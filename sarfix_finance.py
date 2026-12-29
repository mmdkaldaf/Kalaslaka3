# -*- coding: utf-8 -*-
"""SARFIX — صفحه‌های مالی: خرید با تأیید، کیف پول کاربر (w:) و پنل مالی مدیر (fin:).
قواعد پول در sarfix_platform است. داده‌ی Callback قابل اعتماد نیست: مالکیت و مجوز هر بار بررسی می‌شود.
ورودی متنی (مبلغ و …) در ctx.user_data["ask"] نگه داشته می‌شود و با Restart از بین می‌رود."""
import logging, re, secrets, time
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
from telegram.error import TelegramError

import sarfix_bots as b
import sarfix_core as core
import sarfix_texts as tx
import sarfix_users as users

log = logging.getLogger("sarfix.finance")
PAGE = 8
DAY = 86400
RECEIPT_WINDOW = DAY  # عکسِ کاربری که فاکتور باز دارد تا این مدت رسید حساب می‌شود
show, date = users.show, users.date
KINDS = {"topup": "افزایش کیف پول", "purchase": "خرید اشتراک", "refund": "بازپرداخت", "adjust": "اصلاح حساب",
         "markup": "درآمد فروش ربات", "gift": "کد هدیه", "withdraw": "برداشت", "withdraw_rejected": "برگشت برداشت"}
STATUS = {"pending": "در انتظار", "approved": "تأیید شد", "rejected": "رد شد", "cancelled": "لغو شد",
          "waiting": "منتظر پرداخت", "expired": "منقضی شد",
          "paid": "پرداخت شد", "refunded": "بازپرداخت شد", "active": "فعال"}
# مجوز لازم هر صفحه‌ی مدیر
NEEDS = {"pc": "plans.manage", **{a: "finance.view" for a in ("tq", "t", "tr", "wq", "w", "sales", "p", "report", "ux")},
         **{a: "finance.approve" for a in ("tc", "ty", "wc", "wy", "adj", "adjy")},
         **{a: "finance.refund" for a in ("rf", "rfy")},
         **{a: "plans.manage" for a in ("plans", "pl", "pf", "pact", "pdel", "pdely", "pnew",
                                        "s", "sx", "sc", "scy")}}
# فیلدهای قابل ویرایش پلن: نام فیلد دیتابیس، عنوان، ضریب واحد
FIELDS = {"title": ("title", "عنوان", 1), "desc": ("description", "توضیح", 1),
          "price": ("price", "قیمت", 1), "days": ("days", "مدت (روز)", 1),
          "gb": ("volume_bytes", "حجم (گیگابایت)", 1024 ** 3), "count": ("max_downloads", "تعداد دانلود", 1),
          "file": ("max_file_bytes", "سقف هر فایل (مگابایت)", 1024 ** 2),
          "conc": ("concurrency", "دانلود هم‌زمان", 1), "sort": ("sort", "ترتیب نمایش", 1)}
# (توضیح، مثال، قابل خالی‌کردن)
FIELD_HELP = {
    "title": ("نامی که کاربر می‌بیند.", "پلن طلایی", False),
    "desc": ("توضیح کوتاه زیر نام پلن هنگام خرید.", "مناسب استفاده‌ی روزانه", True),
    "price": ("قیمت فروش. بدون قیمت، پلن فروخته نمی‌شود.", "100000", True),
    "days": ("اعتبار اشتراک از روز خرید.", "30", True),
    "gb": ("حجم کل دانلود در مدت اشتراک.", "20", True),
    "count": ("سقف تعداد دانلود؛ خالی یعنی نامحدود.", "100", True),
    "file": ("بزرگ‌ترین فایلی که با این پلن دانلود می‌شود؛ خالی یعنی سقف عمومی.", "400", True),
    "conc": ("چند دانلود هم‌زمان.", "2", False),
    "sort": ("عدد کوچک‌تر بالاتر نشان داده می‌شود.", "1", False),
}


def number(text):
    """عدد صحیح؛ رقم فارسی و جداکننده‌ی هزارگان پذیرفته می‌شود."""
    text = re.sub(r"[,٬\s]", "", text or "")
    if not re.fullmatch(r"-?\d{1,13}", text):
        raise core.UserError("یک عدد صحیح بفرست.")
    return int(text)


def back(data, title=None):
    return [Btn(title or "↩️ بازگشت", callback_data=data)]


def nav(prefix, page, total):
    row = []
    if page > 0:
        row.append(Btn(tx.t("btn.newer"), callback_data=f"{prefix}:{page - 1}"))
    if (page + 1) * PAGE < total:
        row.append(Btn(tx.t("btn.older"), callback_data=f"{prefix}:{page + 1}"))
    return [row] if row else []


def ledger_lines(rows):
    return [f"{date(r['created_at'])} · {r['amount']:+,} · {KINDS.get(r['kind'], 'پورسانت' if r['kind'].startswith('referral') else r['kind'])}"
            + (" (درآمد)" if r["account"] == "earnings" else "") + f" · #{r['id']}" for r in rows]


async def ask(update, ctx, state, text, cancel, extra=()):
    ctx.user_data["ask"] = state
    title = "✖️ انصراف" if cancel.startswith(("fin:", "p:", "adm:", "gr:", "ta:", "bc:")) else tx.t("btn.cancel_input")
    await show(update, text, [*extra, back(cancel, title)])


# ---------------- خرید با تأیید ----------------
def confirm_view(bot_id, uid, plan_id, code=None):
    plan = b.STORE.plan(plan_id)
    if not plan or plan_id not in [p["id"] for p in b.STORE.sellable_plans()]:
        raise core.UserError("این پلن فروخته نمی‌شود.")
    price = b.STORE.quote(bot_id, plan, code, uid)
    text = tx.t("wallet.confirm", title=plan["title"], description=plan["description"] or "",
                size=core.human_bytes(plan["volume_bytes"]), days=plan["days"], price=b.money(price),
                code=f" (کد {code})" if code else "", balance=b.money(b.STORE.balance(bot_id, uid)))
    buttons = [[Btn(tx.t("btn.pay"), callback_data=f"pay:{plan_id}:{price}:{code or ''}:{secrets.token_hex(4)}")]]
    if not code:
        buttons.append([Btn(tx.t("btn.discount"), callback_data=f"code:{plan_id}")])
    if b.STORE.balance(bot_id, uid) < price:
        buttons.append(back("w:home", tx.t("btn.wallet")))
    return "\n".join(x for x in text.split("\n") if x), buttons + [back("plans", tx.t("btn.back"))]


@b.handler
async def on_purchase(update, ctx):
    q = update.callback_query
    action, *args = q.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    try:
        plan_id = int(args[0])
        if action == "buy":
            return await show(update, *confirm_view(bot_id, uid, plan_id))
        if action == "code":
            return await ask(update, ctx, ("code", plan_id), tx.t("wallet.ask_code"), f"buy:{plan_id}")
        # کلید یکتا = همان صفحه‌ی تأیید؛ دو بار زدن دکمه دو بار پول کم نمی‌کند
        pid = b.STORE.buy(bot_id, uid, plan_id, f"btn:{bot_id}:{uid}:{args[3]}",
                    code=args[2] or None, expected=int(args[1]))
    except core.UserError:
        await q.answer()
        raise
    await show(update, tx.t("wallet.bought"), [back("w:subs", tx.t("btn.subs")), back("w:home", tx.t("btn.wallet"))])
    import sarfix_notify as notices
    await notices.receipt(pid)


# ---------------- شارژ کیف پول ----------------
INVOICE_MINUTES = 30


def methods():
    """روش‌هایی که تنظیم‌شان کامل است."""
    found = []
    if b.STORE.setting("card_number") and b.STORE.setting("card_holder"):
        found.append("card")
    if b.STORE.setting("payment_info"):
        found.append("other")
    return found


def topup_amount(text):
    amount = number(text)
    low, high = int(b.STORE.setting("min_topup") or 0), int(b.STORE.setting("max_topup") or 0)
    if amount <= 0:
        raise core.UserError("مبلغ نامعتبر")
    if amount < low or (high and amount > high):
        raise core.UserError(f"مبلغ خارج از بازه است.{limits_text()}")
    return amount


def limits_text():
    low, high = int(b.STORE.setting("min_topup") or 0), int(b.STORE.setting("max_topup") or 0)
    return (f"\nحداقل: {b.money(low)}" if low else "") + (f"\nحداکثر: {b.money(high)}" if high else "")


def methods_view(amount):
    buttons = [[Btn(tx.t(f"btn.method_{m}"), callback_data=f"w:m:{m}:{amount}")] for m in methods()]
    return tx.t("wallet.method", amount=b.money(amount)), buttons + [back("w:top", tx.t("btn.back"))]


async def start_topup(update, ctx, amount=None):
    """صفحه‌ی مبلغ (یا اگر مبلغ داده شده، انتخاب روش)."""
    if not methods():
        raise core.UserError(tx.t("wallet.no_topup"))
    if amount is not None:
        return await show(update, *methods_view(topup_amount(amount)))
    await ask(update, ctx, ("top",), tx.t("wallet.ask_amount", range=limits_text()), "w:home")


def invoice_view(r):
    deadline = core.jalali_time(r["expires_at"]).split()[1]
    values = dict(number=r["id"], amount=b.money(r["amount"]), deadline=deadline,
                  rules=b.STORE.setting("payment_rules"))
    if r["method"] == "card":
        text = tx.t("wallet.invoice_card", card=b.STORE.setting("card_number"),
                    holder=b.STORE.setting("card_holder"), **values)
    else:
        text = tx.t("wallet.invoice_other", info=b.STORE.setting("payment_info"), **values)
    return text, [[Btn(tx.t("btn.paid"), callback_data=f"w:paid:{r['id']}")],
                  [Btn(tx.t("wallet.cancel_topup", number=r["id"]), callback_data=f"w:cx:{r['id']}")],
                  back("w:home", tx.t("btn.back"))]


def is_image(message):
    doc = message.document
    return bool(message.photo or (doc and ((doc.mime_type or "").startswith("image/")
                or (doc.file_name or "").lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic")))))


def receipt_target(message, bot_id, uid, ask):
    """شماره‌ی فاکتوری که این فایل رسیدِ آن است، یا None (= تبدیل فایل به لینک).
    انتظارِ رسید در حافظه است و با Restart یا زدن دکمه‌ی دیگر پاک می‌شود؛ برای تصویر از دیتابیس هم نگاه می‌کنیم."""
    b.STORE.expire_invoices()
    waiting = "SELECT id FROM topups WHERE bot_id = ? AND user_id = ? AND status = 'waiting' "
    if ask and ask[0] == "receipt" and b.STORE.one(waiting + "AND id = ?", bot_id, uid, ask[1]):
        return ask[1]
    if not is_image(message):
        return None
    row = b.STORE.one(waiting + "AND created_at > ? ORDER BY paid_at DESC, id DESC",
                      bot_id, uid, int(time.time()) - RECEIPT_WINDOW)
    return row["id"] if row else None


async def receive_receipt(update, ctx, topup_id):
    """متن کد پیگیری، عکس یا فایل رسید."""
    import sarfix_support as support
    msg = update.message
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    media, note = None, msg.text or msg.caption or ""
    if not msg.text:
        found = support.media_of(msg)  # سقف حجم همان پیوست تیکت
        if not found or found[0] == "video":
            raise core.UserError("رسید باید عکس، فایل یا کد پیگیری باشد.")
        item = msg.photo[-1] if msg.photo else msg.document
        media = (*found, item.file_unique_id)
    elif len(note.strip()) < 4:
        raise core.UserError("رسید باید عکس، فایل یا کد پیگیری باشد.")
    b.STORE.invoice_paid(topup_id, bot_id, uid)  # فرستادن رسید همان «پرداخت کردم» است
    b.STORE.submit_receipt(topup_id, bot_id, uid, note, media)
    ctx.user_data.pop("ask", None)
    if msg.media_group_id:
        ctx.user_data["receipt_group"] = msg.media_group_id
    await show(update, tx.t("wallet.topup_sent", number=topup_id),
               [back("w:pays", tx.t("btn.pays")), back("w:home", tx.t("btn.wallet"))])
    await announce_receipt(topup_id)


def receipt_caption(r):
    u = b.STORE.user(r["bot_id"], r["user_id"])
    lines = [f"💳 رسید شارژ #{r['id']}", f"مبلغ: {b.money(r['amount'])}",
             f"کاربر: {(u and u['first_name']) or '—'}" + (f" (@{u['username']})" if u and u["username"] else ""),
             f"شناسه: {r['user_id']}"]
    if u and u["phone"]:
        lines.append(f"تلفن: {u['phone']}")
    if r["bot_id"]:
        lines.append(f"ربات: @{b.STORE.bot(r['bot_id'])['username']}")
    if r["note"]:
        lines.append(f"کد پیگیری / توضیح: {r['note']}")
    return "\n".join(lines)


async def deliver_receipt(bot, chat_id, r, **kwargs):
    """عکس یا فایل رسید با مشخصات؛ رسید متنی فقط پیام است."""
    import sarfix_support as support
    if not r["receipt_file"]:
        return await bot.send_message(chat_id, receipt_caption(r), **kwargs)
    await support.send_file(bot, chat_id, {"file_bot": r["bot_id"], "file_id": r["receipt_file"],
                                           "media_type": r["receipt_type"]}, caption=receipt_caption(r), **kwargs)


async def announce_receipt(topup_id):
    """رسید تازه برای مالک و مدیران مالی. شکست ارسال لاگ و ثبت می‌شود و درخواست در فهرست می‌ماند."""
    r = b.STORE.one("SELECT * FROM topups WHERE id = ?", topup_id)
    application = b.CHILDREN.get(0)
    if not application:
        return log.error("receipt #%s not sent: mother bot is not running", topup_id)
    for admin in b.staff_with("finance.approve"):
        try:
            await deliver_receipt(application.bot, admin, r, reply_markup=decision_buttons(topup_id))
        except (TelegramError, core.UserError) as e:
            code = b.record_error(e, "ارسال رسید به مدیر")
            log.error("receipt #%s not delivered to %s (%s): %s: %s", topup_id, admin, code, type(e).__name__, e)
            await b.notify(0, admin, f"⚠️ رسید #{topup_id} ارسال نشد (کد {code}).\n{receipt_caption(r)}\n"
                                     "پنل ← 💳 مالی ← 📥 واریزها", reply_markup=decision_buttons(topup_id))


def decision_buttons(tid):
    return Markup([[Btn("✅ تأیید", callback_data=f"rc:ok:{tid}"), Btn("❌ رد", callback_data=f"rc:no:{tid}")]])


def reject_buttons(tid):
    return Markup([[Btn("رد بدون دلیل", callback_data=f"rc:nr:{tid}"),
                    Btn("✏️ رد با دلیل", callback_data=f"rc:why:{tid}")],
                   [Btn("↩️ انصراف", callback_data=f"rc:back:{tid}")]])


async def mark_reviewed(bot, chat_id, message_id, media, tid):
    """زیر رسید نتیجه نوشته و دکمه‌ها برداشته می‌شوند."""
    r = b.STORE.one("SELECT * FROM topups WHERE id = ?", tid)
    text = f"{receipt_caption(r)}\n\n{STATUS[r['status']]}" + (f" توسط {r['decided_by']}" if r["decided_by"] else "")
    edit = bot.edit_message_caption if media else bot.edit_message_text
    try:
        await edit(**{"caption" if media else "text": text}, chat_id=chat_id, message_id=message_id)
    except TelegramError as e:
        log.warning("receipt #%s message not updated: %s", tid, type(e).__name__)


@b.need("finance.approve")
async def on_receipt_decision(update, ctx):
    """دکمه‌های زیر رسید: rc:ok | no | nr | why | back | stop."""
    q = update.callback_query
    _, action, tid = q.data.split(":")
    tid, actor = int(tid), update.effective_user.id
    if action == "stop":  # انتظارِ دلیل را خود handler پاک کرده است
        await q.answer("انصراف داده شد؛ رسید هنوز در انتظار است.")
        return await q.edit_message_text(f"رسید #{tid} هنوز در انتظار است.", reply_markup=decision_buttons(tid))
    r = b.STORE.one("SELECT * FROM topups WHERE id = ?", tid)
    if not r:
        return await q.answer("درخواست پیدا نشد.", show_alert=True)
    where = (q.message.chat.id, q.message.message_id, bool(q.message.photo or q.message.document), tid)
    if r["status"] != "pending":
        await q.answer(f"این رسید قبلاً بررسی شده: {STATUS[r['status']]}", show_alert=True)
        return await mark_reviewed(ctx.bot, *where)
    if action in ("no", "back"):
        await q.answer()
        return await q.edit_message_reply_markup((reject_buttons if action == "no" else decision_buttons)(tid))
    try:
        b.not_own_money(actor, r["user_id"])
        if action == "why":
            ctx.user_data["ask"] = ("rreason", tid, *where[:3])
            await q.answer()
            return await q.message.reply_text(f"دلیل رد رسید #{tid} را بنویس؛ برای کاربر فرستاده می‌شود.",
                                              reply_markup=Markup([[Btn("✖️ انصراف", callback_data=f"rc:stop:{tid}")]]))
        await decide(actor, "topups", tid, action == "ok")
    except core.UserError as e:
        return await q.answer(str(e)[:200], show_alert=True)
    await q.answer("تأیید شد و کیف پول شارژ شد." if action == "ok" else "رد شد.")
    await mark_reviewed(ctx.bot, *where)


async def send_receipt(update, ctx, rid):
    r = b.STORE.one("SELECT * FROM topups WHERE id = ?", rid)
    if not r or not r["receipt_file"]:
        raise core.UserError("رسید پیدا نشد.")
    pending = r["status"] == "pending" and b.can(update.effective_user.id, "finance.approve")
    await deliver_receipt(ctx.bot, update.effective_chat.id, r,
                          reply_markup=decision_buttons(rid) if pending else None)


# ---------------- کیف پول کاربر ----------------
def wallet_view(bot_id, uid):
    ready = methods()
    extra = tx.t("wallet.how_to_pay", info=b.STORE.setting("payment_info")) if ready else "\n" + tx.t("wallet.no_topup")
    text = tx.t("wallet.home", balance=b.money(b.STORE.balance(bot_id, uid)),
                earnings=b.money(b.STORE.balance(bot_id, uid, "earnings")), extra=extra)
    calls = {"btn.topup": "w:top", "btn.tx": "w:tx:0", "btn.pays": "w:pays", "btn.subs": "w:subs",
             "btn.plans": "plans", "btn.withdraw": "w:wd", "btn.gift": "g:gift"}
    if not ready:
        del calls["btn.topup"]
    return text, tx.arrange("wallet", {k: Btn(tx.t(k), callback_data=data) for k, data in calls.items()})


def payments_view(bot_id, uid):
    b.STORE.expire_invoices()
    rows = b.STORE.q("SELECT * FROM topups WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 8", bot_id, uid)
    lines = [f"#{r['id']} · {b.money(r['amount'])} · {STATUS[r['status']]} · {date(r['created_at'])}" for r in rows]
    buttons = [[Btn(tx.t("wallet.cancel_topup", number=r["id"]), callback_data=f"w:cx:{r['id']}")]
               for r in rows if r["status"] in ("pending", "waiting")]
    buttons = [[Btn(tx.t("btn.send_receipt", number=r["id"]), callback_data=f"w:paid:{r['id']}")]
               for r in rows if r["status"] == "waiting"] + buttons
    return (tx.t("wallet.pays", lines="\n".join(lines) or tx.t("wallet.none")),
            buttons + [back("w:home", tx.t("btn.back"))])


def subs_view(bot_id, uid):
    rows = b.STORE.q("SELECT s.*, p.title FROM subscriptions s JOIN plans p ON p.id = s.plan_id "
                     "WHERE s.bot_id = ? AND s.user_id = ? ORDER BY s.id DESC LIMIT 8", bot_id, uid)
    sellable = {p["id"]: p for p in b.STORE.sellable_plans()}
    lines, renew = [], {}
    for s in rows:
        state = "تمام‌شده" if s["status"] == "active" and s["expires_at"] <= time.time() else STATUS.get(s["status"], "لغو شد")
        left = max(0, s["volume_bytes"] - s["used_bytes"] - s["reserved_bytes"])
        lines.append(f"{s['title']} · {state} · تا {date(s['expires_at'])} · باقی‌مانده {core.human_bytes(left)}")
        if s["plan_id"] in sellable:
            renew[s["plan_id"]] = [Btn(tx.t("btn.renew", title=s["title"]), callback_data=f"buy:{s['plan_id']}")]
    return tx.t("wallet.subs", lines="\n".join(lines) or tx.t("wallet.no_subs")), \
        list(renew.values()) + [back("plans", tx.t("btn.plans")), back("w:home", tx.t("btn.back"))]


@b.handler
async def wallet_cmd(update, ctx):
    await show(update, *wallet_view(b.tenant(ctx), update.effective_user.id))


@b.handler
async def on_wallet(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    if action == "top":
        if not methods():
            return await q.answer(tx.t("wallet.no_topup")[:200], show_alert=True)
        return await start_topup(update, ctx)
    if action in ("m", "paid"):
        try:
            if action == "m":
                if args[0] not in methods():
                    raise core.UserError(tx.t("wallet.no_topup"))
                tid = b.STORE.new_invoice(bot_id, uid, topup_amount(args[1]), args[0], INVOICE_MINUTES)
                return await show(update, *invoice_view(b.STORE.invoice(tid, bot_id, uid)))
            tid = int(args[0])
            b.STORE.invoice_paid(tid, bot_id, uid)
        except core.UserError:
            await q.answer()
            raise
        return await ask(update, ctx, ("receipt", tid), tx.t("wallet.ask_receipt", number=tid), "w:pays")
    if action == "wd":
        earned = b.STORE.withdrawable(bot_id, uid)
        if earned <= 0 or earned < int(b.STORE.setting("min_withdraw")):
            rows = b.STORE.q("SELECT * FROM withdrawals WHERE bot_id = ? AND user_id = ? ORDER BY id DESC LIMIT 5",
                             bot_id, uid)
            past = "".join(f"\n#{r['id']} · {b.money(r['amount'])} · {STATUS[r['status']]}" for r in rows)
            return await show(update, tx.t("wallet.not_enough", earnings=b.money(earned), extra=past),
                              [back("w:home", tx.t("btn.back"))])
        return await ask(update, ctx, ("wd",), tx.t("wallet.ask_withdraw", earnings=b.money(earned)), "w:home")
    if action == "cx":
        try:
            b.STORE.cancel_topup(int(args[0]), bot_id, uid)
        except core.UserError:
            await q.answer()
            raise
        view = payments_view(bot_id, uid)
    elif action == "tx":
        page = max(0, int(args[0]))
        rows, total = b.STORE.ledger_page(bot_id, uid, page, PAGE)
        view = (tx.t("wallet.tx", lines="\n".join(ledger_lines(rows)) or tx.t("wallet.none")),
                nav("w:tx", page, total) + [back("w:home", tx.t("btn.back"))])
    else:
        view = {"pays": payments_view, "subs": subs_view}.get(action, wallet_view)(bot_id, uid)
    await show(update, *view)


# ---------------- پنل مالی ----------------
def home_view(actor):
    buttons, lines = [], ["💳 مالی"]
    if b.can(actor, "finance.view"):
        pending = {t: b.STORE.one(f"SELECT COUNT(*) FROM {t} WHERE status = 'pending'")[0]
                   for t in ("topups", "withdrawals")}
        lines.append(f"واریز در انتظار: {pending['topups']} · برداشت در انتظار: {pending['withdrawals']}")
        buttons += [[Btn("📥 واریزها", callback_data="fin:tq:0"), Btn("🏧 برداشت‌ها", callback_data="fin:wq:0")],
                    [Btn("🛍 خریدها", callback_data="fin:sales:0"), Btn("📈 گزارش فروش", callback_data="fin:report")]]
    if b.can(actor, "plans.manage"):
        buttons.append([Btn("💎 پلن‌ها", callback_data="fin:plans")])
    lines.append("کیف پول و اشتراک هر کاربر از پروفایل او در «👥 کاربران» باز می‌شود.")
    return "\n".join(lines), buttons + [back("adm:home")]


def queue_view(table, action, detail, title, page):
    total = b.STORE.one(f"SELECT COUNT(*) FROM {table} WHERE status = 'pending'")[0]
    rows = b.STORE.q(f"SELECT * FROM {table} WHERE status = 'pending' ORDER BY id DESC LIMIT ? OFFSET ?",
                     PAGE, page * PAGE)
    buttons = [[Btn(f"#{r['id']} · {b.money(r['amount'])} · {r['user_id']}", callback_data=f"fin:{detail}:{r['id']}")]
               for r in rows]
    return f"{title} در انتظار: {total}", buttons + nav(f"fin:{action}", page, total) + [back("fin:home")]


def request_view(actor, table, rid, confirm=None):
    """جزئیات واریز یا برداشت؛ confirm = "1"/"0" صفحه‌ی تأیید نهایی است."""
    r = b.STORE.one(f"SELECT * FROM {table} WHERE id = ?", rid)
    if not r:
        raise core.UserError("درخواست پیدا نشد.")
    top = table == "topups"
    d, c, y, q = ("t", "tc", "ty", "tq") if top else ("w", "wc", "wy", "wq")
    text = (f"{'واریز' if top else 'برداشت'} #{rid}\n{b.money(r['amount'])} · ربات {r['bot_id']} · کاربر {r['user_id']}\n"
            f"{'کد پیگیری / توضیح: ' + (r['note'] or '—') if top else 'مقصد: ' + r['destination']}\n"
            f"ثبت: {date(r['created_at'])} · {STATUS[r['status']]}")
    if r["decided_by"]:
        text += f" توسط {r['decided_by']} در {date(r['decided_at'])}"
    buttons = []
    if top and r["method"]:
        text += f"\nروش: {'کارت‌به‌کارت' if r['method'] == 'card' else 'روش دیگر'}"
    if top and r["receipt_file"] and confirm is None:
        buttons.append([Btn("🧾 دیدن رسید", callback_data=f"fin:tr:{rid}")])
    if r["status"] == "pending" and b.can(actor, "finance.approve"):
        if confirm is None:
            buttons += [[Btn("✅ تأیید" if top else "✅ واریز کردم", callback_data=f"fin:{c}:{rid}:1"),
                        Btn("❌ رد", callback_data=f"fin:{c}:{rid}:0")]]
        else:
            text += f"\n\n{'تأیید' if confirm == '1' else 'رد'} نهایی؟"
            buttons = [[Btn("بله", callback_data=f"fin:{y}:{rid}:{confirm}")]]
            if top and confirm == "0":
                buttons.append([Btn("✏️ رد با دلیل", callback_data=f"rc:why:{rid}")])
    return text, buttons + [back(f"fin:{q}:0" if confirm is None else f"fin:{d}:{rid}")]


async def decide(actor, table, rid, approve, reason=""):
    r = b.STORE.one(f"SELECT user_id FROM {table} WHERE id = ?", rid)
    if r:
        b.not_own_money(actor, r["user_id"])
    fn = b.STORE.decide_topup if table == "topups" else b.STORE.decide_withdrawal
    r = fn(rid, approve, actor)
    event = ("topup_ok" if approve else "topup_no") if table == "topups" else "withdraw_done"
    await b.alert(event, r["bot_id"], r["user_id"], f"{'شارژ کیف پول' if table == 'topups' else 'برداشت'} "
                                             f"{b.money(r['amount'])} {'تأیید' if approve else 'رد'} شد."
                                             + (f"\nدلیل: {reason}" if reason else ""))
    if event == "topup_ok":
        import sarfix_flows as flows
        await flows.start("after_topup", r["bot_id"], r["user_id"])
    if reason:
        b.STORE.audit(actor, "topup_reason", f"{rid} {reason}")


def sales_view(page):
    total = b.STORE.one("SELECT COUNT(*) FROM purchases")[0]
    rows = b.STORE.q("SELECT x.*, p.title FROM purchases x JOIN plans p ON p.id = x.plan_id "
                     "ORDER BY x.id DESC LIMIT ? OFFSET ?", PAGE, page * PAGE)
    buttons = [[Btn(f"#{r['id']} · {r['title']} · {b.money(r['price'])} · {STATUS[r['status']]}",
                    callback_data=f"fin:p:{r['id']}")] for r in rows]
    return f"🛍 خریدها: {total}", buttons + nav("fin:sales", page, total) + [back("fin:home")]


def purchase_view(actor, pid, confirm=False):
    r = b.STORE.one("SELECT x.*, p.title, s.used_bytes, s.volume_bytes, s.downloads, s.expires_at "
                    "FROM purchases x JOIN plans p ON p.id = x.plan_id "
                    "LEFT JOIN subscriptions s ON s.id = x.sub_id WHERE x.id = ?", pid)
    if not r:
        raise core.UserError("خرید پیدا نشد.")
    text = (f"خرید #{pid} · {r['title']}\n{b.money(r['price'])} · ربات {r['bot_id']} · کاربر {r['user_id']}\n"
            f"{date(r['created_at'])} · {STATUS[r['status']]}" + (f" · کد {r['discount_code']}" if r["discount_code"] else "")
            + f"\nمصرف: {core.human_bytes(r['used_bytes'] or 0)} از {core.human_bytes(r['volume_bytes'] or 0)} · "
              f"دانلود: {r['downloads'] or 0}")
    buttons = []
    if r["status"] == "paid" and b.can(actor, "finance.refund"):
        if not confirm:
            buttons = [[Btn("↩️ بازپرداخت", callback_data=f"fin:rf:{pid}")]]
        else:
            text += ("\n\nبازپرداخت کامل است (مصرف کسر نمی‌شود)، اشتراک لغو و پورسانت‌ها برمی‌گردد.")
            short = [e["user_id"] for e in b.STORE.q(
                "SELECT bot_id, user_id, SUM(amount) a FROM ledger WHERE ref = ? AND account = 'earnings' "
                "GROUP BY bot_id, user_id", f"purchase:{pid}")
                if b.STORE.balance(e["bot_id"], e["user_id"], "earnings") < e["a"]]
            if short:
                text += f"\n⚠️ پورسانت قبلاً برداشت شده؛ درآمد این کاربران منفی می‌شود: {', '.join(map(str, short))}"
            buttons = [[Btn("بله، بازپرداخت شود", callback_data=f"fin:rfy:{pid}")]]
    return text, buttons + [back(f"fin:p:{pid}" if confirm else "fin:sales:0")]


def report_view():
    offset = b.CFG.tz_min * 60
    now = int(time.time())
    today = (now + offset) // DAY * DAY - offset
    lines = ["📈 فروش از کیف پول (بازپرداخت در روز خودش کم می‌شود)"]
    for title, start, end in (("امروز", today, now + 1), ("دیروز", today - DAY, today),
                              ("۷ روز", today - 6 * DAY, now + 1), ("۳۰ روز", today - 29 * DAY, now + 1),
                              ("۳۶۵ روز", today - 364 * DAY, now + 1)):
        n, sold, rn, refunded = b.STORE.sales_between(start, end)
        lines.append(f"{title}: {n} فروش {b.money(sold)} · {rn} بازپرداخت {b.money(refunded)} · خالص {b.money(sold - refunded)}")
    unknown = b.STORE.one("SELECT COUNT(*) FROM purchases WHERE status = 'refunded' AND refunded_at IS NULL")[0]
    if unknown:
        lines.append(f"بازپرداخت قدیمی بدون تاریخ (در اعداد بالا نیست): {unknown}")
    lines.append("هزینه‌ی سرور و سود: اطلاعات موجود نیست.")
    return "\n".join(lines), [back("fin:home")]


def plans_view():
    rows = b.STORE.q("SELECT * FROM plans WHERE deleted = 0 ORDER BY sort, id")
    buttons = [[Btn(f"{'🟢' if p['active'] else '⚪️'} {p['title']} ({p['code']})", callback_data=f"fin:pl:{p['id']}")]
               for p in rows]
    return "💎 پلن‌ها (⚪️ = غیرفعال)", buttons + [[Btn("➕ پلن تازه", callback_data="fin:pnew")], back("fin:home")]


def live_plan(plan_id):
    p = b.STORE.plan(int(plan_id))
    if not p or p["deleted"]:
        raise core.UserError("پلن پیدا نشد.")
    return p


def plan_view(plan_id):
    p = live_plan(plan_id)
    stats = b.STORE.one("SELECT COUNT(*) c, COALESCE(SUM(price),0) s FROM purchases WHERE plan_id = ? "
                        "AND status = 'paid'", p["id"])
    holders = b.STORE.one("SELECT COUNT(DISTINCT bot_id || ':' || user_id) FROM subscriptions WHERE plan_id = ? "
                          "AND status = 'active' AND expires_at > ?", p["id"], int(time.time()))[0]
    lines = [f"💎 {p['title']} ({p['code']}) — {'فعال' if p['active'] else 'غیرفعال'}"]
    for field, title, unit in FIELDS.values():
        value = p[field]
        lines.append(f"{title}: {'—' if value is None else f'{value / unit:g}' if unit > 1 else value}")
    lines.append(f"فروش: {stats['c']} · {b.money(stats['s'])}\nکاربران فعال: {holders}")
    if p["code"] != "free" and p["id"] not in [x["id"] for x in b.STORE.sellable_plans()]:
        lines.append("برای فروش: فعال، با قیمت، مدت و حجم.")
    buttons = [Btn(f"✏️ {title}", callback_data=f"fin:pf:{p['id']}:{key}") for key, (_, title, _) in FIELDS.items()]
    buttons = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if p["code"] != "free":
        buttons.append([Btn("غیرفعال‌کردن" if p["active"] else "فعال‌کردن",
                            callback_data=f"fin:pact:{p['id']}:{int(not p['active'])}"),
                        Btn("🗑 حذف", callback_data=f"fin:pdel:{p['id']}")])
    return "\n".join(lines), buttons + [back("fin:plans")]


def user_view(actor, bot_id, uid):
    if not b.STORE.user(bot_id, uid):
        raise core.UserError("چنین کاربری ثبت نشده است.")
    lines, buttons = [f"کاربر {uid} · ربات {bot_id}"], []
    if b.can(actor, "finance.view"):
        lines.append(f"کیف پول: {b.money(b.STORE.balance(bot_id, uid))} · درآمد: "
                     f"{b.money(b.STORE.balance(bot_id, uid, 'earnings'))}")
        buttons.append([Btn("🧾 تراکنش‌ها", callback_data=f"fin:ux:{bot_id}:{uid}:0")])
    if b.can(actor, "finance.approve"):
        buttons.append([Btn("± اصلاح کیف پول", callback_data=f"fin:adj:{bot_id}:{uid}")])
    for s in b.STORE.active_subs(bot_id, uid):
        lines.append(f"اشتراک #{s['id']}: {s['title']} تا {date(s['expires_at'])}")
        if b.can(actor, "plans.manage"):
            buttons.append([Btn(f"⚙️ اشتراک #{s['id']}", callback_data=f"fin:s:{s['id']}")])
    return "\n".join(lines), buttons + [back(f"adm:u:{bot_id}:{uid}")]


def sub_view(sid, confirm=False):
    s = b.STORE.one("SELECT s.*, p.title FROM subscriptions s JOIN plans p ON p.id = s.plan_id WHERE s.id = ?", sid)
    if not s:
        raise core.UserError("اشتراک پیدا نشد.")
    text = (f"اشتراک #{sid} · {s['title']}\nکاربر {s['user_id']} · ربات {s['bot_id']}\n"
            f"{STATUS.get(s['status'], 'لغو شد')} · تا {date(s['expires_at'])} · مصرف {core.human_bytes(s['used_bytes'])}")
    buttons = []
    if s["status"] == "active":
        if confirm:
            text += "\n\nلغو بدون برگشت پول است (برای برگشت پول از بازپرداخت خرید استفاده کن)."
            buttons = [[Btn("بله، لغو شود", callback_data=f"fin:scy:{sid}")]]
        else:
            buttons = [[Btn("+۷ روز", callback_data=f"fin:sx:{sid}:7"), Btn("+۳۰ روز", callback_data=f"fin:sx:{sid}:30")],
                       [Btn("➕➖ حجم", callback_data=f"p:q:{sid}"), Btn("🔄 تغییر پلن", callback_data=f"p:cpl:{sid}")],
                       [Btn("لغو اشتراک", callback_data=f"fin:sc:{sid}")]]
    return text, buttons + [back(f"fin:s:{sid}" if confirm else f"fin:u:{s['bot_id']}:{s['user_id']}")]


@b.need()
async def on_finance(update, ctx):
    q = update.callback_query
    _, action, *args = q.data.split(":")
    actor = update.effective_user.id
    seeing = b.can(actor, "finance.view") or b.can(actor, "plans.manage")
    if not (seeing if action in ("home", "u") else action in NEEDS and b.can(actor, NEEDS[action])):
        return await q.answer("مجوز این کار را نداری.", show_alert=True)
    ints = [int(x) for x in args if x.lstrip("-").isdigit()]
    try:
        if action == "tr":
            await send_receipt(update, ctx, ints[0])
            return await q.answer()
        if action == "tq":
            view = queue_view("topups", "tq", "t", "📥 واریز", max(0, ints[0]))
        elif action == "wq":
            view = queue_view("withdrawals", "wq", "w", "🏧 برداشت", max(0, ints[0]))
        elif action in ("t", "tc", "w", "wc"):
            view = request_view(actor, "topups" if action[0] == "t" else "withdrawals", ints[0],
                                args[1] if len(action) == 2 else None)
        elif action in ("ty", "wy"):
            table = "topups" if action == "ty" else "withdrawals"
            await decide(actor, table, ints[0], args[1] == "1")
            view = request_view(actor, table, ints[0])
        elif action == "sales":
            view = sales_view(max(0, ints[0]))
        elif action in ("p", "rf"):
            view = purchase_view(actor, ints[0], action == "rf")
        elif action == "rfy":
            r = b.STORE.one("SELECT user_id FROM purchases WHERE id = ?", ints[0])
            if r:
                b.not_own_money(actor, r["user_id"])
            r = b.STORE.refund(ints[0], actor)
            await b.alert("wallet", r["bot_id"], r["user_id"], f"خرید شما بازپرداخت شد: {b.money(r['price'])}")
            view = purchase_view(actor, ints[0])
        elif action == "report":
            view = report_view()
        elif action == "plans":
            view = plans_view()
        elif action == "pl":
            view = plan_view(ints[0])
        elif action == "pnew":
            return await ask(update, ctx, ("pnew",), "کد (حروف کوچک لاتین و عدد) و عنوان پلن را بفرست.\nمثال: 5g پنج گیگابایت", "fin:plans")
        elif action == "pf":
            p = live_plan(ints[0])
            field, title, unit = FIELDS[args[1]]
            explain, example, optional = FIELD_HELP[args[1]]
            value = p[field]
            current = "خالی" if value is None or value == "" else f"{value / unit:g}" if unit > 1 else value
            extra = ([Btn("🗑 خالی‌کردن", callback_data=f"fin:pc:{p['id']}:{args[1]}")],) \
                if optional and current != "خالی" else ()
            return await ask(update, ctx, ("pf", p["id"], args[1]),
                             f"✏️ {title} · {p['title']}\n{explain}\n\nمقدار فعلی: {current}\nمثال: {example}\n\n"
                             "مقدار تازه را بفرست.", f"fin:pl:{p['id']}", extra)
        elif action == "pc":
            p = live_plan(ints[0])
            field = FIELDS[args[1]][0]
            if not FIELD_HELP[args[1]][2]:
                raise core.UserError("این فیلد مقدار لازم دارد.")
            b.STORE.set_plan(p["code"], field, None)
            b.STORE.audit(actor, "setplan", f"{p['code']} {field}=None")
            view = plan_view(p["id"])
        elif action == "pact":
            p = live_plan(ints[0])
            b.STORE.set_plan(p["code"], "active", ints[1])
            b.STORE.audit(actor, "setplan", f"{p['code']} active={ints[1]}")
            view = plan_view(p["id"])
        elif action == "pdel":
            p = live_plan(ints[0])
            view = (f"پلن «{p['title']}» حذف شود؟ اشتراک‌های خریداری‌شده باقی می‌مانند.",
                    [[Btn("بله، حذف شود", callback_data=f"fin:pdely:{p['id']}")], back(f"fin:pl:{p['id']}")])
        elif action == "pdely":
            b.STORE.delete_plan(live_plan(ints[0])["code"], actor)
            view = plans_view()
        elif action == "u":
            view = user_view(actor, ints[0], ints[1])
        elif action == "ux":
            rows, total = b.STORE.ledger_page(ints[0], ints[1], max(0, ints[2]), PAGE)
            lines = [line + (f" · {r['note']}" if r["note"] else "") for line, r in zip(ledger_lines(rows), rows)]
            view = (f"🧾 تراکنش‌های {ints[1]}\n" + ("\n".join(lines) or "موردی نیست."),
                    nav(f"fin:ux:{ints[0]}:{ints[1]}", ints[2], total) + [back(f"fin:u:{ints[0]}:{ints[1]}")])
        elif action == "adj":
            return await ask(update, ctx, ("adj", ints[0], ints[1]),
                             "مبلغ و دلیل را بفرست؛ منفی یعنی کسر. مثال: -5000 واریز اشتباه",
                             f"fin:u:{ints[0]}:{ints[1]}")
        elif action == "adjy":
            pending = ctx.user_data.pop("adjust", None)
            if not pending or pending[0] != args[0]:
                return await q.answer("این تأیید منقضی شده؛ دوباره شروع کن.", show_alert=True)
            nonce, bot_id, uid, amount, reason = pending
            b.not_own_money(actor, uid)
            b.STORE.adjust(bot_id, uid, amount, reason, actor, nonce)
            await b.alert("wallet", bot_id, uid, f"کیف پول شما اصلاح شد: {amount:+,}\nدلیل: {reason}")
            view = user_view(actor, bot_id, uid)
        elif action == "s":
            view = sub_view(ints[0])
        elif action == "sc":
            view = sub_view(ints[0], confirm=True)
        elif action == "sx":
            if ints[1] not in (7, 30):
                raise core.UserError("مقدار نامعتبر")
            b.STORE.extend_sub(ints[0], ints[1], actor)
            view = sub_view(ints[0])
        elif action == "scy":
            b.STORE.cancel_sub(ints[0], actor)
            view = sub_view(ints[0])
        else:
            view = home_view(actor)
    except core.UserError:
        await q.answer()
        raise
    await show(update, *view)


# ---------------- ورودی متنی ----------------
async def on_input(update, ctx, state):
    """از on_text صدا زده می‌شود (پس از بررسی مسدودی و سقف درخواست). خطا = همان سؤال باز می‌ماند."""
    kind, text = state[0], update.message.text.strip()
    bot_id, uid = b.tenant(ctx), update.effective_user.id
    staff = {"pnew": "plans.manage", "pf": "plans.manage", "adj": "finance.approve", "rreason": "finance.approve"}
    if kind in staff and (bot_id != 0 or not b.can(uid, staff[kind])):
        raise core.UserError("مجوز این کار را نداری.")
    try:
        if kind == "code":
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", text):
                raise core.UserError("کد تخفیف نامعتبر است.")
            await show(update, *confirm_view(bot_id, uid, state[1], text))
        elif kind == "top":
            await show(update, *methods_view(topup_amount(text)))
        elif kind == "receipt":
            await receive_receipt(update, ctx, state[1])
        elif kind == "rreason":
            tid = state[1]
            r = b.STORE.one("SELECT * FROM topups WHERE id = ?", tid)
            if r["status"] != "pending":
                await update.message.reply_text(f"رسید #{tid} قبلاً بررسی شده: {STATUS[r['status']]}")
            else:
                b.not_own_money(uid, r["user_id"])
                await decide(uid, "topups", tid, False, text[:200])
                await update.message.reply_text(f"❌ رسید #{tid} رد شد و دلیل برای کاربر فرستاده شد.")
            await mark_reviewed(ctx.bot, *state[2:], tid)
        elif kind == "wd":
            amount = number(text)
            if not 0 < amount <= b.STORE.withdrawable(bot_id, uid):
                raise core.UserError("مبلغ نامعتبر یا بیشتر از درآمد است.")
            ctx.user_data["ask"] = ("dest", amount)
            await show(update, tx.t("wallet.ask_card"), [back("w:home", tx.t("btn.cancel_input"))])
        elif kind == "dest":
            await b.submit_withdrawal(update, bot_id, uid, state[1], text)
        elif kind == "pnew":
            code, _, title = text.partition(" ")
            if not re.fullmatch(r"[a-z0-9_-]{1,20}", code) or b.STORE.plan(code):
                raise core.UserError("کد باید تازه و لاتین باشد (حروف کوچک و عدد).")
            b.STORE.add_plan(code, title.strip()[:100] or code)
            b.STORE.audit(uid, "addplan", code)
            await show(update, *plan_view(b.STORE.plan(code)["id"]))
        elif kind == "pf":
            p = live_plan(state[1])
            field, _, unit = FIELDS[state[2]]
            value = None if text == "-" else text
            if value is not None and field not in ("title", "description"):
                value = number(value) * unit
            b.STORE.set_plan(p["code"], field, value)
            b.STORE.audit(uid, "setplan", f"{p['code']} {field}={value}")
            await show(update, *plan_view(p["id"]))
        elif kind == "adj":
            raw, _, reason = text.partition(" ")
            amount, reason = number(raw), reason.strip()[:200]
            if not amount or not reason:
                raise core.UserError("مبلغ غیرصفر و دلیل لازم است.")
            nonce = secrets.token_hex(6)
            ctx.user_data["adjust"] = (nonce, state[1], state[2], amount, reason)
            await show(update, f"اصلاح کیف پول کاربر {state[2]}: {amount:+,}\nدلیل: {reason}",
                       [[Btn("✅ ثبت شود", callback_data=f"fin:adjy:{nonce}")],
                        back(f"fin:u:{state[1]}:{state[2]}", "انصراف")])
    except core.UserError:
        ctx.user_data.setdefault("ask", state)
        raise
