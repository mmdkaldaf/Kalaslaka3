# -*- coding: utf-8 -*-
"""SARFIX — منبع تلگرام برای ارسال بدون ذخیره: قطعه‌های فایل از هر جای دلخواه مستقیم خوانده می‌شوند.

چیزی روی دیسک نوشته نمی‌شود. درخواست‌های هم‌زمان (مثل چند Range) یک اتصال Reader مشترک دارند."""
import time, asyncio, logging
from contextlib import asynccontextmanager, AsyncExitStack
from telethon import utils
from telethon.errors import (ChannelPrivateError, FloodWaitError, UsernameNotOccupiedError,
                             UsernameInvalidError)
from telethon.tl.types import InputPhotoFileLocation

import reader_setup_bot as rs
import sarfix_core as core

log = logging.getLogger("sarfix.relay")
CHUNK = 512 * 1024      # بزرگ‌ترین قطعه‌ی upload.getFile؛ شروع هر درخواست باید مضرب آن باشد
TIMEOUT = 60            # ثانیه برای باز کردن منبع یا رسیدن یک قطعه
CACHE = 60              # ثانیه؛ پیام پیداشده برای درخواست‌های بعدی همان لینک
_pool = {}              # نام Reader -> اتصال مشترک
_found = {}             # کلید لینک -> (انقضا، نام Reader، پیام)
ACTIVE = {}             # شماره‌ی لینک -> تعداد دریافت در حال ارسال


class Gone(Exception):
    """فایل دیگر قابل دریافت نیست (پاک، عوض یا محافظت شده)."""


class Unavailable(Exception):
    """خطای گذرا؛ کمی بعد دوباره."""


def acquire(link_id, per_link, total):
    """جای یک اتصال؛ False یعنی سقف همین لینک یا کل سرویس پر است."""
    if ACTIVE.get(link_id, 0) >= per_link or sum(ACTIVE.values()) >= total:
        return False
    ACTIVE[link_id] = ACTIVE.get(link_id, 0) + 1
    return True


def release(link_id):
    ACTIVE[link_id] -= 1
    if not ACTIVE[link_id]:
        del ACTIVE[link_id]


@asynccontextmanager
async def shared(name, factory):
    """یک اتصال برای همه‌ی درخواست‌های هم‌زمان؛ با رفتن آخرین نفر بسته می‌شود."""
    entry = _pool.get(name)
    if not entry:
        cm = factory()
        entry = _pool[name] = {"cm": cm, "client": asyncio.ensure_future(cm.__aenter__()), "users": 0}
    entry["users"] += 1
    try:
        try:
            client = await asyncio.shield(entry["client"])
        except BaseException:
            forget(name, entry)
            raise
        yield client
    finally:
        entry["users"] -= 1
        if not entry["users"]:
            forget(name, entry)
            task = entry["client"]
            if not task.done():
                task.cancel()
            elif not task.cancelled() and not task.exception():
                await entry["cm"].__aexit__(None, None, None)


def forget(name, entry=None):
    """اتصال خراب به درخواست بعدی داده نشود."""
    if entry is None or _pool.get(name) is entry:
        _pool.pop(name, None)


def location(msg):
    """(آرگومان iter_download، گزینه‌ها)."""
    photo = msg.photo
    if not photo:
        return msg.document, {}
    best = max(photo.sizes, key=utils._photo_size_byte_count)  # همان اندازه‌ای که msg.file.size می‌گوید
    return (InputPhotoFileLocation(id=photo.id, access_hash=photo.access_hash,
                                   file_reference=photo.file_reference, thumb_size=best.type),
            {"dc_id": photo.dc_id})


class TelegramFile:
    """openers: [(نام، سازنده‌ی اتصال)]؛ locate(client) پیام را پس از همه‌ی بررسی‌ها می‌دهد."""

    def __init__(self, key, size, openers, locate, gate, priority, failed):
        self.key, self.size, self.openers, self.locate = key, size, openers, locate
        self.gate, self.priority, self.failed = gate, priority, failed
        self.stack = self.client = self.msg = self.name = None

    async def open(self):
        if self.client:
            return
        cached = _found.get(self.key)
        openers = self.openers
        if cached and cached[0] > time.monotonic():
            openers = sorted(openers, key=lambda o: o[0] != cached[1])
        else:
            cached = None
        if not openers:
            raise Unavailable("no reader")
        temporary = None
        for i, (name, factory) in enumerate(openers):
            stack, client = AsyncExitStack(), None
            try:
                async with asyncio.timeout(TIMEOUT):
                    client = await stack.enter_async_context(shared(name, factory))
                    msg = cached[2] if cached and cached[1] == name else await self.locate(client)
            except (rs.NoAccess, ChannelPrivateError) as e:  # مشکل عضویت همین Reader
                await stack.aclose()
                if i == len(openers) - 1 and not temporary:
                    raise Gone("Reader به این کانال دسترسی ندارد.") from e
            except (UsernameNotOccupiedError, UsernameInvalidError) as e:
                await stack.aclose()
                raise Gone("کانال پیدا نشد.") from e
            except Exception as e:
                # UserError پس از اتصال یعنی خود فایل مشکل دارد؛ پیش از اتصال (ربات خاموش) گذرا است
                if isinstance(e, core.UserError) and client is not None:
                    await stack.aclose()
                    raise Gone(str(e)) from e
                temporary = e
                forget(name)
                await stack.aclose()
                if isinstance(e, (RuntimeError, FloodWaitError, ConnectionError, KeyError)):
                    self.failed(name, type(e).__name__)
                log.warning("open source failed: %s", type(e).__name__)
            except BaseException:
                await stack.aclose()
                raise
            else:
                now = time.monotonic()
                for key in [k for k, v in _found.items() if v[0] <= now]:
                    del _found[key]
                if not (cached and cached[1] == name):
                    _found[self.key] = (now + CACHE, name, msg)
                self.stack, self.client, self.msg, self.name = stack, client, msg, name
                return
        raise Unavailable(type(temporary).__name__)

    async def chunks(self, offset):
        """قطعه‌ها از offset تا پایان فایل."""
        await self.open()
        target, options = location(self.msg)
        first = offset - offset % CHUNK
        skip = offset - first
        iterator = self.client.iter_download(target, offset=first, request_size=CHUNK, file_size=self.size,
                                             **options)
        try:
            while True:
                # سقف هم‌زمانی فقط برای دریافت هر قطعه؛ کاربر کند نوبت دیگران را نگه نمی‌دارد
                async with self.gate.slot(self.priority):
                    chunk = await asyncio.wait_for(anext(iterator, None), TIMEOUT)
                if not chunk:
                    return
                if skip:
                    chunk, skip = chunk[skip:], 0
                yield chunk
        finally:
            if getattr(iterator, "_sender", None):  # اتصال DC دیگر پس داده شود
                await iterator.close()

    def broken(self):
        """خطا در دریافت: پیام و اتصال دوباره گرفته شوند (مثلاً file_reference منقضی)."""
        _found.pop(self.key, None)
        if self.name:
            forget(self.name)

    async def close(self):
        stack, self.stack, self.client = self.stack, None, None
        if stack:
            await stack.aclose()
