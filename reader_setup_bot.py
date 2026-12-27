# -*- coding: utf-8 -*-
"""SARFIX — راه‌اندازی و آزمایش اکانت‌های Reader (مرحله ۲، بخش ۱). فقط برای مالک.
متغیرها: BOT_TOKEN, OWNER_ID, API_ID, API_HASH, TOKEN_ENCRYPTION_KEY (با /genkey بساز)
دستورها: /genkey  /addreader  /readers  /join لینک_دعوت  /readtest لینک_پیام  /admins لینک_پیام"""
import os, re, sys, json, time, logging, tempfile
from contextlib import asynccontextmanager
from cryptography.fernet import Fernet
from telegram import Update
from telegram.ext import (ApplicationBuilder, CommandHandler, MessageHandler,
                          ConversationHandler, ContextTypes, filters)
from telethon import TelegramClient
from telethon.sessions import StringSession, SQLiteSession
from telethon.errors import (SessionPasswordNeededError, PhoneCodeInvalidError, PhoneCodeExpiredError,
                             PasswordHashInvalidError, FloodWaitError, PhoneNumberInvalidError)
from telethon.tl.types import Channel, ChannelParticipantsAdmins
from telethon.tl.functions.messages import ImportChatInviteRequest

logging.basicConfig(level=logging.INFO, stream=sys.stdout)  # Railway خروجی stderr را «خطا» می‌شمارد
logging.getLogger("httpx").setLevel(logging.WARNING)  # آدرس درخواست‌ها شامل توکن ربات است
BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
KEY = (os.environ.get("TOKEN_ENCRYPTION_KEY") or os.environ.get("TOKENENCRYPTIONKEY") or "").strip()
fernet = Fernet(KEY.encode()) if KEY else None
DATA = "/data" if os.path.isdir("/data") else "."
FILE = os.path.join(DATA, "readers.json")

LINK = re.compile(r"(?:https?://)?t\.me/(?:(c)/(\d+)|([A-Za-z0-9_]{4,}))/(?:\d+/)?(\d+)")
INVITE = re.compile(r"t\.me/(?:\+|joinchat/)([A-Za-z0-9_-]+)")


def parse_link(text):
    m = LINK.search(text or "")
    if not m:
        return None
    private, cid, name, mid = m.groups()
    return {"private": bool(private), "chat": int(cid) if private else name, "msg_id": int(mid)}


DB = None  # Platform؛ سرویس اصلی با use_db تنظیم می‌کند


def _file():
    if not os.path.exists(FILE):
        return {}
    with open(FILE, encoding="utf-8") as f:
        return json.load(f)


def env_readers():
    """Readerهای تعریف‌شده در Variables: SESSION_STRING و READER_BLOBS. در دیتابیس و فایل نوشته نمی‌شوند."""
    found = {}
    session = os.environ.get("SESSION_STRING", "").strip()
    if session and fernet:
        found["reader_env"] = {"enc": fernet.encrypt(session.encode()).decode(), "id": None, "env": True}
    for part in os.environ.get("READER_BLOBS", "").split(","):  # پشتیبان: label=blob
        if "=" in part:
            k, v = part.strip().split("=", 1)
            found[k] = {"enc": v, "id": None, "env": True}
    return found


def load():
    rd = DB.stored_readers() if DB else _file()
    for label, value in env_readers().items():
        rd.setdefault(label, value)
    return rd


def save(rd):
    rd = {k: v for k, v in rd.items() if not v.get("env")}
    if DB:
        DB.save_readers(rd)
    tmp = FILE + ".tmp"  # آینه‌ی رمزشده برای برگشت به نسخه‌ی قبل
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rd, f, ensure_ascii=False)
    os.replace(tmp, FILE)


def use_db(store):
    """Readerهای readers.json را یک بار به دیتابیس می‌آورد (تکرارش بی‌اثر است)."""
    global DB
    DB = store
    stored, old = store.stored_readers(), _file()
    new = {k: v for k, v in old.items() if k not in stored}
    if new:
        store.save_readers({**new, **stored})
        # ارتقا از نسخه‌ی قبل با یک Reader: کانال‌های تأییدشده‌ی قبلی به همان وصل می‌شوند
        if not stored and len(new) == 1:
            store.bind_unassigned(next(iter(new)))


def next_label(rd):
    n = 1
    while f"reader{n}" in rd:
        n += 1
    return f"reader{n}"


@asynccontextmanager
async def reader(label=None):
    rd = load()
    label = label or next(iter(rd), None)
    if label not in rd:
        raise KeyError("Reader پیدا نشد؛ /readers را ببین")
    sess = fernet.decrypt(rd[label]["enc"].encode()).decode()
    c = TelegramClient(StringSession(sess), API_ID, API_HASH)
    await c.connect()
    try:
        if not await c.is_user_authorized():
            raise RuntimeError(f"سشن {label} باطل شده؛ دوباره /addreader")
        yield c
    finally:
        await c.disconnect()


def owner_only(fn):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != OWNER_ID:
            return
        try:
            return await fn(update, ctx)
        except Exception as e:  # هرگز متن حساس در خطا نیست
            logging.exception("handler error")
            # متن خطای کتابخانه‌ها ممکن است داده‌ی حساس داشته باشد؛ فقط پیام‌های خودمان نشان داده می‌شود
            detail = f": {str(e)[:200]}" if isinstance(e, (KeyError, RuntimeError, NoAccess)) else ""
            await update.effective_chat.send_message(f"❌ {type(e).__name__}{detail}")
    return wrapper


async def _delete(update):
    try:
        await update.message.delete()
    except Exception:
        pass


@owner_only
async def genkey(update, ctx):
    if KEY:  # کلید تازه، سشن‌ها و توکن‌های ذخیره‌شده را بی‌مصرف می‌کرد
        await update.effective_chat.send_message("کلید رمزنگاری از قبل تنظیم شده است؛ کلید تازه ساخته نمی‌شود.")
        return
    await update.effective_chat.send_message(
        "کلید رمزنگاری سشن‌ها (محرمانه):\n\n<code>" + Fernet.generate_key().decode() + "</code>\n\n"
        "آن را در Railway با نام <code>TOKEN_ENCRYPTION_KEY</code> (با آندرلاین‌ها) بگذار و Redeploy کن. "
        "کلید را گم نکن؛ بدون آن سشن‌های ذخیره‌شده بی‌مصرف‌اند.", parse_mode="HTML")


# ---------------- افزودن Reader ----------------
PHONE, CODE, PWD = range(3)


@owner_only
async def add_start(update, ctx):
    if not fernet:
        await update.effective_chat.send_message("اول /genkey بزن و کلید را در Railway بگذار.")
        return ConversationHandler.END
    await update.effective_chat.send_message(
        "شماره‌ی اکانت Reader را با کد کشور بفرست (مثل +98912...).\nانصراف: /cancel")
    return PHONE


@owner_only
async def got_phone(update, ctx):
    phone = re.sub(r"[^\d+]", "", update.message.text)
    await _delete(update)
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
    except PhoneNumberInvalidError:
        await client.disconnect()
        await update.effective_chat.send_message("شماره نامعتبر است. دوباره بفرست یا /cancel.")
        return PHONE
    except FloodWaitError as e:
        await client.disconnect()
        await update.effective_chat.send_message(f"تلگرام محدودیت داد؛ {e.seconds} ثانیه صبر کن.")
        return ConversationHandler.END
    ctx.user_data.update(client=client, phone=phone, hash=sent.phone_code_hash)
    await update.effective_chat.send_message(
        "کد به تلگرام همان اکانت آمد. آن را **با خط تیره** بین رقم‌ها بنویس (مثل 1-2-3-4-5) "
        "تا تلگرام ورود را رد نکند. پیام بعد از خواندن پاک می‌شود.")
    return CODE


async def _finish(update, ctx):
    client = ctx.user_data.pop("client")
    me = await client.get_me()
    sess = client.session.save()
    await client.disconnect()
    rd = load()
    if any(v.get("id") == me.id for v in rd.values()):
        await update.effective_chat.send_message("این اکانت قبلاً ثبت شده بود؛ تکراری ذخیره نشد.")
        return ConversationHandler.END
    label = next_label(rd)
    enc = fernet.encrypt(sess.encode()).decode()
    rd[label] = {"enc": enc, "id": me.id, "name": me.first_name or "", "added": int(time.time())}
    save(rd)
    text = f"✅ {label} ثبت شد: {me.first_name or ''} (id {me.id})"
    if DATA != "/data":  # با Volume لازم نیست سشن رمزشده در تاریخچه‌ی گفت‌وگو بماند
        text += ("\n\nپشتیبان رمزنگاری‌شده (برای متغیر <code>READER_BLOBS</code> در Railway، فقط اگر Volume نداری):\n"
                 f"<code>{label}={enc}</code>")
    await update.effective_chat.send_message(text, parse_mode="HTML")
    return ConversationHandler.END


@owner_only
async def got_code(update, ctx):
    code = re.sub(r"\D", "", update.message.text)
    await _delete(update)
    c = ctx.user_data["client"]
    try:
        await c.sign_in(phone=ctx.user_data["phone"], code=code, phone_code_hash=ctx.user_data["hash"])
    except SessionPasswordNeededError:
        await update.effective_chat.send_message("رمز تأیید دومرحله‌ای (2FA) را بفرست. پیام پاک می‌شود.")
        return PWD
    except PhoneCodeInvalidError:
        await update.effective_chat.send_message("کد اشتباه است. دوباره بفرست یا /cancel.")
        return CODE
    except PhoneCodeExpiredError:
        await c.disconnect()
        ctx.user_data.clear()
        await update.effective_chat.send_message("کد منقضی شد. از اول /addreader بزن.")
        return ConversationHandler.END
    return await _finish(update, ctx)


@owner_only
async def got_pwd(update, ctx):
    pwd = update.message.text
    await _delete(update)
    try:
        await ctx.user_data["client"].sign_in(password=pwd)
    except PasswordHashInvalidError:
        await update.effective_chat.send_message("رمز اشتباه است. دوباره بفرست یا /cancel.")
        return PWD
    return await _finish(update, ctx)


@owner_only
async def cancel(update, ctx):
    c = ctx.user_data.pop("client", None)
    if c:
        await c.disconnect()
    ctx.user_data.clear()
    await update.effective_chat.send_message("لغو شد.")
    return ConversationHandler.END


# ---------------- افزودن با Session ----------------
def session_from_file(data):
    """فایل session تلتون (SQLite) را به رشته تبدیل می‌کند؛ فایل موقت فوراً پاک می‌شود."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "upload.session")
        with open(path, "wb") as f:
            f.write(data)
        try:
            session = SQLiteSession(path)
            try:
                return StringSession.save(session)
            finally:
                session.close()
        except Exception:
            raise ValueError("این فایل session تلتون نیست.") from None


async def add_session(session):
    """نشست را آزمایش و رمزشده ذخیره می‌کند. خروجی: برچسب. متن خطاها هرگز شامل نشست نیست."""
    if not fernet:
        raise ValueError("اول TOKEN_ENCRYPTION_KEY را تنظیم کن.")
    try:
        parsed = StringSession(session.strip())
        if not parsed.auth_key:
            raise ValueError
    except Exception:
        raise ValueError("Session String معتبر نیست.") from None
    client = TelegramClient(parsed, API_ID, API_HASH)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise ValueError("این Session باطل شده یا وارد حساب نیست.")
        me = await client.get_me()
    finally:
        await client.disconnect()
    if me.bot:
        raise ValueError("این Session متعلق به ربات است؛ حساب کاربری لازم است.")
    rd = load()
    if any(v.get("id") == me.id for v in rd.values()):
        raise ValueError("این حساب قبلاً ثبت شده است.")
    label = next_label(rd)
    rd[label] = {"enc": fernet.encrypt(session.strip().encode()).decode(), "id": me.id,
                 "name": me.first_name or "", "added": int(time.time())}
    save(rd)
    return label


# ---------------- ابزارهای آزمایش ----------------
@owner_only
async def readers_cmd(update, ctx):
    rd = load()
    if not rd:
        return await update.effective_chat.send_message("هنوز Readerی ثبت نشده: /addreader")
    lines = []
    for label in rd:
        try:
            async with reader(label) as c:
                me = await c.get_me()
                lines.append(f"{label} ✅ {me.first_name or ''} (id {me.id})")
        except Exception as e:
            lines.append(f"{label} ❌ {type(e).__name__}")
    await update.effective_chat.send_message("\n".join(lines))


@owner_only
async def join_cmd(update, ctx):
    m = INVITE.search(" ".join(ctx.args))
    if not m:
        return await update.effective_chat.send_message("مثال: /join https://t.me/+AbCdEf  (آخرش اسم Reader اختیاری)")
    label = ctx.args[1] if len(ctx.args) > 1 else None
    async with reader(label) as c:
        res = await c(ImportChatInviteRequest(m.group(1)))
        title = res.chats[0].title if getattr(res, "chats", None) else ""
    await update.effective_chat.send_message(
        f"✅ Reader عضو {('«' + title + '» ') if title else ''}شد.\nهشدار: فقط برای کانال‌های خودت و کم انجام بده؛ عضویت زیاد باعث مسدودی می‌شود.")


class NoAccess(Exception):
    def __init__(self):
        super().__init__("Reader عضو این کانال نیست")


async def _resolve(c, info):
    if info["private"]:
        # عضویت واقعی: کانال باید همین الان در گفت‌وگوهای Reader باشد و ترک نشده باشد
        async for d in c.iter_dialogs():
            e = d.entity
            if isinstance(e, Channel) and e.id == info["chat"] and not e.left:
                return e
        raise NoAccess()
    entity = await c.get_entity(info["chat"])
    if not (getattr(entity, "username", None) or getattr(entity, "usernames", None)):
        raise NoAccess()  # لینک عمومی فقط برای کانال عمومی؛ کانال خصوصی فقط با t.me/c و مجوز
    return entity


UNREGISTERED = "این کانال در «کانال‌های مجاز» ثبت و فعال نیست."


def unregistered(info):
    return bool(DB and info["private"] and not DB.any_grant(info["chat"]))


@owner_only
async def readtest(update, ctx):
    info = parse_link(" ".join(ctx.args))
    if not info:
        return await update.effective_chat.send_message("مثال: /readtest https://t.me/name/123  یا  https://t.me/c/123456/78")
    if unregistered(info):
        return await update.effective_chat.send_message(UNREGISTERED)
    label = ctx.args[1] if len(ctx.args) > 1 else None
    async with reader(label) as c:
        ent = await _resolve(c, info)
        msg = await c.get_messages(ent, ids=info["msg_id"])
        prot = bool(getattr(ent, "noforwards", False) or getattr(msg, "noforwards", False))
        lines = [f"کانال/گروه: {getattr(ent, 'title', '?')}",
                 f"محافظت‌شده (noforwards): {'بله ← دانلود رد می‌شود' if prot else 'خیر'}"]
        if msg is None:
            lines.append("پیام پیدا نشد (شماره اشتباه یا Reader به آن دسترسی ندارد)")
        else:
            kind = next((k for k in ("photo", "video", "audio", "voice", "document") if getattr(msg, k, None)), None)
            if kind:
                f = msg.file
                lines.append(f"رسانه: {kind} | حجم: {getattr(f, 'size', None)} | نوع: {getattr(f, 'mime_type', None)}")
            else:
                lines.append("پیام فایل ندارد (متن)")
    await update.effective_chat.send_message("\n".join(lines))


@owner_only
async def admins_cmd(update, ctx):
    info = parse_link(" ".join(ctx.args))
    if not info:
        return await update.effective_chat.send_message("مثال: /admins https://t.me/c/123456/78")
    if unregistered(info):
        return await update.effective_chat.send_message(UNREGISTERED)
    label = ctx.args[1] if len(ctx.args) > 1 else None
    async with reader(label) as c:
        ent = await _resolve(c, info)
        admins = await c.get_participants(ent, filter=ChannelParticipantsAdmins)
    ids = [a.id for a in admins]
    await update.effective_chat.send_message(
        f"ادمین‌ها: {len(ids)} نفر\nآیدی‌ها: {ids[:30]}\nآیدی تو در لیست است: {'بله ✅' if OWNER_ID in ids else 'خیر ❌'}")


@owner_only
async def findcode(update, ctx):
    """اثبات کنترل کانال: ادمین کد را در کانال می‌نویسد؛ Reader آن را می‌خواند."""
    if len(ctx.args) < 2 or not parse_link(ctx.args[0]):
        return await update.effective_chat.send_message(
            "مثال: /findcode https://t.me/c/123456/2 SARFIX-4821\n(اول همین متن را خودت داخل کانال بفرست)")
    info, code = parse_link(ctx.args[0]), ctx.args[1].strip()
    label = ctx.args[2] if len(ctx.args) > 2 else None
    found = None
    async with reader(label) as c:
        ent = await _resolve(c, info)
        async for m in c.iter_messages(ent, limit=50):
            if code in (m.message or ""):
                found = m
                break
    if found:
        await update.effective_chat.send_message(
            f"✅ کد در پیام شماره {found.id} پیدا شد ← فرستنده‌ی آن ادمین (با حق ارسال) این کانال است.\n"
            "الان می‌توانی پیام کد را از کانال پاک کنی.")
    else:
        await update.effective_chat.send_message("❌ کد در ۵۰ پیام آخر پیدا نشد.")


def register(app):
    priv = filters.ChatType.PRIVATE
    text = filters.TEXT & ~filters.COMMAND & priv
    conv = ConversationHandler(
        entry_points=[CommandHandler("addreader", add_start, filters=priv)],
        states={PHONE: [MessageHandler(text, got_phone)],
                CODE: [MessageHandler(text, got_code)],
                PWD: [MessageHandler(text, got_pwd)]},
        fallbacks=[CommandHandler("cancel", cancel)],
        conversation_timeout=600)
    app.add_handler(conv)
    for name, fn in (("genkey", genkey), ("readers", readers_cmd), ("join", join_cmd),
                     ("readtest", readtest), ("admins", admins_cmd), ("findcode", findcode)):
        app.add_handler(CommandHandler(name, fn, filters=priv))


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    register(app)
    app.run_polling()


if __name__ == "__main__":
    main()
