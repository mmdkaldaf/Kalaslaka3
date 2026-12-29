# -*- coding: utf-8 -*-
"""SARFIX — منبع تلگرام برای ارسال بدون ذخیره: قطعه‌های فایل از هر جای دلخواه مستقیم خوانده می‌شوند.

چیزی روی دیسک نوشته نمی‌شود. اتصال، خود ربات از راه MTProto است (bots.bot_reader) و میان درخواست‌ها مشترک."""
import time, asyncio, logging
from contextlib import AsyncExitStack
from telethon import utils
from telethon.tl.types import InputPhotoFileLocation

import sarfix_core as core

log = logging.getLogger("sarfix.relay")
CHUNK = 512 * 1024      # بزرگ‌ترین قطعه‌ی upload.getFile؛ شروع هر درخواست باید مضرب آن باشد
TIMEOUT = 60            # ثانیه برای باز کردن منبع یا رسیدن یک قطعه
CACHE = 60              # ثانیه؛ پیام پیداشده برای درخواست‌های بعدی همان لینک
_found = {}             # کلید لینک -> (انقضا، پیام)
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
    """connect: سازنده‌ی اتصال ربات؛ locate(client) پیام را پس از همه‌ی بررسی‌ها می‌دهد."""

    def __init__(self, key, size, connect, locate, gate, priority):
        self.key, self.size, self.connect, self.locate = key, size, connect, locate
        self.gate, self.priority = gate, priority
        self.stack = self.client = self.msg = None

    async def open(self):
        if self.client:
            return
        cached = _found.get(self.key)
        if cached and cached[0] <= time.monotonic():
            cached = None
        stack, client = AsyncExitStack(), None
        try:
            async with asyncio.timeout(TIMEOUT):
                client = await stack.enter_async_context(self.connect())
                msg = cached[1] if cached else await self.locate(client)
        except Exception as e:
            await stack.aclose()
            # UserError پس از اتصال یعنی خود فایل مشکل دارد؛ پیش از اتصال (ربات خاموش) گذرا است
            if isinstance(e, core.UserError) and client is not None:
                raise Gone(str(e)) from e
            log.warning("open source failed: %s", type(e).__name__)
            raise Unavailable(type(e).__name__) from e
        except BaseException:
            await stack.aclose()
            raise
        now = time.monotonic()
        for key in [k for k, v in _found.items() if v[0] <= now]:
            del _found[key]
        if not cached:
            _found[self.key] = (now + CACHE, msg)
        self.stack, self.client, self.msg = stack, client, msg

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
        """خطا در دریافت: پیام دوباره گرفته شود (مثلاً file_reference منقضی)."""
        _found.pop(self.key, None)

    async def close(self):
        stack, self.stack, self.client = self.stack, None, None
        if stack:
            await stack.aclose()
