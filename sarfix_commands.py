# -*- coding: utf-8 -*-
"""SARFIX — منوی «/» تلگرام (setMyCommands). کاربر عادی فقط دستورهای خودش را می‌بیند؛ مالک، مدیرها و مالک
ربات فرزند با scope مخصوص گفت‌وگوی خودشان دستورهای بیشتر. منو فقط نمایش است؛ مجوز در خود هر دستور بررسی می‌شود."""
import logging
from telegram import (BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, BotCommandScopeDefault,
                      MenuButtonWebApp, WebAppInfo)
from telegram.error import TelegramError

import sarfix_bots as b

log = logging.getLogger("sarfix.commands")

USER = (("start", "شروع و منوی اصلی"), ("help", "راهنمای کوتاه"), ("tutorial", "آموزش قدم‌به‌قدم"), ("quota", "سهمیه و اشتراک من"),
        ("plans", "خرید یا تمدید پلن"), ("buy", "خرید با کد پلن و کد تخفیف"), ("wallet", "کیف پول من"),
        ("topup", "ثبت واریز: مبلغ و کد پیگیری"), ("history", "دانلودهای من"), ("invite", "دعوت دوستان"),
        ("agency", "نمایندگی و درآمد"), ("withdraw", "برداشت: مبلغ و شماره کارت"), ("account", "حساب من"),
        ("support", "پشتیبانی و تیکت"))
MOTHER_USER = (("bots", "ربات‌های من"),)  # ساخت و تنظیم ربات با دکمه است
# (مجوز لازم، دستور، توضیح)؛ مجوز None یعنی هر مدیر
STAFF = (
    (None, "admin", "پنل مدیریت"),
    ("users.view", "finduser", "جستجوی کاربر"), ("users.note", "note", "یادداشت روی کاربر"),
    ("users.block", "block", "مسدودکردن کاربر"), ("users.block", "unblock", "رفع مسدودی کاربر"),
    ("plans.manage", "plans_admin", "فهرست پلن‌ها"), ("plans.manage", "addplan", "ساخت پلن"),
    ("plans.manage", "setplan", "ویرایش پلن"), ("plans.manage", "discount", "ساخت کد تخفیف"),
    ("finance.view", "pending", "درخواست‌های مالی در انتظار"),
    ("finance.approve", "ok_wd", "تأیید برداشت"), ("finance.approve", "no_wd", "رد برداشت"),
    ("finance.refund", "refund", "بازپرداخت خرید"),
    ("bots.view", "allbots", "همه‌ی ربات‌ها"), ("bots.manage", "ban", "مسدودکردن ربات"),
    ("bots.manage", "unban", "آزادکردن ربات"),
    ("settings.manage", "set", "تغییر یک تنظیم"), ("settings.manage", "settings", "دیدن تنظیمات"),
    ("settings.manage", "setlog", "تاریخچه‌ی تنظیمات"), ("broadcast.send", "broadcast", "پیام همگانی"),
    ("system.backup", "backup", "پشتیبان‌گیری"))
OWNER = (("addadmin", "افزودن مدیر"),)
ALL = [(name, text) for name, text in USER + MOTHER_USER] + [(n, t) for _, n, t in STAFF] + list(OWNER)
HIDDEN = "cmd:"  # کلید ui_texts دستوری که مالک از منو برداشته


def removed():
    return {r["key"][len(HIDDEN):] for r in b.STORE.q("SELECT key FROM ui_texts WHERE key LIKE ?", HIDDEN + "%")}


def turn(actor, name, show):
    b.STORE.set_ui_text(HIDDEN + name, None if show else "1", actor)
    b.STORE.audit(actor, "command_on" if show else "command_off", name)


def _visible(items):
    gone = removed()
    return [item for item in items if item[0] not in gone]


def base_items(bot_id):
    return _visible(list(USER) + ([] if bot_id else list(MOTHER_USER)))


def commands_for(bot_id, uid):
    """دستورهایی که این کاربر در این ربات در منو می‌بیند."""
    items = list(USER)
    if bot_id:
        return _visible(items)
    items += MOTHER_USER
    if b.is_staff(uid):
        items += [(name, text) for need, name, text in STAFF if need is None or b.can(uid, need)]
    if uid == b.config.OWNER_ID:
        items += OWNER
    return _visible(items)


def _bot_commands(items):
    return [BotCommand(name, text) for name, text in items]


async def sync_chat(application, bot_id, uid):
    """منوی گفت‌وگوی یک نفر؛ اگر چیزی بیشتر از کاربر عادی ندارد، scope اختصاصی پاک می‌شود.
    خطا (مثلاً هنوز /start نزده) نادیده گرفته می‌شود و با /start بعدی دوباره تلاش می‌شود."""
    scope = BotCommandScopeChat(uid)
    base = base_items(bot_id)
    items = commands_for(bot_id, uid)
    try:
        if items == base or not items:
            await application.bot.delete_my_commands(scope=scope)
        else:
            await application.bot.set_my_commands(_bot_commands(items), scope=scope)
    except TelegramError as e:
        log.info("command menu for a chat not set: %s", type(e).__name__)


def privileged(bot_id):
    """کسانی که منوی اختصاصی دارند."""
    if bot_id:
        return [b.STORE.bot(bot_id)["owner_id"]]
    rows = b.STORE.q("SELECT user_id AS id FROM admins UNION SELECT owner_id FROM bots")
    return list(dict.fromkeys([b.config.OWNER_ID] + [r["id"] for r in rows]))


async def sync(application, bot_id):
    """پیش‌فرض همه و سپس منوی اختصاصی افراد دارای دسترسی."""
    await sync_menu_button(application, bot_id)
    base = _bot_commands(base_items(bot_id))
    try:
        for scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats()):
            if base:
                await application.bot.set_my_commands(base, scope=scope)
            else:
                await application.bot.delete_my_commands(scope=scope)
    except TelegramError as e:
        log.warning("command menu not set: %s", type(e).__name__)
        return
    for uid in privileged(bot_id):
        await sync_chat(application, bot_id, uid)


async def sync_menu_button(application, bot_id):
    """دکمه‌ی کنار کادر پیام، مینی‌اپ را باز می‌کند (فقط با آدرس https)."""
    import sarfix_miniapp as miniapp
    address = miniapp.url(bot_id)
    if address:
        try:
            await application.bot.set_chat_menu_button(menu_button=MenuButtonWebApp("برنامه", WebAppInfo(address)))
        except TelegramError as e:
            log.warning("mini app button not set: %s", type(e).__name__)


async def sync_all():
    for bot_id, application in list(b.CHILDREN.items()):
        await sync(application, bot_id)
