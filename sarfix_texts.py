# -*- coding: utf-8 -*-
"""SARFIX — متن‌ها، اسم دکمه‌ها و چیدمان منوهای کاربر.

پیش‌فرض همه این‌جاست و مالک از پنل آن را عوض می‌کند (sarfix_editor). فقط تغییرها در دیتابیس می‌مانند
(ui_texts و ui_menu)، پس «بازگشت به پیش‌فرض» یعنی پاک‌کردن همان ردیف. متن‌ها برای همه‌ی ربات‌ها مشترک‌اند.
متغیرها به شکل {name} نوشته می‌شوند و فقط همان‌هایی که در متن پیش‌فرض هستند پر می‌شوند."""
import re

VAR = re.compile(r"\{(\w+)\}")
MAX_TEXT, MAX_LABEL = 3000, 40

VARS = {
    "name": "نام", "username": "یوزرنیم با @", "id": "شناسه‌ی عددی کاربر", "date": "تاریخ",
    "count": "تعداد", "amount": "مبلغ همراه واحد پول", "balance": "موجودی کیف پول",
    "earnings": "درآمد قابل برداشت", "size": "حجم", "left": "باقی‌مانده", "total": "کل", "days": "تعداد روز",
    "title": "عنوان", "description": "توضیح پلن", "price": "قیمت", "code": "کد", "url": "لینک دانلود",
    "filename": "نام فایل", "ttl": "مدت اعتبار", "limit": "محدودیت دفعات", "percent": "درصد", "info": "متن واریز/پشتیبانی",
    "link": "لینک دعوت", "stats": "آمار دعوت", "money": "مبلغ‌های تسویه", "body": "متن گفت‌وگو",
    "status": "وضعیت", "lines": "فهرست ردیف‌ها", "extra": "خط‌های اضافه (گاهی خالی)", "subs": "تعداد اشتراک فعال",
    "downloads": "تعداد دانلود موفق", "role": "خط نقش (فقط برای مدیران)", "invited": "تعداد دعوت‌شده",
    "buyers": "تعداد خریدار", "purchases": "تعداد خرید", "sales": "مبلغ فروش", "commission": "پورسانت",
    "paid": "تسویه‌شده", "held": "در انتظار تسویه", "available": "قابل برداشت", "number": "شماره",
    "state": "وضعیت ربات", "users": "تعداد کاربران", "bytes": "حجم مصرفی", "category": "موضوع تیکت",
    "created": "تاریخ ثبت", "hours": "ساعت تا تمدید سهمیه", "updated": "تاریخ آخرین تغییر", "seconds": "ثانیه",
}

# ---------------- متن‌ها ----------------
# کلید → (دسته، عنوان فارسی در پنل، متن پیش‌فرض)
GROUPS = {"start": "👋 خوش‌آمد و راهنما", "menu": "🔘 دکمه‌های منوی اصلی", "btn": "🔘 دکمه‌های صفحه‌ها",
          "dl": "📥 دانلود", "wallet": "👛 کیف پول و خرید", "account": "👤 حساب و تنظیمات",
          "invite": "🎁 دعوت و نمایندگی", "support": "🆘 پشتیبانی", "bots": "🤖 ربات‌های کاربر",
          "notice": "🔔 اعلان‌ها", "err": "⚠️ پیام‌های خطا"}
TEXTS = {}


def add(group, key, title, default):
    TEXTS[f"{group}.{key}"] = (group, title, default)


# خوش‌آمد و راهنما
add("start", "welcome", "پیام خوش‌آمد",
    "👋 به SARFIX خوش آمدی! لینک یک پیام تلگرام را بفرست تا لینک دانلود مستقیم موقت بگیری.")
add("start", "help", "راهنما (/help)",
    "• لینک پیام بفرست: https://t.me/name/123 یا https://t.me/c/123456/78 (فقط کانال‌های تأییدشده)\n"
    "/account حساب من\n/prefs تنظیمات\n/support پشتیبانی و تیکت\n"
    "• محتوای محافظت‌شده دانلود نمی‌شود.\n"
    "/quota اشتراک و سهمیه\n/history تاریخچه\n/wallet کیف پول\n/topup مبلغ کدپیگیری\n/plans خرید پلن\n"
    "/buy کدپلن کدتخفیف\n/invite لینک دعوت\n/agency درآمد و زیرمجموعه‌ها\n/withdraw مبلغ شماره‌کارت")

# دکمه‌های منوی اصلی
for _key, _label in (("download", "⬇️ دانلود"), ("sub", "📦 اشتراک من"), ("wallet", "💰 کیف پول"),
                     ("invite", "🎁 دعوت دوستان"), ("agency", "🤝 نمایندگی"), ("history", "🕘 تاریخچه"),
                     ("account", "👤 حساب من"), ("prefs", "🔧 تنظیمات"), ("help", "📖 راهنما"),
                     ("support", "🆘 پشتیبانی"), ("mybots", "🤖 ربات‌های من"), ("manage", "⚙️ مدیریت ربات")):
    add("menu", _key, _label, _label)

# دکمه‌های صفحه‌ها
for _key, _label in (
        ("topup", "➕ ثبت واریز"), ("tx", "🧾 تراکنش‌ها"), ("pays", "💳 واریزهای من"),
        ("subs", "📦 اشتراک‌های من"), ("plans", "🛒 پلن‌ها"), ("withdraw", "🏧 برداشت درآمد"),
        ("gift", "🎁 کد هدیه"), ("prefs", "🔧 تنظیمات"), ("wallet", "👛 کیف پول"), ("my_downloads", "📂 دانلودهای من"),
        ("buy_plan", "🛒 خرید / تمدید / تغییر پلن"), ("pay", "✅ تأیید و پرداخت از کیف پول"),
        ("discount", "🎟 کد تخفیف دارم"), ("back", "↩️ بازگشت"), ("cancel_input", "✖️ انصراف"),
        ("broadcast_off", "خاموش کردن پیام همگانی"), ("broadcast_on", "روشن کردن پیام همگانی"),
        ("cancel_job", "✖️ لغو"), ("job_status", "🔄 وضعیت"), ("refresh", "🔄 تازه‌سازی"),
        ("retry", "🔁 تلاش دوباره"), ("details", "📂 جزئیات"), ("report", "🚩 گزارش محتوا"),
        ("new_link", "🔗 لینک تازه"), ("delete_link", "🗑 حذف لینک"), ("yes_delete", "بله، حذف شود"),
        ("newer", "◀️ جدیدتر"), ("older", "قدیمی‌تر ▶️"),
        ("apply", "📝 درخواست نمایندگی"), ("guide", "📖 راهنما"), ("friends", "🎁 دعوت دوستان"),
        ("agency", "🤝 نمایندگی"), ("my_users", "👥 کاربران من"), ("my_sales", "🛍 فروش‌ها"),
        ("performance", "📈 گزارش عملکرد"), ("my_codes", "🎟 کدهای من"), ("settle", "🏧 برداشت و تسویه"),
        ("invite_link", "🎁 لینک دعوت"),
        ("ticket_new", "➕ ثبت تیکت"), ("tickets", "📋 تیکت‌های من"), ("tickets_open", "📂 باز"),
        ("tickets_closed", "🔒 بسته‌شده"), ("ticket_reply", "✍️ ارسال پیام"), ("ticket_close", "🔒 بستن تیکت"),
        ("yes_close", "بله، بسته شود"), ("bot_off", "خاموش کردن"), ("bot_on", "روشن کردن"),
        ("older_messages", "◀️ پیام‌های قدیمی‌تر"), ("newer_messages", "پیام‌های تازه‌تر ▶️")):
    add("btn", _key, _label, _label)
add("btn", "plan_row", "دکمه‌ی هر پلن در فهرست خرید", "{title} · {days} روز · {price}")
add("btn", "renew", "دکمه‌ی تمدید اشتراک", "🔁 تمدید {title}")

# دانلود
add("dl", "send_link", "راهنمای دکمه‌ی دانلود", "لینک پیام تلگرام را بفرست. مثال: https://t.me/name/123")
add("dl", "not_link", "وقتی کاربر چیزی غیر از لینک می‌فرستد",
    "لینک یک پیام تلگرام بفرست. مثال: https://t.me/name/123")
add("dl", "media", "وقتی کاربر بی‌دلیل فایل می‌فرستد",
    "لینک یک پیام تلگرام بفرست. برای ارسال فایل به پشتیبانی تیکت باز کن.")
add("dl", "queued", "ثبت در صف", "🔎 در صف پردازش...")
add("dl", "progress", "پیشرفت دریافت", "⬇️ در حال دریافت... {percent}% ({size} از {total})")
add("dl", "retrying", "تلاش دوباره‌ی خودکار", "⏳ خطای موقت؛ دوباره تلاش می‌شود...")
add("dl", "ready", "لینک آماده", "✅ آماده شد: {filename}\nحجم: {size}\n⏳ اعتبار لینک: {ttl}{limit}\n\n{url}")
add("dl", "old_link", "یادآوری هنگام ساخت لینک تازه", "(آدرس قبلی دیگر کار نمی‌کند.)")
add("dl", "cancelled", "لغو دانلود", "✖️ دانلود لغو شد.")
add("dl", "resumed", "ادامه پس از راه‌اندازی دوباره", "🔁 سرویس دوباره راه افتاد؛ دانلودت ادامه پیدا می‌کند...")
add("dl", "empty", "تاریخچه‌ی خالی", "هنوز دانلودی نداری.")
add("dl", "list", "عنوان تاریخچه", "📂 دانلودهای من: {count}")
add("dl", "confirm_delete", "تأیید حذف لینک", "لینک و فایل «{filename}» حذف شود؟ مصرف سهمیه برنمی‌گردد.")
add("dl", "reported", "پس از گزارش محتوا", "گزارشت ثبت شد؛ بررسی می‌شود.")

# کیف پول و خرید
add("wallet", "home", "صفحه‌ی کیف پول", "👛 موجودی: {balance}\nدرآمد قابل برداشت: {earnings}\n{extra}")
add("wallet", "how_to_pay", "بخش افزایش موجودی", "\nافزایش موجودی (واریز دستی):\n{info}")
add("wallet", "no_topup", "وقتی افزایش موجودی بسته است", "افزایش موجودی هنوز فعال نیست.")
add("wallet", "pays", "واریزهای من", "💳 واریزهای من\n{lines}")
add("wallet", "cancel_topup", "دکمه‌ی لغو یک واریز", "لغو درخواست #{number}")
add("wallet", "subs", "اشتراک‌های من", "📦 اشتراک‌های من\n{lines}")
add("wallet", "no_subs", "وقتی اشتراکی ندارد", "اشتراکی نداری.")
add("wallet", "none", "فهرست خالی", "موردی نیست.")
add("wallet", "tx", "تراکنش‌ها", "🧾 تراکنش‌ها\n{lines}")
add("wallet", "ask_amount", "پرسیدن مبلغ واریز", "مبلغ واریزشده را بفرست (عدد).")
add("wallet", "ask_note", "پرسیدن کد پیگیری", "کد پیگیری واریز را بفرست.")
add("wallet", "topup_sent", "پس از ثبت واریز", "درخواست #{number} ثبت شد؛ پس از تأیید واریز، موجودی اضافه می‌شود.")
add("wallet", "not_enough", "درآمد کافی نیست", "درآمد قابل برداشت کافی نیست: {earnings}{extra}")
add("wallet", "ask_withdraw", "پرسیدن مبلغ برداشت", "درآمد قابل برداشت: {earnings}\nمبلغ برداشت را بفرست.")
add("wallet", "ask_card", "پرسیدن شماره‌ی کارت", "شماره کارت مقصد را بفرست.")
add("wallet", "withdraw_sent", "پس از ثبت برداشت", "درخواست برداشت #{number} ثبت شد.")
add("wallet", "quota", "سهمیه و اشتراک", "رایگان امروز: {left} از {total}\n{lines}")
add("wallet", "quota_sub", "هر اشتراک در سهمیه", "{title}: {left} باقی‌مانده، {days} روز")
add("wallet", "plans", "فهرست پلن‌ها", "پلن را انتخاب کن (از کیف پول پرداخت می‌شود):")
add("wallet", "no_plans", "پلنی برای فروش نیست", "فعلاً پلنی برای فروش فعال نیست.")
add("wallet", "confirm", "تأیید خرید", "🛒 {title}\n{description}\n{size} · {days} روز\nقیمت: {price}{code}\n"
                                      "موجودی کیف پول: {balance}")
add("wallet", "ask_code", "پرسیدن کد تخفیف", "کد تخفیف را بفرست.")
add("wallet", "bought", "خرید موفق", "✅ پلن فعال شد.")

# حساب و تنظیمات
add("account", "home", "حساب من", "👤 {name}{username}\nشناسه: {id}\nعضویت: {date}\nاشتراک فعال: {subs}\n"
                                 "دانلود موفق: {downloads} · {size}\nکیف پول: {balance}\n"
                                 "درآمد قابل برداشت: {earnings}{role}")
add("account", "prefs_on", "تنظیمات (پیام همگانی روشن)",
    "پیام‌های همگانی: روشن\nاعلان‌های خرید، پرداخت و تیکت خودت جدا از این گزینه‌اند.")
add("account", "prefs_off", "تنظیمات (پیام همگانی خاموش)",
    "پیام‌های همگانی: خاموش\nاعلان‌های خرید، پرداخت و تیکت خودت جدا از این گزینه‌اند.")

# دعوت و نمایندگی
add("invite", "home", "صفحه‌ی دعوت", "{link}\n{stats}\n{money}")
add("invite", "link", "بخش لینک دعوت", "🎁 لینک دعوت تو:\n{link}")
add("invite", "off", "وقتی دعوت خاموش است", "سیستم دعوت فعلاً غیرفعال است.")
add("invite", "stats", "آمار دعوت", "دعوت‌ها: {invited} · خریدار: {buyers} · خرید: {purchases}\n"
                                   "فروش زیرمجموعه: {sales}\nپورسانت: {commission} · تسویه‌شده: {paid}")
add("invite", "money", "مبلغ‌های تسویه", "در انتظار تسویه: {held}\nقابل برداشت: {available}")
add("invite", "agency_apply", "نمایندگی (پیش از تأیید)", "🤝 نمایندگی\n{status}")
add("invite", "agency_none", "هنوز درخواستی نیست", "هنوز درخواستی ثبت نکرده‌ای.")
add("invite", "agency", "پنل نمایندگی", "🤝 پنل نمایندگی{percent}\n{stats}\n{money}")
add("invite", "guide", "راهنمای دعوت و نمایندگی",
    "📖 لینک دعوتت را بده. از خرید هر کاربری که با آن وارد شود پورسانت می‌گیری و پس از دوره‌ی تسویه "
    "قابل برداشت است. نمایندگی درصد اختصاصی و کد تخفیف دارد و با تأیید مدیر فعال می‌شود.")
add("invite", "users", "کاربران معرفی‌شده", "👥 کاربران معرفی‌شده: {count}\n{lines}")
add("invite", "sales", "فروش‌های زیرمجموعه", "🛍 فروش‌ها: {count}\n{lines}")
add("invite", "codes", "کدهای من", "🎟 کدهای من\n{lines}")
add("invite", "no_codes", "وقتی کدی ندارد", "کدی برایت ساخته نشده؛ مدیر می‌سازد.")
add("invite", "ask_gift", "پرسیدن کد هدیه", "کد هدیه را بفرست.")
add("invite", "ask_apply", "پرسیدن متن درخواست نمایندگی", "کوتاه بنویس چطور می‌خواهی معرفی کنی.")
add("invite", "gift_ok", "هدیه ثبت شد", "✅ هدیه ثبت شد: {title} {amount}")
add("invite", "applied", "درخواست نمایندگی ثبت شد", "درخواست نمایندگی ثبت شد.")

# پشتیبانی
add("support", "home", "صفحه‌ی پشتیبانی", "🆘 پشتیبانی{info}")
add("support", "category", "انتخاب موضوع", "موضوع تیکت را انتخاب کن:")
add("support", "ask_new", "پرسیدن متن تیکت",
    "مشکل را بنویس؛ می‌توانی عکس، ویدئو یا فایل (تا ۱۰ مگابایت) با توضیح بفرستی.")
add("support", "ask_reply", "پرسیدن پیام بعدی", "پیامت را بفرست (متن یا پیوست).")
add("support", "confirm_close", "تأیید بستن تیکت", "تیکت #{number} بسته شود؟")
add("support", "ticket", "صفحه‌ی تیکت", "🎫 تیکت #{number} · {category}\n{status}\n"
                                       "ثبت: {created} · آخرین تغییر: {updated}\n\n{body}")
add("support", "list", "فهرست تیکت‌ها", "🎫 {title}: {count}")

# ربات‌های کاربر
add("bots", "howto", "راهنمای ساخت ربات", "ساخت ربات: توکن را از @BotFather بگیر و بفرست: /newbot توکن\n"
                                          "/welcome شماره متن\n/price شماره کدپلن قیمت\n/botname شماره نام")
add("bots", "manage", "راهنمای مدیریت ربات فرزند",
    "/welcome متن\n/price کدپلن قیمت\n/botname نام\n/withdraw مبلغ شماره‌کارت")

# جزئیات دانلود
add("dl", "detail", "جزئیات یک دانلود", "{title} دانلود #{number}: {status}\nمنبع: {url}\n{extra}")
add("dl", "link_active", "وضعیت لینک فعال", "لینک فعال تا {ttl} دیگر · دریافت‌ها: {downloads}{limit}")
add("dl", "no_link", "وقتی لینک فعال نیست", "لینک دیگر فعال نیست.")
add("dl", "nothing_to_cancel", "چیزی برای لغو نیست", "دانلود فعالی نیست.")
add("dl", "cancel_done", "تأیید لغو", "لغو شد.")
add("dl", "not_found", "دانلود پیدا نشد", "دانلود پیدا نشد.")
add("dl", "no_retry", "تکرارناپذیر", "این دانلود قابل تکرار نیست.")
add("dl", "revoked", "مجوز کانال برداشته شده", "مجوز این کانال برداشته شده است.")
add("dl", "already_reported", "گزارش تکراری", "این لینک را قبلاً گزارش کرده‌ای.")

# کارت و پیام‌های ربات‌های کاربر
add("bots", "card", "کارت هر ربات", "🤖 #{number} @{name} — {state}\nکاربران: {users} · دانلود: {downloads} · "
                                   "مصرف: {bytes}\nفروش: {sales} · درآمد قابل برداشت: {earnings}")
add("bots", "created", "ربات ساخته شد", "✅ ربات @{name} ثبت شد (#{number}) و روشن است.")
add("bots", "created_off", "ربات ساخته شد ولی روشن نشد", "✅ ربات @{name} ثبت شد (#{number})؛ ولی روشن نشد.")
add("bots", "turned_on", "ربات روشن شد", "ربات @{name} روشن شد.")
add("bots", "turned_off", "ربات خاموش شد", "ربات @{name} خاموش شد.")
add("bots", "banned", "ربات مسدود", "این ربات توسط مدیریت مسدود شده است.")
add("bots", "welcome_saved", "خوش‌آمد ربات ذخیره شد", "✅ پیام خوشامد ذخیره شد.")
add("bots", "price_saved", "قیمت ذخیره شد", "✅ قیمت ذخیره شد.")
add("bots", "name_saved", "نام ربات عوض شد", "✅ نام ربات تغییر کرد.")

add("support", "attachment", "زیرنویس پیوست", "پیوست تیکت #{number}")

# اعلان‌ها
add("notice", "admin_message", "پیام مدیریت به کاربر", "📨 پیام مدیریت:\n{body}")
add("notice", "receipt", "رسید خرید", "🧾 رسید خرید #{number}\n{title} · {price}\nاعتبار تا {date}")
add("notice", "renewal", "رسید تمدید", "🧾 رسید تمدید #{number}\n{title} · {price}\nاعتبار تا {date}")
add("notice", "sub_expiring", "نزدیک پایان اشتراک", "⏰ اشتراک {title} تا {date} تمام می‌شود. تمدید: /plans")
add("notice", "sub_expired", "پایان اشتراک", "⌛️ اشتراک {title} تمام شد. تمدید: /plans")
add("notice", "quota", "اتمام حجم", "📉 حجم اشتراک {title} تمام شد. خرید دوباره: /plans")
add("notice", "download_done", "اتمام دانلود", "✅ دانلود #{number} آماده شد.")
add("notice", "download_error", "خطای دانلود", "⛔ دانلود #{number} ناموفق ماند.")


# ---------------- خطاها ----------------
# کلید → الگوی پیامی که کد تولید می‌کند. متن نمایشی پیش‌فرض همان متن TEXTS است.
MATCH = {}


def error_case(key, title, raised, shown):
    """raised متنی است که کد پرتاب می‌کند ({x} = بخش متغیر)؛ shown چیزی که کاربر می‌بیند."""
    add("err", key, title, shown)
    parts = VAR.split(raised)
    pattern = "".join(f"(?P<{p}>.+?)" if i % 2 else re.escape(p) for i, p in enumerate(parts))
    MATCH[f"err.{key}"] = re.compile(pattern, re.S)


def same(key, title, raised):
    error_case(key, title, raised, raised)


same("blocked", "حساب مسدود", "دسترسی تو مسدود شده است.")
same("suspended", "حساب تعلیق‌شده", "حساب تو تا {date} UTC تعلیق شده است.")
same("closed", "ربات برای عموم بسته", "ربات هنوز برای عموم باز نیست.")
same("rate", "درخواست زیاد", "درخواست‌ها زیاد است؛ یک دقیقه صبر کن.")
same("bad_command", "دستور نادرست", "دستور نادرست است؛ /help")
same("internal", "خطای پیش‌بینی‌نشده", "مشکلی پیش آمد. کد پیگیری: {code}")
same("invite_link", "لینک دعوت کانال", "لینک دعوت پشتیبانی نمی‌شود؛ لینک یک پیام (مثل t.me/name/123) بفرست.")
same("not_channel", "لینک غیرکانال", "فقط لینک پیامِ کانال‌ها و گروه‌ها پشتیبانی می‌شود.")
same("no_message", "پیام پیدا نشد", "پیام پیدا نشد (شماره‌ی پیام اشتباه است یا پاک شده).")
same("no_file", "پیام بدون فایل", "این پیام فایل ندارد (فقط متن است).")
same("protected", "محتوای محافظت‌شده",
     "🔒 این کانال/پیام «محافظت‌شده» است و طبق قوانین سرویس دانلودش ممکن نیست. "
     "(صاحب کانال می‌تواند موقتاً Restrict Saving Content را خاموش کند.)")
same("private", "کانال خصوصی تأییدنشده",
     "🔐 این کانال خصوصی است و هنوز تأیید نشده. فعلاً فقط کانال‌های تأییدشده پشتیبانی می‌شوند.")
same("too_big_max", "فایل بزرگ‌تر از سقف (با عدد)", "حجم فایل ({size}) بیشتر از سقف مجاز ({limit}) است.")
same("too_big", "فایل بزرگ‌تر از سقف", "حجم فایل ({size}) بیشتر از سقف مجاز است.")
same("disk", "فضای سرور", "فضای سرور فعلاً کافی نیست؛ کمی بعد دوباره امتحان کن.")
same("no_reader", "Reader فعال نیست", "Reader فعالی نیست؛ به پشتیبانی بگو.")
same("not_ready", "سرویس آماده نیست", "سرویس هنوز آماده نیست (Reader ثبت نشده).")
same("concurrency", "سقف دانلود هم‌زمان", "به سقف دانلود هم‌زمان رسیده‌ای؛ صبر کن یکی تمام شود.")
same("busy", "سرور شلوغ", "سرور شلوغ است؛ چند دقیقه بعد دوباره بفرست.")
same("links", "لینک فعال زیاد", "تعداد لینک‌های فعالت زیاد است؛ از «دانلودهای من» یکی را حذف کن.")
same("daily_count", "تعداد رایگان روزانه", "تعداد دانلود رایگان امروز تمام شده است.")
same("quota", "سهمیه‌ی روزانه", "سهمیه‌ی امروزت کافی نیست. باقی‌مانده: {left}؛ حجم این فایل: {size}. "
                                "تمدید حدود {hours} ساعت دیگر.")
same("flood", "محدودیت تلگرام", "تلگرام ربات را موقتاً کند کرده؛ حدود {seconds} ثانیه بعد دوباره بفرست.")
same("no_channel", "کانال پیدا نشد", "کانال پیدا نشد (اسم کانال اشتباه است).")
same("no_access", "عدم دسترسی به کانال", "Reader به این کانال دسترسی ندارد (عضو نیست، خارج یا حذف شده است).")
same("timeout", "دریافت طولانی", "دریافت فایل بیش از مهلت طول کشید.")
same("unknown", "خطای داخلی دانلود", "خطای داخلی؛ دوباره امتحان کن. اگر تکرار شد به پشتیبانی بگو.")
same("gone", "لینک نامعتبر", "لینک دیگر فعال نیست.")
same("no_money", "موجودی ناکافی", "موجودی کیف پول کافی نیست.")
same("price_changed", "تغییر قیمت", "قیمت تغییر کرده؛ دوباره پلن‌ها را باز کن.")
same("not_sold", "پلن فروشی نیست", "این پلن فروخته نمی‌شود.")
same("no_plan", "پلن پیدا نشد", "پلن پیدا نشد؛ /plans")
same("number", "عدد نادرست", "یک عدد صحیح بفرست.")
same("amount", "مبلغ نادرست", "مبلغ نامعتبر")
same("withdraw_amount", "مبلغ برداشت نادرست", "مبلغ نامعتبر یا بیشتر از درآمد است.")
same("withdraw_min", "کمتر از حداقل برداشت", "مبلغ کمتر از حداقل برداشت است.")
same("earnings", "درآمد ناکافی", "درآمد قابل برداشت کافی نیست.")
same("topup_note", "کد پیگیری لازم", "کد پیگیری واریز را هم بنویس: /topup مبلغ کدپیگیری")
same("topup_dup", "کد پیگیری تکراری", "این کد پیگیری قبلاً ثبت شده است.")
same("topup_many", "درخواست‌های در انتظار", "چند درخواست در انتظار داری؛ صبر کن بررسی شوند.")
same("code_bad", "کد تخفیف نامعتبر", "کد تخفیف یا هدیه نامعتبر یا تمام شده است.")
same("code_used", "سقف استفاده از کد", "سقف استفاده‌ی تو از این کد پر شده است.")
same("code_is_gift", "کد هدیه به‌جای تخفیف", "این کد هدیه است؛ از دکمه‌ی «🎁 کد هدیه» استفاده کن.")
same("code_is_discount", "کد تخفیف به‌جای هدیه", "این کد تخفیف خرید است؛ هنگام خرید پلن وارد کن.")
same("code_plan", "کد برای پلن دیگر", "این کد برای این پلن نیست.")
same("code_min", "کمتر از حداقل کد", "مبلغ خرید کمتر از حداقلِ این کد است.")
same("code_sub", "هدیه بدون اشتراک", "برای این هدیه اشتراک فعال (از پلن مجاز) لازم است.")
same("agency_dup", "درخواست تکراری", "درخواست تو قبلاً ثبت شده است.")
same("agency_dup2", "نمایندگی تکراری", "درخواست یا نمایندگی تو قبلاً ثبت شده است.")
same("ticket_missing", "تیکت پیدا نشد", "تیکت پیدا نشد.")
same("ticket_closed", "تیکت بسته", "تیکت بسته است یا پیدا نشد.")
same("tickets_many", "تیکت باز زیاد", "چند تیکت باز داری؛ اول یکی را ببند یا همان را ادامه بده.")
same("empty_message", "پیام خالی", "متن پیام خالی است.")
same("attachment_big", "پیوست بزرگ", "حجم پیوست بیشتر از ۱۰ مگابایت است.")
same("bot_limit", "سقف تعداد ربات", "به سقف تعداد ربات رسیده‌ای.")
same("bot_dup", "ربات تکراری", "این ربات قبلاً ثبت شده است.")
same("bot_token", "توکن نادرست", "توکن نامعتبر است. شکل درست: /newbot 123456:ABC...")
same("bot_rejected", "توکن رد شد", "تلگرام این توکن را نپذیرفت.")
same("bot_missing", "ربات پیدا نشد", "چنین رباتی در حساب تو نیست.")
same("bot_off", "ربات خاموش", "ربات خاموش است یا نام خالی است.")
same("bot_price", "قیمت کمتر از پایه", "قیمت نباید کمتر از قیمت پایه ({price}) باشد.")


# ---------------- خواندن ----------------
def _store():
    import sarfix_bots as b  # هنگام فراخوانی، تا دیتابیسِ فعلی خوانده شود
    return b.STORE


def variables(key):
    return list(dict.fromkeys(VAR.findall(TEXTS[key][2])))


def template(key):
    return _store().ui_text(key) or TEXTS[key][2]


def fill(text, values):
    """یک‌باره جایگزین می‌شود؛ {…} داخل مقدارها دوباره تفسیر نمی‌شود."""
    return VAR.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def t(key, **values):
    return fill(template(key), values)


def error(message):
    """متنی که برای این خطا به کاربر نشان داده می‌شود؛ خطای ناشناخته همان‌طور می‌ماند."""
    message = str(message)
    for key, pattern in MATCH.items():
        found = pattern.fullmatch(message)
        if found:
            return t(key, **found.groupdict())
    return message


def problem(key, value):
    """چرا این مقدار پذیرفتنی نیست؛ None یعنی خوب است."""
    label = key.startswith(("btn.", "menu."))
    if not value.strip():
        return "متن خالی است."
    limit = MAX_LABEL if label else MAX_TEXT
    if len(value) > limit:
        return f"حداکثر {limit} حرف؛ این متن {len(value)} حرف است."
    unknown = [v for v in VAR.findall(value) if v not in variables(key)]
    if unknown:
        allowed = "، ".join("{%s}" % v for v in variables(key)) or "هیچ متغیری"
        return f"متغیر ناشناخته: {{{unknown[0]}}}. در این متن فقط این‌ها مجازند: {allowed}"
    if label and "\n" in value:
        return "اسم دکمه باید یک خط باشد."
    if key.startswith("menu."):
        if value.startswith("/") or "t.me/" in value:
            return "اسم دکمه‌ی منو نباید دستور یا لینک باشد."
        if any(value in labels(other) for other in MENU_KEYS if f"menu.{other}" != key):
            return "دکمه‌ی دیگری همین اسم را دارد."
    return None


# ---------------- منوها ----------------
# منو → (عنوان، ردیف‌ها به ترتیب پیش‌فرض؛ هر آیتم کلید یک متنِ دکمه است)
MENUS = {
    "main": ("منوی اصلی ربات", [["menu.download", "menu.sub"], ["menu.wallet", "menu.invite"],
                                ["menu.agency", "menu.history"], ["menu.account", "menu.prefs"],
                                ["menu.help", "menu.support"], ["menu.mybots", "menu.manage"]]),
    "wallet": ("کیف پول", [["btn.topup"], ["btn.tx", "btn.pays"], ["btn.subs", "btn.plans"],
                           ["btn.withdraw", "btn.gift"]]),
    "account": ("حساب من", [["btn.prefs"], ["btn.plans"]]),
    "support": ("پشتیبانی", [["btn.ticket_new"], ["btn.tickets"], ["btn.tickets_open", "btn.tickets_closed"]]),
    "invite": ("دعوت دوستان", [["btn.withdraw", "btn.gift"], ["btn.agency"]]),
    "agency": ("پنل نمایندگی", [["btn.my_users", "btn.my_sales"], ["btn.performance", "btn.my_codes"],
                                ["btn.settle", "btn.guide"], ["btn.invite_link"]]),
}
MENU_KEYS = [key.split(".", 1)[1] for row in MENUS["main"][1] for key in row]


def labels(name):
    """نام فعلی و پیش‌فرض دکمه‌ی منوی اصلی؛ صفحه‌کلیدِ قدیمیِ کاربران هم باید کار کند."""
    key = f"menu.{name}"
    return {template(key), TEXTS[key][2]}


def layout(menu):
    """[(کلید، مخفی؟)] به ترتیبی که مالک چیده است."""
    default = [key for row in MENUS[menu][1] for key in row]
    saved = _store().ui_menu(menu)
    order = sorted(default, key=lambda k: saved[k][0] if k in saved else default.index(k))
    return [(key, bool(saved.get(key, (0, 0))[1])) for key in order]


def arrange(menu, items):
    """items: کلید → دکمه (فقط دکمه‌های مجاز برای این کاربر). ردیف‌های مرتب‌شده و بدون مخفی‌ها."""
    order = layout(menu)
    shown = [key for key, hidden in order if not hidden and key in items]
    default = [key for row in MENUS[menu][1] for key in row]
    if [key for key, _ in order] == default:  # چیدمان دست‌نخورده: همان ردیف‌های اصلی
        return [r for r in ([items[k] for k in row if k in shown] for row in MENUS[menu][1]) if r]
    return [[items[k] for k in shown[i:i + 2]] for i in range(0, len(shown), 2)]
