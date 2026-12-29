# -*- coding: utf-8 -*-
"""SARFIX — تأیید شماره‌ی خود کاربر پیش از استفاده.

شماره فقط با دکمه‌ی «اشتراک مخاطب» تلگرام و فقط اگر مالِ خود فرستنده باشد پذیرفته می‌شود، رمزنگاری‌شده
(TOKEN_ENCRYPTION_KEY) ذخیره می‌شود و فقط مالک آن را می‌بیند. بدون کلید رمزنگاری هیچ شماره‌ای ذخیره نمی‌شود."""
import re
import time

from telegram import KeyboardButton, ReplyKeyboardMarkup
from telegram.ext import ApplicationHandlerStop

import sarfix_bots as b
import sarfix_texts as tx


def required():
    return bool(b.config.fernet) and b.STORE.setting("require_phone") == "1"


def verified(uid):
    """تأیید در یک ربات برای همه‌ی ربات‌های سرویس کافی است."""
    return bool(b.STORE.one("SELECT 1 FROM users WHERE user_id = ? AND consent_at IS NOT NULL", uid))


def save(bot_id, uid, phone, consent):
    b.STORE.db.execute("UPDATE users SET phone = NULL, phone_enc = ?, consent_at = ? WHERE bot_id = ? AND user_id = ?",
                       (b.config.fernet.encrypt(phone.encode()).decode(), int(time.time()) if consent else None,
                        bot_id, uid))


def forget(uid):
    b.STORE.db.execute("UPDATE users SET phone = NULL, phone_enc = NULL, consent_at = NULL WHERE user_id = ?", (uid,))


def has_number(uid):
    return bool(b.STORE.one("SELECT 1 FROM users WHERE user_id = ? AND (phone_enc IS NOT NULL OR phone IS NOT NULL)",
                            uid))


def number(uid):
    """فقط برای نمایش به مالک."""
    row = b.STORE.one("SELECT phone, phone_enc FROM users WHERE user_id = ? AND (phone_enc IS NOT NULL "
                      "OR phone IS NOT NULL) ORDER BY consent_at DESC", uid)
    if not row:
        return None
    if not row["phone_enc"]:
        return row["phone"]
    try:
        return b.config.fernet.decrypt(row["phone_enc"].encode()).decode()
    except Exception:  # کلید عوض شده است
        return "(با کلید فعلی خوانده نمی‌شود)"


def encrypt_legacy():
    """شماره‌های متن‌ساده‌ی نسخه‌های قبل رمز می‌شوند. رضایت ثبت نمی‌شود؛ کاربر دوباره تأیید می‌کند."""
    if not b.config.fernet:
        return
    for row in b.STORE.q("SELECT bot_id, user_id, phone, phone_enc FROM users WHERE phone IS NOT NULL"):
        value = row["phone_enc"] or b.config.fernet.encrypt(row["phone"].encode()).decode()
        b.STORE.db.execute("UPDATE users SET phone = NULL, phone_enc = ? WHERE bot_id = ? AND user_id = ?",
                           (value, row["bot_id"], row["user_id"]))


async def ask(update):
    keyboard = [[KeyboardButton(tx.t("btn.share_phone"), request_contact=True)]]
    await update.effective_chat.send_message(tx.t("account.consent"),
                                             reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True))


async def gate(update, ctx):
    """پیش از همه‌ی Handlerها: کاربرِ تأییدنشده فقط درخواست شماره می‌گیرد."""
    user = update.effective_user
    q = update.callback_query
    if q and (q.data or "").startswith("ads:"):  # لغو تبلیغ منتظر تأیید شماره نمی‌ماند
        return
    if not user or not required():
        return
    bot_id, uid = b.tenant(ctx), user.id
    if uid == b.config.OWNER_ID or b.is_staff(uid) or verified(uid):
        return
    # مسدود، ربات بسته و حالت تعمیر: پاسخ همیشگیِ خود Handlerها
    if b.STORE.is_blocked(bot_id, uid) or not b.is_open(uid) or b.STORE.setting("maintenance") == "1":
        return
    text = update.message.text if update.message else ""
    ref = re.match(r"/start(?:@\w+)? ref(\d+)$", text or "")
    b.STORE.seen(bot_id, uid, int(ref.group(1)) if ref else None)  # معرف پیش از تأیید از دست نمی‌رود
    b.STORE.touch(bot_id, uid, user.first_name, user.username)
    if update.callback_query:
        await update.callback_query.answer()
    if text.startswith("/start"):
        await b.announce_new_user(bot_id, user)
    if b.rate_ok((bot_id, uid)):
        await ask(update)
    raise ApplicationHandlerStop
