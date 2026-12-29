# -*- coding: utf-8 -*-
"""SARFIX — ویرایش متن‌ها، اسم دکمه‌ها و چیدمان منوها از پنل (ed:)؛ فقط مالک، فقط ربات مادر.
متن تازه اول پیش‌نمایش می‌شود و با «ذخیره» می‌نشیند. تعریف‌ها در sarfix_texts است."""
from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_colors as colors
import sarfix_commands as cmds
import sarfix_core as core
import sarfix_finance as fin
import sarfix_flows as flows
import sarfix_format as formatting
import sarfix_off as off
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
    buttons += [[Btn("🧩 ترتیب و نمایش دکمه‌ها", callback_data="ed:m")],
                [Btn("🎨 رنگ دکمه‌ها", callback_data="ed:cl"), Btn("🪄 رنگ‌آمیزی خودکار", callback_data="ed:au")],
                [Btn("⛔️ دکمه‌های غیرفعال", callback_data="ed:ol")],
                [Btn("⌨️ دستورهای منوی /", callback_data="ed:cm"), Btn("💬 پیام مرحله‌ای", callback_data="ed:fl")],
                back("adm:home")]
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
    if key.startswith(("btn.", "menu.")):
        reset.append([Btn(f"🎨 رنگ: {colors.STYLES[colors.of(key)]}", callback_data=f"ed:c:{key}")])
        state = "فعال ✅" if off.message_of(key) is None else "غیرفعال ⛔️"
        reset.append([Btn(f"کارکرد دکمه: {state}", callback_data=f"ed:o:{key}")])
    return text, [row] + reset + [back(group_back(key))]


def preview(key, value):
    """متن با مقدارهای نمونه؛ برای دکمه‌ها خود دکمه هم ساخته می‌شود."""
    text = tx.fill(value, SAMPLES)
    if key.startswith(("btn.", "menu.")):
        return f"👁 دکمه این‌طور دیده می‌شود:", [[Btn(text[:60] or "…", callback_data="ed:noop")]]
    return f"👁 پیش‌نمایش (مقدارها نمونه‌اند):\n\n{text}", []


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


def colors_view():
    buttons = []
    for i, (target, style) in enumerate(colors.chosen()[:40]):
        label = tx.fill(colors.label_of(target), SAMPLES) or target
        buttons.append([Btn(f"{colors.STYLES[style].split()[0]} {label}"[:60], callback_data=f"ed:co:{i}")])
    buttons += [[Btn("🎯 انتخاب دکمه با نوشتن اسمش", callback_data="ed:cn")], back("ed:home")]
    return ("🎨 رنگ دکمه‌ها\nدکمه‌های منو و صفحه‌ها را از دسته‌ی خودشان هم می‌توانی رنگ کنی. هر دکمه‌ی دیگری را با "
            "نوشتن اسمش انتخاب کن.\nنسخه‌های قدیمی تلگرام رنگ را نشان نمی‌دهند."), buttons


AUTO_SAMPLES = (("btn.pay", "btn.topup"), ("✅ تأیید", "❌ رد"), ("btn.cancel_input", "btn.delete_link"),
                ("btn.plans", "menu.wallet"), ("btn.back", "btn.main_menu"))


def auto_view():
    """نمونه‌ها با رنگی که پس از اعمال خواهند داشت (رنگ دستی مقدم است)."""
    manual, on = colors.matcher(), colors.auto_on()

    def sample(item):
        label = tx.fill(tx.t(item) if item in tx.TEXTS else item, SAMPLES)
        style = manual(label) if manual else None
        style = colors.auto_style(label) if style is None else style
        return Btn(label[:60], callback_data="ed:noop", api_kwargs={"style": style} if style else None)

    buttons = [[sample(item) for item in row] for row in AUTO_SAMPLES]
    action = Btn("↩️ برگشت به رنگ‌های قبلی", callback_data="ed:aun") if on else \
        Btn("✅ اعمال روی همه‌ی دکمه‌ها", callback_data="ed:auy")
    return (f"🪄 رنگ‌آمیزی خودکار — {'روشن' if on else 'پیش‌نمایش'}\nلغو و حذف 🔴، خرید و تأیید 🟢، بقیه‌ی مسیرها "
            "🔵. رنگ‌هایی که دستی انتخاب کرده‌ای همان می‌مانند. دکمه‌های زیر نمونه‌اند."), \
        buttons + [[action], back("ed:home")]


def color_view(ctx, target):
    """target: کلید متن، یا «=» برای دکمه‌ای که اسمش در user_data است."""
    if target == "=":
        label = ctx.user_data.get("color_label")
        if not label:
            raise core.UserError("دوباره اسم دکمه را بفرست.")
        real, back_to = f"={label}", "ed:cl"
    else:
        real, back_to = known(target), f"ed:k:{target}"
        label = tx.fill(tx.template(target), SAMPLES)
    current = colors.of(real)
    options = [Btn(("✔️ " if style == current else "") + title, callback_data=f"ed:cs:{style}:{target}")
               for style, title in colors.STYLES.items()]
    return (f"🎨 رنگ دکمه‌ی «{label}»\nفعلی: {colors.STYLES[current]}\nدکمه‌های هم‌اسم هم همین رنگ را می‌گیرند. "
            "نمونه‌ی زیر با رنگ فعلی است:",
            [[Btn(label[:60], callback_data="ed:noop")], options[:2], options[2:], back(back_to)])


def offs_view():
    rows = colors.chosen(colors.OFF)[:40]
    buttons = [[Btn(f"⛔️ {tx.fill(colors.label_of(target), SAMPLES) or target}"[:60], callback_data=f"ed:oo:{i}")]
               for i, (target, _) in enumerate(rows)]
    buttons += [[Btn("🎯 انتخاب دکمه با نوشتن اسمش", callback_data="ed:on")], back("ed:home")]
    return ("⛔️ دکمه‌های غیرفعال\nدکمه‌ی غیرفعال دیده می‌شود ولی کار نمی‌کند و پیام می‌دهد. دکمه‌های منو و صفحه‌ها "
            "را از دسته‌ی خودشان و هر دکمه‌ی دیگر (مثل دکمه‌های پنل) را با نوشتن اسمش انتخاب کن. خودِ تو در پنل "
            "مدیریت هیچ‌وقت قفل نمی‌شوی."), buttons


def off_view(ctx, target):
    """target: کلید متن، یا «=» برای دکمه‌ای که اسمش در user_data است."""
    if target == "=":
        label = ctx.user_data.get("off_label")
        if not label:
            raise core.UserError("دوباره اسم دکمه را بفرست.")
        real, back_to = f"={label}", "ed:ol"
    else:
        real, back_to = known(target), f"ed:k:{target}"
        label = tx.fill(tx.template(target), SAMPLES)
    message = off.message_of(real)
    if message is None:
        text = f"دکمه‌ی «{label}» الان فعال است."
        buttons = [[Btn("⛔️ غیرفعال کن", callback_data=f"ed:os:1:{target}")]]
    else:
        shown = message or f"{tx.t('err.button_off')} (پیام پیش‌فرض)"
        text = f"دکمه‌ی «{label}» غیرفعال است.\nپیامی که کاربر می‌بیند:\n\n{shown}"
        buttons = [[Btn("✅ فعال کن", callback_data=f"ed:os:0:{target}")],
                   [Btn("💬 پیام اختصاصی این دکمه", callback_data=f"ed:om:{target}")],
                   [Btn("✏️ پیام پیش‌فرضِ همه", callback_data="ed:k:err.button_off")]]
    return text, buttons + [back(back_to)]


def target_of(ctx, target):
    off_view(ctx, target)  # هدف معتبر است
    return f"={ctx.user_data['off_label']}" if target == "=" else target


def commands_view():
    gone = cmds.removed()
    buttons = [Btn(f"{'➖' if name in gone else '✅'} /{name}", callback_data=f"ed:ct:{name}") for name, _ in cmds.ALL]
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    rows.append([Btn("♻️ برگرداندن همه", callback_data="ed:cr")])
    return ("⌨️ دستورهای منوی /\n✅ در منو است، ➖ برداشته شده. با زدن هر کدام برداشته یا برگردانده می‌شود.\n"
            "این فقط فهرست منو را عوض می‌کند؛ اگر کسی دستور را بنویسد همچنان کار می‌کند. تلگرام ممکن است منو را "
            "چند دقیقه دیرتر تازه کند."), rows + [back("ed:home")]


def flows_view():
    buttons = []
    for stage, title in flows.STAGES.items():
        data = flows.load(stage)
        mark = "⚪️" if not data["steps"] else "🟢" if data["on"] else "⏸"
        buttons.append([Btn(f"{mark} {title} ({len(data['steps'])})", callback_data=f"ed:fs:{stage}")])
    return ("💬 پیام و گفت‌وگوی مرحله‌ای\nبرای هر مرحله قدم بساز: «پیام» با دکمه‌ی ادامه، یا «سؤال» که منتظر جواب کاربر "
            "می‌ماند. جواب‌ها برایت فرستاده می‌شوند."), buttons + [back("ed:home")]


def flow_view(stage):
    data = flows.load(stage)
    buttons = []
    for i, step in enumerate(data["steps"]):
        label = formatting.plain(step["text"]).replace("\n", " ")[:25]
        buttons.append([Btn(f"✏️ {i + 1}. {label}", callback_data=f"ed:fe:{stage}:{i}"),
                        Btn("❔ سؤال" if step["ask"] else "💬 پیام", callback_data=f"ed:ft:{stage}:{i}"),
                        Btn("🗑", callback_data=f"ed:fd:{stage}:{i}")])
    buttons.append([Btn("➕ پیام", callback_data=f"ed:fa:{stage}:0"),
                    Btn("➕ سؤال", callback_data=f"ed:fa:{stage}:1")])
    if data["steps"]:
        buttons.append([Btn("⏸ خاموش کن" if data["on"] else "▶️ روشن کن", callback_data=f"ed:fo:{stage}"),
                        Btn("👁 امتحان روی خودم", callback_data=f"ed:fp:{stage}")])
    state = "روشن" if data["on"] else "خاموش"
    return (f"💬 {flows.STAGES[stage]} — {state}\nقدم‌ها به ترتیب فرستاده می‌شوند. با زدن «پیام/سؤال» نوع قدم عوض "
            "می‌شود."), buttons + [back("ed:fl")]


def step_of(stage, index):
    data = flows.load(stage)
    if not 0 <= index < len(data["steps"]):
        raise core.UserError("این قدم دیگر وجود ندارد.")
    return data


async def on_flow(update, ctx, actor, action, args):
    if action == "fl":
        return flows_view()
    stage = args[0]
    if stage not in flows.STAGES:
        raise core.UserError("مرحله‌ی ناشناخته")
    index = int(args[1]) if len(args) > 1 else 0
    if action == "fa":
        if len(flows.load(stage)["steps"]) >= flows.MAX_STEPS:
            raise core.UserError(f"هر مرحله حداکثر {flows.MAX_STEPS} قدم دارد.")
        await ask(update, ctx, ("e_flow", f"{stage}:-1:{index}"),
                  "متن سؤال را بفرست." if index else "متن پیام را بفرست.", f"ed:fs:{stage}")
        return None
    if action == "fe":
        step = step_of(stage, index)["steps"][index]
        await ask(update, ctx, ("e_flow", f"{stage}:{index}:{int(step['ask'])}"),
                  f"متن فعلی:\n{step['text'][:2500]}\n\nمتن تازه را بفرست.", f"ed:fs:{stage}")
        return None
    if action == "fd":
        step_of(stage, index)
        return (f"قدم {index + 1} حذف شود؟",
                [[Btn("✅ بله", callback_data=f"ed:fy:{stage}:{index}")], back(f"ed:fs:{stage}", "✖️ انصراف")])
    if action == "fp":
        await update.callback_query.answer()
        await flows.start(stage, 0, actor)
        return None
    data = flows.load(stage) if action in ("fs", "fo") else step_of(stage, index)
    if action == "fy":
        del data["steps"][index]
    elif action == "ft":
        data["steps"][index]["ask"] = not data["steps"][index]["ask"]
    elif action == "fo":
        data["on"] = not data["on"]
    if action != "fs":
        flows.save(actor, stage, data)
    return flow_view(stage)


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
    if actor != b.config.OWNER_ID:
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
            problem = tx.problem(key, formatting.plain(draft[1]))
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
        elif action in ("fl", "fs", "fa", "fe", "fd", "fy", "ft", "fo", "fp"):
            view = await on_flow(update, ctx, actor, action, args)
            if view is None:
                return
        elif action in ("au", "auy", "aun"):
            if action != "au":
                colors.set_auto(actor, action == "auy")
            view = auto_view()
        elif action == "cl":
            view = colors_view()
        elif action == "c":
            view = color_view(ctx, args[0])
        elif action == "co":  # یکی از دکمه‌های رنگ‌شده
            rows = colors.chosen()
            if int(args[0]) >= len(rows):
                view = colors_view()
            else:
                target = rows[int(args[0])][0]
                if target.startswith("="):
                    ctx.user_data["color_label"] = target[1:]
                view = color_view(ctx, "=" if target.startswith("=") else target)
        elif action == "cn":
            return await ask(update, ctx, ("e_color", ""),
                             "اسم دکمه را همین‌جا بفرست، همان‌طور که روی آن نوشته شده (ایموجی لازم نیست).", "ed:cl")
        elif action == "cs":
            style, target = args[0], args[1]
            color_view(ctx, target)  # هدف معتبر است
            colors.choose(actor, f"={ctx.user_data['color_label']}" if target == "=" else target,
                          style if style in colors.STYLES else "")
            view = color_view(ctx, target)
        elif action in ("cm", "ct", "cr"):
            if action != "cm":
                gone = cmds.removed()
                names = [n for n, _ in cmds.ALL]
                if action == "ct" and args[0] not in names:
                    raise core.UserError("دستور ناشناخته")
                for name in ([args[0]] if action == "ct" else gone):
                    cmds.turn(actor, name, name in gone)
                await cmds.sync_all()
            view = commands_view()
        elif action == "ol":
            view = offs_view()
        elif action == "o":
            view = off_view(ctx, args[0])
        elif action == "oo":
            rows = colors.chosen(colors.OFF)
            if int(args[0]) >= len(rows):
                view = offs_view()
            else:
                target = rows[int(args[0])][0]
                if target.startswith("="):
                    ctx.user_data["off_label"] = target[1:]
                view = off_view(ctx, "=" if target.startswith("=") else target)
        elif action == "on":
            return await ask(update, ctx, ("e_off", ""),
                             "اسم دکمه را همین‌جا بفرست، همان‌طور که روی آن نوشته شده (ایموجی لازم نیست).", "ed:ol")
        elif action == "os":
            off.turn(actor, target_of(ctx, args[1]), args[0] == "1")
            view = off_view(ctx, args[1])
        elif action == "om":
            target_of(ctx, args[0])
            return await ask(update, ctx, ("e_offmsg", args[0]),
                             f"پیام تازه را بفرست (حداکثر {off.MAX_MESSAGE} حرف).", f"ed:o:{args[0]}")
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
    if b.tenant(ctx) != 0 or uid != b.config.OWNER_ID:
        raise core.UserError("مجوز این کار را نداری.")
    value = update.message.text.strip()
    marked = formatting.capture(update.message.text, update.message.entities)
    if state[0] == "e_flow":
        stage, index, is_ask = key.split(":")
        if not 0 < len(value) <= tx.MAX_TEXT:
            ctx.user_data["ask"] = state
            raise core.UserError(f"متن باید بین ۱ تا {tx.MAX_TEXT} حرف باشد. دوباره بفرست.")
        data, index = flows.load(stage), int(index)
        if index < 0:
            data["steps"].append({"text": marked, "ask": is_ask == "1"})
        else:
            step_of(stage, index)
            data["steps"][index]["text"] = marked
        flows.save(uid, stage, data)
        return await show(update, *flow_view(stage))
    if state[0] == "e_off":
        ctx.user_data["off_label"] = value[:60]
        return await show(update, *off_view(ctx, "="))
    if state[0] == "e_offmsg":
        if not 0 < len(value) <= off.MAX_MESSAGE:
            ctx.user_data["ask"] = state
            raise core.UserError(f"پیام باید بین ۱ تا {off.MAX_MESSAGE} حرف باشد. دوباره بفرست.")
        off.turn(uid, target_of(ctx, key), True, marked)
        return await show(update, *off_view(ctx, key))
    if state[0] == "e_color":
        ctx.user_data["color_label"] = value[:60]
        return await show(update, *color_view(ctx, "="))
    problem = tx.problem(key, value)
    ctx.user_data["ask"] = state  # تا ذخیره یا انصراف، پیام بعدی هم متن تازه است
    if problem:
        raise core.UserError(f"{problem}\nدوباره بفرست.")
    if not key.startswith(("btn.", "menu.")):  # دکمه قالب نمی‌پذیرد
        value = marked
    ctx.user_data["draft"] = (key, value)
    text, buttons = preview(key, value)
    await show(update, f"{text}\n\nذخیره شود؟ برای اصلاح، متن دیگری بفرست."[:4000],
               buttons + [[Btn("✅ ذخیره", callback_data=f"ed:s:{key}")], back(f"ed:k:{key}", "✖️ انصراف")])
