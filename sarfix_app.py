# -*- coding: utf-8 -*-
"""SARFIX v0 — ربات مادر: فایل ارسالی یا فورواردشده ← لینک مستقیم موقت (استریم از تلگرام، بدون دیسک).
اجرا: python sarfix_app.py  (با --check فقط متغیرها و Migration روی کپی بررسی می‌شود)
هندلرهای ربات (مادر و فرزند) در sarfix_bots.py و قواعد داده در sarfix_platform.py است.
متغیرهای لازم: BOT_TOKEN OWNER_ID API_ID API_HASH TOKEN_ENCRYPTION_KEY PUBLIC_BASE_URL
اختیاری: OPEN_TO_PUBLIC=1  ALLOWED_IDS=1,2  FREE_DAILY_BYTES  MAX_FILE_BYTES  PUBLIC_TTL_HOURS ..."""
import os, re, sys, time, asyncio, logging, secrets, hashlib, hmac, heapq, itertools
from contextlib import asynccontextmanager
from aiohttp import web

import sarfix_deploy as deploy

if __name__ == "__main__":  # پیش از خواندن تنظیمات و بازشدن دیتابیس
    deploy.guard(sys.argv[1:])

import sarfix_config as config
import sarfix_core as core
import sarfix_platform as platform
import sarfix_relay as relay
import sarfix_stream as stream

log = logging.getLogger("sarfix")
GB = 1024 ** 3


class Cfg:
    base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    port = int(os.environ.get("PORT", "8080"))
    data = config.DATA
    files_dir = os.path.join(config.DATA, "files")
    free_daily = int(os.environ.get("FREE_DAILY_BYTES", str(GB)))
    max_file = int(os.environ.get("MAX_FILE_BYTES", str(400 * 1024 ** 2)))     # برای تست؛ بعداً از پنل
    public_ttl = int(float(os.environ.get("PUBLIC_TTL_HOURS", "24")) * 3600)
    reset_hour = int(os.environ.get("QUOTA_RESET_HOUR", "0"))
    tz_min = int(os.environ.get("TZ_OFFSET_MIN", "210"))
    max_concurrent = int(os.environ.get("MAX_CONCURRENT", "3"))
    open_public = os.environ.get("OPEN_TO_PUBLIC", "0") == "1"
    allowed = {config.OWNER_ID} | {int(x) for x in os.environ.get("ALLOWED_IDS", "").split(",") if x.strip().isdigit()}
    secret = hmac.new(hashlib.sha256((config.KEY or "no-key").encode()).digest(), b"sarfix-links", hashlib.sha256).digest()


CFG = Cfg()
os.makedirs(CFG.files_dir, exist_ok=True)
STORE = platform.Platform(os.path.join(CFG.data, "sarfix.db"))


class Gate:
    """سقف دانلود هم‌زمان کل سرویس؛ مقدار هر بار خوانده می‌شود تا تغییر از پنل بدون ری‌استارت اثر کند.
    صف اولویت‌دار است: عدد کوچک‌تر زودتر، و در اولویت برابر به ترتیب ورود."""

    def __init__(self, limit):
        self.limit, self.active, self._cond = limit, 0, asyncio.Condition()
        self._waiting, self._seq = [], itertools.count()

    async def acquire(self, priority=1):
        key = (priority, next(self._seq))
        async with self._cond:
            heapq.heappush(self._waiting, key)
            try:
                await self._cond.wait_for(lambda: self._waiting[0] == key and self.active < self.limit())
                self.active += 1
            finally:  # لغو در صف هم باید نوبت را آزاد کند
                self._waiting.remove(key)
                heapq.heapify(self._waiting)
                self._cond.notify_all()

    async def release(self):
        self.active -= 1  # پیش از await تا لغو هم‌زمان، ظرفیت را گم نکند
        async with self._cond:
            self._cond.notify_all()

    @asynccontextmanager
    async def slot(self, priority=1):
        await self.acquire(priority)
        try:
            yield
        finally:
            await self.release()

    async def __aenter__(self):
        await self.acquire()

    async def __aexit__(self, *exc):
        await self.release()


SEM = Gate(lambda: STORE.limit("max_concurrent", CFG))
def log_speed(stage, nbytes, started, ok=True, **ids):
    """زمان و سرعت یک مرحله. فقط شماره‌ی کار/لینک و حجم؛ توکن، آدرس، نام فایل و IP ثبت نمی‌شوند."""
    seconds = max(time.monotonic() - started, 1e-6)
    log.info("speed stage=%s %s status=%s bytes=%s seconds=%.2f MB/s=%s", stage,
             " ".join(f"{k}={v}" for k, v in ids.items()), "ok" if ok else "failed", nbytes, seconds,
             f"{nbytes / 1024 ** 2 / seconds:.2f}" if ok else "-")


PROTECTED = ("🔒 این پیام «محافظت‌شده» است و طبق قوانین سرویس دانلودش ممکن نیست. "
             "(فرستنده می‌تواند موقتاً Restrict Saving Content را خاموش کند.)")


UserError = core.UserError


def safe_name(name):
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", name or "file").strip(". ") or "file"
    return name[:120]


def file_key(msg, bot_id, uid):
    """شناسه‌ی پایدار فایل تلگرام؛ همان فایل از هر پیام یا ربات یک بار دریافت می‌شود."""
    media = getattr(msg.photo, "id", None) or getattr(msg.document, "id", None)
    if media:
        source = f"{'photo' if msg.photo else 'document'}:{media}"
    else:
        source = f"upload:{bot_id}:{uid}:{msg.id}"
    return hashlib.sha256(f"{source}:{msg.file.size}".encode()).hexdigest()[:32]


def link_url(row, cfg=None, store=None, rotate=False):
    """آدرس لینک از شماره و «نسل» آن ساخته می‌شود تا پس از تلاش دوباره یا Restart همان آدرس قبلی باشد.
    rotate=True آدرس تازه می‌دهد و قبلی را از کار می‌اندازد. خود توکن ذخیره نمی‌شود."""
    cfg, store = cfg or CFG, store or STORE
    gen = row["gen"]
    if rotate or gen is None:
        gen = (gen or 0) + 1
    token, token_hash = core.derive_token(cfg.secret, f"link:{row['id']}:{row['created_at']}:{gen}")
    if gen != row["gen"]:
        store.set_link_token(row["id"], token_hash, gen)
    return f"{cfg.base_url}/d/{token}"


def fail_link(link_id, store=None):
    """لینک ناتمام (مانده از نسخه‌ی قبل یا کار لغوشده)؛ دیگر چیزی تحویل نمی‌دهد."""
    store = store or STORE
    row = store.link(link_id)
    if row and row["state"] != "ready":
        store.set_link(link_id, state="failed")


async def find_message(client, msg_id, uid):
    """پیامِ فایل در گفت‌وگوی همین کاربر با ربات (MTProto)."""
    msg = await client.get_messages(None, ids=msg_id)
    if msg is None or getattr(msg.peer_id, "user_id", None) != uid:
        raise UserError("فایل پیدا نشد (شاید پیام پاک شده)؛ دوباره بفرست.")
    if not (msg.photo or msg.document) or not msg.file:
        raise UserError("این پیام فایل ندارد (فقط متن است).")
    if getattr(msg, "noforwards", False):
        raise UserError(PROTECTED)
    return msg


async def process_file(msg_id, uid, cfg, store, bot_cm, bot_id=0, job_id=None, timeout=None):
    """لینک فوری برای فایل ارسالی: فقط بررسی، کسر سهمیه و ساخت لینک؛ چیزی دانلود یا نوشته نمی‌شود.
    فایل هنگام باز شدن لینک از تلگرام خوانده می‌شود. اتصال ربات تزریق می‌شود تا قابل تست باشد."""
    async with asyncio.timeout(timeout):
        async with bot_cm() as client:
            msg = await find_message(client, msg_id, uid)
    if not msg.file.size:  # بدون حجم دقیق، Content-Length و Range ممکن نیست
        raise UserError("تلگرام حجم این فایل را اعلام نکرده؛ دانلودش ممکن نیست.")
    size = msg.file.size
    if size > max(store.limit("max_file_mb", cfg), store.free_limits(cfg)[1],
                  max((x["max_file_bytes"] or 0 for x in store.active_subs(bot_id, uid)), default=0)):
        raise UserError(f"حجم فایل ({core.human_bytes(size)}) بیشتر از سقف مجاز است.")

    # از اینجا تا ثبت لینک await نیست، تا دو درخواست هم‌زمان دو کسر نسازند
    path = os.path.join(cfg.files_dir, file_key(msg, bot_id, uid))  # فقط شناسه‌ی فایل؛ چیزی ذخیره نمی‌شود
    ttl = store.limit("public_ttl_hours", cfg)
    name = safe_name(msg.file.name or f"file_{msg.id}{msg.file.ext or ''}")

    def result(row):
        return {"url": link_url(row, cfg, store), "link_id": row["id"], "size": row["size"],
                "ttl": ttl, "max": row["max_downloads"], "name": row["filename"]}

    job = store.job(job_id) if job_id else None
    row = store.link(job["link_id"]) if job and job["link_id"] else None
    if row:
        if row["path"] != path or row["state"] == "failed" or row["revoked"] or row["deleted"]:
            raise UserError("این لینک دیگر معتبر نیست؛ فایل را دوباره بفرست.")
    else:
        old = store.reusable_link(bot_id, uid, path, "upload", None)
        if old:  # لینک زنده‌ی همین کاربر برای همین فایل: سهمیه دوباره کم نمی‌شود
            if job_id:
                store.set_job(job_id, link_id=old["id"])
            return result(old)

    usage = store.begin_usage(bot_id, uid, size, cfg, job_id)
    try:
        with store.tx():  # کسر سهمیه و ساخت لینک با هم، تا Restart دوباره کسر نکند
            usage.commit(size)
            if row:
                store.set_link(row["id"], state="ready")
                link_id = row["id"]
            else:
                link_id = store.add_link(secrets.token_hex(32), uid, path, name, size, "upload", ttl, None,
                                         bot_id=bot_id, chat_id=None)
                if job_id:  # اجرای دوباره‌ی همین کار، همین لینک را ادامه می‌دهد
                    store.set_job(job_id, link_id=link_id)
    except BaseException:
        usage.release()
        raise
    return result(store.link(link_id))


def ttl_text(ttl):
    return f"{ttl // 3600} ساعت" if ttl >= 3600 else f"{ttl // 60} دقیقه"


def purge(row):
    STORE.mark_deleted(row["id"])


def purge_readers():
    """حذف Sessionهای حساب Reader که نسخه‌های قبل روی دیسک و دیتابیس گذاشته‌اند؛ تکرارش بی‌اثر است."""
    removed = STORE.purge_readers()
    for name in ("readers.json", "readers.json.tmp", os.path.join("backups", "readers.json.bak")):
        try:
            os.remove(os.path.join(CFG.data, name))
            removed += 1
        except FileNotFoundError:
            pass
    if removed:
        log.info("removed stored reader sessions (%s items)", removed)


# ---------------- سرور فایل ----------------
GONE = {"expired": "لینک منقضی شده است.", "limit": "سقف دفعات دانلود این لینک تمام شده است.",
        "revoked": "این لینک حذف شده است."}
FAILED = "دریافت این فایل از تلگرام کامل نشد و لینک باطل شد. فایل را دوباره برای ربات بفرست."
LINK_REMOVED = "دانلود از لینک تلگرام حذف شده است؛ خود فایل را برای ربات فوروارد کن."


def link_job(row):
    """کاری که این لینک را ساخته؛ پیام تلگرامِ منبع را می‌دهد."""
    return STORE.one("SELECT chat, msg_id FROM jobs WHERE link_id = ? AND chat IS NOT NULL ORDER BY id DESC",
                     row["id"])


def telegram_file(row, msg_id):
    """منبع ارسال؛ بررسی‌های زمان ساخت لینک با هر دریافت دوباره انجام می‌شوند."""
    bot_id, uid = row["bot_id"], row["user_id"]

    async def locate(client):
        msg = await find_message(client, msg_id, uid)
        if file_key(msg, bot_id, uid) != os.path.basename(row["path"]):
            raise UserError("فایل این پیام عوض شده است؛ فایل را دوباره برای ربات بفرست.")
        return msg

    def connect():
        import sarfix_bots as bots
        return bots.bot_reader(bot_id)

    priority = 0 if STORE.active_subs(bot_id, uid) else 1
    return relay.TelegramFile((row["id"], row["path"], row["created_at"]), row["size"], connect, locate,
                              SEM, priority)


def requested_bytes(request, row):
    """تعداد بایتی که برای این درخواست فرستاده می‌شود."""
    _, first, stop = stream.byte_range(request, row)
    return stop - first


async def handle_dl(request: web.Request):
    th = core.token_hash_if_valid(request.match_info["token"], CFG.secret)
    if not th:
        raise web.HTTPNotFound()
    row = STORE.get_link(th)
    if row and link_closed(row):  # لینک کاربر مسدود یا ربات مسدود هم بسته است
        raise web.HTTPGone(text="این لینک در دسترس نیست.")
    if row and row["state"] != "ready":
        raise web.HTTPGone(text=FAILED)
    job = link_job(row) if row else None
    if job and job["chat"] != "@upload":  # لینک‌هایی که از «لینک تلگرام» ساخته شده بودند
        raise web.HTTPGone(text=LINK_REMOVED)
    nbytes = requested_bytes(request, row) if job and request.method != "HEAD" else 0
    source = slot = None
    try:
        # منبع پیش از شمردن دریافت باز می‌شود تا خطای تلگرام از سقف دفعات لینک کم نکند
        if nbytes and not (row["deleted"] or row["revoked"] or row["expires_at"] <= time.time()):
            if not relay.acquire(row["id"], int(STORE.setting("stream_per_link")),
                                 int(STORE.setting("stream_total"))):
                raise web.HTTPServiceUnavailable(text="اتصال هم‌زمان زیاد است؛ کمی بعد دوباره امتحان کن.",
                                                 headers={"Retry-After": "10"})
            slot = row["id"]
            source = telegram_file(row, job["msg_id"])
            try:
                await source.open()
            except relay.Gone as e:
                raise web.HTTPGone(text=str(e))
            except relay.Unavailable:
                raise web.HTTPServiceUnavailable(text="ارتباط با تلگرام برقرار نشد؛ کمی بعد دوباره امتحان کن.",
                                                 headers={"Retry-After": "10"})
        row, err = STORE.claim_download(th, bool(row) and nbytes == row["size"], nbytes=nbytes,
                                        client=request.headers.get("X-Real-IP") or request.remote or "")
        if err in GONE:
            raise web.HTTPGone(text=GONE[err])
        if err or not job:
            raise web.HTTPNotFound()
        return await send_file(request, row, source or telegram_file(row, job["msg_id"]))
    finally:
        if slot:
            relay.release(slot)
        if source:
            await source.close()


async def send_file(request, row, source):
    if request.method != "HEAD":
        STORE.set_link(row["id"], opened=1)
    link_id, started = row["id"], time.monotonic()

    def refresh():
        """در حین دریافت: ابطال یا مسدودی ارسال را متوقف می‌کند؛ انقضا دریافتِ در جریان را قطع نمی‌کند."""
        now = STORE.link(link_id)
        return None if not now or now["state"] == "failed" or now["revoked"] or link_closed(now) else now

    def sent(nbytes, ok):
        log_speed("link_transfer", nbytes, started, ok, link=link_id)

    try:
        return await stream.relay(request, row, source, refresh, sent, int(STORE.setting("retry_count")))
    finally:
        await source.close()


def link_closed(row):
    bot = STORE.bot(row["bot_id"]) if row["bot_id"] else None
    return bool(bot and bot["banned"]) or STORE.is_blocked(row["bot_id"], row["user_id"])


def sweep():
    """لینک‌های منقضی و باطل حذف می‌شوند و فایل‌های مانده از نسخه‌ی قبل پاک می‌شوند (فقط پوشه‌ی files).
    خروجی: (تعداد لینک، تعداد فایل)."""
    expired = STORE.expired_links()
    for row in expired:
        purge(row)
    orphans = 0
    for entry in os.scandir(CFG.files_dir):
        if entry.is_file():
            os.remove(entry.path)
            orphans += 1
    return len(expired), orphans


async def cleanup_loop():
    while True:
        try:
            sweep()
        except Exception:
            log.exception("cleanup failed")
        await asyncio.sleep(600)


def make_web_app():
    import sarfix_miniapp as miniapp  # از sarfix_bots می‌خواند که خودش این ماژول را می‌خواهد
    web_app = web.Application(client_max_size=miniapp.MAX_UPLOAD + 65536)
    web_app.router.add_get("/d/{token}", handle_dl)
    web_app.router.add_get("/", health)
    miniapp.setup(web_app)
    return web_app


async def health(request):
    try:
        STORE.one("SELECT 1 FROM settings LIMIT 1")
    except Exception as e:
        log.error("health check failed: %s", type(e).__name__)
        return web.Response(status=503, text="SARFIX database error")
    reason = deploy.not_ready()
    if reason:  # Railway نسخه‌ای را که ربات مادرش وصل نیست فعال نمی‌کند
        return web.Response(status=503, text=f"SARFIX {reason}")
    if not os.access(CFG.data, os.W_OK):
        return web.Response(status=503, text="SARFIX storage error")
    return web.Response(text="SARFIX ok")


def main():
    sys.modules["sarfix_app"] = sys.modules[__name__]  # تا sarfix_bots همین نمونه (STORE و SEM) را ببیند
    import sarfix_bots
    sarfix_bots.run()


if __name__ == "__main__":
    main()
