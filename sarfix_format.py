# -*- coding: utf-8 -*-
"""SARFIX — حفظ قالب‌بندی متن‌های مالک (ضخیم، کج، زیرخط، خط‌خورده، مخفی، نقل‌قول، کد، لینک).

قالب با نشانه‌های نامرئی داخل خود متن می‌ماند تا با چسباندن و پرکردن متغیرها جابه‌جا نشود؛
درست پیش از ارسال (Painter در sarfix_colors) نشانه‌ها برداشته و به entities تلگرام تبدیل می‌شوند.
نشانه‌ها کلید مخفی دارند، پس نوشته‌ی کاربران نمی‌تواند قالب یا لینک جعلی بسازد."""
import hashlib
import re

from telegram import MessageEntity

import sarfix_config as config

OPEN, CLOSE, SEP = "\ue000", "\ue001", "\ue002"
KEY = hashlib.sha256(f"format:{config.KEY or config.BOT_TOKEN}".encode()).hexdigest()[:8]
TYPES = {"bold", "italic", "underline", "strikethrough", "spoiler", "code", "pre", "blockquote",
         "expandable_blockquote", "text_link"}
TOKEN = re.compile(f"{OPEN}([^{SEP}{OPEN}{CLOSE}]*){SEP}|{CLOSE}|{OPEN}[^{SEP}]*$")
PLACEHOLDER = re.compile(r"\{\w+\}")


def capture(text, entities):
    """متن پیام (با entities تلگرام) → متن نشانه‌دار، بدون فاصله‌ی اضافه در دو سر."""
    text = TOKEN.sub("", text or "")
    # تلگرام جای entity را با واحدهای UTF-16 می‌دهد
    index, units = {}, 0
    for i, ch in enumerate(text):
        index[units] = i
        units += 2 if ord(ch) > 0xFFFF else 1
    index[units] = len(text)
    left, right = len(text) - len(text.lstrip()), len(text.rstrip())
    holes = [m.span() for m in PLACEHOLDER.finditer(text)]
    spans = []
    for e in entities or ():
        if e.type not in TYPES or e.offset not in index or e.offset + e.length not in index:
            continue
        start, end = index[e.offset], index[e.offset + e.length]
        for a, z in holes:  # نشانه وسط {متغیر} نمی‌نشیند
            start = a if a < start < z else start
            end = z if a < end < z else end
        start, end = max(start, left), min(end, right)
        if start < end:
            extra = e.url if e.type == "text_link" else e.language if e.type == "pre" else None
            spans.append((start, end, f"{e.type}|{extra}" if extra else e.type))
    opens, closes = {}, {}
    for start, end, spec in sorted(spans, key=lambda s: (s[0], -s[1])):  # بیرونی‌تر اول
        opens[start] = opens.get(start, "") + f"{OPEN}{KEY}|{spec}{SEP}"
        closes[end] = closes.get(end, "") + CLOSE
    return "".join(closes.get(i, "") + opens.get(i, "") + (text[i] if i < right else "")
                   for i in range(left, right + 1))


def render(text):
    """متن نشانه‌دار → (متن ساده، entities). متن بریده‌شده هم قالبِ بازمانده را تا آخر نگه می‌دارد."""
    out, entities, stack, units, last = [], [], [], 0, 0

    def add(chunk):
        nonlocal units
        out.append(chunk)
        units += len(chunk.encode("utf-16-le", "surrogatepass")) // 2

    def close():
        item = stack.pop()
        if item and units > item[1]:
            parts, start = item[0], item[1]
            extra = {}
            if len(parts) > 1:
                extra = {"url": parts[1]} if parts[0] == "text_link" else {"language": parts[1]}
            entities.append(MessageEntity(parts[0], start, units - start, **extra))

    for m in TOKEN.finditer(text):
        add(text[last:m.start()])
        last = m.end()
        if m.group(0) == CLOSE:
            if stack:
                close()
        elif m.group(1) is not None:
            key, _, spec = m.group(1).partition("|")
            parts = spec.split("|", 1)
            stack.append((parts, units) if key == KEY and parts[0] in TYPES else None)
    add(text[last:])
    while stack:
        close()
    return "".join(out), sorted(entities, key=lambda e: (e.offset, -e.length))


def plain(text):
    return render(text)[0]


def apply(data):
    """روی پارامترهای یک درخواست Bot API؛ جایی که قالب ممکن نیست فقط نشانه‌ها برداشته می‌شوند."""
    for field, target in (("text", "entities"), ("caption", "caption_entities")):
        value = data.get(field)
        if isinstance(value, str) and (OPEN in value or CLOSE in value):
            data[field], entities = render(value)
            if "callback_query_id" not in data and not data.get("parse_mode") and entities:
                data[target] = entities
