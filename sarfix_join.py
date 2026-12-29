# -*- coding: utf-8 -*-
"""SARFIX — عضویت اجباری در چند کانال و گروه، با روشن/خاموش جدا، متن و دکمه‌ی قابل ویرایش و آمار.

فهرست در ui_texts می‌ماند (join:list)، پس در پشتیبان هم هست. بررسی عضویت همیشه با ربات مادر است، پس فقط
همان باید مدیر کانال/گروه باشد. اگر تلگرام اجازه‌ی بررسی ندهد کاربر قفل نمی‌شود و به مالک خبر داده می‌شود."""
import json
import logging
import re
import time

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop

import sarfix_bots as b
import sarfix_core as core
import sarfix_finance as fin
import sarfix_texts as tx

log = logging.getLogger("sarfix.join")
KEY = "join:list"
MAX_ITEMS = 10
TTL = 600  # عضویتِ تأییدشده تا این مدت دوباره پرسیده نمی‌شود
_ok = {}       # user_id -> زمان آخرین تأیید
_warned = {}   # chat_id -> زمان آخرین هشدار به مالک


def items():
    raw = b.STORE.ui_text(KEY)
    return json.loads(raw) if raw else []


def save(actor, rows, detail):
    b.STORE.set_ui_text(KEY, json.dumps(rows, ensure_ascii=False) if rows else None, actor)
    b.STORE.audit(actor, "join", detail)
    _ok.clear()


def find(chat_id):
    item = next((x for x in items() if x["id"] == chat_id), None)
    if not item:
        raise core.UserError("این مورد دیگر در فهرست نیست.")
    return item


# ---------------- بررسی ----------------
async def joined(chat_id, uid):
    mother = b.CHILDREN.get(0)
    if not mother:
        return True
    try:
        member = await mother.bot.get_chat_member(chat_id, uid)
    except TelegramError as e:
        message = str(e).lower()
        if "user not found" in message or "participant" in message:
            return False
        log.warning("membership check for %s failed: %s", chat_id, type(e).__name__)
        if time.time() - _warned.get(chat_id, 0) > 86400:
            _warned[chat_id] = time.time()
            await b.notify(0, b.config.OWNER_ID, f"⚠️ عضویت اجباری: بررسی {chat_id} ممکن نیست. ربات اصلی را "
                                                 "در آن کانال یا گروه مدیر کن. تا آن وقت این مورد نادیده است.")
        return True
    if member.status == "restricted":
        return bool(getattr(member, "is_member", False))
    return member.status in ("member", "administrator", "creator", "owner")


async def missing(uid):
    """موردهای روشنی که کاربر عضوشان نیست؛ آمار هم همین‌جا ثبت می‌شود."""
    out, now = [], int(time.time())
    for item in items():
        if not item["on"]:
            continue
        if await joined(item["id"], uid):
            b.STORE.db.execute("UPDATE join_stats SET joined_at = ? WHERE chat_id = ? AND user_id = ? "
                               "AND joined_at IS NULL", (now, item["id"], uid))
        else:
            b.STORE.db.execute("INSERT OR IGNORE INTO join_stats (chat_id, user_id, asked_at) VALUES (?,?,?)",
                               (item["id"], uid, now))
            out.append(item)
    if not out:
        _ok[uid] = time.time()
    return out


def exempt(uid):
    return uid == b.config.OWNER_ID or b.is_staff(uid) or time.time() - _ok.get(uid, 0) < TTL \
        or not any(x["on"] for x in items())


async def prompt(update, rows):
    buttons = [[Btn(tx.t("btn.join_channel", title=x["title"]), url=x["url"])] for x in rows]
    buttons.append([Btn(tx.t("btn.join_check"), callback_data="join:check")])
    await update.effective_chat.send_message(tx.t("notice.join"), reply_markup=Markup(buttons))


async def gate(update, ctx):
    """پس از تأیید شماره: کاربری که عضو نیست فقط درخواست عضویت می‌گیرد."""
    user, q = update.effective_user, update.callback_query
    if q and (q.data == "join:check" or (q.data or "").startswith("ads:")):
        return
    if not user or exempt(user.id):
        return
    bot_id, uid = b.tenant(ctx), user.id
    if b.STORE.is_blocked(bot_id, uid) or not b.is_open(uid) or b.STORE.setting("maintenance") == "1":
        return
    rows = await missing(uid)
    if not rows:
        return
    text = update.message.text if update.message else ""
    ref = re.match(r"/start(?:@\w+)? ref(\d+)$", text or "")
    b.STORE.seen(bot_id, uid, int(ref.group(1)) if ref else None)
    b.STORE.touch(bot_id, uid, user.first_name, user.username)
    if q:
        await q.answer()
    if (text or "").startswith("/start"):
        await b.announce_new_user(bot_id, user)
    if b.rate_ok((bot_id, uid)):
        await prompt(update, rows)
    raise ApplicationHandlerStop


@b.handler
async def on_check(update, ctx):
    q = update.callback_query
    rows = await missing(update.effective_user.id)
    if rows:
        names = "، ".join(x["title"] for x in rows)
        return await q.answer(tx.t("notice.join_not_yet", names=names)[:200], show_alert=True)
    await q.answer(tx.t("notice.join_done")[:200])
    try:
        await q.edit_message_reply_markup(None)
    except TelegramError:
        pass
    await b.greet(update, ctx)


# ---------------- پنل ----------------
def counts(chat_id):
    row = b.STORE.one("SELECT COUNT(*) asked, COUNT(joined_at) done FROM join_stats WHERE chat_id = ?", chat_id)
    return row["asked"], row["done"]


def home_view():
    rows = items()
    lines = ["📣 عضویت اجباری", "کاربر پیش از استفاده باید عضو همه‌ی موردهای روشن باشد. ربات اصلی باید مدیر "
             "هر کانال یا گروه باشد.", ""]
    for x in rows:
        asked, done = counts(x["id"])
        lines.append(f"{'✅' if x['on'] else '❌ خاموش'} · {x['title']} — {done} عضو شدند از {asked}")
    if not rows:
        lines.append("هنوز کانالی اضافه نشده.")
    buttons = [[Btn(("✅ " if x["on"] else "⏸ ") + x["title"], callback_data=f"jn:v:{x['id']}")] for x in rows]
    buttons.append([Btn("➕ افزودن کانال یا گروه", callback_data="jn:add")])
    buttons.append([Btn("✏️ متن و دکمه‌ها", callback_data="jn:texts")])
    return "\n".join(lines), buttons + [fin.back("adm:home")]


def item_view(chat_id):
    x = find(chat_id)
    asked, done = counts(chat_id)
    text = (f"{x['title']}\nوضعیت: {'روشن' if x['on'] else 'خاموش'}\nلینک: {x['url']}\n\n"
            f"از {asked} کاربری که عضو نبودند، {done} نفر بعد عضو شدند.")
    return text, [[Btn("خاموش کن" if x["on"] else "روشن کن", callback_data=f"jn:on:{chat_id}:{int(not x['on'])}")],
                  [Btn("✏️ اسم دکمه", callback_data=f"jn:ttl:{chat_id}"),
                   Btn("🔗 لینک", callback_data=f"jn:url:{chat_id}")],
                  [Btn("🗑 حذف", callback_data=f"jn:del:{chat_id}")], fin.back("jn:home")]


def texts_view():
    text = (f"متن درخواست:\n{tx.template('notice.join')}\n\nدکمه‌ی هر کانال: {tx.template('btn.join_channel')}\n"
            f"دکمه‌ی بررسی: {tx.template('btn.join_check')}")
    keys = (("📝 متن درخواست", "notice.join"), ("دکمه‌ی کانال", "btn.join_channel"),
            ("دکمه‌ی بررسی", "btn.join_check"))
    return text, [[Btn(title, callback_data=f"jn:t:{key}")] for title, key in keys] + [fin.back("jn:home")]


@b.need("settings.manage")
async def on_panel(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    try:
        if action == "add":
            return await fin.ask(update, ctx, ("jn_add",),
                                 "برای کانال یا گروه عمومی نامش را بفرست: ‎@name\nبرای خصوصی: یک پیام از کانال را "
                                 "فوروارد کن، یا «‎-100… | لینک دعوت» را بفرست.\nاول ربات را مدیر آنجا کن.", "jn:home")
        if action in ("ttl", "url"):
            find(int(args[0]))
            prompt_text = "اسم تازه‌ی دکمه را بفرست (تا ۴۰ حرف)." if action == "ttl" else "لینک دعوت تازه را بفرست."
            return await fin.ask(update, ctx, (f"jn_{action}", int(args[0])), prompt_text, f"jn:v:{args[0]}")
        if action == "t" and args[0] in ("notice.join", "btn.join_channel", "btn.join_check"):
            return await fin.ask(update, ctx, ("jn_text", args[0]),
                                 "متن تازه را بفرست. «-» یعنی برگشت به متن اصلی.\nدر دکمه‌ی کانال، ‎{title}‎ اسم "
                                 "کانال است.", "jn:texts")
        if action == "v":
            view = item_view(int(args[0]))
        elif action == "on":
            chat_id, value = int(args[0]), args[1] == "1"
            find(chat_id)
            save(actor, [{**x, "on": value} if x["id"] == chat_id else x for x in items()], f"{chat_id} on={value}")
            view = item_view(chat_id)
        elif action == "del":
            x = find(int(args[0]))
            view = (f"«{x['title']}» از عضویت اجباری حذف شود؟",
                    [[Btn("بله، حذف شود", callback_data=f"jn:dely:{args[0]}")], fin.back(f"jn:v:{args[0]}")])
        elif action == "dely":
            save(actor, [x for x in items() if x["id"] != int(args[0])], f"delete {args[0]}")
            view = home_view()
        elif action == "texts":
            view = texts_view()
        else:
            view = home_view()
    except core.UserError:
        await q.answer()
        raise
    await fin.show(update, *view)


def link_of(text):
    url = text.strip()
    if not re.fullmatch(r"https://t\.me/\S{2,200}", url):
        raise core.UserError("لینک باید با ‎https://t.me/‎ شروع شود.")
    return url


async def add(ctx, actor, message):
    """‎@name، «id | لینک»، یا پیام فورواردشده از کانال."""
    origin = getattr(message, "forward_origin", None)
    chat_id, url = getattr(getattr(origin, "chat", None), "id", None), None
    if chat_id is None:
        name, _, link = (p.strip() for p in (message.text or "").partition("|"))
        if re.fullmatch(r"@\w{4,64}", name):
            chat_id = name
        elif re.fullmatch(r"-\d{5,20}", name):
            chat_id = int(name)
        else:
            raise core.UserError("‎@name‎ کانال را بفرست، یا پیامی از آن فوروارد کن.")
        url = link_of(link) if link else None
    mother = b.CHILDREN[0].bot
    try:
        chat = await mother.get_chat(chat_id)
        me = await mother.get_chat_member(chat.id, mother.id)
    except TelegramError:
        raise core.UserError("ربات به آن دسترسی ندارد؛ اول آن را مدیر کانال یا گروه کن.")
    if me.status not in ("administrator", "creator"):
        raise core.UserError("ربات هنوز مدیر آنجا نیست.")
    url = url or (f"https://t.me/{chat.username}" if chat.username else chat.invite_link)
    if not url:
        raise core.UserError("لینک دعوت پیدا نشد؛ «‎-100… | لینک دعوت» را بفرست.")
    rows = [x for x in items() if x["id"] != chat.id]
    if len(rows) >= MAX_ITEMS:
        raise core.UserError(f"حداکثر {MAX_ITEMS} مورد.")
    rows.append({"id": chat.id, "title": (chat.title or str(chat.id))[:40], "url": url, "on": True})
    save(actor, rows, f"add {chat.id}")
    return chat.id


async def on_input(update, ctx, state):
    uid, message = update.effective_user.id, update.message
    if b.tenant(ctx) != 0 or not b.can(uid, "settings.manage"):
        raise core.UserError("مجوز این کار را نداری.")
    kind, text = state[0], (message.text or "").strip()
    try:
        if kind == "jn_add":
            view = item_view(await add(ctx, uid, message))
        elif kind == "jn_text":
            if not text or len(text) > (1000 if state[1] == "notice.join" else 40):
                raise core.UserError("متن خالی یا خیلی بلند است.")
            b.STORE.set_ui_text(state[1], None if text == "-" else text, uid)
            b.STORE.audit(uid, "text", state[1])
            view = texts_view()
        else:
            chat_id = state[1]
            find(chat_id)
            if kind == "jn_url":
                change = {"url": link_of(text)}
            elif not text or len(text) > 40:
                raise core.UserError("اسم دکمه ۱ تا ۴۰ حرف است.")
            else:
                change = {"title": text}
            save(uid, [{**x, **change} if x["id"] == chat_id else x for x in items()], f"edit {chat_id}")
            view = item_view(chat_id)
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise
    await fin.show(update, *view)
