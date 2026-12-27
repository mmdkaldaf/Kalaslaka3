# -*- coding: utf-8 -*-
"""SARFIX — «📚 آموزش» قدم‌به‌قدم (tut:) و منوی اصلی درون‌پیامی (home و m:).
متن قدم‌ها در sarfix_texts است و مالک می‌تواند عوضشان کند."""
from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_texts as tx
from sarfix_users import show


def topics(bot_id):
    return [t for t in tx.TUTORIAL if bot_id == 0 or t != "bots"]  # ربات ساختن فقط در ربات مادر


def home_view(bot_id):
    items = {f"btn.tut_{t}": Btn(tx.t(f"btn.tut_{t}"), callback_data=f"tut:{t}:1") for t in topics(bot_id)}
    return tx.t("tut.home"), tx.arrange("tutorial", items)


def step_view(bot_id, topic, number):
    if topic not in topics(bot_id):
        return home_view(bot_id)
    total = len(tx.TUTORIAL[topic][1])
    number = min(max(number, 1), total)
    text = tx.t("tut.page", title=tx.t(f"btn.tut_{topic}"), number=number, total=total,
                body=tx.t(f"tut.{topic}_{number}"))
    row = []
    if number > 1:
        row.append(Btn(tx.t("btn.prev_step"), callback_data=f"tut:{topic}:{number - 1}"))
    if number < total:
        row.append(Btn(tx.t("btn.next_step"), callback_data=f"tut:{topic}:{number + 1}"))
    return text, ([row] if row else []) + [[Btn(tx.t("btn.back"), callback_data="tut:home")]]


@b.handler
async def tutorial_cmd(update, ctx):
    await show(update, *home_view(b.tenant(ctx)))


@b.handler
async def on_tutorial(update, ctx):
    _, topic, *number = update.callback_query.data.split(":")
    bot_id = b.tenant(ctx)
    await show(update, *(home_view(bot_id) if topic == "home" else step_view(bot_id, topic, int(number[0]))))


def menu_view(bot_id, uid):
    """همان دکمه‌های صفحه‌کلید پایین، با همان ترتیب و اسم."""
    names = {tx.t(f"menu.{n}"): n for n in tx.MENU_KEYS}
    rows = [[Btn(k.text, callback_data=f"m:{names[k.text]}") for k in row] for row in b.menu(bot_id, uid).keyboard]
    return tx.t("home.title"), rows


@b.handler
async def on_home(update, ctx):
    data = update.callback_query.data
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    fn = ctx.application.bot_data["menu"].get(data[2:]) if data.startswith("m:") else None
    if fn:
        return await fn.__wrapped__(update, ctx)
    await show(update, *menu_view(bot_id, uid))
