# -*- coding: utf-8 -*-
"""SARFIX — پیام‌ها و گفت‌وگوهای مرحله‌ای که مالک در مراحل مختلف می‌سازد.

هر مرحله فهرستی از قدم‌ها دارد: «پیام» (با دکمه‌ی ادامه) یا «سؤال» (منتظر جواب کاربر). جواب‌ها در پایان
برای مالک فرستاده می‌شوند. تعریف‌ها در ui_texts می‌مانند (flow:<مرحله>)، پس در پشتیبان هم هستند."""
import json

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup

import sarfix_bots as b
import sarfix_format as formatting
import sarfix_texts as tx

STAGES = {"first_start": "اولین ورود کاربر", "after_phone": "پس از تأیید شماره", "every_start": "هر بار /start",
          "after_link": "پس از دریافت لینک دانلود", "after_purchase": "پس از خرید پلن",
          "after_topup": "پس از تأیید شارژ کیف پول"}
MAX_STEPS = 10


def load(stage):
    raw = b.STORE.ui_text(f"flow:{stage}")
    return json.loads(raw) if raw else {"on": True, "steps": []}


def save(actor, stage, data):
    b.STORE.set_ui_text(f"flow:{stage}", json.dumps(data, ensure_ascii=False) if data["steps"] else None, actor)
    b.STORE.audit(actor, "flow", stage)


async def start(stage, bot_id, uid):
    """اگر کاربر وسط سؤال دیگری است، گفت‌وگوی تازه جای آن را نمی‌گیرد."""
    application = b.CHILDREN.get(bot_id)
    data = load(stage)
    if not application or not data["on"] or not data["steps"]:
        return
    user_data = application.user_data[uid]
    if user_data.get("ask", ("flow",))[0] != "flow" and data["steps"][0]["ask"]:
        return
    user_data["flow"] = {"stage": stage, "answers": []}
    await send(bot_id, uid, user_data, stage, 0)


async def send(bot_id, uid, user_data, stage, index):
    data = load(stage)
    if not data["on"] or index >= len(data["steps"]):
        return await finish(bot_id, uid, user_data)
    step, last = data["steps"][index], index == len(data["steps"]) - 1
    buttons = []
    if step["ask"]:
        user_data["ask"] = ("flow", stage, index)
        buttons = [Btn(tx.t("btn.flow_exit"), callback_data="fl:x:0")]
    elif not last:
        buttons = [Btn(tx.t("btn.flow_next"), callback_data=f"fl:{stage}:{index + 1}")]
    await b.notify(bot_id, uid, step["text"], reply_markup=InlineKeyboardMarkup([buttons]) if buttons else None)
    if last and not step["ask"]:
        await finish(bot_id, uid, user_data)


async def finish(bot_id, uid, user_data):
    flow = user_data.pop("flow", None)
    if not flow or not flow["answers"]:
        return
    lines = [f"📝 پاسخ‌های کاربر {uid} (ربات {bot_id}) — {STAGES[flow['stage']]}"]
    lines += [f"❔ {question}\n↪️ {answer}" for question, answer in flow["answers"]]
    await b.notify(0, b.config.OWNER_ID, "\n\n".join(lines)[:4000])


async def answer(update, ctx, ask):
    """پیام متنی کاربر، جوابِ سؤالِ باز."""
    _, stage, index = ask
    steps = load(stage)["steps"]
    flow = ctx.user_data.get("flow")
    if not flow or flow["stage"] != stage or index >= len(steps):
        return
    flow["answers"].append((formatting.plain(steps[index]["text"])[:200], update.message.text[:500]))
    await send(b.tenant(ctx), update.effective_user.id, ctx.user_data, stage, index + 1)


@b.handler
async def on_button(update, ctx):
    q = update.callback_query
    _, stage, index = q.data.split(":")
    await q.answer()
    await q.edit_message_reply_markup(None)  # دکمه‌ی همان قدم دوباره زده نمی‌شود
    if stage == "x":
        return ctx.user_data.pop("flow", None)
    if stage in STAGES:
        uid = update.effective_user.id
        ctx.user_data.setdefault("flow", {"stage": stage, "answers": []})
        await send(b.tenant(ctx), uid, ctx.user_data, stage, int(index))
