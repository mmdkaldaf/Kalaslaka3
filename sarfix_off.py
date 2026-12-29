# -*- coding: utf-8 -*-
"""SARFIX — دکمه‌ی غیرفعال: دیده می‌شود ولی کار نمی‌کند و پیام قابل ویرایش می‌دهد (جدا از «مخفی»).
دکمه مثل رنگ با «اسمش» شناخته می‌شود. پیش از همه‌ی Handlerها اجرا می‌شود."""
from telegram.ext import ApplicationHandlerStop

import sarfix_bots as b
import sarfix_colors as colors
import sarfix_texts as tx

MAX_MESSAGE = 200  # سقف متن هشدار تلگرام
# دستورهایی که همان کار دکمه‌ی منوی اصلی را می‌کنند
COMMANDS = {"quota": "sub", "wallet": "wallet", "invite": "invite", "agency": "agency", "history": "history",
            "help": "help", "support": "support", "tutorial": "tutorial", "account": "account",
            "newbot": "newbot", "bots": "mybots"}


def message_of(target):
    """None = فعال."""
    return b.STORE.ui_text(colors.OFF + target)


def turn(actor, target, off, message=""):
    b.STORE.set_ui_text(colors.OFF + target, message if off else None, actor)
    b.STORE.audit(actor, "button_off" if off else "button_on", target)


def label_pressed(update):
    """اسم دکمه‌ای که زده شده (یا دستور هم‌ارزش)، وگرنه None."""
    q = update.callback_query
    if q:
        markup = getattr(q.message, "reply_markup", None)
        return next((x.text for row in (markup.inline_keyboard if markup else ()) for x in row
                     if x.callback_data == q.data), None)
    text = update.message.text
    if text.startswith("/"):
        name = COMMANDS.get(text[1:].split()[0].split("@")[0].lower()) if len(text) > 1 else None
        return tx.template(f"menu.{name}") if name else None
    return text


def blocked(update):
    """پیام غیرفعال بودن، یا None."""
    import sarfix_users as users
    q = update.callback_query
    if q and q.data.startswith("ads:"):  # لغو تبلیغ غیرفعال‌شدنی نیست
        return None
    # مالک هیچ‌وقت از پنل خودش بیرون نمی‌ماند
    if q and update.effective_user.id == b.config.OWNER_ID and q.data.startswith(users.ADMIN_PREFIXES):
        return None
    value_of = colors.matcher(colors.OFF)
    label = label_pressed(update) if value_of else None
    value = value_of(label) if label else None
    if value is None:
        return None
    return value or tx.t("err.button_off")


async def gate(update, ctx):
    q = update.callback_query
    text = blocked(update)
    if text is None:
        if q and q.data == "off":  # دکمه دوباره فعال شده ولی پیام قدیمی است
            await q.answer("دوباره صفحه را باز کن.")
            raise ApplicationHandlerStop
        return
    reason = b.admit(b.tenant(ctx), update.effective_user.id)  # مسدود و اسپم مثل بقیه‌ی درخواست‌ها
    if not isinstance(reason, b.Quiet):
        text = reason or text
        if q:
            await q.answer(text[:MAX_MESSAGE], show_alert=True)
        else:
            await update.message.reply_text(text)
    elif q:
        await q.answer()
    raise ApplicationHandlerStop
