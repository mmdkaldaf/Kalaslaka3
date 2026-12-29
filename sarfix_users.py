# -*- coding: utf-8 -*-
"""SARFIX — حساب کاربر و پنل کاربران/مدیران/گزارش عملیات. ابزارها و STORE از sarfix_bots گرفته می‌شوند.
هر دکمه‌ی مدیریتی مجوز را دوباره در سرور بررسی می‌کند؛ داده‌ی Callback قابل اعتماد نیست."""
import time
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, ReplyKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import filters

import sarfix_bots as b
import sarfix_core as core
import sarfix_downloads as dl
import sarfix_phone as phones
import sarfix_roles as roles
import sarfix_settings as conf
import sarfix_texts as tx

PAGE = 8
FILTERS = {"all": "همه", "active": "فعال", "new": "جدید", "subs": "اشتراک‌دار", "nosubs": "بی‌اشتراک",
           "expired": "منقضی", "blocked": "مسدود", "heavy": "پرمصرف", "pending": "پرداخت معوق",
           "tickets": "تیکت باز"}


def date(ts):
    return core.jalali(ts) if ts else "—"


ADMIN_PREFIXES = ("adm:", "p:", "fin:", "gr:", "ta:", "bc:", "nt:", "ed:", "rc:")
MAIN_MENU = "🏠 منوی اصلی"


def user_nav(buttons, back_to="home"):
    """«بازگشت» (اگر صفحه خودش ندارد) و «منوی اصلی» برای صفحه‌های کاربر."""
    flat = [x for row in buttons for x in row]
    backs = ("↩️", "انصراف", tx.t("btn.back"), tx.t("btn.cancel_input"))
    extra = [] if any(mark in x.text for x in flat for mark in backs) else \
        [Btn(tx.t("btn.back"), callback_data=back_to)]
    return list(buttons) + [extra + [Btn(tx.t("btn.main_menu"), callback_data="home")]]


def with_nav(update, buttons):
    """هر صفحه «بازگشت» و «منوی اصلی» دارد."""
    q = update.callback_query
    if q and q.data in ("adm:home", "home"):
        return buttons
    flat = [x for row in buttons for x in row]
    if not (any((x.callback_data or "").startswith(ADMIN_PREFIXES) for x in flat)
            or (q and q.data.startswith(ADMIN_PREFIXES))):
        return user_nav(buttons)
    extra = []
    if not any("↩️" in x.text or "انصراف" in x.text for x in flat):
        extra.append(Btn("↩️ بازگشت", callback_data="adm:home"))
    extra.append(Btn(MAIN_MENU, callback_data="adm:home"))
    return list(buttons) + [extra]


async def show(update, text, buttons):
    """دکمه: همان پیام ویرایش می‌شود؛ دستور: پیام تازه."""
    buttons = with_nav(update, buttons)
    kb = Markup(buttons) if buttons else None
    q = update.callback_query
    if not q:
        return await update.effective_message.reply_text(text[:4000], reply_markup=kb)
    await q.answer()
    try:
        await q.edit_message_text(text[:4000], reply_markup=kb)
    except BadRequest as e:
        if "no text in the message" in str(e).lower():  # دکمه‌ی زیر عکس یا فایل: صفحه در پیام تازه
            return await q.message.reply_text(text[:4000], reply_markup=kb)
        if "not modified" not in str(e).lower():  # دوبار زدن همان دکمه
            raise


# ---------------- حساب من ----------------
def user_group(bot_id, uid):
    if uid == b.config.OWNER_ID and bot_id == 0:
        return "مالک"
    staff = b.STORE.admin_row(uid) if bot_id == 0 else None
    if staff:
        return roles.ROLES[staff["role"]][0]
    if b.STORE.one("SELECT 1 FROM agents WHERE bot_id = ? AND user_id = ? AND status = 'approved'", bot_id, uid):
        return "نماینده"
    return "مشترک" if b.STORE.active_subs(bot_id, uid) else "کاربر عادی"


def account_view(bot_id, uid):
    u = b.STORE.user(bot_id, uid)
    done = b.STORE.one("SELECT COUNT(*) c, COALESCE(SUM(bytes),0) s FROM jobs "
                       "WHERE bot_id = ? AND user_id = ? AND status = 'done'", bot_id, uid)
    group = user_group(bot_id, uid)
    text = tx.t("account.home", name=u["first_name"] or "", username=f" (@{u['username']})" if u["username"] else "",
                id=uid, date=date(u["created_at"]), subs=len(b.STORE.active_subs(bot_id, uid)),
                downloads=done["c"], size=core.human_bytes(done["s"]), balance=b.money(b.STORE.balance(bot_id, uid)),
                earnings=b.money(b.STORE.balance(bot_id, uid, "earnings")), ref_code=f"ref{uid}",
                phone="تأیید شده ✅" if phones.has_number(uid) else "ثبت نشده", group=group, role="", **b.STORE.account_counts(bot_id, uid))
    calls = {"btn.phone": "acc:phone", "btn.pays": "w:pays", "btn.prefs": "acc:prefs", "btn.plans": "plans"}
    if phones.required() or not b.config.fernet:  # شماره‌ی تأییدشده حذف‌شدنی نیست؛ بدون کلید ذخیره نمی‌شود
        del calls["btn.phone"]
    elif phones.has_number(uid):
        calls["btn.phone"] = "acc:nophone"
    labels = {k: tx.t(k) for k in calls}
    if calls.get("btn.phone") == "acc:nophone":
        labels["btn.phone"] = tx.t("btn.phone_remove")
    return text, tx.arrange("account", {k: Btn(labels[k], callback_data=data) for k, data in calls.items()})


def prefs_view(bot_id, uid):
    on = bool(b.STORE.user(bot_id, uid)["notify"])
    return (tx.t("account.prefs_on" if on else "account.prefs_off"),
            [[Btn(tx.t("btn.broadcast_off" if on else "btn.broadcast_on"), callback_data=f"acc:notify:{int(not on)}")],
             [Btn(tx.t("btn.back"), callback_data="acc:me")]])


@b.handler
async def account_cmd(update, ctx):
    await show(update, *account_view(b.tenant(ctx), update.effective_user.id))


@b.handler
async def prefs_cmd(update, ctx):
    await show(update, *prefs_view(b.tenant(ctx), update.effective_user.id))


@b.handler
async def on_account(update, ctx):
    """فقط حساب خود فشاردهنده‌ی دکمه؛ شناسه‌ای از Callback خوانده نمی‌شود."""
    parts = update.callback_query.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    if parts[1] == "notify":
        b.STORE.set_notify(bot_id, uid, parts[2] == "1")
    if parts[1] == "phone":
        return await ask_phone(update)
    if parts[1] == "nophone" and not phones.required():
        phones.forget(uid)
    view = account_view if parts[1] in ("me", "nophone") else prefs_view
    await show(update, *view(bot_id, uid))


async def ask_phone(update):
    """دکمه‌ی اشتراک مخاطب فقط در صفحه‌کلید پایین ممکن است."""
    await update.callback_query.answer()
    keyboard = [[KeyboardButton(tx.t("btn.share_phone"), request_contact=True)],
                [KeyboardButton(tx.t("btn.back")), KeyboardButton(tx.t("btn.main_menu"))]]
    await update.effective_chat.send_message(tx.t("account.ask_phone"),
                                             reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True,
                                                                              one_time_keyboard=True))


class PhoneNav(filters.MessageFilter):
    """«بازگشت» و «منوی اصلی» صفحه‌کلیدِ اشتراک شماره."""

    def filter(self, message):
        return message.text in (tx.t("btn.back"), tx.t("btn.main_menu"))


@b.handler
async def on_phone_nav(update, ctx):
    bot_id, uid, back = b.tenant(ctx), update.effective_user.id, update.message.text == tx.t("btn.back")
    await update.message.reply_text(tx.t("account.phone_skipped"), reply_markup=b.menu(bot_id, uid))
    if back:
        await show(update, *account_view(bot_id, uid))
    else:
        from sarfix_tutorial import menu_view
        await show(update, *menu_view(bot_id, uid))


@b.handler
async def on_contact(update, ctx):
    bot_id, uid, contact = b.tenant(ctx), update.effective_user.id, update.message.contact
    if contact.user_id != uid:  # شماره‌ی دیگران ثبت نمی‌شود
        raise core.UserError("فقط شماره‌ی خودت را با دکمه‌ی «اشتراک شماره» بفرست.")
    if not b.config.fernet:
        return await update.message.reply_text(tx.t("account.phone_skipped"), reply_markup=b.menu(bot_id, uid))
    first = phones.required() and not phones.verified(uid)
    phones.save(bot_id, uid, "+" + contact.phone_number.lstrip("+")[:20], consent=phones.required())
    await update.message.reply_text(tx.t("account.phone_saved"), reply_markup=b.menu(bot_id, uid))
    if first:
        return await b.greet(update, ctx, after_phone=True)
    await show(update, *account_view(bot_id, uid))


# ---------------- کاربران ----------------
def user_button(u):
    name = (u["username"] and "@" + u["username"]) or u["first_name"] or str(u["user_id"])
    return Btn(f"{name} · {u['user_id']} · ربات {u['bot_id']}", callback_data=f"adm:u:{u['bot_id']}:{u['user_id']}")


def users_view(kind, page):
    rows, total = b.STORE.list_users(kind, page, PAGE)
    tabs = [Btn(("• " if k == kind else "") + title, callback_data=f"adm:users:{k}:0") for k, title in FILTERS.items()]
    buttons = [tabs[i:i + 3] for i in range(0, len(tabs), 3)] + [[Btn("🔎 جستجو", callback_data="p:find")]]
    buttons += [[user_button(u)] for u in rows]
    nav = []
    if page > 0:
        nav.append(Btn("◀️ قبلی", callback_data=f"adm:users:{kind}:{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(Btn("بعدی ▶️", callback_data=f"adm:users:{kind}:{page + 1}"))
    buttons += ([nav] if nav else []) + [[Btn("↩️ بازگشت", callback_data="adm:home")]]
    return (f"👥 کاربران ({FILTERS[kind]}): {total}\nصفحه {page + 1} از {max(1, -(-total // PAGE))}\n"
            "", buttons)


def profile_view(actor, bot_id, uid):
    u = b.STORE.user(bot_id, uid)
    if not u:
        raise core.UserError("چنین کاربری ثبت نشده است.")
    blocked = b.STORE.is_blocked(bot_id, uid)
    until = b.STORE.suspended_until(bot_id, uid)
    status = "مسدود" if blocked else "فعال"
    if until:
        status = "تعلیق تا " + core.jalali_time(until)
    done = b.STORE.one("SELECT COUNT(*) c, COALESCE(SUM(bytes),0) s FROM jobs "
                       "WHERE bot_id = ? AND user_id = ? AND status = 'done'", bot_id, uid)
    lines = [f"👤 {u['first_name'] or ''}" + (f" (@{u['username']})" if u["username"] else ""),
             f"شناسه: {uid} · ربات {bot_id}",
             f"عضویت: {date(u['created_at'])} · آخرین فعالیت: {date(u['last_seen'])}",
             f"وضعیت: {status}",
             f"معرف: {u['referrer_id'] or '—'}",
             f"دانلود موفق: {done['c']} · {core.human_bytes(done['s'])}"]
    if actor == b.config.OWNER_ID:
        lines.append(f"تلفن: {phones.number(uid) or '—'}")
    if b.can(actor, "finance.view"):
        lines.append(f"کیف پول: {b.money(b.STORE.balance(bot_id, uid))} · درآمد: "
                     f"{b.money(b.STORE.balance(bot_id, uid, 'earnings'))}")
    lines += [f"اشتراک: {s['title']} تا {date(s['expires_at'])}" for s in b.STORE.active_subs(bot_id, uid)]
    if u["note"]:
        lines.append(f"یادداشت: {u['note']}")
    key = f"{bot_id}:{uid}"
    buttons = [[Btn("📥 دانلودها", callback_data=f"p:ud:{key}:0"), Btn("📜 فعالیت‌ها", callback_data=f"p:act:{key}")]]
    extra = []
    if b.can(actor, "users.note"):
        extra.append(Btn("📝 یادداشت", callback_data=f"p:note:{key}"))
    if b.can(actor, "broadcast.send"):
        extra.append(Btn("✉️ پیام", callback_data=f"p:msg:{key}"))
    if b.can(actor, "finance.view"):
        extra.append(Btn("🧾 تراکنش‌ها", callback_data=f"fin:ux:{key}:0"))
    if u["referrer_id"]:
        extra.append(Btn("👤 معرف", callback_data=f"adm:u:{bot_id}:{u['referrer_id']}"))
    buttons += [extra[i:i + 2] for i in range(0, len(extra), 2)]
    if b.can(actor, "users.block") and uid != b.config.OWNER_ID:
        buttons.append([Btn("رفع تعلیق" if until else "رفع مسدودی" if blocked else "مسدود کردن در همه‌ی ربات‌ها",
                            callback_data=f"adm:blk:{bot_id}:{uid}:{int(not blocked)}")])
        if not blocked:
            buttons.append([Btn(f"⏸ تعلیق {title}", callback_data=f"adm:sus:{bot_id}:{uid}:{days}")
                            for days, title in SUSPEND.items()])
    if b.can(actor, "finance.view") or b.can(actor, "plans.manage"):
        buttons.append([Btn("💳 حساب مالی و اشتراک", callback_data=f"fin:u:{bot_id}:{uid}")])
    buttons.append([Btn("↩️ بازگشت", callback_data="adm:users:all:0")])
    return "\n".join(lines), buttons


@b.need("users.view")
async def finduser_cmd(update, ctx):
    rows = b.STORE.find_users(ctx.args[0])
    await show(update, f"نتیجه: {len(rows)}" if rows else "کاربری پیدا نشد. شناسه‌ی عددی یا @نام را درست بنویس.",
               [[user_button(u)] for u in rows] + [[Btn("↩️ بازگشت", callback_data="adm:users:all:0")]])


@b.need("users.note")
async def note_cmd(update, ctx):
    parts = update.message.text.split(None, 3)
    b.STORE.set_note(int(parts[1]), int(parts[2]), parts[3] if len(parts) > 3 else "", update.effective_user.id)
    await update.message.reply_text("✅ یادداشت ذخیره شد.")


# ---------------- مدیران و مجوزها (فقط مالک) ----------------
def role_buttons(uid):
    items = [Btn(title, callback_data=f"adm:role:{uid}:{key}") for key, (title, _) in roles.ROLES.items()]
    return [items[i:i + 2] for i in range(0, len(items), 2)]


def staff_view():
    rows = b.STORE.q("SELECT * FROM admins ORDER BY created_at")
    buttons = [[Btn(f"{r['user_id']} · {roles.ROLES[r['role']][0]}", callback_data=f"adm:a:{r['user_id']}")]
               for r in rows]
    buttons.append([Btn("↩️ بازگشت", callback_data="adm:home")])
    return f"🛡 مدیران: {len(rows)}\nافزودن مدیر: /addadmin شناسه‌ی‌تلگرام", buttons


def member_view(uid):
    row = b.STORE.admin_row(uid)
    if not row:
        return staff_view()
    have = b.STORE.permissions(uid)
    buttons = [[Btn(f"{'✅' if p in have else '❌'} {title}", callback_data=f"adm:perm:{uid}:{p}")]
               for p, title in roles.PERMISSIONS.items()]
    buttons += [[Btn("تغییر نقش", callback_data=f"adm:roles:{uid}"), Btn("حذف مدیر", callback_data=f"adm:del:{uid}")],
                [Btn("↩️ بازگشت", callback_data="adm:staff")]]
    return f"مدیر {uid}\nنقش: {roles.ROLES[row['role']][0]}\nهر مجوز با لمس روشن یا خاموش می‌شود.", buttons


@b.need()
async def addadmin_cmd(update, ctx):
    if update.effective_user.id != b.config.OWNER_ID:
        return await update.message.reply_text("❌ فقط مالک.")
    uid = int(ctx.args[0])
    if uid <= 0 or uid == b.config.OWNER_ID:
        raise core.UserError("شناسه‌ی عددی یک کاربر دیگر را بده.")
    await show(update, f"نقش مدیر {uid} را انتخاب کن:", role_buttons(uid))


# ---------------- گزارش عملیات ----------------
ACTIONS = {"button_off": "غیرفعال‌کردن دکمه", "flow": "پیام مرحله‌ای", "color_auto": "رنگ‌آمیزی خودکار", "command_off": "حذف دستور از منو", "command_on": "برگرداندن دستور به منو", "button_on": "فعال‌کردن دکمه", 
    "text": "تغییر متن", "menu": "تغییر چیدمان",
    "addplan": "ساخت پلن", "setplan": "ویرایش پلن", "plan_deleted": "حذف پلن", "adjust": "اصلاح کیف پول",
    "agent": "وضعیت نماینده", "agent_percent": "درصد نماینده", "backup": "پشتیبان‌گیری", "ban": "مسدودی ربات",
    "broadcast": "پیام همگانی", "broadcast_stop": "توقف پیام همگانی", "campaign": "کمپین", "cleanup": "پاکسازی",
    "code_deleted": "حذف کد", "code_new": "ساخت کد", "code_set": "ویرایش کد", "expense": "ثبت هزینه",
    "expense_deleted": "حذف هزینه", "grant": "تأیید کانال", "ungrant": "لغو مجوز کانال",
    "integrity_check": "بررسی یکپارچگی", "job_cancel": "لغو دانلود", "job_retry": "تکرار دانلود",
    "message": "پیام به کاربر", "newbot": "ساخت ربات", "note": "یادداشت", "permission": "تغییر مجوز",
    "reader_disabled": "وضعیت Reader", "reader_removed": "حذف Reader", "refund": "بازپرداخت",
    "restore_drill": "بازیابی آزمایشی", "revoke": "ابطال لینک", "role": "تعیین نقش", "role_removed": "حذف مدیر",
    "set": "تغییر تنظیم", "sub_cancel": "لغو اشتراک", "sub_extend": "تمدید اشتراک", "sub_plan": "تغییر پلن اشتراک",
    "sub_quota": "تغییر حجم اشتراک", "suspend": "تعلیق کاربر", "block": "مسدودی کاربر",
    "ticket_close": "بستن تیکت", "ticket_reopen": "بازگشایی تیکت", "ticket_reply": "پاسخ تیکت",
    "topup": "بررسی واریز", "withdrawal": "بررسی برداشت",
}


def audit_text(action, detail):
    """ردیف گزارش به فارسی؛ نام‌های داخلی (کلید تنظیم، نام فیلد) نشان داده نمی‌شوند."""
    if action == "set":
        key, _, value = detail.partition("=")
        detail = conf.title_of(key) + (f": {'روشن' if value == '1' else 'خاموش'}" if value else "")
    elif action in ("setplan", "code_set"):
        detail = detail.partition(" ")[0]
    elif action == "permission":
        uid, _, rest = detail.partition(" ")
        permission, _, value = rest.partition("=")
        detail = f"{uid} · {roles.PERMISSIONS.get(permission, '')}: {'داده شد' if value == 'True' else 'گرفته شد'}"
    elif action == "role":
        uid, _, role = detail.partition("=")
        detail = f"{uid} · {roles.ROLES[role][0] if role in roles.ROLES else ''}"
    elif action in ("topup", "withdrawal"):
        rid, _, value = detail.partition(" approve=")
        detail = f"#{rid} · {'تأیید' if value == 'True' else 'رد'}"
    elif action == "agent":
        who, _, status = detail.partition("=")
        detail = f"{who} · " + {"approved": "تأیید", "rejected": "رد", "suspended": "تعلیق",
                                "revoked": "لغو"}.get(status, "")
    elif action in ("ban", "block", "reader_disabled"):
        who, _, value = detail.partition("=")
        detail = f"{who} · {'برداشته شد' if value in ('0', 'False') else 'اعمال شد'}"
    elif action in ("suspend", "campaign", "cleanup", "agent_percent", "grant", "code_new"):
        for old, new in (("links=", "لینک "), ("files=", "فایل "), ("active=1", "فعال"), ("active=0", "متوقف"),
                         ("bot=-1", "همه‌ی ربات‌ها"), ("bot=", "ربات "), ("=None", " · عمومی"), ("=", " · ")):
            detail = detail.replace(old, new)
    if action == "text":
        detail = tx.TEXTS[detail][1] if detail in tx.TEXTS else ""
    elif action == "menu":
        detail = tx.MENUS[detail][0] if detail in tx.MENUS else ""
    return f"{ACTIONS.get(action, action)} {detail[:60]}".strip()


def audit_view(page):
    rows = b.STORE.q("SELECT * FROM audit ORDER BY id DESC LIMIT 11 OFFSET ?", page * 10)
    lines = [f"{core.jalali_time(r['created_at'])} · {r['actor']} · "
             f"{audit_text(r['action'], r['detail'])}" for r in rows[:10]]
    nav = []
    if page > 0:
        nav.append(Btn("◀️ جدیدتر", callback_data=f"adm:audit:{page - 1}"))
    if len(rows) > 10:
        nav.append(Btn("قدیمی‌تر ▶️", callback_data=f"adm:audit:{page + 1}"))
    return ("\n".join(lines) or "موردی ثبت نشده.",
            ([nav] if nav else []) + [[Btn("↩️ بازگشت", callback_data="adm:home")]])


# ---------------- مسیریاب دکمه‌های مدیریت ----------------
SUSPEND = {1: "۱ روزه", 7: "۷ روزه"}
NEEDS = {"users": "users.view", "u": "users.view", "blk": "users.block", "sus": "users.block", "audit": "audit.view",
         **{a: "downloads.manage" for a in ("dl", "dj", "dc", "dr", "rv", "rvy", "disk", "clean")}}
OWNER_ONLY = {"staff", "a", "role", "roles", "perm", "del", "delok"}


@b.need()
async def on_admin(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    allowed = (actor == b.config.OWNER_ID if action in OWNER_ONLY
               else action == "home" or (action in NEEDS and b.can(actor, NEEDS[action])))
    if not allowed:
        return await q.answer("مجوز این کار را نداری.", show_alert=True)
    if action == "home":
        text, kb = b.admin_home(actor)
        return await show(update, text, kb.inline_keyboard)
    if action == "users":
        view = users_view(args[0], max(0, int(args[1])))
    elif action == "u":
        view = profile_view(actor, int(args[0]), int(args[1]))
    elif action == "blk":
        b.set_block(actor, int(args[1]), args[2] == "1")
        view = profile_view(actor, int(args[0]), int(args[1]))
    elif action == "sus":
        bot_id, uid, days = int(args[0]), int(args[1]), int(args[2])
        if days not in SUSPEND:
            raise core.UserError("مدت تعلیق نامعتبر است.")
        if b.STORE.is_blocked(bot_id, uid) and not b.STORE.suspended_until(bot_id, uid):
            raise core.UserError("این کاربر مسدود دائمی است.")
        b.set_block(actor, uid, True, until=int(time.time()) + days * 86400)
        view = profile_view(actor, bot_id, uid)
    elif action in dl.ADMIN_ACTIONS:
        view = await dl.admin_action(actor, action, args)
    elif action == "audit":
        view = audit_view(max(0, int(args[0])))
    elif action == "staff":
        view = staff_view()
    elif action == "roles":
        view = (f"نقش تازه‌ی مدیر {int(args[0])} (مجوزها به پیش‌فرض نقش برمی‌گردند):", role_buttons(int(args[0])))
    elif action == "role":
        uid = int(args[0])
        if uid == b.config.OWNER_ID:
            raise core.UserError("نقش مالک تغییر نمی‌کند.")
        b.STORE.set_role(uid, args[1], actor)
        view = member_view(uid)
    elif action == "perm":
        b.STORE.toggle_permission(int(args[0]), args[1], actor)
        view = member_view(int(args[0]))
    elif action == "del":
        uid = int(args[0])
        view = (f"مدیر {uid} حذف شود؟", [[Btn("بله، حذف شود", callback_data=f"adm:delok:{uid}")],
                                        [Btn("انصراف", callback_data=f"adm:a:{uid}")]])
    elif action == "delok":
        b.STORE.remove_admin(int(args[0]), actor)
        view = staff_view()
    else:  # a
        view = member_view(int(args[0]))
    await show(update, *view)
    if action in ("role", "perm", "delok"):  # منوی «/» آن مدیر با دسترسی تازه یکی شود
        import sarfix_commands as cmds
        await cmds.sync_chat(ctx.application, 0, int(args[0]))
