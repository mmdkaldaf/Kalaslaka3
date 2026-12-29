# -*- coding: utf-8 -*-
"""SARFIX — گزارش خطاهای ربات به مالک. هر log.error از کد خود پروژه یک گزارش کوتاه می‌شود.
متن خطا، متن کاربر و مقدارها هرگز فرستاده نمی‌شوند؛ فقط نوع خطا و جای آن در کد. پس Secretی درز نمی‌کند."""
import asyncio
import logging
import os
import time
import traceback

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup

import sarfix_bots as b

HERE = os.path.dirname(os.path.abspath(__file__))
SAME_EVERY = 3600  # هر خطای تکراری حداکثر ساعتی یک‌بار
PER_HOUR = 10      # و در مجموع حداکثر این تعداد در ساعت


class ErrorReporter(logging.Handler):
    def __init__(self, loop):
        super().__init__(logging.ERROR)
        self.loop = loop
        self.seen, self.sent, self.tasks = {}, [], set()

    def allow(self, key, now):
        self.sent = [t for t in self.sent if now - t < 3600]
        if now - self.seen.get(key, 0) < SAME_EVERY or len(self.sent) >= PER_HOUR:
            return False
        self.seen[key] = now
        self.sent.append(now)
        return True

    def emit(self, record):
        try:
            if b.STORE.setting("error_reports") != "1":
                return
            kind, where = describe(record)
            if not self.allow((where, kind), time.time()):
                return
            lines = ["⚠️ خطای ربات", f"نوع: {kind}", f"جای کد: {where}"]
            if place := getattr(record, "place", None):
                lines.append(f"هنگام: {place}")
            if code := getattr(record, "code", None):
                lines.append(f"کد پیگیری: {code}")
            self.loop.call_soon_threadsafe(self.send, "\n".join(lines))  # ممکن است از رشته‌ی دیگری باشد
        except Exception:  # گزارش‌دهی خودش نباید خطا بسازد
            self.handleError(record)

    def send(self, text):
        markup = InlineKeyboardMarkup([[Btn("🧯 خطاهای اخیر", callback_data="p:secerr:0")]])
        task = self.loop.create_task(b.notify(0, b.config.OWNER_ID, text, reply_markup=markup))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)


def describe(record):
    """(نوع خطا، فایل و خط)؛ عمیق‌ترین خطِ کدِ خود پروژه."""
    kind, path, line, func = "خطا", record.pathname, record.lineno, record.funcName
    if record.exc_info and record.exc_info[1] is not None:
        kind = type(record.exc_info[1]).__name__
        ours = [f for f in traceback.extract_tb(record.exc_info[2]) if os.path.dirname(f.filename) == HERE]
        if ours:
            path, line, func = ours[-1].filename, ours[-1].lineno, ours[-1].name
    return kind, f"{os.path.basename(path)}:{line} ({func})"


def install():
    """یک‌بار روی ریشه‌ی لاگ‌های پروژه می‌نشیند؛ داخل حلقه‌ی asyncio صدا زده شود."""
    logger = logging.getLogger("sarfix")
    for old in [h for h in logger.handlers if isinstance(h, ErrorReporter)]:
        logger.removeHandler(old)
    handler = ErrorReporter(asyncio.get_running_loop())
    logger.addHandler(handler)
    return handler
