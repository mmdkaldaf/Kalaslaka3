# -*- coding: utf-8 -*-
"""SARFIX — رابط تلگرام: ربات مادر، ربات‌های فرزند، مدیریت، صف پیام همگانی و پشتیبان‌گیری."""
import os, re, time, shutil, sqlite3, asyncio, logging
from contextlib import asynccontextmanager
from aiohttp import web
from telegram import Bot, Update, InlineKeyboardButton as Btn, InlineKeyboardMarkup, ReplyKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError
from telethon import TelegramClient
from telethon.errors import RPCError
from telethon.sessions import StringSession
from telegram.ext import (ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler,
                          ContextTypes, filters)

import sarfix_config as config
import sarfix_core as core
import sarfix_format as formatting
import sarfix_texts as tx
import sarfix_app as app_core
import sarfix_deploy as deploy
import sarfix_roles as roles
import sarfix_settings as conf

log = logging.getLogger("sarfix.bots")
CFG, STORE = app_core.CFG, app_core.STORE
UserError = core.UserError
TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")
LINK_RE = re.compile(r"/d/[A-Za-z0-9_.-]{20,}")
LONG_SECRET_RE = re.compile(r"[A-Za-z0-9_+=-]{120,}")  # سشن‌ها و متن‌های رمزشده
ANY_LINK_RE = re.compile(r"https?://|t\.me/|www\.", re.I)
BACKUP_DIR = os.path.join(CFG.data, "backups")

CHILDREN = {}   # bot_id -> Application
RUNNING = {}    # job_id -> (bot_id, user_id, task)
_hits = {}
_strikes = {}   # (bot_id, user_id) -> زمان درخواست‌های ردشده در یک دقیقه‌ی اخیر
FLOOD = 30      # این تعداد درخواست ردشده در یک دقیقه یعنی اسپم
_background = set()


class Quiet(str):
    """دلیل ردی که برای پیام‌ها دوباره فرستاده نمی‌شود (دکمه همچنان پاسخ می‌گیرد)."""
_pruned = [0.0]
_children_lock = asyncio.Lock()  # دو راه‌اندازی هم‌زمان یک توکن یعنی دو polling
_mtproto = {}   # bot_id -> TelegramClient؛ ورود دوباره برای هر فایل FloodWait می‌آورد
_mtproto_lock = asyncio.Lock()

DOWNLOAD, SUB, WALLET, INVITE, AGENCY, HISTORY, HELP, SUPPORT, MYBOTS, MANAGE = (
    "⬇️ دانلود", "📦 اشتراک من", "💰 کیف پول", "🎁 دعوت دوستان", "🤝 نمایندگی", "🕘 تاریخچه",
    "📖 راهنما", "🆘 پشتیبانی", "🤖 ربات‌های من", "⚙️ مدیریت ربات")
ACCOUNT = "👤 حساب من"


class Redact(logging.Formatter):
    """توکن، کلید، سشن و لینک دانلودی که در متن خطاها بیاید پیش از نوشتن لاگ پنهان می‌شود."""

    def format(self, record):
        text = super().format(record)
        for secret in (config.API_HASH, config.KEY):
            if secret and len(secret) >= 8:
                text = text.replace(secret, "<secret>")
        text = TOKEN_RE.sub("<token>", text)
        text = LINK_RE.sub("/d/<link>", text)
        return LONG_SECRET_RE.sub("<secret>", text)


# ---------------- خطا ----------------
def error_category(e):
    if isinstance(e, BadRequest):  # زیرکلاس NetworkError است ولی خطای درخواست ماست
        return "telegram"
    if isinstance(e, (NetworkError, ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return "network"
    if isinstance(e, TelegramError):
        return "telegram"
    if isinstance(e, RPCError):
        return "telegram"
    if isinstance(e, sqlite3.Error):
        return "database"
    if isinstance(e, OSError):
        return "storage"
    return "internal"


def record_error(e, place, bot_id=0, job_id=None):
    """ثبت خطا و برگرداندن کد پیگیری؛ خودش هرگز خطا نمی‌دهد."""
    try:
        return STORE.log_error(error_category(e), type(e).__name__, place, bot_id, job_id)
    except Exception as failure:
        log.error("could not record error: %s", type(failure).__name__)
        return "E?"


def place_of(update):
    if not isinstance(update, Update):
        return "پس‌زمینه"
    if update.callback_query:
        return "دکمه " + ":".join((update.callback_query.data or "").split(":")[:2])[:30]
    message = update.effective_message
    text = message.text if message else None
    return text.split()[0][:30] if text and text.startswith("/") else "پیام"


async def on_error(update, ctx):
    """خطای پیش‌بینی‌نشده: ثبت با کد پیگیری و خبر دادن به کاربر (دکمه بی‌پاسخ نمی‌ماند)."""
    e = ctx.error
    if not isinstance(update, Update) and isinstance(e, NetworkError):
        return  # قطعی دریافت Update را خود کتابخانه دوباره امتحان می‌کند
    place = place_of(update)
    code = record_error(e, place, tenant(ctx))
    log.error("error %s in %s: %s", code, place, type(e).__name__, exc_info=e,
              extra={"code": code, "place": place})
    if not isinstance(update, Update):
        return
    if update.callback_query:
        try:
            await update.callback_query.answer()
        except TelegramError:
            pass
    if update.effective_chat and update.effective_chat.type == "private":
        try:
            await update.effective_chat.send_message("❌ " + tx.t("err.internal", code=code))
        except TelegramError:
            pass


# ---------------- ابزارها ----------------
def tenant(ctx):
    return ctx.bot_data.get("tenant", 0)


def is_open(uid):
    setting = STORE.setting("open_public")
    return (setting == "1" if setting else CFG.open_public) or uid in CFG.allowed


def rate_ok(key, now=None):
    now = now or time.time()
    if now - _pruned[0] >= 60:  # کاربرانی که یک دقیقه درخواستی نداشته‌اند از حافظه پاک می‌شوند
        _pruned[0] = now
        for log_ in (_hits, _strikes):
            for old in [k for k, v in log_.items() if not v or now - v[-1] >= 60]:
                del log_[old]
    recent = [t for t in _hits.get(key, []) if now - t < 60]
    ok = len(recent) < int(STORE.setting("rate_per_minute"))
    _hits[key] = recent + [now] if ok else recent
    return ok


def can(uid, permission):
    return uid == config.OWNER_ID or permission in STORE.permissions(uid)


def is_staff(uid):
    return uid == config.OWNER_ID or bool(STORE.admin_row(uid))


def strike(bot_id, uid, now=None):
    """ثبت یک درخواست بیش از سقف و خروجیِ دلیل رد؛ فقط بار اول با پیام جواب داده می‌شود.
    اسپم پیوسته کاربر را موقت تعلیق می‌کند."""
    now = now or time.time()
    recent = [t for t in _strikes.get((bot_id, uid), []) if now - t < 60] + [now]
    _strikes[(bot_id, uid)] = recent
    minutes = int(STORE.setting("flood_suspend_minutes"))
    if minutes and len(recent) == FLOOD:
        STORE.block(uid, until=int(now) + minutes * 60)
        STORE.audit(0, "suspend", f"{uid}=flood")
        task = asyncio.get_running_loop().create_task(notify_staff(
            "users.block", f"🚨 کاربر {uid} به‌خاطر اسپم {minutes} دقیقه تعلیق شد.",
            reply_markup=InlineKeyboardMarkup([[Btn("👤 پروفایل و رفع تعلیق", callback_data=f"adm:u:{bot_id}:{uid}")]])))
        _background.add(task)
        task.add_done_callback(_background.discard)
    reason = "درخواست‌ها زیاد است؛ یک دقیقه صبر کن."
    return reason if len(recent) == 1 else Quiet(reason)


def admit(bot_id, uid):
    """دلیل رد، یا None."""
    if STORE.is_blocked(bot_id, uid):
        until = STORE.suspended_until(bot_id, uid)
        reason = f"حساب تو تا {core.jalali_time(until)} (وقت تهران) تعلیق شده است." \
            if until else "دسترسی تو مسدود شده است."
        return reason if rate_ok((bot_id, uid)) else Quiet(reason)
    staff = bot_id == 0 and is_staff(uid)  # مدیران در ربات مادر حتی وقتی برای عموم بسته است
    if not staff and not is_open(uid):
        return "ربات هنوز برای عموم باز نیست."
    if not staff and uid != config.OWNER_ID and not rate_ok((bot_id, uid)):
        return strike(bot_id, uid)
    if not staff and uid != config.OWNER_ID and STORE.setting("maintenance") == "1":
        return STORE.setting("maintenance_message")
    return None


def handler(fn):
    async def wrapped(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id
        reason = admit(tenant(ctx), uid)
        if isinstance(reason, Quiet) and not update.callback_query:
            return
        if reason:
            if update.callback_query:
                return await update.callback_query.answer(tx.error(reason)[:200], show_alert=True)
            return await update.effective_message.reply_text(tx.error(reason))
        text = update.message.text if update.message else ""
        ref = re.match(r"/start(?:@\w+)? ref(\d+)$", text or "")
        STORE.seen(tenant(ctx), uid, int(ref.group(1)) if ref else None)
        STORE.touch(tenant(ctx), uid, update.effective_user.first_name, update.effective_user.username)
        if fn.__name__ not in ("on_text", "on_media"):  # هر دستور یا دکمه‌ای انتظارِ ورودی متنی قبلی را لغو می‌کند
            ctx.user_data.pop("ask", None)
        ask = ctx.user_data.get("ask")
        try:
            return await fn(update, ctx)
        except UserError as e:
            await update.effective_chat.send_message(f"❌ {tx.error(e)}", reply_markup=error_nav(update, ask))
        except (ValueError, IndexError, OverflowError):
            await update.effective_chat.send_message(tx.t("err.bad_command"), reply_markup=error_nav(update, ask))
    wrapped.__wrapped__ = fn  # منوی درون‌پیامی بدون بررسی دوباره‌ی سقف درخواست صدا می‌زند
    return wrapped


# ورودی‌های متنی پنل مدیریت
ADMIN_INPUTS = ("rreason", "p_", "e_", "bc_", "g_new", "g_cf", "g_camp", "g_percent", "g_acode", "t_staff", "t_note",
                "t_find", "pnew", "pf", "adj", "jn_")


def error_nav(update, ask):
    """دکمه‌های زیر پیام خطا: منوی اصلی پنل یا کاربر."""
    import sarfix_users as users
    q = update.callback_query
    admin = q.data.startswith(users.ADMIN_PREFIXES) if q else bool(ask and ask[0].startswith(ADMIN_INPUTS))
    if admin:
        return InlineKeyboardMarkup([[Btn("↩️ بازگشت", callback_data="adm:home"),
                                      Btn(users.MAIN_MENU, callback_data="adm:home")]])
    return InlineKeyboardMarkup(users.user_nav([]))


def need(permission=None):
    """فقط ربات مادر و مالک یا مدیر دارای مجوز (None = هر مدیر). برای دیگران بی‌پاسخ می‌ماند."""
    def wrap(fn):
        inner = handler(fn)

        async def wrapped(update, ctx):
            uid = update.effective_user.id
            if tenant(ctx) != 0 or not is_staff(uid):
                return
            if permission and not can(uid, permission):
                if update.callback_query:
                    return await update.callback_query.answer("مجوز این کار را نداری.", show_alert=True)
                return await update.effective_message.reply_text("❌ مجوز این کار را نداری.")
            await inner(update, ctx)
        return wrapped
    return wrap


def not_own_money(actor, user_id):
    if actor != config.OWNER_ID and actor == user_id:
        raise UserError("درخواست مالی خودت را مدیر دیگری باید بررسی کند.")


def staff_with(permission):
    ids = [config.OWNER_ID] + [r["user_id"] for r in STORE.q("SELECT user_id FROM admins")]
    return [uid for uid in dict.fromkeys(ids) if can(uid, permission)]


async def notify_staff(permission, text, **kwargs):
    for uid in staff_with(permission):
        await notify(0, uid, text, **kwargs)


def money(n):
    return f"{n:,} {STORE.setting('currency')}"


def menu(bot_id, uid):
    names = [n for n in tx.MENU_KEYS if n not in ("newbot", "mybots", "manage")]
    if bot_id == 0:
        names += ["newbot", "mybots"]
    elif STORE.bot(bot_id)["owner_id"] == uid:
        names.append("manage")
    rows = tx.arrange("main", {f"menu.{n}": tx.t(f"menu.{n}") for n in names})
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


class MenuButton(filters.MessageFilter):
    """متن فعلی یا پیش‌فرض دکمه؛ مالک می‌تواند اسم را عوض کند بدون راه‌اندازی دوباره."""

    def __init__(self, key):
        super().__init__(name=f"menu.{key}")
        self.key = key

    def filter(self, message):
        return message.text in tx.labels(self.key)


def enabled(event):
    """آیا مالک این اعلان را روشن گذاشته است؟"""
    return STORE.setting(f"notif_{event}") == "1"


async def alert(event, bot_id, user_id, text):
    if enabled(event):
        await notify(bot_id, user_id, text)


async def notify(bot_id, user_id, text, **kwargs):
    application = CHILDREN.get(bot_id)
    if application:
        try:
            try:
                await application.bot.send_message(user_id, text, **kwargs)
            except RetryAfter as e:  # محدودیت تلگرام رعایت و یک بار دوباره فرستاده می‌شود
                await asyncio.sleep(float(getattr(e.retry_after, "total_seconds", lambda: e.retry_after)()))
                await application.bot.send_message(user_id, text, **kwargs)
        except Forbidden:
            STORE.mark_gone(bot_id, user_id)
        except TelegramError as e:
            log.warning("message to %s via bot %s failed: %s: %s", user_id, bot_id, type(e).__name__, e)


@asynccontextmanager
async def bot_reader(bot_id):
    """خود ربات از راه MTProto (با توکن خودش)، برای خواندن فایل‌های ارسالی؛ Bot API بالای 20MB را نمی‌دهد."""
    application = CHILDREN.get(bot_id)
    if not application:
        raise UserError("ربات خاموش است.")
    async with _mtproto_lock:
        client = _mtproto.get(bot_id)
        if not client:
            client = _mtproto[bot_id] = TelegramClient(StringSession(), config.API_ID, config.API_HASH, receive_updates=False)
        if not client.is_connected():
            await client.start(bot_token=application.bot.token)
    yield client


async def close_reader(bot_id):
    client = _mtproto.pop(bot_id, None)
    if client:
        await client.disconnect()


# ---------------- کاربر ----------------
@handler
async def start(update, ctx):
    await announce_new_user(tenant(ctx), update.effective_user)
    await greet(update, ctx)


async def announce_new_user(bot_id, user):
    """با اولین /start هر کاربر (نه تکراری) به مالک خبر می‌دهد."""
    if not STORE.mark_started(bot_id, user.id) or user.id == config.OWNER_ID or not enabled("new_user"):
        return
    name = (user.first_name or "—") + (f" (@{user.username})" if user.username else "")
    where = f"\nربات: @{STORE.bot(bot_id)['username']}" if bot_id else ""
    await notify(0, config.OWNER_ID, f"🆕 کاربر جدید: {name}\nشناسه: {user.id}{where}",
                 reply_markup=InlineKeyboardMarkup([[Btn("👤 پروفایل", callback_data=f"adm:u:{bot_id}:{user.id}")]]))


async def greet(update, ctx, after_phone=False):
    """خوش‌آمد و منو: با /start، یا بلافاصله پس از تأیید شماره."""
    bot_id, uid = tenant(ctx), update.effective_user.id
    welcome = STORE.bot(bot_id)["welcome"] if bot_id else None
    await update.effective_message.reply_text(welcome or tx.t("start.welcome"), reply_markup=menu(bot_id, uid))
    import sarfix_commands as cmds
    import sarfix_flows as flows
    first = STORE.first_start(bot_id, uid)
    stage = "first_start" if first and flows.load("first_start")["steps"] else "every_start"
    if after_phone and flows.load("after_phone")["steps"]:
        stage = "after_phone"
    await flows.start(stage, bot_id, uid)
    if uid in cmds.privileged(bot_id):  # منوی «/» مدیر پیش از اولین /start قابل تنظیم نیست
        await cmds.sync_chat(ctx.application, bot_id, uid)


@handler
async def help_cmd(update, ctx):
    from sarfix_users import show
    await show(update, tx.t("start.help"), [])


@handler
async def download_hint(update, ctx):
    from sarfix_users import show
    await show(update, tx.t("dl.send_link"), [[Btn(tx.t("btn.my_downloads"), callback_data="dl:list:0")]])


@handler
async def quota_cmd(update, ctx):
    bot_id, uid = tenant(ctx), update.effective_user.id
    daily, _, _ = STORE.free_limits(CFG)
    left = STORE.remaining(uid, core.quota_day(time.time(), CFG.reset_hour, CFG.tz_min), daily)
    lines = []
    for s in STORE.active_subs(bot_id, uid):
        days = max(0, int((s["expires_at"] - time.time()) / 86400))
        remain = max(0, s["volume_bytes"] - s["used_bytes"] - s["reserved_bytes"])
        lines.append(tx.t("wallet.quota_sub", title=s["title"], left=core.human_bytes(remain), days=days))
    text = tx.t("wallet.quota", left=core.human_bytes(left), total=core.human_bytes(daily), lines="\n".join(lines))
    from sarfix_users import show
    await show(update, text.strip(), [[Btn(tx.t("btn.buy_plan"), callback_data="plans")]])


@handler
async def plans_cmd(update, ctx):
    from sarfix_users import show
    bot_id = tenant(ctx)
    rows = [[Btn(tx.t("btn.plan_row", title=p["title"], days=p["days"], price=money(STORE.price_for(bot_id, p))),
                 callback_data=f"buy:{p['id']}:{STORE.price_for(bot_id, p)}")] for p in STORE.sellable_plans()]
    await show(update, tx.t("wallet.plans" if rows else "wallet.no_plans"), rows)


@handler
async def buy_cmd(update, ctx):
    bot_id, uid = tenant(ctx), update.effective_user.id
    plan = STORE.plan(ctx.args[0])
    if not plan:
        raise UserError("پلن پیدا نشد؛ /plans")
    code = ctx.args[1] if len(ctx.args) > 1 else None
    pid = STORE.buy(bot_id, uid, plan["id"], f"cmd:{bot_id}:{uid}:{update.message.message_id}", code=code)
    from sarfix_users import show
    await show(update, tx.t("wallet.bought") + " /quota", [])
    import sarfix_notify as notices
    await notices.receipt(pid)


@handler
async def topup_cmd(update, ctx):
    """میان‌بر دکمه‌ی شارژ؛ «/topup مبلغ» مستقیم به انتخاب روش می‌رود."""
    import sarfix_finance as finance
    await finance.start_topup(update, ctx, ctx.args[0] if ctx.args else None)


@handler
async def withdraw_cmd(update, ctx):
    bot_id, uid = tenant(ctx), update.effective_user.id
    amount, destination = int(ctx.args[0]), ctx.args[1]
    await submit_withdrawal(update, bot_id, uid, amount, destination)


async def submit_withdrawal(update, bot_id, uid, amount, destination):
    wid = STORE.request_withdrawal(bot_id, uid, amount, destination)
    await update.effective_message.reply_text(tx.t("wallet.withdraw_sent", number=wid))
    if enabled("withdraw_new"):
        await notify_staff("finance.approve", f"برداشت #{wid}: {money(amount)} ربات {bot_id} کاربر {uid} → {destination}\n"
                                 f"/ok_wd {wid} (پس از واریز)  یا  /no_wd {wid}")


@handler
async def on_text(update, ctx):
    """متنی که دستور و دکمه‌ی منو نیست: پاسخ سؤالی که باز است، وگرنه راهنمای فرستادن فایل."""
    msg = update.message
    link = bool(ANY_LINK_RE.search(msg.text))
    ask = ctx.user_data.pop("ask", None)
    # متن تیکت و پیام همگانی ممکن است لینک داشته باشد
    if ask and ask[0].startswith(("t_", "bc_")):
        import sarfix_broadcast as broadcast
        import sarfix_support as support
        return await (support if ask[0].startswith("t_") else broadcast).on_input(update, ctx, ask)
    if ask and ask[0].startswith("bot_"):  # توکن، اسم، خوش‌آمد و قیمت ربات
        import sarfix_mybots as mine
        return await mine.on_input(update, ctx, ask)
    if ask and ask[0].startswith("jn_"):
        import sarfix_join as join
        return await join.on_input(update, ctx, ask)
    if ask and ask[0] == "flow":
        import sarfix_flows as flows
        return await flows.answer(update, ctx, ask)
    if ask and ask[0].startswith("e_"):  # متن تازه ممکن است لینک داشته باشد
        import sarfix_editor as editor
        return await editor.on_input(update, ctx, ask)
    if ask and ask[0].startswith(("p_", "g_")):
        import sarfix_growth as growth
        import sarfix_panel as panel
        return await (panel if ask[0].startswith("p_") else growth).on_input(update, ctx, ask)
    if ask and ask[0] == "search" and not link:
        import sarfix_search as search
        return await search.on_input(update, ctx, ask)
    if ask and ask[0] != "search":
        if ask[0] == "rreason" or "t.me/" not in msg.text.lower():
            import sarfix_finance as finance
            return await finance.on_input(update, ctx, ask)
        ctx.user_data["ask"] = ask  # لینک تلگرام پاسخِ این سؤال نیست؛ سؤال باز می‌ماند
    await msg.reply_text(tx.t("dl.not_link"))


@handler
async def on_media(update, ctx):
    """فایل ارسالی یا فورواردشده لینک دانلود می‌گیرد، مگر تیکت یا پیام همگانی منتظرش باشد."""
    import sarfix_broadcast as broadcast
    import sarfix_downloads as downloads
    import sarfix_support as support
    ask = ctx.user_data.get("ask")
    if ask and ask[0] == "jn_add":  # پیام فورواردشده از کانال ممکن است رسانه باشد
        import sarfix_join as join
        return await join.on_input(update, ctx, ask)
    if ask and ask[0] == "p_restore" and tenant(ctx) == 0 and update.effective_user.id == config.OWNER_ID:
        import sarfix_backup
        return await sarfix_backup.on_file(update, ctx)
    if ask and ask[0].startswith(("t_", "bc_")):
        ctx.user_data.pop("ask")
        return await (support if ask[0].startswith("t_") else broadcast).on_input(update, ctx, ask)
    if update.message.has_protected_content:
        raise UserError(app_core.PROTECTED)
    import sarfix_finance as finance
    if update.message.media_group_id and update.message.media_group_id == ctx.user_data.get("receipt_group"):
        return  # بقیه‌ی عکس‌های همان آلبومِ رسید
    topup_id = finance.receipt_target(update.message, tenant(ctx), update.effective_user.id, ask)
    if topup_id:
        return await finance.receive_receipt(update, ctx, topup_id)
    if ask and ask[0] == "receipt":  # فاکتورش دیگر باز نیست
        ctx.user_data.pop("ask", None)
    await downloads.enqueue(ctx.bot, tenant(ctx), update.effective_user.id, update.message.message_id)


@handler
async def on_cancel_button(update, ctx):
    import sarfix_downloads as downloads
    q = update.callback_query
    job = STORE.job(int(q.data.split(":")[1]))
    if not job or (job["bot_id"], job["user_id"]) != (tenant(ctx), update.effective_user.id) \
            or not await downloads.cancel(job["id"]):
        return await q.answer(tx.t("dl.nothing_to_cancel")[:200])
    await q.answer(tx.t("dl.cancel_done")[:200])


@handler
async def on_report(update, ctx):
    import sarfix_downloads as downloads
    q = update.callback_query
    lid, uid = int(q.data.split(":")[1]), update.effective_user.id
    if not STORE.one("SELECT 1 FROM links WHERE id = ? AND bot_id = ? AND user_id = ?", lid, tenant(ctx), uid):
        return await q.answer(tx.t("dl.no_link")[:200])
    if not STORE.add_report_once(lid, uid):
        return await q.answer(tx.t("dl.already_reported")[:200], show_alert=True)
    await q.answer(tx.t("dl.reported")[:200], show_alert=True)
    await notify_staff("downloads.manage", f"🚩 گزارش لینک #{lid} از کاربر {uid}",
                       reply_markup=InlineKeyboardMarkup([[downloads.revoke_button(lid)]]))


# ---------------- مدیریت ربات فرزند ----------------
def managed_bot(update, ctx):
    """در ربات مادر آرگومان اول شماره‌ی ربات است؛ در ربات فرزند خود همان ربات. مالکیت همیشه بررسی می‌شود."""
    bot_id, args = tenant(ctx), list(ctx.args)
    if not bot_id:
        bot_id = int(args.pop(0))
    STORE.own_bot(bot_id, update.effective_user.id)
    return bot_id, args


@handler
async def newbot(update, ctx):
    """میان‌بر تایپی؛ راه اصلی دکمه‌ی «ساخت ربات من» است."""
    if tenant(ctx):
        return
    import sarfix_mybots as mine
    if not ctx.args:
        return await mine.new_bot.__wrapped__(update, ctx)
    await mine.create(update, ctx, ctx.args[0])


@handler
async def welcome_cmd(update, ctx):
    bot_id, _ = managed_bot(update, ctx)
    skip = 1 if tenant(ctx) else 2
    parts = formatting.capture(update.message.text, update.message.entities).split(None, skip)
    STORE.set_bot(bot_id, update.effective_user.id, "welcome", parts[skip][:1000])
    await update.message.reply_text(tx.t("bots.welcome_saved"))


@handler
async def price_cmd(update, ctx):
    bot_id, args = managed_bot(update, ctx)
    STORE.set_bot_price(bot_id, update.effective_user.id, args[0], int(args[1]))
    await update.message.reply_text(tx.t("bots.price_saved"))


@handler
async def botname_cmd(update, ctx):
    bot_id, args = managed_bot(update, ctx)
    import sarfix_mybots as mine
    await mine.rename(bot_id, " ".join(args))
    await update.message.reply_text(tx.t("bots.name_saved"))


# ---------------- مدیریت مرکزی ----------------
# (مجوز لازم، متن راهنما)
ADMIN_HELP = (
    ("plans.manage", "/plans_admin فهرست پلن‌ها\n/addplan کد عنوان — ساخت پلن (ویرایش از «مالی و اشتراک ← پلن‌ها»)\n"
                     "/discount کد درصد تعداد"),
    ("finance.refund", "/refund شماره‌ی‌خرید"),
    ("finance.view", "/pending"),
    ("finance.approve", "/ok_wd N · /no_wd N (واریزها: دکمه‌ی زیر هر رسید)"),
    ("bots.view", "/allbots"),
    ("bots.manage", "/ban N · /unban N"),
    ("users.view", "/finduser شناسه‌یا@نام"),
    ("users.note", "/note شماره‌ربات کاربر متن"),
    ("users.block", "/block کاربر · /unblock کاربر"),
    ("downloads.manage", "ابطال لینک: دکمه‌ی «📥 دانلودها» یا دکمه‌ی زیر گزارش"),
    ("settings.manage", "/settings دیدن تنظیمات · /setlog تاریخچه (تغییر از دکمه‌ی «⚙️ تنظیمات»)"),
    ("broadcast.send", "/broadcast مقصد [+دقیقه] متن"),
    ("system.backup", "/backup"),
)


def admin_home(uid):
    """متن و دکمه‌های منوی مدیریت؛ فقط چیزهایی که این مدیر مجوزش را دارد."""
    import sarfix_panel as panel
    lines = ["🛠 پنل مدیریت SARFIX"]
    if can(uid, "reports.view"):
        lines.append(f"کاربران: {STORE.one('SELECT COUNT(DISTINCT user_id) FROM users')[0]} · "
                     f"ربات‌ها: {STORE.one('SELECT COUNT(*) FROM bots WHERE deleted = 0')[0]}")
    return "\n".join(lines), InlineKeyboardMarkup(panel.home_buttons(uid))


@need()
async def admin_cmd(update, ctx):
    text, kb = admin_home(update.effective_user.id)
    await update.message.reply_text(text, reply_markup=kb)


@need("plans.manage")
async def plans_admin(update, ctx):
    def line(p):
        gb = f"{p['volume_bytes'] / 1024 ** 3:g} گیگ" if p["volume_bytes"] else "بدون حجم"
        days = f"{p['days']} روز" if p["days"] else "بدون مدت"
        price = money(p["price"]) if p["price"] is not None else "بدون قیمت"
        return f"{p['code']} «{p['title']}» — {'✅ روشن' if p['active'] else '❌ خاموش'}\n{gb} · {days} · {price}"

    await update.message.reply_text("\n\n".join(
        line(p) for p in STORE.q("SELECT * FROM plans WHERE deleted = 0 ORDER BY id")) or "پلنی نیست.")


@need("plans.manage")
async def addplan(update, ctx):
    STORE.add_plan(ctx.args[0], " ".join(ctx.args[1:]) or ctx.args[0])
    STORE.audit(update.effective_user.id, "addplan", ctx.args[0])
    await update.message.reply_text("✅")


@need("plans.manage")
async def setplan(update, ctx):
    code, field, raw = ctx.args[0], ctx.args[1], " ".join(ctx.args[2:])
    value = None if raw == "-" else raw
    units = {"gb": ("volume_bytes", 1024 ** 3), "max_file_mb": ("max_file_bytes", 1024 ** 2)}
    if field in units:
        field, unit = units[field]
        value = None if value is None else int(float(value) * unit)
    STORE.set_plan(code, field, value)
    STORE.audit(update.effective_user.id, "setplan", f"{code} {field}={value}")
    await update.message.reply_text("✅")


@need("plans.manage")
async def discount_cmd(update, ctx):
    code, percent, uses = ctx.args[0], int(ctx.args[1]), int(ctx.args[2])
    if not 1 <= percent <= 100:
        raise UserError("درصد بین ۱ و ۱۰۰")
    existing = STORE.code(code)
    if existing and existing["kind"] == "percent":  # مثل قبل: همان دستور کد را به‌روز می‌کند
        STORE.set_code(code, "value", percent, update.effective_user.id)
        STORE.set_code(code, "max_uses", uses, update.effective_user.id)
    else:
        STORE.create_code(code, "percent", percent, uses, update.effective_user.id, per_user=None)
    await update.message.reply_text("✅")


@need("finance.refund")
async def refund_cmd(update, ctx):
    purchase = STORE.one("SELECT user_id FROM purchases WHERE id = ?", int(ctx.args[0]))
    if purchase:
        not_own_money(update.effective_user.id, purchase["user_id"])
    row = STORE.refund(int(ctx.args[0]), update.effective_user.id)
    await update.message.reply_text("✅ بازپرداخت شد.")
    await alert("wallet", row["bot_id"], row["user_id"], f"خرید شما بازپرداخت شد: {money(row['price'])}")


@need("finance.view")
async def pending_cmd(update, ctx):
    lines = [f"شارژ #{r['id']} ربات {r['bot_id']} کاربر {r['user_id']}: {money(r['amount'])} ({r['note']})"
             for r in STORE.q("SELECT * FROM topups WHERE status = 'pending' LIMIT 20")]
    lines += [f"برداشت #{r['id']} کاربر {r['user_id']}: {money(r['amount'])} → {r['destination']}"
              for r in STORE.q("SELECT * FROM withdrawals WHERE status = 'pending' LIMIT 20")]
    lines += [f"خرید #{r['id']} ربات {r['bot_id']} کاربر {r['user_id']}: {money(r['price'])} {r['status']}"
              for r in STORE.q("SELECT * FROM purchases ORDER BY id DESC LIMIT 10")]
    await update.message.reply_text("\n".join(lines) or "موردی نیست.")


def decision(approve):
    """برداشت؛ واریز فقط با دکمه‌ی زیر رسید یا پنل تأیید می‌شود."""
    @need("finance.approve")
    async def fn(update, ctx):
        pending = STORE.one("SELECT user_id FROM withdrawals WHERE id = ?", int(ctx.args[0]))
        if pending:
            not_own_money(update.effective_user.id, pending["user_id"])
        row = STORE.decide_withdrawal(int(ctx.args[0]), approve, update.effective_user.id)
        await update.message.reply_text("✅ ثبت شد.")
        await alert("withdraw_done", row["bot_id"], row["user_id"],
                    f"برداشت {money(row['amount'])} {'تأیید' if approve else 'رد'} شد.")
    return fn


@need("bots.view")
async def allbots(update, ctx):
    await update.message.reply_text("\n".join(
        f"#{b['id']} @{b['username']} · مالک {b['owner_id']} · "
        f"{'حذف‌شده' if b['deleted'] else 'مسدود' if b['banned'] else 'فعال' if b['active'] else 'خاموش'}"
        for b in STORE.q("SELECT * FROM bots")) or "رباتی نیست.")


async def set_ban(actor, bot_id, value):
    if not STORE.db.execute("UPDATE bots SET banned = ? WHERE id = ?", (value, bot_id)).rowcount:
        raise UserError("ربات پیدا نشد.")
    STORE.audit(actor, "ban", f"{bot_id}={value}")
    await (stop_child(bot_id) if value else start_child(bot_id))


def ban(value):
    @need("bots.manage")
    async def fn(update, ctx):
        await set_ban(update.effective_user.id, int(ctx.args[0]), value)
        await update.message.reply_text("✅")
    return fn


def set_block(actor, user_id, value, until=None):
    """مالک مسدود نمی‌شود؛ مدیر دیگر را فقط مالک مسدود یا آزاد می‌کند. until = تعلیق موقت."""
    if user_id == config.OWNER_ID or (actor != config.OWNER_ID and STORE.admin_row(user_id)):
        raise UserError("این حساب را نمی‌توانی مسدود یا آزاد کنی.")
    STORE.block(user_id, blocked=value, until=until)
    STORE.audit(actor, "suspend" if until else "block", f"{user_id}={until or value}")


def block(value):
    @need("users.block")
    async def fn(update, ctx):
        set_block(update.effective_user.id, int(ctx.args[0]), value)
        await update.message.reply_text("✅")
    return fn


@need("settings.manage")
async def set_cmd(update, ctx):
    parts = update.message.text.split(None, 2)
    uid = update.effective_user.id
    import sarfix_settings as conf
    if parts[1] in conf.OWNER_ONLY and uid != config.OWNER_ID:  # مقصد پول کاربران
        raise UserError("این تنظیم را فقط مالک تغییر می‌دهد.")
    STORE.set_setting(parts[1], parts[2] if len(parts) > 2 else "", uid)
    STORE.audit(uid, "set", parts[1])
    await update.message.reply_text("✅")


@need("settings.manage")
async def settings_cmd(update, ctx):
    await update.message.reply_text(settings_text())


@need("settings.manage")
async def setlog_cmd(update, ctx):
    import sarfix_panel as panel
    await update.message.reply_text(panel.settings_log()[0])


def settings_text():
    import sarfix_panel as panel
    lines = []
    for title, keys in conf.GROUPS:
        lines.append(title)
        lines += [f"  {conf.SPECS[k].title}: {panel.shown(k)[:100]}" for k in keys]
    return "\n".join(lines + ["", "برای تغییر: /admin ← ⚙️ تنظیمات"])[:4000]


@need("broadcast.send")
async def broadcast_cmd(update, ctx):
    _, target, text = update.message.text.split(None, 2)
    send_at = None
    delay = re.match(r"\+(\d+)\s+", text)
    if delay:
        send_at, text = int(time.time()) + int(delay.group(1)) * 60, text[delay.end():]
    bid, n = STORE.create_broadcast(target, text[:4000], send_at, actor=update.effective_user.id)
    STORE.audit(update.effective_user.id, "broadcast", f"#{bid} {target} n={n}")
    await update.message.reply_text(f"پیام #{bid} برای {n} گیرنده در صف است.")


@need("system.backup")
async def backup_cmd(update, ctx):
    path = backup()
    STORE.audit(update.effective_user.id, "backup", os.path.basename(path))
    await update.message.reply_text(f"✅ {os.path.basename(path)}")
    if update.effective_user.id == config.OWNER_ID:
        import sarfix_backup
        await sarfix_backup.send(path)


# ---------------- کارهای پس‌زمینه ----------------
def backup():
    return STORE.backup(BACKUP_DIR)


def latest_backup():
    """(مسیر، زمان) تازه‌ترین پشتیبان دیتابیس، یا None."""
    try:
        names = [n for n in os.listdir(BACKUP_DIR) if n.startswith("sarfix-") and n.endswith(".db")]
        path = os.path.join(BACKUP_DIR, max(names))
        return path, os.path.getmtime(path)
    except (OSError, ValueError):
        return None


async def backup_once():
    """پشتیبان روی Volume و نسخه‌ی رمزشده برای مالک."""
    import sarfix_backup
    STORE.audit(0, "backup_auto", "")  # تلاش ثبت می‌شود تا ری‌استارت‌ها دوباره نفرستند
    try:
        await sarfix_backup.send(backup())
    except Exception as e:
        log.exception("backup failed")
        code = record_error(e, "پشتیبان‌گیری خودکار")
        await notify(0, config.OWNER_ID, f"⚠️ پشتیبان‌گیری خودکار ناموفق بود. کد پیگیری: {code}")


async def backup_loop():
    while True:  # روزی یک‌بار، حتی اگر سرویس چند بار ری‌استارت شود
        if not STORE.one("SELECT 1 FROM audit WHERE action = 'backup_auto' AND created_at > ?",
                         int(time.time()) - 86400):
            await backup_once()
        await asyncio.sleep(3600)


async def send_due(limit=20):
    import sarfix_broadcast as broadcast
    await broadcast.send_due(limit)


async def broadcast_loop():
    while True:
        try:
            await send_due()
        except Exception:
            log.exception("broadcast failed")
        await asyncio.sleep(1)


# ---------------- ساخت و اجرا ----------------
def add_handlers(application, bot_id):
    import sarfix_users as users  # این دو ماژول از همین فایل ابزار می‌گیرند
    import sarfix_downloads as downloads
    import sarfix_finance as finance
    import sarfix_growth as growth
    import sarfix_panel as panel
    import sarfix_support as support
    import sarfix_broadcast as broadcast
    import sarfix_notify as notices
    import sarfix_editor as editor
    import sarfix_tutorial as tutorial
    import sarfix_mybots as mine
    import sarfix_search as search
    import sarfix_off as off
    import sarfix_flows as flows
    import sarfix_phone as phone
    import sarfix_join as join
    application.bot_data["tenant"] = bot_id
    priv = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
    commands = {
        "start": start, "help": help_cmd, "tutorial": tutorial.tutorial_cmd, "quota": quota_cmd, "plans": plans_cmd, "buy": buy_cmd,
        "wallet": finance.wallet_cmd, "topup": topup_cmd, "invite": growth.invite_cmd, "agency": growth.agency_cmd,
        "withdraw": withdraw_cmd, "history": downloads.history_cmd, "welcome": welcome_cmd, "price": price_cmd,
        "botname": botname_cmd, "support": support.support_cmd, "account": users.account_cmd}
    buttons = {"download": download_hint, "sub": quota_cmd, "wallet": finance.wallet_cmd, "invite": growth.invite_cmd,
               "agency": growth.agency_cmd, "history": downloads.history_cmd, "help": help_cmd,
               "support": support.support_cmd, "tutorial": tutorial.tutorial_cmd, "search": search.search_cmd, "manage": mine.manage, "account": users.account_cmd}
    if bot_id == 0:
        commands.update({
            "newbot": newbot, "bots": mine.mybots, "admin": admin_cmd, "plans_admin": plans_admin, "addplan": addplan,
            "setplan": setplan, "discount": discount_cmd, "refund": refund_cmd, "pending": pending_cmd,
            "ok_wd": decision(True), "no_wd": decision(False),
            "allbots": allbots, "ban": ban(1), "unban": ban(0),
            "block": block(True), "unblock": block(False), "set": set_cmd,
            "settings": settings_cmd, "setlog": setlog_cmd, "broadcast": broadcast_cmd, "backup": backup_cmd,
            "finduser": users.finduser_cmd, "note": users.note_cmd, "addadmin": users.addadmin_cmd})
        buttons.update({"newbot": mine.new_bot, "mybots": mine.mybots})
    application.bot_data["menu"] = buttons
    application.add_handler(CallbackQueryHandler(phone.gate), group=-3)  # پیش از تأیید شماره هیچ‌چیز اجرا نمی‌شود
    application.add_handler(MessageHandler(filters.ALL & ~filters.CONTACT & priv, phone.gate), group=-3)
    application.add_handler(CallbackQueryHandler(join.gate), group=-2)
    application.add_handler(MessageHandler(filters.ALL & ~filters.CONTACT & priv, join.gate), group=-2)
    application.add_handler(CallbackQueryHandler(off.gate), group=-1)  # دکمه‌ی غیرفعال به هیچ Handlerی نمی‌رسد
    application.add_handler(MessageHandler(filters.TEXT & priv, off.gate), group=-1)
    for name, fn in commands.items():
        application.add_handler(CommandHandler(name, fn, filters=priv))
    for pattern, fn in ((r"^(buy|pay|code):", finance.on_purchase), (r"^w:", finance.on_wallet),
                        (r"^fin:", finance.on_finance), (r"^rc:(ok|no|nr|why|back|stop):\d+$", finance.on_receipt_decision),
                        (r"^g:", growth.on_user), (r"^gr:", growth.on_admin), (r"^p:", panel.on_panel),
                        (r"^plans$", plans_cmd), (r"^tk:", support.on_user), (r"^ta:", support.on_staff),
                        (r"^bc:", broadcast.on_broadcast), (r"^go:", broadcast.on_go), (r"^ads:(on|off)$", broadcast.on_ads), (r"^join:check$", join.on_check),
                        (r"^jn:", join.on_panel), (r"^nt:", notices.on_notices), (r"^cancel:", on_cancel_button),
                        (r"^rep:", on_report), (r"^dl:", downloads.on_download), (r"^(mb|tog):", mine.on_button),
                        (r"^acc:", users.on_account), (r"^adm:", users.on_admin), (r"^ed:", editor.on_editor),
                        (r"^tut:", tutorial.on_tutorial), (r"^fl:", flows.on_button), (r"^(home$|m:)", tutorial.on_home)):
        application.add_handler(CallbackQueryHandler(fn, pattern=pattern))
    application.add_error_handler(on_error)
    for name, fn in buttons.items():
        application.add_handler(MessageHandler(MenuButton(name) & priv, fn))
    application.add_handler(MessageHandler(users.PhoneNav() & priv, users.on_phone_nav))
    application.add_handler(MessageHandler(filters.CONTACT & priv, users.on_contact))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & priv, on_text))
    media = (filters.PHOTO | filters.VIDEO | filters.Document.ALL | filters.AUDIO | filters.VOICE |
             filters.ANIMATION | filters.VIDEO_NOTE)
    application.add_handler(MessageHandler(media & priv, on_media))


def build(token, bot_id):
    from sarfix_colors import Painter
    application = ApplicationBuilder().token(token).concurrent_updates(True).rate_limiter(Painter()).build()
    add_handlers(application, bot_id)
    return application


async def start_child(bot_id):
    async with _children_lock:
        row = STORE.bot(bot_id)
        if not row or not row["active"] or row["banned"] or bot_id in CHILDREN:
            return bot_id in CHILDREN
        try:
            child = build(config.fernet.decrypt(row["token_enc"].encode()).decode(), bot_id)
            await child.initialize()
            await child.start()
            await child.updater.start_polling()
        except Exception as e:  # فقط نوع خطا؛ متن ممکن است توکن داشته باشد
            log.error("child bot %s failed to start: %s", bot_id, type(e).__name__)
            return False
        CHILDREN[bot_id] = child
        import sarfix_commands as cmds
        await cmds.sync(child, bot_id)
        return True


async def stop_child(bot_id):
    async with _children_lock:
        child = CHILDREN.pop(bot_id, None)
        if child:
            await child.updater.stop()
            await child.stop()
            await child.shutdown()
        await close_reader(bot_id)


async def start_children():
    """ربات‌های فعالی که بالا نیستند (مثلاً خطای شبکه هنگام شروع) دوباره راه می‌افتند."""
    for row in STORE.q("SELECT id FROM bots WHERE active = 1 AND banned = 0"):
        if row["id"] not in CHILDREN:
            await start_child(row["id"])


async def post_init(application):
    import sarfix_downloads as downloads
    import sarfix_notify as notices
    import sarfix_reports as reports
    reports.install()
    deploy.STATE["mother"] = application
    STORE.recover(CFG.files_dir)
    STORE.recover_deliveries()
    import sarfix_phone
    sarfix_phone.encrypt_legacy()
    app_core.purge_readers()
    try:  # فایل‌های مانده از نسخه‌ی قبل همین ابتدا پاک می‌شوند (دیتابیس نه)
        log.info("startup cleanup: %s expired links, %s files removed", *app_core.sweep())
    except Exception:
        log.exception("startup cleanup failed")
    runner = web.AppRunner(app_core.make_web_app(), access_log=None)  # مسیر درخواست شامل توکن دانلود است
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", CFG.port).start()
    CHILDREN[0] = application
    import sarfix_commands as cmds
    await cmds.sync(application, 0)
    await start_children()
    application.bot_data["runner"] = runner
    await downloads.resume()
    supervisor = deploy.STATE["supervisor"] = deploy.Supervisor()
    for name, factory in (("cleanup", app_core.cleanup_loop), ("backup", backup_loop),
                          ("broadcast", broadcast_loop), ("notices", notices.scan_loop)):
        supervisor.start(name, factory)
    supervisor.watch(start_children)
    log.info("web server on :%s | base url: %s | child bots: %s", CFG.port,
             CFG.base_url or "(PUBLIC_BASE_URL خالی است!)", len(CHILDREN) - 1)


async def post_stop(application):
    import sarfix_downloads as downloads
    if deploy.STATE["supervisor"]:  # پیش از خاموش‌کردن ربات‌ها، تا ناظر دوباره روشنشان نکند
        await deploy.STATE["supervisor"].stop()
    await downloads.shutdown()


async def post_shutdown(application):
    CHILDREN.pop(0, None)
    await close_reader(0)
    for bot_id in list(CHILDREN):
        await stop_child(bot_id)
    if "runner" in application.bot_data:
        await application.bot_data["runner"].cleanup()
    deploy.STATE.update(mother=None, supervisor=None)


def run():
    for h in logging.getLogger().handlers:
        h.setFormatter(Redact(logging.BASIC_FORMAT))
    from sarfix_colors import Painter
    mother = (ApplicationBuilder().token(config.BOT_TOKEN).concurrent_updates(True).rate_limiter(Painter())
              .post_init(post_init).post_stop(post_stop).post_shutdown(post_shutdown).build())
    add_handlers(mother, 0)
    mother.run_polling()
