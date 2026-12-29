# -*- coding: utf-8 -*-
"""SARFIX — ارسال فایل به کاربر: قطعه‌ها از تلگرام خوانده و همان لحظه فرستاده می‌شوند، بدون دیسک."""
import os, asyncio, logging, mimetypes
from email.utils import formatdate
from urllib.parse import quote
from aiohttp import web

STALL = 600         # ثانیه بدون هیچ پیشرفت ← اتصال قطع می‌شود (کاربر بعداً ادامه می‌دهد)
CLOSING = False     # هنگام خاموش شدن، ارسال‌های منتظر رها می‌شوند
BACKOFF = 1         # ضریب مکث پیش از تلاش دوباره؛ در تست‌ها کوچک می‌شود


# ---------------- ارسال به کاربر ----------------
def etag(row):
    return f'"{os.path.basename(row["path"])[:32]}-{row["size"]}"'


def byte_range(request, row):
    """(وضعیت HTTP، شروع، پایان). حجم کامل از دیتابیس است، نه از فایلِ در حال رشد."""
    size = row["size"]
    condition = request.headers.get("If-Range")
    if condition:
        if condition.startswith(('"', "W/")):
            if condition != etag(row):
                return 200, 0, size
        else:
            when = request.if_range
            if when is None or row["created_at"] > when.timestamp():
                return 200, 0, size
    if "Range" not in request.headers:
        return 200, 0, size
    try:
        start_at, stop, _ = request.http_range.indices(size)
    except ValueError:
        return 416, 0, 0
    if start_at >= stop:
        return 416, 0, 0
    return 206, start_at, stop


async def _respond(request, row):
    """سرآیندها را می‌فرستد. خروجی: (پاسخ، شروع، پایان)؛ شروع و پایان برابر یعنی بدنه‌ای نیست."""
    status, pos, stop = byte_range(request, row)
    name = row["filename"]
    headers = {
        "Content-Type": mimetypes.guess_type(name)[0] or "application/octet-stream",
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name),
        "Accept-Ranges": "bytes", "ETag": etag(row), "Last-Modified": formatdate(row["created_at"], usegmt=True),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'"}
    if status == 416:
        headers["Content-Range"] = f"bytes */{row['size']}"
        return web.Response(status=416, headers=headers), 0, 0
    if status == 206:
        headers["Content-Range"] = f"bytes {pos}-{stop - 1}/{row['size']}"
    response = web.StreamResponse(status=status, headers=headers)
    response.content_length = stop - pos
    await response.prepare(request)
    if request.method == "HEAD":
        return response, 0, 0
    return response, pos, stop


def _connected(request):
    return request.transport is not None and not request.transport.is_closing()


def _cut(request, response):
    """با Content-Length ناقص بسته می‌شود تا مرورگر فایل را کامل حساب نکند."""
    response.force_close()
    if request.transport is not None:
        request.transport.close()


async def relay(request, row, source, refresh, log, retries):
    """از تلگرام مستقیم به کاربر. source.chunks(offset) قطعه‌ها را می‌دهد؛ پس از خطای دریافت از همان بایت
    ادامه می‌دهد. سرعت دریافت با سرعت کاربر تنظیم می‌شود، چون قطعه‌ی بعدی پس از ارسال قبلی خواسته می‌شود."""
    response, pos, stop = await _respond(request, row)
    if pos >= stop:
        return response
    first, chunks, tries, ok = pos, None, 0, False
    try:
        while pos < stop and not CLOSING and _connected(request) and refresh() is not None:
            try:
                chunks = chunks or source.chunks(pos)
                chunk = await anext(chunks, None)
                if not chunk:
                    raise ConnectionError("short file from Telegram")
            except Exception as e:
                tries += 1
                source.broken()
                if chunks:
                    await chunks.aclose()
                    chunks = None
                await source.close()
                if tries > retries:
                    logging.getLogger("sarfix.relay").warning("link %s stopped: %s", row["id"], type(e).__name__)
                    break
                await asyncio.sleep(min(2 ** tries, 10) * BACKOFF)
                continue
            chunk = chunk[:stop - pos]
            await asyncio.wait_for(response.write(chunk), STALL)
            pos += len(chunk)
            tries = 0
        ok = pos >= stop
        if ok:
            await response.write_eof()
    except (ConnectionError, asyncio.TimeoutError):  # کاربر قطع کرد یا مدت‌ها چیزی نگرفت
        pass
    finally:
        if chunks:
            await chunks.aclose()
        log(pos - first, ok)
    if not ok:
        _cut(request, response)
    return response
