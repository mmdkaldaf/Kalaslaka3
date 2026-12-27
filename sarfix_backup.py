# -*- coding: utf-8 -*-
"""SARFIX — پشتیبان رمزشده برای مالک و بازیابی آن.

فایل = Fernet(tar.gz(sarfix.db, readers.json)) با کلید TOKEN_ENCRYPTION_KEY. کلید داخل فایل نیست و هیچ
متغیر محیطی هم در آن نمی‌رود؛ توکن ربات‌ها و Sessionها در خود دیتابیس هم رمز شده‌اند.
بازکردن دستی:  python sarfix_backup.py <فایل> <پوشه>   (همان متغیر محیطی لازم است)"""
import asyncio
import io
import json
import logging
import os
import sqlite3
import sys
import tarfile
import tempfile
import time

from cryptography.fernet import InvalidToken
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup, InputFile
from telegram.error import TelegramError

import reader_setup_bot as rs
import sarfix_core as core
import sarfix_migrations as migrations

log = logging.getLogger("sarfix.backup")
DB_NAME, READERS_NAME = "sarfix.db", "readers.json"
SEND_LIMIT = 49 * 1024 ** 2  # سقف ارسال فایل با Bot API
GET_LIMIT = 20 * 1024 ** 2   # سقف دریافت فایل با Bot API


def pack(db_path):
    """(نام فایل، بایت‌های رمزشده) از یک کپی سالم دیتابیس."""
    if not rs.fernet:
        raise core.UserError("TOKEN_ENCRYPTION_KEY تنظیم نشده؛ پشتیبان بدون رمز فرستاده نمی‌شود.")
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        tar.add(db_path, DB_NAME)
        if os.path.exists(rs.FILE):
            tar.add(rs.FILE, READERS_NAME)
    name = os.path.basename(db_path).removesuffix(".db") + ".backup"
    return name, rs.fernet.encrypt(raw.getvalue())


def decrypt(data, directory):
    """فایل‌های شناخته‌شده را در پوشه می‌نویسد؛ مسیرهای داخل آرشیو نادیده گرفته می‌شوند."""
    try:
        raw = rs.fernet.decrypt(bytes(data))
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers()
                     if m.isfile() and m.name in (DB_NAME, READERS_NAME)}
    except (AttributeError, InvalidToken, tarfile.TarError, OSError, EOFError, ValueError):
        raise core.UserError("این فایل پشتیبانِ این سرویس نیست یا با کلید دیگری رمز شده است.")
    if DB_NAME not in files:
        raise core.UserError("دیتابیس داخل این فایل نیست.")
    for name, content in files.items():
        with open(os.path.join(directory, name), "wb") as f:
            f.write(content)
    return files


def open_copy(data, directory):
    """پشتیبان را باز، بررسی و روی کپی موقت Migrate می‌کند. خروجی: (Platform، فایل‌ها)."""
    import sarfix_platform as platform
    files = decrypt(data, directory)
    path = os.path.join(directory, DB_NAME)
    try:
        if READERS_NAME in files:
            json.loads(files[READERS_NAME])
        check = sqlite3.connect(path)
        try:
            healthy = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            version = check.execute("PRAGMA user_version").fetchone()[0]
        finally:
            check.close()
        if not healthy or not 1 <= version <= len(migrations.MIGRATIONS):
            raise core.UserError("دیتابیس پشتیبان خراب است یا از نسخه‌ی تازه‌تری آمده.")
        return platform.Platform(path), files
    except (sqlite3.Error, ValueError, RuntimeError):
        raise core.UserError("دیتابیس پشتیبان خوانده نشد.")


def inspect(data):
    """خلاصه‌ی محتوای پشتیبان برای صفحه‌ی تأیید."""
    with tempfile.TemporaryDirectory() as tmp:
        copy, _ = open_copy(data, tmp)
        try:
            users, bots, rows = [copy.one(f"SELECT COUNT(*) FROM {t}")[0] for t in ("users", "bots", "ledger")]
            last = copy.one("SELECT MAX(created_at) FROM audit")[0]
        finally:
            copy.db.close()
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(last)) if last else "—"
    return f"آخرین رویداد ثبت‌شده: {when}\nکاربران: {users} · ربات‌ها: {bots} · ردیف دفترکل: {rows}"


async def send(path=None):
    """پشتیبان رمزشده را برای مالک می‌فرستد؛ نتیجه را برمی‌گرداند و خطا را ثبت می‌کند."""
    import sarfix_bots as b
    application = b.CHILDREN.get(0)
    if not application:
        return False
    try:
        name, data = pack(path or b.backup())
        if len(data) > SEND_LIMIT:
            raise core.UserError("حجم پشتیبان از سقف ارسال تلگرام بیشتر است؛ روی Volume نگه داشته شد.")
        await application.bot.send_document(
            b.rs.OWNER_ID, document=InputFile(data, filename=name),
            caption="💾 پشتیبان رمزشده. بدون TOKEN_ENCRYPTION_KEY باز نمی‌شود؛ کلید را جای امن نگه دار.",
            reply_markup=InlineKeyboardMarkup([[Btn("♻️ بازیابی از فایل", callback_data="p:rst")]]))
        return True
    except core.UserError as e:
        await b.notify(0, b.rs.OWNER_ID, f"⚠️ پشتیبان فرستاده نشد: {e}")
    except (TelegramError, OSError) as e:
        code = b.record_error(e, "ارسال پشتیبان")
        log.error("backup not sent (%s): %s", code, type(e).__name__, extra={"code": code})
    return False


async def restore(data, actor):
    """دیتابیس فعلی با پشتیبان جایگزین می‌شود؛ اول از وضعیت فعلی کپی برمی‌دارد."""
    import sarfix_bots as b
    import sarfix_downloads as downloads
    import sarfix_stream as stream
    with tempfile.TemporaryDirectory() as tmp:
        copy, files = open_copy(data, tmp)  # فایل خراب پیش از دست‌زدن به چیزی رد می‌شود
        try:
            os.makedirs(b.BACKUP_DIR, exist_ok=True)
            migrations.verified_copy(b.STORE.db, os.path.join(b.BACKUP_DIR, "before-restore.db"))
            await downloads.shutdown()  # کار نیمه‌تمام نباید روی دیتابیس تازه بنویسد
            stream.CLOSING = False
            for bot_id in [i for i in b.CHILDREN if i != 0]:
                await b.stop_child(bot_id)
            copy.db.backup(b.STORE.db)
        finally:
            copy.db.close()
    if READERS_NAME in files:
        rs.save(json.loads(files[READERS_NAME]))
    settle(b)
    b.STORE.audit(actor, "restore", "from file")
    await b.start_children()


def settle(b):
    """کارها و پیام‌های نیمه‌تمامِ زمانِ پشتیبان دوباره اجرا نمی‌شوند (دوباره‌فرستادن و دوباره‌کسرکردن ندارد)."""
    for job in b.STORE.q("SELECT id, link_id FROM jobs WHERE status = 'running'"):
        b.STORE.finish_job(job["id"], "interrupted", error="بازیابی پشتیبان")
        b.app_core.fail_link(job["link_id"])
    b.STORE.db.execute("UPDATE deliveries SET status = 'cancelled' WHERE status IN ('pending','sending')")
    b.STORE.recover(b.CFG.files_dir)


# ---------------- تلگرام ----------------
async def on_file(update, ctx):
    """فایلی که مالک برای بازیابی فرستاده: بررسی و درخواست تأیید."""
    document = update.message.document
    if not document:
        raise core.UserError("فایل ‎.backup را به‌صورت «فایل» بفرست.")
    if (document.file_size or 0) > GET_LIMIT:
        raise core.UserError("ربات فایل بزرگ‌تر از ۲۰ مگابایت را نمی‌گیرد؛ راهنمای بازیابی دستی در README است.")
    data = bytes(await (await ctx.bot.get_file(document.file_id)).download_as_bytearray())
    summary = inspect(data)
    ctx.user_data.pop("ask", None)
    ctx.user_data["restore"] = data
    await update.message.reply_text(
        f"♻️ بازیابی این پشتیبان؟\n{summary}\n\nهمه‌ی تغییرهای بعد از آن (کاربران، پرداخت‌ها، موجودی‌ها) از بین "
        "می‌رود. از وضعیت فعلی یک کپی روی Volume می‌ماند.",
        reply_markup=InlineKeyboardMarkup([[Btn("بله، بازیابی شود", callback_data="p:rsty")],
                                           [Btn("انصراف", callback_data="p:rstn")]]))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python sarfix_backup.py <file.backup> <directory>")
    os.makedirs(sys.argv[2], exist_ok=True)
    with open(sys.argv[1], "rb") as source:
        print(", ".join(decrypt(source.read(), sys.argv[2])))
