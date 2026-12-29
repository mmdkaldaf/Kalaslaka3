# -*- coding: utf-8 -*-
"""SARFIX v0 — ربات مادر: لینک پیام تلگرام ← فایل با Reader ← لینک مستقیم موقت.
اجرا: python sarfix_app.py  (با --check فقط متغیرها و Migration روی کپی بررسی می‌شود)
(جایگزین reader_setup_bot.py؛ دستورهای مالک آن را هم دارد)
هندلرهای ربات (مادر و فرزند) در sarfix_bots.py و قواعد داده در sarfix_platform.py است.
متغیرهای لازم: BOT_TOKEN OWNER_ID API_ID API_HASH TOKEN_ENCRYPTION_KEY PUBLIC_BASE_URL
اختیاری: OPEN_TO_PUBLIC=1  ALLOWED_IDS=1,2  FREE_DAILY_BYTES  MAX_FILE_BYTES  PUBLIC_TTL_HOURS ..."""
import os, re, sys, time, asyncio, logging, secrets, shutil, hashlib, hmac, heapq, itertools
from contextlib import asynccontextmanager, AsyncExitStack
from aiohttp import web
from telethon.errors import ChannelPrivateError, FloodWaitError

import sarfix_deploy as deploy

if __name__ == "__main__":  # پیش از خواندن تنظیمات و بازشدن دیتابیس
    deploy.guard(sys.argv[1:])

import reader_setup_bot as rs
import sarfix_core as core
import sarfix_platform as platform
import sarfix_remote as remote
import sarfix_stream as stream

log = logging.getLogger("sarfix")
GB = 1024 ** 3


class Cfg:
    base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    port = int(os.environ.get("PORT", "8080"))
    data = rs.DATA
    files_dir = os.path.join(rs.DATA, "files")
    free_daily = int(os.environ.get("FREE_DAILY_BYTES", str(GB)))
    max_file = int(os.environ.get("MAX_FILE_BYTES", str(400 * 1024 ** 2)))     # برای تست؛ بعداً از پنل
    public_ttl = int(float(os.environ.get("PUBLIC_TTL_HOURS", "24")) * 3600)
    private_ttl = int(float(os.environ.get("PRIVATE_TTL_MINUTES", "60")) * 60)
    private_max = int(os.environ.get("PRIVATE_MAX_DOWNLOADS", "2"))
    reset_hour = int(os.environ.get("QUOTA_RESET_HOUR", "0"))
    tz_min = int(os.environ.get("TZ_OFFSET_MIN", "210"))
    max_concurrent = int(os.environ.get("MAX_CONCURRENT", "3"))
    open_public = os.environ.get("OPEN_TO_PUBLIC", "0") == "1"
    allowed = {rs.OWNER_ID} | {int(x) for x in os.environ.get("ALLOWED_IDS", "").split(",") if x.strip().isdigit()}
    save_to_disk = os.environ.get("SAVE_TO_DISK", "0") == "1"   # پیش‌فرض: Stream بدون دیسک
    unknown_size = 10 * 1024 ** 2
    secret = hmac.new(hashlib.sha256((rs.KEY or "no-key").encode()).digest(), b"sarfix-links", hashlib.sha256).digest()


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
_rr = {"i": 0}
INFLIGHT = {}  # مسیر فایل در حال دریافت -> حجم اعلام‌شده

def log_speed(stage, nbytes, started, ok=True, **ids):
    """زمان و سرعت یک مرحله. فقط شماره‌ی کار/لینک و حجم؛ توکن، آدرس، نام فایل و IP ثبت نمی‌شوند."""
    seconds = max(time.monotonic() - started, 1e-6)
    log.info("speed stage=%s %s status=%s bytes=%s seconds=%.2f MB/s=%s", stage,
             " ".join(f"{k}={v}" for k, v in ids.items()), "ok" if ok else "failed", nbytes, seconds,
             f"{nbytes / 1024 ** 2 / seconds:.2f}" if ok else "-")


REASON_TEXT = {
    "protected": "🔒 این کانال/پیام «محافظت‌شده» است و طبق قوانین سرویس دانلودش ممکن نیست. "
                 "(صاحب کانال می‌تواند موقتاً Restrict Saving Content را خاموش کند.)",
    "private_not_authorized": "🔐 این کانال خصوصی است و هنوز تأیید نشده. فعلاً فقط کانال‌های تأییدشده پشتیبانی می‌شوند.",
}


UserError = core.UserError


def safe_name(name):
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", name or "file").strip(". ") or "file"
    return name[:120]


def pick_label(labels):
    _rr["i"] = (_rr["i"] + 1) % len(labels)
    return labels[_rr["i"]]


def file_key(info, msg, bot_id, uid):
    """شناسه‌ی پایدار فایل تلگرام؛ همان فایل از هر پیام یا ربات یک بار دریافت می‌شود."""
    media = getattr(msg.photo, "id", None) or getattr(msg.document, "id", None)
    if media:
        source = f"{'photo' if msg.photo else 'document'}:{media}"
    elif info.get("file"):
        source = f"upload:{bot_id}:{uid}:{msg.id}"
    else:
        source = f"message:{info['chat']}:{msg.id}"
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


def file_ready(path, size=None):
    """فایل فقط پس از دریافت کامل در این مسیر می‌نشیند."""
    return os.path.isfile(path) and (size is None or os.path.getsize(path) == size)


def drop_files(path, store=None):
    """فایل مشترک فقط وقتی پاک می‌شود که هیچ لینک یا دریافتی به آن نیاز نداشته باشد."""
    if path in stream.FETCHES:
        return
    states = {r["state"] for r in (store or STORE).q("SELECT state FROM links WHERE path = ? AND deleted = 0", path)}
    unused = [stream.part(path)] if "fetching" not in states else []
    if not states - {"failed"}:
        unused.append(path)
    for name in unused:
        try:
            os.remove(name)
        except FileNotFoundError:
            pass


def fail_link(link_id, store=None):
    """لینکی که فایلش کامل نشد؛ دیگر چیزی تحویل نمی‌دهد."""
    store = store or STORE
    row = store.link(link_id)
    if row and row["state"] != "ready":  # دوباره صدا زدن، فایلِ مانده را هم پاک می‌کند
        store.set_link(link_id, state="failed")
        drop_files(row["path"], store)


async def fetch_file(fetch, resources, client, msg, path, size, priority, timeout, job_id):
    """دریافت از تلگرام، مستقل از سرعت و اتصال کاربر. resources اتصال Reader را تا پایان باز نگه می‌دارد."""
    async with resources:
        async with SEM.slot(priority):
            fetch.started = True
            target = stream.part(path)
            # تلتون ممکن است پسوند به نام اضافه کند؛ مسیر واقعی را برمی‌گرداند
            got, started, fetched = target, time.monotonic(), False
            try:
                got = await asyncio.wait_for(client.download_media(msg, file=target), timeout) or target
                fetched = True
            finally:  # در شکست، حجمِ تا آن لحظه رسیده ثبت می‌شود
                log_speed("telegram_fetch", os.path.getsize(got) if os.path.exists(got) else 0, started,
                          fetched, job=job_id)
            actual = os.path.getsize(got)
            if size and actual < size:
                raise ConnectionError("incomplete file from Telegram")
            if size and actual > size:
                raise UserError("حجم دریافت‌شده با حجم اعلامی تلگرام یکی نیست؛ دوباره بفرست.")
            os.replace(got, path)
            return actual


async def process_link(info, uid, cfg, store, reader_cm, resolve, progress=None, bot_id=0, job_id=None,
                       on_link=None, priority=1, timeout=None):
    """منطق اصلی؛ همه‌ی وابستگی‌ها تزریق می‌شوند تا قابل تست باشد.
    on_link پس از همه‌ی بررسی‌ها و پیش از پایان دریافت صدا زده می‌شود (لینک فوری)."""
    # مالک فقط در ربات مادر دسترسی ویژه دارد (دارنده‌ی توکن ربات فرزند چت‌های آن را کنترل می‌کند)
    is_owner = bot_id == 0 and uid == rs.OWNER_ID
    granted = info["private"] and store.is_granted(info["chat"], bot_id)
    if info["private"] and not (is_owner or granted):  # پیش از هر تماس Reader؛ وجود پیام هم لو نمی‌رود
        raise UserError(REASON_TEXT["private_not_authorized"])
    upload = info.get("file")  # فایلی که خود کاربر برای همین ربات فرستاده یا فوروارد کرده
    async with AsyncExitStack() as resources:
        async with asyncio.timeout(timeout):
            c = await resources.enter_async_context(reader_cm())
            if upload:  # reader_cm اینجا خود ربات است (MTProto)، نه اکانت Reader
                ent = None
                msg = await c.get_messages(None, ids=info["msg_id"])
                # فقط پیامِ گفت‌وگوی همین کاربر با ربات
                if msg is None or getattr(msg.peer_id, "user_id", None) != uid:
                    raise UserError("فایل پیدا نشد (شاید پیام پاک شده)؛ دوباره بفرست.")
            else:
                ent = await resolve(c, info)
                # فقط کانال/سوپرگروه؛ وگرنه لینک t.me/<کاربر>/<شماره> گفت‌وگوی خصوصی Reader را می‌خواند
                if not any(getattr(ent, k, False) for k in ("broadcast", "megagroup", "gigagroup")):
                    raise UserError("فقط لینک پیامِ کانال‌ها و گروه‌ها پشتیبانی می‌شود.")
                msg = await c.get_messages(ent, ids=info["msg_id"])
                if msg is None:
                    raise UserError("پیام پیدا نشد (شماره‌ی پیام اشتباه است یا پاک شده).")
        if not (msg.photo or msg.document) or not msg.file:
            raise UserError("این پیام فایل ندارد (فقط متن است).")
        protected = bool(getattr(ent, "noforwards", False) or getattr(msg, "noforwards", False))
        ok, reason = core.decide_access(is_private=info["private"], protected=protected,
                                        requester_id=uid, owner_id=rs.OWNER_ID if is_owner else None,
                                        granted=granted)
        if not ok:
            raise UserError(REASON_TEXT[reason])
        size = msg.file.size or cfg.unknown_size
        exact = bool(msg.file.size)  # بدون حجم دقیق، لینک پس از پایان دریافت داده می‌شود
        if size > max(store.limit("max_file_mb", cfg), store.free_limits(cfg)[1], max((x["max_file_bytes"] or 0 for x in store.active_subs(bot_id, uid)), default=0)):
            raise UserError(f"حجم فایل ({core.human_bytes(size)}) بیشتر از سقف مجاز است.")

        # از اینجا تا ثبت لینک await نیست، تا دو درخواست هم‌زمان دو دریافت یا دو کسر نسازند
        path = os.path.join(cfg.files_dir, file_key(info, msg, bot_id, uid))
        private = info["private"]
        scope = "upload" if upload else "private_source" if private else "public_source"
        chat_id = info["chat"] if private else None
        ttl = store.limit("private_ttl_minutes" if private else "public_ttl_hours", cfg)
        maxd = store.limit("private_max_downloads", cfg) if private else None
        name = safe_name(msg.file.name or f"file_{msg.id}{msg.file.ext or ''}")

        def result(row):
            return {"url": link_url(row, cfg, store), "link_id": row["id"], "size": row["size"],
                    "ttl": ttl, "max": maxd, "name": row["filename"]}

        def new_link_row(state, nbytes):
            lid = store.add_link(secrets.token_hex(32), uid, path, name, nbytes, scope, ttl, maxd,
                                 bot_id=bot_id, chat_id=chat_id)
            store.set_link(lid, state=state)
            if job_id:  # از این به بعد اجرای دوباره‌ی همین کار، همین لینک را ادامه می‌دهد
                store.set_job(job_id, link_id=lid)
            return store.link(lid)

        keep = bool(store.limit("save_to_disk", cfg))
        if not keep and not exact:  # بدون حجم دقیق، Content-Length و Range ممکن نیست
            raise UserError("تلگرام حجم این فایل را اعلام نکرده و لینک مستقیم ممکن نیست.")
        job = store.job(job_id) if job_id else None
        row = store.link(job["link_id"]) if job and job["link_id"] else None
        if row:
            if row["path"] != path or row["state"] == "failed" or row["revoked"] or row["deleted"]:
                raise UserError("این لینک دیگر معتبر نیست؛ پیام را دوباره بفرست.")
        else:
            old = store.reusable_link(bot_id, uid, path, scope, chat_id)
            if old and (old["state"] == "fetching" or file_ready(path, old["size"])
                        or not keep and old["state"] == "ready"):
                if job_id:  # لینک زنده‌ی همین کاربر برای همین فایل: سهمیه دوباره کم نمی‌شود
                    store.set_job(job_id, link_id=old["id"])
                return result(old)

        if not keep:  # چیزی دریافت نمی‌شود: لینک همین الان آماده است و سهمیه همین‌جا کسر می‌شود
            usage = store.begin_usage(bot_id, uid, size, cfg, job_id)
            try:
                with store.tx():
                    row = row or new_link_row("ready", size)
                    usage.commit(size)
                    store.set_link(row["id"], state="ready")
            except BaseException:
                usage.release()
                raise
            return result(store.link(row["id"]))

        ready = file_ready(path, size if exact else None)
        fetch = None if ready else stream.FETCHES.get(path)
        if not ready and not fetch:
            # حجمی که دانلودهای در جریان هنوز ننوشته‌اند هم کنار گذاشته می‌شود
            pending = sum(max(n - (os.path.getsize(p) if os.path.exists(p) else
                                   os.path.getsize(stream.part(p)) if os.path.exists(stream.part(p)) else 0), 0)
                          for p, n in INFLIGHT.items())
            if size * 1.1 > shutil.disk_usage(cfg.files_dir).free - pending:
                raise UserError("فضای سرور فعلاً کافی نیست؛ کمی بعد دوباره امتحان کن.")
        usage = store.begin_usage(bot_id, uid, size, cfg, job_id)

        def forget():
            INFLIGHT.pop(path, None)

        if not ready:
            if not fetch:
                INFLIGHT[path] = size
                held = resources.pop_all()  # اتصال Reader از این به بعد در اختیار کار دریافت است
                fetch = stream.start(path, size, lambda f: fetch_file(
                    f, held, c, msg, path, size if exact else None, priority, timeout, job_id), forget)
            fetch.followers += 1
        try:
            if exact and not row:
                row = new_link_row("ready" if ready else "fetching", size)
            if fetch:
                if row and on_link:
                    await on_link(result(row))
                actual = await stream.wait(fetch, progress)
            else:
                actual = os.path.getsize(path)
            # مجوز ممکن است در حین دریافت لغو شده باشد
            if private and not (is_owner or store.is_granted(info["chat"], bot_id)):
                raise UserError(REASON_TEXT["private_not_authorized"])
            with store.tx():  # کسر سهمیه و آماده شدن لینک با هم، تا Restart دوباره کسر نکند
                usage.commit(actual)
                if row:
                    store.set_link(row["id"], state="ready")
            if not row:
                row = new_link_row("ready", actual)
        except BaseException:
            if fetch:
                stream.leave(fetch, forget)
                fetch = None
            job = store.job(job_id) if job_id else None
            cancelled = bool(job and job["status"] == "cancelled")
            if cancelled and row and store.link(row["id"])["opened"]:
                usage.commit(size)  # کاربر از لینک دریافت کرده؛ لغو، سهمیه را برنمی‌گرداند
            else:
                usage.release()
            if row and (cancelled or not job_id):
                fail_link(row["id"], store)
            raise
        finally:
            if fetch:
                stream.leave(fetch, forget)
        return result(store.link(row["id"]))


async def process_with_readers(info, uid, labels, cfg, store, reader, resolve, progress=None, **tenant):
    """Readerهای فعال یکی‌یکی امتحان می‌شوند تا آن‌که عضو و سالم است پیدا شود."""
    labels = [x for x in labels if not store.reader_disabled(x)]
    if not labels:
        raise UserError("Reader فعالی نیست؛ به پشتیبانی بگو.")
    first = labels.index(pick_label(labels))
    order = labels[first:] + labels[:first]
    for i, label in enumerate(order):
        @asynccontextmanager
        async def cm(label=label):
            store.reader_used(label)
            async with reader(label) as c:
                yield c

        try:
            res = await process_link(info, uid, cfg, store, cm, resolve, progress, **tenant)
            store.reader_ok(label)
            return res
        except (rs.NoAccess, ChannelPrivateError):  # مشکل عضویت است، نه خرابی Reader
            if i == len(order) - 1:
                raise
        except (RuntimeError, FloodWaitError, ConnectionError, KeyError) as e:
            store.reader_failed(label, type(e).__name__)
            if i == len(order) - 1:
                raise


def ttl_text(ttl):
    return f"{ttl // 3600} ساعت" if ttl >= 3600 else f"{ttl // 60} دقیقه"


def purge(row):
    STORE.mark_deleted(row["id"])
    drop_files(row["path"])


# ---------------- سرور فایل ----------------
GONE = {"expired": "لینک منقضی شده است.", "limit": "سقف دفعات دانلود این لینک تمام شده است.",
        "revoked": "این لینک حذف شده است."}
FAILED = "دریافت این فایل از تلگرام کامل نشد و لینک باطل شد. پیام را دوباره برای ربات بفرست."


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
    if row and row["state"] == "failed":
        raise web.HTTPGone(text=FAILED)
    if not row:
        raise web.HTTPNotFound()
    link_id, started = row["id"], time.monotonic()
    # فایلِ روی دیسک (حالت ذخیره) از دیسک؛ بقیه مستقیم از تلگرام
    local = (file_ready(row["path"], row["size"]) if row["state"] == "ready" else
             row["path"] in stream.FETCHES or bool(STORE.limit("save_to_disk", CFG)))
    nbytes = requested_bytes(request, row) if request.method != "HEAD" else 0
    source = chunk = None
    try:
        if not local and nbytes and STORE.live_link(link_id):
            # پیش از شمردن دریافت، تا خطای تلگرام از سقف دفعات کاربر کم نکند
            source, chunk = await open_source(request, row)
        row, err = STORE.claim_download(th, nbytes == row["size"], nbytes=nbytes,
                                        client=request.headers.get("X-Real-IP") or request.remote or "")
        if err in GONE:
            raise web.HTTPGone(text=GONE[err])
        if err:
            raise web.HTTPNotFound()
        if request.method != "HEAD":
            STORE.set_link(link_id, opened=1)
        return await send_file(request, link_id, row, local, source, chunk, started)
    finally:
        if source:
            remote.ACTIVE[link_id] -= 1
            if not remote.ACTIVE[link_id]:
                del remote.ACTIVE[link_id]
            await source.close()


def allowed_now(link_id):
    """ردیف لینک اگر ابطال، مسدودی یا لغو مجوز کانال جلوی ارسال را نگرفته باشد."""
    now = STORE.link(link_id)
    if not now or now["state"] == "failed" or now["revoked"] or link_closed(now):
        return None
    owner = now["bot_id"] == 0 and now["user_id"] == rs.OWNER_ID
    if now["chat_id"] and not (owner or STORE.is_granted(now["chat_id"], now["bot_id"])):
        return None
    return now


async def open_source(request, row):
    """اتصال به تلگرام و گرفتن تکه‌ی اول پیش از فرستادن سرآیندها، تا خطا کد HTTP درست داشته باشد."""
    link_id = row["id"]
    if not allowed_now(link_id):
        raise web.HTTPGone(text="این لینک در دسترس نیست.")
    if remote.busy(link_id):
        raise web.HTTPServiceUnavailable(text="اتصال هم‌زمان زیاد است؛ کمی بعد دوباره امتحان کن.",
                                         headers={"Retry-After": "10"})
    offset = stream.byte_range(request, row)[1]
    source = remote.Source(lambda: telegram_media(row), row["size"], offset)
    remote.ACTIVE[link_id] = remote.ACTIVE.get(link_id, 0) + 1
    ok = False
    try:
        chunk = await source.read()
        ok = True
        return source, chunk
    except remote.Gone as e:
        raise web.HTTPGone(text=str(e))
    except (rs.NoAccess, ChannelPrivateError):
        raise web.HTTPGone(text="Reader دیگر به این کانال دسترسی ندارد.")
    except Exception as e:  # فقط نوع خطا
        log.warning("link %s: telegram read failed: %s", link_id, type(e).__name__)
        raise web.HTTPServiceUnavailable(text="دریافت از تلگرام فعلاً ممکن نیست؛ کمی بعد دوباره امتحان کن.",
                                         headers={"Retry-After": "30"})
    finally:
        if not ok:
            remote.ACTIVE[link_id] -= 1
            if not remote.ACTIVE[link_id]:
                del remote.ACTIVE[link_id]
            await source.close()


@asynccontextmanager
async def telegram_media(row):
    """(client, msg) برای منبع لینک. پیام هر بار دوباره خوانده می‌شود (file reference تازه) و بررسی‌های
    محافظت‌شده بودن و یکی بودن فایل تکرار می‌شوند."""
    import sarfix_bots as bots
    import sarfix_downloads as downloads
    job = STORE.link_source(row["id"])
    if not job:
        raise remote.Gone("منبع این فایل دیگر پیدا نمی‌شود؛ پیام را دوباره برای ربات بفرست.")
    info, bot_id, uid = downloads.info_of(job), row["bot_id"], row["user_id"]
    async with AsyncExitStack() as held:
        ent = None
        if info.get("file"):
            client = await held.enter_async_context(bots.bot_reader(bot_id))
            msg = await client.get_messages(None, ids=info["msg_id"])
            if msg is not None and getattr(msg.peer_id, "user_id", None) != uid:
                msg = None
        else:
            labels = [x for x in rs.load() if not STORE.reader_disabled(x)]
            if not labels:
                raise ConnectionError("no active reader")
            first = labels.index(pick_label(labels))
            order = labels[first:] + labels[:first]
            for i, label in enumerate(order):
                try:
                    client = await held.enter_async_context(rs.reader(label))
                    ent = await rs._resolve(client, info)
                    msg = await client.get_messages(ent, ids=info["msg_id"])
                    break
                except (rs.NoAccess, ChannelPrivateError, RuntimeError, FloodWaitError, ConnectionError, KeyError):
                    if i == len(order) - 1:
                        raise
            if not any(getattr(ent, k, False) for k in ("broadcast", "megagroup", "gigagroup")):
                msg = None
        if msg is None or not (msg.photo or msg.document) or not msg.file:
            raise remote.Gone("پیام اصلی در تلگرام پاک شده یا در دسترس نیست.")
        if getattr(ent, "noforwards", False) or getattr(msg, "noforwards", False):
            raise remote.Gone(REASON_TEXT["protected"])
        if file_key(info, msg, bot_id, uid) != os.path.basename(row["path"]):
            raise remote.Gone("فایل این پیام عوض شده است؛ پیام را دوباره برای ربات بفرست.")
        yield client, msg


async def send_file(request, link_id, row, local, source, chunk, started):

    def refresh():
        """در حین دریافت: لغو، ابطال، مسدودی یا لغو مجوز کانال ارسال را متوقف می‌کند."""
        now = STORE.link(link_id)
        if not now or now["state"] == "failed" or now["revoked"] or now["deleted"] or link_closed(now):
            return None
        owner = now["bot_id"] == 0 and now["user_id"] == rs.OWNER_ID
        if now["chat_id"] and not (owner or STORE.is_granted(now["chat_id"], now["bot_id"])):
            return None
        return now

    def sent(nbytes, ok):
        log_speed("link_transfer", nbytes, started, ok, link=link_id)

    if not local:  # حذف پس از انقضا، دریافتِ در جریان را قطع نمی‌کند
        return await stream.serve_remote(request, row, lambda: allowed_now(link_id), sent, source, chunk)
    return await stream.serve(request, row, refresh, sent)


def link_closed(row):
    bot = STORE.bot(row["bot_id"]) if row["bot_id"] else None
    return bool(bot and bot["banned"]) or STORE.is_blocked(row["bot_id"], row["user_id"])


def sweep():
    """لینک‌های منقضی و باطل و فایل‌های بی‌صاحب (فقط در files_dir، نه دیتابیس و Session) حذف می‌شوند. خروجی: (تعداد لینک، تعداد فایل بی‌صاحب)."""
    expired = STORE.expired_links()
    for row in expired:
        purge(row)
    keep = set()
    # در حالت Stream هیچ فایلی نگه داشته نمی‌شود؛ دانلودهای کامل و ناقص قبلی هم پاک می‌شوند
    disk = bool(STORE.limit("save_to_disk", CFG))
    for r in STORE.q("SELECT path, state FROM links WHERE deleted = 0 AND state != 'failed'") if disk else ():
        path = os.path.abspath(r["path"])
        keep.add(path)
        if r["state"] == "fetching":  # بین دو تلاش، فایل ناتمام هنوز لازم است
            keep.add(stream.part(path))
    busy = [os.path.abspath(p) for p in INFLIGHT]
    orphans = 0
    for entry in os.scandir(CFG.files_dir):
        path = os.path.abspath(entry.path)
        if entry.is_file() and path not in keep and not any(path.startswith(p) for p in busy):
            os.remove(path)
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
    web_app = web.Application()
    web_app.router.add_get("/d/{token}", handle_dl)
    web_app.router.add_get("/", health)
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
