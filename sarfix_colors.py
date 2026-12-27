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


def of(target):
    return b.STORE.ui_text(PREFIX + target) or ""


def choose(actor, target, style):
    if style not in STYLES:
        raise ValueError("style")
    b.STORE.set_ui_text(PREFIX + target, style or None, actor)
    b.STORE.audit(actor, "button_color", f"{target} {style or 'default'}")


def chosen():
    """[(هدف، رنگ)] قدیمی‌تر اول؛ اگر دو هدف یک اسم داشته باشند آخرین انتخاب می‌ماند."""
    rows = b.STORE.q("SELECT key, value FROM ui_texts WHERE key LIKE ? ORDER BY updated_at", PREFIX + "%")
    return [(r["key"][len(PREFIX):], r["value"]) for r in rows]


def label_of(target):
    if target.startswith("="):
        return target[1:]
    return tx.template(target) if target in tx.TEXTS else ""


def _plain(label):
    return normalize(label) or label.strip()  # «تأیید» و «✅ تأیید» یکی‌اند


def matcher():
    """تابعی که رنگِ متنِ یک دکمه را می‌دهد."""
    exact, patterns = {}, []
    for target, style in chosen():
        label = label_of(target)
        parts = re.split(r"\{\w+\}", label)
        if len(parts) > 1 and normalize("".join(parts)):  # دکمه‌ی متغیردار، مثل «تمدید {title}»
            patterns.append((re.compile(".+".join(map(re.escape, parts)), re.S), style))
        elif label:
            exact[_plain(label)] = style
    if not exact and not patterns:
        return None

    def style_of(text):
        found = exact.get(_plain(text))
        return found or next((s for p, s in patterns if p.fullmatch(text)), None)

    return style_of


def paint(markup):
    """کیبورد رنگ‌شده (dict)، یا همان ورودی اگر رنگی انتخاب نشده."""
    style_of = matcher()
    if not style_of or not hasattr(markup, "to_dict"):
        return markup
    data = markup.to_dict()
    for row in data.get("inline_keyboard") or data.get("keyboard") or []:
        for button in row:
            if isinstance(button, dict) and (style := style_of(button.get("text", ""))):
                button["style"] = style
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
