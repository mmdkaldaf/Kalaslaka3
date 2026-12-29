# -*- coding: utf-8 -*-
"""SARFIX — رنگ دکمه‌ها (فیلد style در Bot API): آبی، سبز، قرمز یا پیش‌فرض.
رنگ با «اسم دکمه» شناخته می‌شود و درست پیش از ارسال روی همه‌ی کیبوردها می‌نشیند.
کلیدهای ذخیره در جدول ui_texts: color:<کلید متن> یا color:=<متن دکمه>."""
import logging
import re

from telegram.ext import BaseRateLimiter

import sarfix_bots as b
import sarfix_texts as tx
from sarfix_search import normalize

log = logging.getLogger("sarfix.colors")
STYLES = {"primary": "🔵 آبی", "success": "🟢 سبز", "danger": "🔴 قرمز", "": "⚪️ پیش‌فرض"}
PREFIX = "color:"
OFF = "off:"  # دکمه‌ی غیرفعال؛ مقدار = پیام اختصاصی یا خالی (پیام پیش‌فرض)


def of(target):
    return b.STORE.ui_text(PREFIX + target) or ""


def choose(actor, target, style):
    if style not in STYLES:
        raise ValueError("style")
    b.STORE.set_ui_text(PREFIX + target, style or None, actor)
    b.STORE.audit(actor, "button_color", f"{target} {style or 'default'}")


def chosen(prefix=PREFIX):
    """[(هدف، مقدار)] قدیمی‌تر اول؛ اگر دو هدف یک اسم داشته باشند آخرین انتخاب می‌ماند."""
    rows = b.STORE.q("SELECT key, value FROM ui_texts WHERE key LIKE ? ORDER BY updated_at, rowid", prefix + "%")
    return [(r["key"][len(prefix):], r["value"]) for r in rows]


def label_of(target):
    if target.startswith("="):
        return target[1:]
    return tx.template(target) if target in tx.TEXTS else ""


def _plain(label):
    return normalize(label) or label.strip()  # «تأیید» و «✅ تأیید» یکی‌اند


def matcher(prefix=PREFIX):
    """تابعی که مقدارِ ذخیره‌شده (مثلاً رنگ) برای متنِ یک دکمه را می‌دهد؛ None اگر چیزی ذخیره نشده."""
    exact, patterns = {}, []
    for target, value in chosen(prefix):
        # اسم پیش‌فرض هم پذیرفته می‌شود: پیام‌ها و صفحه‌کلیدهای قدیمی همان را دارند
        for label in {label_of(target), tx.TEXTS[target][2] if target in tx.TEXTS else ""}:
            parts = re.split(r"\{\w+\}", label)
            if len(parts) > 1 and normalize("".join(parts)):  # دکمه‌ی متغیردار، مثل «تمدید {title}»
                patterns.append((re.compile(".+".join(map(re.escape, parts)), re.S), value))
            elif label:
                exact[_plain(label)] = value
    if not exact and not patterns:
        return None

    def value_of(text):
        found = exact.get(_plain(text))
        return found if found is not None else next((v for p, v in patterns if p.fullmatch(text)), None)

    return value_of


def paint(markup):
    """کیبورد رنگ‌شده (dict)، یا همان ورودی اگر رنگ یا دکمه‌ی غیرفعالی نیست."""
    style_of, off_of = matcher(), matcher(OFF)
    if not (style_of or off_of) or not hasattr(markup, "to_dict"):
        return markup
    data = markup.to_dict()
    for row in data.get("inline_keyboard") or data.get("keyboard") or []:
        for button in row:
            if not isinstance(button, dict):
                continue
            label = button.get("text", "")
            if style_of and (style := style_of(label)):
                button["style"] = style
            # دکمه‌ی لینک‌دارِ غیرفعال نباید باز شود؛ فشردنش پیام غیرفعال بودن می‌دهد
            if off_of and off_of(label) is not None:
                for field in ("url", "web_app", "login_url"):
                    if button.pop(field, None):
                        button["callback_data"] = "off"
    return data


class Painter(BaseRateLimiter):
    """قلاب رسمی کتابخانه پیش از هر درخواست؛ محدودیتی اعمال نمی‌کند."""

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def process_request(self, callback, args, kwargs, endpoint, data, rate_limit_args):
        if data.get("reply_markup") is not None:
            try:
                data["reply_markup"] = paint(data["reply_markup"])
            except Exception as e:  # رنگ هرگز نباید جلوی ارسال پیام را بگیرد
                log.warning("button colours not applied: %s", type(e).__name__)
        return await callback(*args, **kwargs)
