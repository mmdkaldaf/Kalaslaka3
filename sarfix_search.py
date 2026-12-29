# -*- coding: utf-8 -*-
"""SARFIX — «🔎 جستجو»: نزدیک‌ترین دکمه‌ها به چیزی که کاربر نوشته (فارسی، غلط املایی یا فینگلیش).
همه‌چیز محلی است. فهرست برای هر کاربر از همان مجوزهای منو ساخته می‌شود؛ خود دکمه‌ها هم دوباره بررسی می‌کنند."""
import re
from difflib import SequenceMatcher

from telegram import InlineKeyboardButton as Btn

import sarfix_bots as b
import sarfix_texts as tx
from sarfix_users import show

LIMIT = 6
THRESHOLD = 0.68

# ---------------- تطبیق ----------------
_ARABIC = str.maketrans("يىكةأإآؤئ۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "ییکهاااوی01234567890123456789")
_PERSIAN = {"ب": "b", "پ": "p", "ت": "t", "ط": "t", "ث": "s", "س": "s", "ص": "s", "ج": "j", "چ": "C", "ح": "h",
            "ه": "h", "خ": "K", "د": "d", "ذ": "z", "ز": "z", "ض": "z", "ظ": "z", "ر": "r", "ژ": "Z", "ش": "S",
            "غ": "q", "ق": "q", "ف": "f", "ک": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "و": "v", "ی": "y",
            "ا": "", "ع": "", "ء": ""}
_DIGRAPHS = (("kh", "K"), ("sh", "S"), ("ch", "C"), ("zh", "Z"), ("gh", "q"), ("ph", "f"), ("ck", "k"))


def normalize(text):
    text = (text or "").translate(_ARABIC).lower()
    text = re.sub("[\u064b-\u065f\u0670\u0640]", "", text)  # اِعراب و کشیده
    return " ".join(re.findall(r"[^\W_]+", text))  # نیم‌فاصله، ایموجی و نشانه‌ها جداکننده‌اند


def skeleton(word):
    """اسکلت صامت‌ها؛ «کیف»، «kif» و «keef» یکی می‌شوند."""
    if re.search("[a-z]", word):
        for pair, one in _DIGRAPHS:
            word = word.replace(pair, one)
        word = word.replace("w", "v").replace("c", "k").replace("x", "K")
        word = word[:1] + re.sub("[aeiouy]", "", word[1:])
        if word[:1] in ("a", "e", "i", "o", "u"):
            word = word[1:]
    else:
        word = "".join(_PERSIAN.get(c, c) for c in word)
    word = word[:1] + re.sub("[vy]", "", word[1:])  # «و» و «ی» میان کلمه معمولاً صدای کشیده‌اند
    word = re.sub(r"(.)\1+", r"\1", word)
    return word[:-1] if len(word) > 2 and word.endswith("h") else word


def _ratio(a, c):
    return SequenceMatcher(None, a, c).ratio()


def _word_score(word, other):
    if word == other:
        return 1.0
    if len(word) >= 3 and other.startswith(word):
        return 0.9
    score = _ratio(word, other) if min(len(word), len(other)) >= 3 else 0.0
    mine, theirs = skeleton(word), skeleton(other)
    latin = bool(re.search("[a-z]", word)) != bool(re.search("[a-z]", other))
    if len(mine) >= 2 and mine == theirs:
        score = max(score, 0.85 if latin else 0.75)
    elif min(len(mine), len(theirs)) >= 3:
        score = max(score, _ratio(mine, theirs) * 0.85)
    return score


def score(query, phrases):
    """میانگین بهترین تطبیقِ هر کلمه‌ی پرسش با یکی از عبارت‌های مورد."""
    words = [w for w in normalize(query).split() if w not in ("من", "رو", "را", "می", "خوام", "میخوام", "چطور")]
    if not words:
        return 0.0
    best = 0.0
    for phrase in phrases:
        parts = normalize(phrase).split()
        if not parts:
            continue
        found = sum(max(_word_score(w, p) for p in parts) for w in words) / len(words)
        # «kifepool» یا «کیفپول» بدون فاصله
        joined = _word_score("".join(words), "".join(parts))
        best = max(best, found, joined)
    return best


# ---------------- فهرست امکانات ----------------
# کلید منوی اصلی ← عبارت‌های هم‌معنی
MENU_WORDS = {
    "download": ("دانلود فایل لینک", "download link file"),
    "sub": ("سهمیه حجم باقیمانده اشتراک", "quota eshterak sahmie hajm"),
    "wallet": ("کیف پول موجودی حساب", "wallet balance kife pool mojodi"),
    "invite": ("دعوت دوستان معرف پورسانت", "invite referral davat"),
    "agency": ("نمایندگی درآمد زیرمجموعه", "agency namayandegi"),
    "history": ("تاریخچه دانلودها", "history tarikhche"),
    "account": ("حساب من پروفایل شناسه شماره تماس", "account profile hesab"),
    "prefs": ("تنظیمات اعلان خاموش پیام همگانی", "settings notifications tanzimat"),
    "help": ("راهنما کمک دستورها", "help rahnama komak"),
    "support": ("پشتیبانی تماس مشکل تیکت", "support poshtibani ticket"),
    "tutorial": ("آموزش قدم به قدم", "tutorial amozesh"),
    "newbot": ("ساخت ربات تازه توکن", "new bot sakht robot"),
    "mybots": ("ربات های من", "my bots robot"),
    "manage": ("مدیریت ربات قیمت خوشامد", "manage modiriat robot"),
}
# (کلید متن دکمه، مقصد، عبارت‌ها)
PAGES = (
    ("btn.topup", "w:top", ("شارژ کیف پول افزایش موجودی واریز پرداخت کارت به کارت", "topup sharj variz pardakht")),
    ("btn.tx", "w:tx:0", ("تراکنش ها گردش حساب", "transactions tarakonesh")),
    ("btn.pays", "w:pays", ("واریزهای من رسید فاکتور", "payments receipt resid factor")),
    ("btn.subs", "w:subs", ("اشتراک های من تمدید", "subscriptions tamdid")),
    ("btn.plans", "plans", ("خرید پلن قیمت تعرفه بسته", "plans buy kharid gheymat")),
    ("btn.gift", "g:gift", ("کد هدیه تخفیف", "gift code discount hediye takhfif")),
    ("btn.withdraw", "w:wd", ("برداشت درآمد تسویه", "withdraw bardasht tasvie")),
    ("btn.my_downloads", "dl:list:0", ("دانلودهای من لینک های من", "my downloads")),
    ("btn.ticket_new", "tk:new", ("ثبت تیکت تازه گزارش مشکل", "new ticket moshkel")),
    ("btn.tickets", "tk:l:all:0", ("تیکت های من پاسخ پشتیبانی", "my tickets pasokh")),
)
# عبارت‌های بیشتر برای دکمه‌های پنل مدیریت (عنوان خود دکمه همیشه جستجو می‌شود)
PANEL_WORDS = {
    "p:dash": "dashboard amar آمار", "adm:users:all:0": "users karbaran جستجوی کاربر مسدود",
    "ta:home": "tickets", "bc:home": "broadcast hamegani", "nt:home": "notifications",
    "fin:home": "finance mali واریز برداشت", "adm:dl:active:0": "downloads صف لینک ابطال",
    "p:set:0": "settings tanzimat", "ed:home": "texts buttons matn dokme اسم دکمه چیدمان",
    "adm:staff": "admins modiran", "p:sec": "security amniat", "p:bk": "backup poshtiban بکاپ بک‌آپ",
    "p:res": "health disk فضا حافظه", "p:reps": "reports gozaresh فروش",
}
# (مجوز، عنوان، مقصد، عبارت‌ها) برای صفحه‌هایی که در منوی اول پنل نیستند
ADMIN_PAGES = (
    ("finance.view", "📥 واریزها و رسیدهای در انتظار", "fin:tq:0", "تأیید رد رسید شارژ deposit receipt resid variz"),
    ("finance.view", "🏧 درخواست‌های برداشت", "fin:wq:0", "withdraw bardasht"),
    ("finance.view", "🛍 خریدها و بازپرداخت", "fin:sales:0", "refund sales kharid"),
    ("plans.manage", "💎 پلن‌ها و قیمت‌ها", "fin:plans", "plans gheymat"),
    ("downloads.manage", "💾 صف و فضا", "adm:disk", "پاکسازی disk volume"),
    ("users.view", "⛔ کاربران مسدود", "adm:users:blocked:0", "block ban مسدودی رفع"),
)


def plain(title):
    return normalize(title)


def entries(bot_id, uid):
    """[(عنوان دکمه، مقصد، عبارت‌ها)] فقط چیزهای مجاز همین کاربر در همین ربات."""
    import sarfix_finance as finance
    found = []
    names = {tx.t(f"menu.{n}"): n for n in tx.MENU_KEYS}
    for row in b.menu(bot_id, uid).keyboard:  # همان دکمه‌هایی که خودش می‌بیند
        for key in row:
            name = names[key.text]
            if name in MENU_WORDS:
                found.append((key.text, f"m:{name}", (key.text, *MENU_WORDS[name])))
    for key, data, words in PAGES:
        if data == "w:top" and not finance.methods():
            continue
        found.append((tx.t(key), data, (tx.t(key), *words)))
    if bot_id == 0 and b.is_staff(uid):
        import sarfix_panel as panel
        for row in panel.home_buttons(uid):
            for button in row:
                data = button.callback_data
                found.append((button.text, data, (button.text, PANEL_WORDS.get(data, ""))))
        found += [(title, data, (title, words)) for need, title, data, words in ADMIN_PAGES if b.can(uid, need)]
        if b.can(uid, "settings.manage"):
            for _, keys in b.conf.GROUPS:
                for key in keys:
                    if key in b.conf.OWNER_ONLY and uid != b.config.OWNER_ID:
                        continue
                    title = b.conf.title_of(key)
                    found.append((f"⚙️ {title}", f"p:st:{key}", (title,)))
    return found


def search(bot_id, uid, query):
    scored = [(score(query, phrases), i, title, data) for i, (title, data, phrases) in enumerate(entries(bot_id, uid))]
    scored = sorted((s for s in scored if s[0] >= THRESHOLD), key=lambda s: (-s[0], s[1]))
    if not scored:
        return []
    return [(title, data) for value, _, title, data in scored[:LIMIT] if value >= scored[0][0] - 0.2]


# ---------------- تلگرام ----------------
@b.handler
async def search_cmd(update, ctx):
    ctx.user_data["ask"] = ("search",)
    await show(update, tx.t("search.ask"), [[Btn(tx.t("btn.cancel_input"), callback_data="home")]])


async def on_input(update, ctx, state):
    ctx.user_data["ask"] = state  # تا زدن دکمه‌ی دیگر، متن بعدی هم جستجوست
    found = search(b.tenant(ctx), update.effective_user.id, update.message.text[:100])
    buttons = [[Btn(title, callback_data=data)] for title, data in found]
    await show(update, tx.t("search.results" if found else "search.nothing"), buttons)
