# -*- coding: utf-8 -*-
"""SARFIX — ویرایش متن‌ها، اسم دکمه‌ها و چیدمان منوها از پنل (ed:)؛ فقط مالک، فقط ربات مادر.
متن تازه اول پیش‌نمایش می‌شود و با «ذخیره» می‌نشیند. تعریف‌ها در sarfix_texts است."""
from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_core as core
import sarfix_finance as fin
import sarfix_texts as tx

show, back, ask = fin.show, fin.back, fin.ask
PAGE = 8
GROUP_NAMES = list(tx.GROUPS)
# نمونه‌ی مقدار متغیرها در پیش‌نمایش
SAMPLES = {"name": "علی", "username": " (@ali)", "id": "123456789", "date": "1405-10-06", "count": "3",
           "amount": "50,000 تومان", "balance": "50,000 تومان", "earnings": "20,000 تومان", "size": "120 MB",
           "left": "800 MB", "total": "1 GB", "days": "30", "title": "پلن طلایی", "description": "۲۰ گیگ در ماه",
           "price": "100,000 تومان", "code": "YALDA", "url": "https://example.com/d/abc", "filename": "video.mp4",
           "ttl": "۲۴ ساعت", "limit": "400 MB", "percent": "45", "info": "متن نمونه", "link": "https://t.me/bot?start=ref1",
           "stats": "(آمار)", "money": "(مبلغ‌ها)", "body": "(گفت‌وگو)", "status": "باز", "lines": "ردیف ۱\nردیف ۲",
           "extra": "", "subs": "1", "downloads": "12", "role": "", "invited": "5", "buyers": "2", "purchases": "3",
           "sales": "300,000 تومان", "commission": "30,000 تومان", "paid": "0 تومان", "held": "10,000 تومان",
           "available": "20,000 تومان", "number": "17", "category": "دانلود", "created": "1405-10-06",
           "updated": "1405-10-07", "seconds": "30", "hours": "5"}


def title_of(key):
    return tx.TEXTS[key][1]


def keys_of(group):
    return [k for k, v in tx.TEXTS.items() if v[0] == group]


def changed(key):
    return b.STORE.ui_text(key) is not None


def home_view():
    buttons = [Btn(title, callback_data=f"ed:g:{i}:0") for i, title in enumerate(tx.GROUPS.values())]
    buttons = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    buttons += [[Btn("🧩 ترتیب و نمایش دکمه‌ها", callback_data="ed:m")], back("adm:home")]
    return ("✏️ متن‌ها و دکمه‌ها\nیک دسته را انتخاب کن. موردهای تغییرکرده با ✳️ نشان داده می‌شوند.\n"
            "متن‌ها برای ربات مادر و ربات‌های فرزند مشترک‌اند."), buttons


def group_view(index, page):
    group = GROUP_NAMES[index]
    keys = keys_of(group)
    buttons = [[Btn(("✳️ " if changed(k) else "") + title_of(k), callback_data=f"ed:k:{k}")]
               for k in keys[page * PAGE:(page + 1) * PAGE]]
    nav = []
    if page:
        nav.append(Btn("◀️ قبلی", callback_data=f"ed:g:{index}:{page - 1}"))
    if (page + 1) * PAGE < len(keys):
        nav.append(Btn("بعدی ▶️", callback_data=f"ed:g:{index}:{page + 1}"))
    return (f"{tx.GROUPS[group]}\nصفحه {page + 1} از {max(1, -(-len(keys) // PAGE))}",
            buttons + ([nav] if nav else []) + [back("ed:home")])


def group_back(key):
    group = tx.TEXTS[key][0]
    return f"ed:g:{GROUP_NAMES.index(group)}:{keys_of(group).index(key) // PAGE}"


def help_lines(key):
    names = tx.variables(key)
    if not names:
        return "این متن متغیر ندارد."
    return "متغیرها (همین‌طور داخل آکولاد بنویس؛ هنگام ارسال پر می‌شوند):\n" + \
        "\n".join(f"{{{v}}} = {tx.VARS.get(v, v)}" for v in names)


def key_view(key):
    state = "تغییرکرده ✳️" if changed(key) else "پیش‌فرض"
    text = f"✏️ {title_of(key)}\nوضعیت: {state}\n\nمتن فعلی:\n{tx.template(key)[:2600]}\n\n{help_lines(key)}"
    row = [Btn("✏️ تغییر", callback_data=f"ed:e:{key}"), Btn("👁 پیش‌نمایش", callback_data=f"ed:v:{key}")]
    reset = [[Btn("♻️ بازگشت به پیش‌فرض", callback_data=f"ed:r:{key}")]] if changed(key) else []
    return text, [row] + reset + [back(group_back(key))]


def preview(key, value):
    """متن با مقدارهای نمونه؛ برای دکمه‌ها خود دکمه هم ساخته می‌شود."""
    text = tx.fill(value, SAMPLES)
    if key.startswith(("btn.", "menu.")):
        return f"👁 دکمه این‌طور دیده می‌شود:", [[Btn(text[:60] or "…", callback_data="ed:noop")]]
    return f"👁 پیش‌نمایش (مقدارها نمونه‌اند):\n\n{text}"[:4000], []


def menus_view():
    buttons = [[Btn(title, callback_data=f"ed:mm:{name}")] for name, (title, _) in tx.MENUS.items()]
    return "🧩 ترتیب و نمایش دکمه‌ها\nکدام صفحه؟", buttons + [back("ed:home")]


def menu_view(name):
    title, _ = tx.MENUS[name]
    buttons = []
    for i, (key, hidden) in enumerate(tx.layout(name)):
        buttons.append([Btn(("🙈 " if hidden else "") + tx.t(key)[:30], callback_data=f"ed:k:{key}"),
                        Btn("⬆️", callback_data=f"ed:up:{name}:{i}"), Btn("⬇️", callback_data=f"ed:dn:{name}:{i}"),
                        Btn("نمایش" if hidden else "مخفی", callback_data=f"ed:h:{name}:{i}")])
    buttons += [[Btn("👁 پیش‌نمایش", callback_data=f"ed:mp:{name}")],
                [Btn("♻️ بازگشت به پیش‌فرض", callback_data=f"ed:mr:{name}")], back("ed:m")]
    return (f"🧩 {title}\n⬆️ و ⬇️ جای دکمه را عوض می‌کنند. «مخفی» دکمه را از صفحه برمی‌دارد (دستورش همچنان "
            "کار می‌کند). روی اسم بزن تا آن را تغییر دهی."), buttons


def menu_preview(name):
    items = {key: Btn(tx.t(key), callback_data="ed:noop") for key, _ in tx.layout(name)}
    return ("👁 چیدمان فعلی (دکمه‌ها نمایشی‌اند):",
            tx.arrange(name, items) + [back(f"ed:mm:{name}")])


def change_menu(actor, name, action, index):
    order = tx.layout(name)
    if not 0 <= index < len(order):
        raise core.UserError("دکمه پیدا نشد.")
    if action == "h":
        key, hidden = order[index]
        order[index] = (key, not hidden)
        if all(h for _, h in order):
            raise core.UserError("دست‌کم یک دکمه باید نمایان بماند.")
    else:
        other = index + (-1 if action == "up" else 1)
        if not 0 <= other < len(order):
            return
        order[index], order[other] = order[other], order[index]
    b.STORE.set_ui_menu(name, order)
    b.STORE.audit(actor, "menu", name)


def save(actor, key, value):
    b.STORE.set_ui_text(key, None if value == tx.TEXTS[key][2] else value, actor)
    b.STORE.audit(actor, "text", key)


def known(key):
    if key not in tx.TEXTS:
        raise core.UserError("متن ناشناخته")
    return key


@b.need()
async def on_editor(update, ctx):
    q = update.callback_query
    actor = update.effective_user.id
    if actor != b.rs.OWNER_ID:
        return await q.answer("فقط مالک.", show_alert=True)
    _, action, *args = q.data.split(":")
    try:
        if action == "home":
            view = home_view()
        elif action == "g":
            view = group_view(int(args[0]), max(0, int(args[1])))
        elif action == "k":
            view = key_view(known(args[0]))
        elif action == "e":
            key = known(args[0])
            return await ask(update, ctx, ("e_text", key),
                             f"✏️ {title_of(key)}\n\nمتن تازه را همین‌جا بفرست.\n\n{help_lines(key)}", f"ed:k:{key}")
        elif action == "v":
            key = known(args[0])
            text, buttons = preview(key, tx.template(key))
            view = text, buttons + [back(f"ed:k:{key}")]
        elif action == "s":  # ذخیره‌ی پیش‌نویسِ پیش‌نمایش‌شده
            key = known(args[0])
            draft = ctx.user_data.pop("draft", None)
            if not draft or draft[0] != key:
                raise core.UserError("پیش‌نویس پیدا نشد؛ دوباره متن را بفرست.")
            problem = tx.problem(key, draft[1])
            if problem:
                raise core.UserError(problem)
            save(actor, key, draft[1])
            view = key_view(key)
        elif action == "r":
            key = known(args[0])
            view = (f"«{title_of(key)}» به متن پیش‌فرض برگردد؟",
                    [[Btn("✅ بله", callback_data=f"ed:ry:{key}")], back(f"ed:k:{key}", "✖️ انصراف")])
        elif action == "ry":
            key = known(args[0])
            if key.startswith("menu.") and tx.problem(key, tx.TEXTS[key][2]):
                raise core.UserError("اسم پیش‌فرض را دکمه‌ی دیگری گرفته است؛ اول آن را عوض کن.")
            save(actor, key, tx.TEXTS[key][2])
            view = key_view(key)
        elif action == "m":
            view = menus_view()
        elif action in ("mm", "mp", "mr", "up", "dn", "h"):
            name = args[0]
            if name not in tx.MENUS:
                raise core.UserError("منوی ناشناخته")
            if action == "mr":
                b.STORE.set_ui_menu(name, [])
                b.STORE.audit(actor, "menu", name)
            elif action in ("up", "dn", "h"):
                change_menu(actor, name, action, int(args[1]))
            view = menu_preview(name) if action == "mp" else menu_view(name)
        else:
            return await q.answer("این دکمه فقط نمایشی است.")
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


async def on_input(update, ctx, state):
    """متن تازه: بررسی و پیش‌نمایش؛ تا «ذخیره» زده نشود چیزی عوض نمی‌شود."""
    uid, key = update.effective_user.id, state[1]
    if b.tenant(ctx) != 0 or uid != b.rs.OWNER_ID:
        raise core.UserError("مجوز این کار را نداری.")
    value = update.message.text.strip()
    problem = tx.problem(key, value)
    ctx.user_data["ask"] = state  # تا ذخیره یا انصراف، پیام بعدی هم متن تازه است
    if problem:
        raise core.UserError(f"{problem}\nدوباره بفرست.")
    ctx.user_data["draft"] = (key, value)
    text, buttons = preview(key, value)
    await show(update, f"{text}\n\nذخیره شود؟ برای اصلاح، متن دیگری بفرست."[:4000],
               buttons + [[Btn("✅ ذخیره", callback_data=f"ed:s:{key}")], back(f"ed:k:{key}", "✖️ انصراف")])
