# -*- coding: utf-8 -*-
"""SARFIX — مینی‌اپ (/app): همان صفحه‌های ربات در یک برنامه‌ی وب راست‌چین.

هر درخواست با initData امضاشده‌ی تلگرام شناسایی می‌شود و به شکل یک Update از همان Handlerهای ربات می‌گذرد.
پس دسترسی، مسدودی، سقف درخواست، تأیید شماره، عضویت اجباری، متن‌ها، دکمه‌ها و قواعد پول همان ربات‌اند.
پاسخی که ربات به گفتگوی همین کاربر می‌دهد گرفته و در صفحه نشان داده می‌شود؛ بقیه (اعلان مدیر، رسید، فایل)
مثل همیشه به تلگرام می‌رود."""
import asyncio
import contextvars
import hashlib
import hmac
import itertools
import json
import logging
import os
import time
from collections import OrderedDict
from urllib.parse import parse_qsl

from aiohttp import web
from telegram import InputFile, Update
from telegram.error import TelegramError
from telegram.ext import ApplicationBuilder

import sarfix_bots as b
import sarfix_colors as colors
import sarfix_format as formatting
import sarfix_texts as tx

log = logging.getLogger("sarfix.miniapp")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "miniapp")
MAX_AGE = 86400          # initData قدیمی‌تر از یک روز پذیرفته نمی‌شود
MAX_UPLOAD = 20 * 1024 * 1024  # سقف خواندن فایل در Bot API (بازیابی پشتیبان)
MAX_SESSIONS = 2000
# زبانه ← دستور ربات
TARGETS = {"tutorial": "/tutorial", "account": "/account", "plans": "/plans", "wallet": "/wallet",
           "sub": "/quota", "admin": "/admin"}
SECURITY = {"Content-Security-Policy": "default-src 'self'; script-src 'self' https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
SINK = contextvars.ContextVar("miniapp_sink", default=None)
_ids = itertools.count(1)
_apps = {}                # bot_id -> Application آینه (همان Handlerها، حافظه‌ی گفتگوی جدا)
_apps_lock = asyncio.Lock()
_sessions = OrderedDict()  # (bot_id, user_id) -> Session


def url(bot_id):
    """آدرس مینی‌اپ؛ تلگرام فقط https می‌پذیرد."""
    base = b.CFG.base_url
    return f"{base}/app?bot={bot_id}" if base.startswith("https://") else None


def verify(init_data, token, now=None):
    """کاربرِ initData اگر امضای همین ربات را دارد و تازه است، وگرنه None."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        received = pairs.pop("hash")
        check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), received):
            return None
        if not -300 <= (now or time.time()) - int(pairs["auth_date"]) <= MAX_AGE:
            return None
        user = json.loads(pairs["user"])
        if type(user["id"]) is not int or user["id"] <= 0 or user.get("is_bot"):
            return None
        return user
    except (KeyError, ValueError, TypeError):
        return None


def _dict(value):
    return value.to_dict() if hasattr(value, "to_dict") else value


class Session:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.screen = {}  # message_id -> پیامی که الان روی صفحه است


def session_of(bot_id, uid):
    key = (bot_id, uid)
    found = _sessions.get(key) or Session()
    _sessions[key] = found
    _sessions.move_to_end(key)
    while len(_sessions) > MAX_SESSIONS:
        _sessions.popitem(last=False)
    return found


class Sink:
    """پاسخ‌های یک درخواست. شناسه‌ی پیام‌های صفحه منفی است تا با پیام واقعی تلگرام اشتباه نشود."""

    def __init__(self, uid, screen):
        self.uid, self.messages = uid, dict(screen)
        self.query_id = f"app{next(_ids)}"
        self.touched, self.removed, self.alert, self.notes, self.closed = [], set(), None, [], False

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    def message(self, mid, **changes):
        message = dict(self.messages.get(mid) or {"message_id": mid, "date": int(time.time()),
                                                  "chat": {"id": self.uid, "type": "private"}, "text": ""})
        for key, value in changes.items():
            if value:
                message[key] = value
            else:
                message.pop(key, None)
        self.messages[mid] = message
        if mid not in self.touched:
            self.touched.append(mid)
        return message

    def take(self, endpoint, data):
        """پاسخ ساختگی Bot API، یا None یعنی درخواست واقعاً به تلگرام برود."""
        if endpoint == "answerCallbackQuery":
            if data.get("callback_query_id") != self.query_id:
                return None
            if data.get("text"):
                self.alert = {"text": data["text"], "modal": bool(data.get("show_alert"))}
            return True
        if str(data.get("chat_id")) != str(self.uid):
            return None
        markup = _dict(data.get("reply_markup"))
        entities = [_dict(e) for e in data.get("entities") or data.get("caption_entities") or []]
        mid = data.get("message_id")
        if endpoint == "sendMessage":
            inline = markup if markup and "inline_keyboard" in markup else None
            message = self.message(-next(_ids), text=data.get("text"), entities=entities, reply_markup=inline)
            if markup and not inline:  # صفحه‌کلید پایین (مثلاً اشتراک شماره) فقط در گفتگو کار می‌کند
                self.note("برای ادامه، گفتگوی ربات را باز کن.")
                return None
            return message
        if isinstance(mid, int) and mid < 0:
            if endpoint == "editMessageText":
                return self.message(mid, text=data.get("text"), entities=entities, reply_markup=markup)
            if endpoint == "editMessageCaption":
                return self.message(mid, text=data.get("caption"), entities=entities, reply_markup=markup)
            if endpoint == "editMessageReplyMarkup":
                return self.message(mid, reply_markup=markup)
            if endpoint == "deleteMessage":
                self.removed.add(mid)
                return True
        if endpoint.startswith(("send", "copy", "forward")) and endpoint != "sendChatAction":
            self.note("فایل در گفتگوی ربات برایت فرستاده شد.")
        return None


class Capture(colors.Painter):
    """پس از همان رنگ و قالب‌بندی ربات، پاسخ‌های گفتگوی کاربر را به صفحه می‌برد."""

    async def process_request(self, callback, args, kwargs, endpoint, data, rate_limit_args):
        sink = SINK.get()
        if sink is None or sink.closed:
            return await super().process_request(callback, args, kwargs, endpoint, data, rate_limit_args)

        async def deliver(*a, **kw):
            result = sink.take(endpoint, data)
            return await callback(*a, **kw) if result is None else result

        return await super().process_request(deliver, args, kwargs, endpoint, data, rate_limit_args)


async def mirror(bot_id):
    token = b.CHILDREN[bot_id].bot.token
    async with _apps_lock:
        application = _apps.get(bot_id)
        if not application or application.bot.token != token:
            application = ApplicationBuilder().token(token).updater(None).rate_limiter(Capture()).build()
            b.add_handlers(application, bot_id)
            await application.initialize()
            _apps[bot_id] = application
    return application


async def close(web_app=None):
    for application in list(_apps.values()):
        await application.shutdown()
    _apps.clear()
    _sessions.clear()


# ---------------- نمایش ----------------
def button_view(button):
    item = {"text": formatting.plain(button["text"])}
    if button.get("callback_data") == "home":  # «منوی اصلی» همان زبانه‌های پایین است
        return None
    if "callback_data" in button:
        item["data"] = button["callback_data"]
    elif "url" in button:
        item["url"] = button["url"]
    elif "web_app" in button:
        item["url"] = button["web_app"]["url"]
    else:
        return None
    if button.get("style"):
        item["style"] = button["style"]
    return item


def buttons_of(message):
    rows = (message.get("reply_markup") or {}).get("inline_keyboard") or []
    shown = [[item for item in (button_view(x) for x in row) if item] for row in rows]
    return [row for row in shown if row]


def input_of(application, uid):
    """آیا ربات منتظر متن یا فایل است؟"""
    state = application.user_data.get(uid, {}).get("ask")
    if not state:
        return None
    kind = state[0]
    return {"text": kind != "p_restore", "file": kind in ("receipt", "p_restore") or kind.startswith(("t_", "bc_"))}


def tabs_of(bot_id, uid):
    tabs = [{"id": "tutorial", "title": tx.t("menu.tutorial")}, {"id": "account", "title": tx.t("menu.account")},
            {"id": "plans", "title": "🛒 پلن‌ها و خرید", "sections": [
                {"id": "plans", "title": "پلن‌ها"}, {"id": "wallet", "title": tx.t("menu.wallet")},
                {"id": "sub", "title": tx.t("menu.sub")}]}]
    if bot_id == 0 and b.is_staff(uid):
        tabs.append({"id": "admin", "title": "🛠 مدیریت"})
    for tab in tabs:
        for item in [tab, *tab.get("sections", [])]:
            item["title"] = formatting.plain(item["title"])
    return tabs


async def process(bot_id, user, build, fresh=False):
    """یک Update از Handlerها می‌گذرد و صفحه‌ی تازه برمی‌گردد. build: Sink ← بدنه‌ی Update (یا None = کهنه)."""
    application = await mirror(bot_id)
    uid = user["id"]
    session = session_of(bot_id, uid)
    async with session.lock:
        sink = Sink(uid, {} if fresh else session.screen)
        body = build(sink)
        if body is None:
            raise web.HTTPConflict(text="stale")
        token = SINK.set(sink)
        try:
            await application.process_update(Update.de_json({"update_id": next(_ids), **body}, application.bot))
        finally:
            sink.closed = True
            SINK.reset(token)
        if sink.touched:
            session.screen = {mid: sink.messages[mid] for mid in sink.touched if mid not in sink.removed}
        elif fresh:
            session.screen = {}
        else:
            session.screen = {mid: m for mid, m in session.screen.items() if mid not in sink.removed}
        if not (sink.touched or sink.alert or sink.notes or sink.removed):
            sink.note("پاسخی نیامد؛ کمی بعد دوباره امتحان کن.")
        screen = [{"id": mid, "text": m.get("text", ""), "entities": m.get("entities", []),
                   "buttons": buttons_of(m)} for mid, m in session.screen.items()]
    return web.json_response({"screen": screen, "alert": sink.alert, "notes": sink.notes,
                              "input": input_of(application, uid), "tabs": tabs_of(bot_id, uid)},
                             headers=SECURITY)


def sender(user):
    return {"id": user["id"], "is_bot": False, "first_name": user.get("first_name") or "",
            **({"username": user["username"]} if user.get("username") else {})}


def incoming(user, **content):
    return {"message": {"message_id": -next(_ids), "date": int(time.time()),
                        "chat": {"id": user["id"], "type": "private"}, "from": sender(user), **content}}


# ---------------- مسیرها ----------------
def authenticate(request):
    try:
        bot_id = int(request.query.get("bot") or 0)
    except ValueError:
        raise web.HTTPBadRequest(text="bot")
    application = b.CHILDREN.get(bot_id)
    if not application:
        raise web.HTTPNotFound(text="bot")
    user = verify(request.headers.get("X-Init-Data", ""), application.bot.token)
    if not user:
        raise web.HTTPUnauthorized(text="initData")
    return bot_id, user


async def body_of(request):
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="json")
    return data


async def open_tab(request):
    bot_id, user = authenticate(request)
    tab = (await body_of(request)).get("tab")
    command = TARGETS.get(tab) if isinstance(tab, str) else None
    if not command:
        raise web.HTTPBadRequest(text="tab")
    if tab == "admin" and not (bot_id == 0 and b.is_staff(user["id"])):
        raise web.HTTPForbidden(text="admin")
    entities = [{"type": "bot_command", "offset": 0, "length": len(command)}]
    return await process(bot_id, user, lambda sink: incoming(user, text=command, entities=entities), fresh=True)


async def press(request):
    bot_id, user = authenticate(request)
    body = await body_of(request)
    mid, data = body.get("msg"), body.get("data")

    def build(sink):
        message = sink.messages.get(mid) if isinstance(mid, int) else None
        # فقط دکمه‌ای که واقعاً روی صفحه‌ی همین کاربر است
        if not message or not any(x.get("data") == data for row in buttons_of(message) for x in row):
            return None
        me = b.CHILDREN[bot_id].bot
        return {"callback_query": {"id": sink.query_id, "from": sender(user), "chat_instance": "app", "data": data,
                                   "message": {**message, "from": {"id": me.id, "is_bot": True,
                                                                   "first_name": "bot"}}}}

    return await process(bot_id, user, build)


async def text(request):
    bot_id, user = authenticate(request)
    value = (await body_of(request)).get("text")
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise web.HTTPBadRequest(text="text")
    application = await mirror(bot_id)
    if not (input_of(application, user["id"]) or {}).get("text"):
        raise web.HTTPConflict(text="stale")
    return await process(bot_id, user, lambda sink: incoming(user, text=value.strip()))


async def upload(request):
    """فایل (رسید، پیوست، پشتیبان) اول به گفتگوی خود کاربر می‌رود تا file_id بگیرد، سپس مثل پیام ربات است."""
    bot_id, user = authenticate(request)
    uid = user["id"]
    application = await mirror(bot_id)
    wanted = input_of(application, uid)
    if not wanted or not wanted["file"]:
        raise web.HTTPConflict(text="stale")
    as_document = application.user_data[uid]["ask"][0] == "p_restore"  # پشتیبان باید «فایل» باشد
    if not b.rate_ok(("app-upload", bot_id, uid)):
        raise web.HTTPTooManyRequests(text="rate")
    if not request.content_type.startswith("multipart/"):
        raise web.HTTPBadRequest(text="multipart")
    data, name, mime, note = None, "file", "", ""
    async for part in await request.multipart():
        if part.name == "file":
            name, mime = os.path.basename(part.filename or "file")[:100], part.headers.get("Content-Type", "")
            data = bytearray()
            while chunk := await part.read_chunk(65536):
                data += chunk
                if len(data) > MAX_UPLOAD:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD, actual_size=len(data))
        elif part.name == "note":
            note = (await part.text())[:1000].strip()
    if not data:
        raise web.HTTPBadRequest(text="file")
    photo = (not as_document and mime in ("image/jpeg", "image/png", "image/webp")
             and len(data) <= 10 * 1024 * 1024)
    real = b.CHILDREN[bot_id].bot
    try:
        send = real.send_photo if photo else real.send_document
        sent = await send(uid, InputFile(bytes(data), filename=name), caption=note or None,
                          disable_notification=True)
    except TelegramError as e:
        log.warning("mini app upload failed: %s", type(e).__name__)
        raise web.HTTPBadGateway(text="telegram")
    content = {key: value for key, value in sent.to_dict().items()
               if key in ("message_id", "date", "caption", "photo", "document")}
    return await process(bot_id, user, lambda sink: {"message": {**content, "chat": {"id": uid, "type": "private"},
                                                                 "from": sender(user)}})


async def static(request):
    name = request.match_info.get("name") or "index.html"
    kinds = {"index.html": "text/html", "app.js": "text/javascript", "app.css": "text/css"}
    if name not in kinds:
        raise web.HTTPNotFound()
    with open(os.path.join(STATIC, name), "rb") as source:
        return web.Response(body=source.read(), content_type=kinds[name], charset="utf-8", headers=SECURITY)


def setup(web_app):
    web_app.router.add_get("/app", static)
    web_app.router.add_get("/app/{name}", static)
    for action, fn in (("open", open_tab), ("press", press), ("text", text), ("file", upload)):
        web_app.router.add_post(f"/app/api/{action}", fn)
    web_app.on_cleanup.append(close)
