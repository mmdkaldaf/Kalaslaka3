# -*- coding: utf-8 -*-
"""SARFIX — منوی «/» تلگرام (setMyCommands). کاربر عادی فقط دستورهای خودش را می‌بیند؛ مالک، مدیرها و مالک
ربات فرزند با scope مخصوص گفت‌وگوی خودشان دستورهای بیشتر. منو فقط نمایش است؛ مجوز در خود هر دستور بررسی می‌شود."""
import logging
from telegram import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, BotCommandScopeDefault
from telegram.error import TelegramError

import sarfix_bots as b

log = logging.getLogger("sarfix.commands")

USER = (("start", "شروع و منوی اصلی"), ("help", "راهنمای کوتاه"), ("tutorial", "آموزش قدم‌به‌قدم"), ("quota", "سهمیه و اشتراک من"),
        ("plans", "خرید یا تمدید پلن"), ("buy", "خرید با کد پلن و کد تخفیف"), ("wallet", "کیف پول من"),
        ("topup", "ثبت واریز: مبلغ و کد پیگیری"), ("history", "دانلودهای من"), ("invite", "دعوت دوستان"),
        ("agency", "نمایندگی و درآمد"), ("withdraw", "برداشت: مبلغ و شماره کارت"), ("account", "حساب من"),
        ("prefs", "تنظیمات من"), ("support", "پشتیبانی و تیکت"))
MOTHER_USER = (("newbot", "ساخت ربات با توکن"), ("bots", "ربات‌های من"))
BOT_OWNER = (("welcome", "پیام خوشامد ربات"), ("price", "قیمت فروش در ربات"), ("botname", "تغییر نام ربات"))
# (مجوز لازم، دستور، توضیح)؛ مجوز None یعنی هر مدیر
STAFF = (
    (None, "admin", "پنل مدیریت"),
    ("users.view", "finduser", "جستجوی کاربر"), ("users.note", "note", "یادداشت روی کاربر"),
    ("users.block", "block", "مسدودکردن کاربر"), ("users.block", "unblock", "رفع مسدودی کاربر"),
    ("plans.manage", "plans_admin", "فهرست پلن‌ها"), ("plans.manage", "addplan", "ساخت پلن"),
    ("plans.manage", "setplan", "ویرایش پلن"), ("plans.manage", "discount", "ساخت کد تخفیف"),
    ("finance.view", "pending", "درخواست‌های مالی در انتظار"),
    ("finance.approve", "ok_topup", "تأیید واریز"), ("finance.approve", "no_topup", "رد واریز"),
    ("finance.approve", "ok_wd", "تأیید برداشت"), ("finance.approve", "no_wd", "رد برداشت"),
    ("finance.refund", "refund", "بازپرداخت خرید"),
    ("channels.manage", "approve", "تأیید کانال خصوصی"), ("channels.manage", "unapprove", "برداشتن مجوز کانال"),
    ("channels.manage", "grants", "کانال‌های تأییدشده"),
    ("bots.view", "allbots", "همه‌ی ربات‌ها"), ("bots.manage", "ban", "مسدودکردن ربات"),
    ("bots.manage", "unban", "آزادکردن ربات"), ("downloads.manage", "revoke", "باطل‌کردن لینک دانلود"),
    ("settings.manage", "set", "تغییر یک تنظیم"), ("settings.manage", "settings", "دیدن تنظیمات"),
    ("settings.manage", "setlog", "تاریخچه‌ی تنظیمات"), ("broadcast.send", "broadcast", "پیام همگانی"),
    ("system.backup", "backup", "پشتیبان‌گیری"))
OWNER = (("addadmin", "افزودن مدیر"), ("addreader", "افزودن Reader"), ("readers", "وضعیت Readerها"),
         ("join", "عضویت Reader با لینک دعوت"), ("readtest", "آزمایش خواندن یک پیام"),
         ("admins", "مدیرهای یک کانال"), ("findcode", "بررسی مالکیت کانال با کد"), ("genkey", "ساخت کلید رمزنگاری"),
         ("cancel", "انصراف از افزودن Reader"))


def commands_for(bot_id, uid):
    """دستورهایی که این کاربر در این ربات در منو می‌بیند."""
    items = list(USER)
    if bot_id:
        if b.STORE.bot(bot_id)["owner_id"] == uid:
            items += BOT_OWNER
        return items
    items += MOTHER_USER
    if b.STORE.one("SELECT 1 FROM bots WHERE owner_id = ?", uid):
        items += BOT_OWNER
    if b.is_staff(uid):
        items += [(name, text) for need, name, text in STAFF if need is None or b.can(uid, need)]
    if uid == b.rs.OWNER_ID:
        items += OWNER
    return items


def _bot_commands(items):
    return [BotCommand(name, text) for name, text in items]


async def sync_chat(application, bot_id, uid):
    """منوی گفت‌وگوی یک نفر؛ اگر چیزی بیشتر از کاربر عادی ندارد، scope اختصاصی پاک می‌شود.
    خطا (مثلاً هنوز /start نزده) نادیده گرفته می‌شود و با /start بعدی دوباره تلاش می‌شود."""
    scope = BotCommandScopeChat(uid)
    base = list(USER) + ([] if bot_id else list(MOTHER_USER))
    items = commands_for(bot_id, uid)
    try:
        if items == base:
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
    return list(dict.fromkeys([b.rs.OWNER_ID] + [r["id"] for r in rows]))


async def sync(application, bot_id):
    """پیش‌فرض همه و سپس منوی اختصاصی افراد دارای دسترسی."""
    base = _bot_commands(list(USER) + ([] if bot_id else list(MOTHER_USER)))
    try:
        for scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats()):
            await application.bot.set_my_commands(base, scope=scope)
    except TelegramError as e:
        log.warning("command menu not set: %s", type(e).__name__)
        return
    for uid in privileged(bot_id):
        await sync_chat(application, bot_id, uid)
