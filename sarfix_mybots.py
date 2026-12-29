# -*- coding: utf-8 -*-
"""SARFIX — ساخت و مدیریت ربات فرزند با دکمه: راهنمای BotFather، دریافت توکن و پنل «ربات‌های من».
مالکیت و مستأجر (tenant) در هر دکمه و هر ورودی دوباره در سرور بررسی می‌شود."""
import asyncio
from telegram import Bot, InlineKeyboardButton as Btn
from telegram.error import TelegramError

import sarfix_config as config
import sarfix_bots as b
import sarfix_format as formatting
import sarfix_core as core
import sarfix_texts as tx
from sarfix_users import show

BAD_TOKEN = "توکن نامعتبر است. کل توکنی را که @BotFather داد بفرست."


def state(row):
    return "مسدود توسط مدیریت" if row["banned"] else "روشن" if row["active"] else "خاموش"


def list_view(uid):
    rows = b.STORE.my_bots(uid)
    buttons = [[Btn(f"@{r['username']} · {state(r)}"[:60], callback_data=f"mb:v:{r['id']}")] for r in rows]
    buttons.append([Btn(tx.t("btn.new_bot"), callback_data="mb:new")])
    return tx.t("bots.list", count=len(rows)) if rows else tx.t("bots.empty"), buttons


def bot_view(row, tenant):
    bot_id, st = row["id"], b.STORE.bot_stats(row["id"])
    text = tx.t("bots.card", number=bot_id, name=row["username"], state=state(row), users=st["users"],
                downloads=st["downloads"], bytes=core.human_bytes(st["bytes"]), sales=b.money(st["sales"]),
                earnings=b.money(b.STORE.balance(bot_id, row["owner_id"], "earnings")))
    buttons = [[Btn(tx.t("btn.bot_name"), callback_data=f"mb:name:{bot_id}"),
                Btn(tx.t("btn.bot_welcome"), callback_data=f"mb:wel:{bot_id}")],
               [Btn(tx.t("btn.bot_price"), callback_data=f"mb:price:{bot_id}"),
                Btn(tx.t("btn.bot_off" if row["active"] else "btn.bot_on"), callback_data=f"mb:t:{bot_id}")]]
    if not tenant:  # حذف فقط از ربات مادر؛ ربات نمی‌تواند خودش را حذف کند
        buttons.append([Btn(tx.t("btn.bot_delete"), callback_data=f"mb:del:{bot_id}")])
        buttons.append([Btn(tx.t("btn.back"), callback_data="mb:list")])
    return text, buttons


def prompt(ctx, ask, text, back, extra=()):
    ctx.user_data["ask"] = ask
    return text, list(extra) + [[Btn(tx.t("btn.cancel_input"), callback_data=back)]]


@b.handler
async def mybots(update, ctx):
    if not b.tenant(ctx):
        await show(update, *list_view(update.effective_user.id))


@b.handler
async def new_bot(update, ctx):
    if not b.tenant(ctx):
        await show(update, *prompt(ctx, ("bot_token",), tx.t("bots.guide"), "mb:list"))


@b.handler
async def manage(update, ctx):
    if b.tenant(ctx):
        row = b.STORE.own_bot(b.tenant(ctx), update.effective_user.id)
        await show(update, *bot_view(row, b.tenant(ctx)))


async def create(update, ctx, text):
    """توکن را از متن برمی‌دارد، پیام را پاک می‌کند، بررسی و ربات را روشن می‌کند."""
    found = b.TOKEN_RE.search(text or "")
    try:
        await update.message.delete()
    except TelegramError:
        pass
    if not found or not config.fernet:
        raise core.UserError(BAD_TOKEN)
    token = found.group(0)
    try:
        me = await Bot(token).get_me()
    except TelegramError:  # متن خطا شامل توکن است؛ ثبت نمی‌شود
        raise core.UserError("تلگرام این توکن را نپذیرفت.") from None
    if me.id == int(config.BOT_TOKEN.split(":")[0]):
        raise core.UserError("این توکن ربات مادر است.")
    uid = update.effective_user.id
    bot_id = b.STORE.add_bot(uid, me.id, me.username, config.fernet.encrypt(token.encode()).decode())
    b.STORE.audit(uid, "newbot", bot_id)
    ok = await b.start_child(bot_id)
    import sarfix_commands as cmds
    await cmds.sync_chat(ctx.application, 0, uid)
    await show(update, tx.t("bots.created" if ok else "bots.created_off",
                                                         name=me.username, number=bot_id),
               [[Btn(tx.t("btn.manage_bot"), callback_data=f"mb:v:{bot_id}")]])


async def toggle(update, ctx, row):
    bot_id, uid = row["id"], row["owner_id"]
    if row["banned"]:
        return await update.callback_query.answer(tx.t("bots.banned")[:200], show_alert=True)
    b.STORE.set_bot(bot_id, uid, "active", 0 if row["active"] else 1)
    if not row["active"]:
        await b.start_child(bot_id)
    await show(update, *bot_view(b.STORE.bot(bot_id), b.tenant(ctx)))
    if row["active"]:
        # ربات نمی‌تواند از داخل هندلر خودش متوقف شود
        asyncio.create_task(b.stop_child(bot_id))


def confirm_delete(row):
    bot_id = row["id"]
    impact = b.STORE.bot_impact(bot_id)
    return tx.t("bots.delete_confirm", name=row["username"], users=impact["users"], subs=impact["subs"],
                balance=b.money(impact["balance"]),
                earnings=b.money(b.STORE.balance(bot_id, row["owner_id"], "earnings"))), \
        [[Btn(tx.t("btn.yes_delete"), callback_data=f"mb:delok:{bot_id}")],
         [Btn(tx.t("btn.cancel_input"), callback_data=f"mb:v:{bot_id}")]]


async def delete(update, ctx, row):
    import sarfix_commands as cmds
    import sarfix_downloads as downloads
    bot_id, uid = row["id"], row["owner_id"]
    b.STORE.delete_bot(bot_id, uid)
    for job in b.STORE.q("SELECT id FROM jobs WHERE bot_id = ? AND status = 'running'", bot_id):
        await downloads.cancel(job["id"])
    await b.stop_child(bot_id)
    await cmds.sync_chat(ctx.application, 0, uid)
    text, buttons = list_view(uid)
    await show(update, tx.t("bots.deleted", name=row["username"]) + "\n\n" + text, buttons)


@b.handler
async def on_button(update, ctx):
    """mb:list | mb:new | mb:<کار>:<ربات>[:<پلن>]"""
    q, uid, tenant = update.callback_query, update.effective_user.id, b.tenant(ctx)
    parts = q.data.split(":")
    action = "t" if parts[0] == "tog" else parts[1]  # tog: دکمه‌ی کارت‌های قدیمی
    if action in ("list", "new"):
        if tenant:
            return await q.answer()
        if action == "new":
            return await show(update, *prompt(ctx, ("bot_token",), tx.t("bots.guide"), "mb:list"))
        return await show(update, *list_view(uid))
    bot_id = int(parts[1 if parts[0] == "tog" else 2])
    if tenant not in (0, bot_id):
        return await q.answer()
    row, view = b.STORE.own_bot(bot_id, uid), f"mb:v:{bot_id}"
    if action == "v":
        return await show(update, *bot_view(row, tenant))
    if action == "t":
        return await toggle(update, ctx, row)
    if action == "name":
        return await show(update, *prompt(ctx, ("bot_name", bot_id), tx.t("bots.ask_name", name=row["username"]), view))
    if action == "wel":
        reset = [[Btn(tx.t("btn.welcome_default"), callback_data=f"mb:weld:{bot_id}")]] if row["welcome"] else []
        return await show(update, *prompt(ctx, ("bot_welcome", bot_id), tx.t("bots.ask_welcome"), view, reset))
    if action == "weld":
        b.STORE.set_bot(bot_id, uid, "welcome", None)
        return await show(update, tx.t("bots.welcome_saved"), [[Btn(tx.t("btn.back"), callback_data=view)]])
    if action == "price":
        buttons = [[Btn(tx.t("btn.plan_row", title=p["title"], days=p["days"],
                             price=b.money(b.STORE.price_for(bot_id, p))), callback_data=f"mb:pp:{bot_id}:{p['id']}")]
                   for p in b.STORE.sellable_plans()]
        return await show(update, tx.t("bots.price_list" if buttons else "wallet.no_plans"),
                          buttons + [[Btn(tx.t("btn.back"), callback_data=view)]])
    if action == "pp":
        plan = b.STORE.plan(int(parts[3]))
        if not plan or plan["price"] is None:
            raise core.UserError("این پلن هنوز قیمت پایه ندارد.")
        text = tx.t("bots.ask_price", title=plan["title"], price=b.money(plan["price"]))
        return await show(update, *prompt(ctx, ("bot_price", bot_id, plan["id"]), text, f"mb:price:{bot_id}"))
    if tenant:
        return await q.answer()
    if action == "del":
        return await show(update, *confirm_delete(row))
    if action == "delok":
        return await delete(update, ctx, row)
    await q.answer()


async def on_input(update, ctx, ask):
    """متن‌های منتظر (از on_text). خطا = همان سؤال باز می‌ماند."""
    uid, tenant, message = update.effective_user.id, b.tenant(ctx), update.message
    try:
        if ask[0] == "bot_token":
            return None if tenant else await create(update, ctx, message.text)
        bot_id = ask[1]
        if tenant not in (0, bot_id):
            return None
        b.STORE.own_bot(bot_id, uid)
        text = message.text.strip()
        if ask[0] == "bot_welcome":
            b.STORE.set_bot(bot_id, uid, "welcome", formatting.capture(message.text, message.entities)[:1000])
            done = "bots.welcome_saved"
        elif ask[0] == "bot_name":
            await rename(bot_id, text)
            done = "bots.name_saved"
        else:
            import sarfix_finance as finance
            b.STORE.set_bot_price(bot_id, uid, b.STORE.plan(ask[2])["code"], finance.number(text))
            done = "bots.price_saved"
        await show(update, tx.t(done), [[Btn(tx.t("btn.back"), callback_data=f"mb:v:{bot_id}")]])
    except core.UserError:
        ctx.user_data.setdefault("ask", ask)
        raise


async def rename(bot_id, name):
    child = b.CHILDREN.get(bot_id)
    if not child or not name.strip():
        raise core.UserError("ربات خاموش است یا نام خالی است.")
    try:
        await child.bot.set_my_name(name.strip()[:64])
    except TelegramError:
        raise core.UserError("تلگرام تغییر نام را نپذیرفت؛ کمی بعد دوباره امتحان کن.") from None
