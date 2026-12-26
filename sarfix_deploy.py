# -*- coding: utf-8 -*-
"""SARFIX — استقرار: بررسی متغیرها پیش از شروع، آزمایش Migration روی کپی، نظارت بر کارهای پس‌زمینه و آمادگی سرویس.
این ماژول پیش از تنظیمات برنامه اجرا می‌شود، پس در سطح بالا چیزی از برنامه import نمی‌کند."""
import os, sys, shutil, asyncio, logging, sqlite3, tempfile
from urllib.parse import urlsplit

log = logging.getLogger("sarfix.deploy")
REQUIRED = ("BOT_TOKEN", "OWNER_ID", "API_ID", "API_HASH")
NUMBERS = {"OWNER_ID": int, "API_ID": int, "PORT": int, "FREE_DAILY_BYTES": int, "MAX_FILE_BYTES": int,
           "PUBLIC_TTL_HOURS": float, "PRIVATE_TTL_MINUTES": float, "PRIVATE_MAX_DOWNLOADS": int,
           "QUOTA_RESET_HOUR": int, "TZ_OFFSET_MIN": int, "MAX_CONCURRENT": int}
STATE = {"mother": None, "supervisor": None}


def data_dir():
    return "/data" if os.path.isdir("/data") else "."  # همان قاعده‌ی reader_setup_bot.DATA


def check_env(env):
    """(خطاهای مانع شروع، هشدارها). فقط نام متغیر گزارش می‌شود، هرگز مقدار آن."""
    errors = [f"{name} تعریف نشده است." for name in REQUIRED if not env.get(name, "").strip()]
    for name, kind in NUMBERS.items():
        value = env.get(name, "").strip()
        if value:
            try:
                kind(value)
            except ValueError:
                errors.append(f"{name} باید عدد باشد.")
    warnings = []
    key = (env.get("TOKEN_ENCRYPTION_KEY") or env.get("TOKENENCRYPTIONKEY") or "").strip()
    if not key:
        warnings.append("TOKEN_ENCRYPTION_KEY تعریف نشده؛ Reader و ربات فرزند کار نمی‌کنند.")
    else:
        from cryptography.fernet import Fernet
        try:
            Fernet(key.encode())
        except ValueError:
            errors.append("TOKEN_ENCRYPTION_KEY قالب درستی ندارد (کلید Fernet).")
    url = urlsplit(env.get("PUBLIC_BASE_URL", "").strip())
    if not url.netloc:
        warnings.append("PUBLIC_BASE_URL خالی یا نادرست است؛ لینک دانلود باز نمی‌شود.")
    elif url.scheme != "https":
        warnings.append("PUBLIC_BASE_URL باید با https شروع شود.")
    if env.get("RAILWAY_ENVIRONMENT_ID") and env.get("RAILWAY_VOLUME_MOUNT_PATH") != "/data":
        warnings.append("Volume روی /data وصل نیست؛ با هر Deploy داده‌ها پاک می‌شوند.")
    return errors, warnings


def dry_run(path):
    """Migration روی کپی دیتابیس؛ اصل فایل فقط خوانده می‌شود. خروجی: (نسخه‌ی قبل، نسخه‌ی بعد)."""
    import sarfix_platform as platform
    work = tempfile.mkdtemp()
    try:
        copy_path = os.path.join(work, "check.db")
        source = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
        copy = sqlite3.connect(copy_path)
        try:
            source.backup(copy)
            old = copy.execute("PRAGMA user_version").fetchone()[0]
        finally:
            source.close()
            copy.close()
        store = platform.Platform(copy_path)
        try:
            new = store.one("PRAGMA user_version")[0]
            result = store.one("PRAGMA integrity_check")[0]
        finally:
            store.db.close()
        if result != "ok":
            raise RuntimeError("integrity_check failed after migration")
        return old, new
    finally:
        shutil.rmtree(work, ignore_errors=True)


def guard(argv, env=os.environ):
    """پیش از بازشدن دیتابیس. با --check فقط گزارش می‌دهد و خارج می‌شود."""
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    errors, warnings = check_env(env)
    for text in warnings:
        log.warning(text)
    for text in errors:
        log.error(text)
    checking = "--check" in argv
    if checking:
        path = os.path.join(data_dir(), "sarfix.db")
        if not os.path.exists(path):
            log.info("دیتابیسی در %s نیست؛ در اولین اجرا ساخته می‌شود.", path)
        else:
            try:
                log.info("آزمایش Migration روی کپی: نسخه %s ← %s موفق", *dry_run(path))
            except Exception as e:
                errors.append("migration")
                log.error("آزمایش Migration روی کپی ناموفق: %s", type(e).__name__)
    if errors:
        sys.exit(1)
    if checking:
        sys.exit(0)


class Supervisor:
    """کارهای پس‌زمینه را نگه می‌دارد و هر کدام را که تمام شده یا خطا داده دوباره راه می‌اندازد."""

    def __init__(self, interval=30):
        self.interval, self.factories, self.tasks, self.restarts = interval, {}, {}, {}
        self._watch = None

    def start(self, name, factory):
        self.factories[name], self.restarts[name] = factory, 0
        self.tasks[name] = asyncio.create_task(factory())

    def check(self):
        for name, task in list(self.tasks.items()):
            if not task.done():
                continue
            error = None if task.cancelled() else task.exception()
            log.error("worker %s stopped (%s); restarting", name, type(error).__name__ if error else "no error")
            self.restarts[name] += 1
            self.tasks[name] = asyncio.create_task(self.factories[name]())

    def status(self):
        return {name: (not task.done(), self.restarts[name]) for name, task in self.tasks.items()}

    def watch(self, extra=None, every=10):
        """extra هر `every` نوبت اجرا می‌شود (راه‌اندازی دوباره‌ی ربات‌های فرزند)."""
        async def loop():
            turn = 0
            while True:
                await asyncio.sleep(self.interval)
                turn += 1
                try:
                    self.check()
                    if extra and turn % every == 0:
                        await extra()
                except Exception:
                    log.exception("supervisor failed")

        self._watch = asyncio.create_task(loop())

    async def stop(self):
        tasks = ([self._watch] if self._watch else []) + list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks, self._watch = {}, None


def not_ready():
    """دلیل آماده نبودن ربات مادر، یا None. پیش از post_init (و در تست وب) چیزی بررسی نمی‌شود."""
    mother = STATE["mother"]
    if mother and not (mother.running and mother.updater.running):
        return "bot not polling"
    return None
