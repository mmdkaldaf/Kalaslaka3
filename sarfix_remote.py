# -*- coding: utf-8 -*-
"""SARFIX — خواندن مستقیم فایل از تلگرام، تکه‌به‌تکه و از هر نقطه، بدون ذخیره روی دیسک.

هر درخواست کاربر خودش از همان بایتی که خواسته (Range) می‌خواند و تکه‌ی بعدی فقط وقتی گرفته می‌شود که
قبلی فرستاده شده باشد؛ پس حافظه‌ی هر اتصال به اندازه‌ی یک تکه است."""
import asyncio
from contextlib import AsyncExitStack

from telethon.errors import FloodWaitError, ServerError, FileReferenceExpiredError

REQUEST = 512 * 1024   # بیشترین تکه‌ی MTProto؛ شروع خواندن باید مضرب آن باشد
TIMEOUT = 60           # ثانیه برای اتصال یا هر تکه
RETRIES = 3            # تلاش دوباره از همان بایت
BACKOFF = 1
PER_LINK, TOTAL = 8, 32  # اتصال هم‌زمان (مدیر دانلودها چند تکه موازی می‌گیرند)
ACTIVE = {}            # شماره‌ی لینک -> تعداد اتصال باز
TRANSIENT = (ConnectionError, TimeoutError, OSError, ServerError, FileReferenceExpiredError)


class Gone(Exception):
    """فایل دیگر از تلگرام قابل دریافت نیست؛ متنش به کاربر نشان داده می‌شود."""


def busy(link_id):
    return ACTIVE.get(link_id, 0) >= PER_LINK or sum(ACTIVE.values()) >= TOTAL


def location(msg):
    """(فایل برای iter_download، شماره‌ی DC). برای عکس، بزرگ‌ترین اندازه (همان msg.file.size)."""
    photo = getattr(msg, "photo", None)
    if not getattr(photo, "sizes", None):
        return msg.document or photo, None
    from telethon import types
    largest = max(photo.sizes, key=lambda s: max(getattr(s, "sizes", None) or [getattr(s, "size", 0)]))
    return types.InputPhotoFileLocation(id=photo.id, access_hash=photo.access_hash,
                                        file_reference=photo.file_reference, thumb_size=largest.type), photo.dc_id


class Source:
    """opener() یک context manager است که (client, msg) می‌دهد؛ پس از خطای موقت دوباره صدا زده می‌شود."""

    def __init__(self, opener, size, offset):
        self.opener, self.size, self.pos = opener, size, offset
        self.stack = self.chunks = None

    async def _open(self):
        self.stack = AsyncExitStack()
        client, msg = await self.stack.enter_async_context(self.opener())
        media, dc_id = location(msg)
        aligned = self.pos - self.pos % REQUEST
        self.skip = self.pos - aligned
        self.chunks = client.iter_download(media, offset=aligned, request_size=REQUEST, file_size=self.size,
                                           dc_id=dc_id)

    async def read(self):
        """تکه‌ی بعدی از self.pos."""
        for attempt in range(RETRIES + 1):
            try:
                async with asyncio.timeout(TIMEOUT):
                    if self.chunks is None:
                        await self._open()
                    chunk = b""
                    while not chunk:
                        chunk = bytes(await anext(self.chunks))
                        chunk, self.skip = chunk[self.skip:], max(self.skip - len(chunk), 0)
                self.pos += len(chunk)
                return chunk
            except StopAsyncIteration:  # تلگرام کمتر از حجم اعلامی داد
                error = ConnectionError("short file from Telegram")
            except FloodWaitError as e:
                if e.seconds > TIMEOUT:
                    raise
                error = e
            except TRANSIENT as e:
                error = e
            await self.close()
            if attempt == RETRIES:
                raise error
            await asyncio.sleep(error.seconds if isinstance(error, FloodWaitError) else BACKOFF * 2 ** attempt)

    async def close(self):
        chunks, stack = self.chunks, self.stack
        self.chunks = self.stack = None
        try:
            if hasattr(chunks, "close"):
                await chunks.close()  # فرستنده‌ی قرضی DC دیگر را پس می‌دهد
        finally:
            if stack:
                await stack.aclose()
