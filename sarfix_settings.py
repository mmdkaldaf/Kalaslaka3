# -*- coding: utf-8 -*-
"""SARFIX — تعریف مرکزی تنظیمات: پیش‌فرض، بازه‌ی مجاز و توضیح. مقدار فعلی در جدول settings است."""
from typing import NamedTuple, Optional
import sarfix_core as core


class Spec(NamedTuple):
    title: str                      # نام فارسی در پنل
    description: str                # توضیح ساده
    example: str                    # نمونه‌ی مقدار
    default: str = ""               # خالی = پیش‌فرض از متغیر محیطی یا «تنظیم‌نشده»
    low: Optional[int] = None       # اگر low داشته باشد عددی است
    high: Optional[int] = None
    env: str = ""                   # نام ویژگی Cfg برای محدودیت‌هایی که پیش‌فرض‌شان از محیط می‌آید
    unit: int = 1                   # ضریب تبدیل مقدار پنل به واحد پایه
    switch: bool = False            # روشن/خاموش (مقدار 0 یا 1)


MB = 1024 ** 2

SPECS = {
    "open_public": Spec("باز بودن ربات برای همه", "اگر روشن باشد هر کسی می‌تواند از ربات استفاده کند؛ خاموش یعنی "
                        "فقط مالک، مدیرها و افراد مجاز.", "روشن", switch=True, env="open_public"),
    "payment_info": Spec("روش واریز دیگر", "راهنمای یک روش پرداخت غیر از کارت‌به‌کارت (مثلاً شبا یا رمزارز). "
                         "خالی یعنی این روش نمایش داده نمی‌شود. فقط مالک تغییرش می‌دهد.",
                         "کارت 6037-0000-0000-0000 به نام علی؛ سپس کد پیگیری را ثبت کن."),
    "card_number": Spec("شماره‌ی کارت", "کارتی که کاربر به آن واریز می‌کند (۱۶ رقم). همراه با نام صاحب کارت، "
                        "روش «کارت‌به‌کارت» را فعال می‌کند. فقط مالک تغییرش می‌دهد.", "6037-9911-0000-0000"),
    "card_holder": Spec("نام صاحب کارت", "نامی که کنار شماره‌ی کارت نشان داده می‌شود. فقط مالک تغییرش می‌دهد.",
                        "علی رضایی"),
    "payment_rules": Spec("قوانین پرداخت", "متنی که هنگام شارژ کیف پول به کاربر نشان داده می‌شود.",
                          "فقط از کارت خودت واریز کن.",
                          "مبلغ را دقیق واریز کن و پس از آن رسید بفرست. شارژ پس از تأیید مدیر اضافه می‌شود."),
    "min_topup": Spec("حداقل شارژ", "کمترین مبلغ هر شارژ کیف پول. ۰ یعنی بدون حداقل.", "10000", "0", 0, 10 ** 12),
    "max_topup": Spec("حداکثر شارژ", "بیشترین مبلغ هر شارژ کیف پول. ۰ یعنی بدون سقف.", "5000000", "0", 0,
                      10 ** 12),
    "support": Spec("متن پشتیبانی", "متنی که بالای صفحه‌ی پشتیبانی نشان داده می‌شود.", "پاسخ‌گویی از ۹ تا ۲۱."),
    "currency": Spec("واحد پول", "کلمه‌ای که کنار مبلغ‌ها می‌آید.", "تومان", "تومان"),
    "rate_per_minute": Spec("سقف درخواست در دقیقه", "هر کاربر در یک دقیقه حداکثر چند درخواست می‌تواند بفرستد.",
                            "20", "20", 0, 1000),
    "maintenance": Spec("حالت تعمیر", "وقتی روشن است کاربران فقط پیام تعمیر را می‌گیرند؛ مالک و مدیرها عادی کار "
                        "می‌کنند. لینک‌های دانلود ساخته‌شده همچنان کار می‌کنند.", "خاموش", "0", 0, 1, switch=True),
    "maintenance_message": Spec("پیام حالت تعمیر", "متنی که کاربران در حالت تعمیر می‌بینند (تا ۲۰۰ حرف).",
                                "تا ساعت ۱۸ در حال به‌روزرسانی هستیم.",
                                "🛠 ربات در حال تعمیر است؛ کمی بعد دوباره امتحان کن."),
    "error_reports": Spec("گزارش خطا به مالک", "اگر روشن باشد خطاهای ربات برای مالک فرستاده می‌شود؛ فقط نوع خطا و "
                          "جای آن در کد، بدون متن خطا و Secret.", "روشن", "1", 0, 1, switch=True),
    "flood_suspend_minutes": Spec("تعلیق خودکار اسپم (دقیقه)", "کاربری که پیوسته بیش از سقف درخواست می‌فرستد این مدت "
                                  "تعلیق می‌شود. ۰ یعنی خاموش.", "15", "15", 0, 10080),
    "max_bots_per_user": Spec("سقف ربات هر کاربر", "هر کاربر حداکثر چند ربات فرزند می‌تواند بسازد.",
                              "3", "3", 0, 1000),
    "free_daily_mb": Spec("سهمیه‌ی رایگان روزانه (مگابایت)", "حجم رایگان هر کاربر در روز. اگر برای پلن رایگان حجم "
                          "گذاشته باشی، آن مقدم است.", "1024 (یعنی ۱ گیگابایت)",
                          low=0, high=1024 * 1024, env="free_daily", unit=MB),
    "max_file_mb": Spec("سقف حجم هر فایل (مگابایت)", "فایل بزرگ‌تر از این دانلود نمی‌شود. سقف پلن کاربر مقدم است.",
                        "400", low=1, high=4096, env="max_file", unit=MB),
    "public_ttl_hours": Spec("اعتبار لینک عمومی (ساعت)", "لینک دانلود پیام کانال عمومی تا چند ساعت کار می‌کند.",
                             "24", low=1, high=720, env="public_ttl", unit=3600),
    "private_ttl_minutes": Spec("اعتبار لینک خصوصی (دقیقه)", "لینک دانلود کانال خصوصی تا چند دقیقه کار می‌کند.",
                                "60", low=1, high=1440, env="private_ttl", unit=60),
    "private_max_downloads": Spec("دفعات دانلود لینک خصوصی", "هر لینک خصوصی چند بار قابل دریافت است.", "2",
                                  low=1, high=100, env="private_max"),
    "max_concurrent": Spec("دانلود هم‌زمان کل سرویس", "چند دریافت هم‌زمان از تلگرام انجام شود. عدد بالا حافظه "
                           "(و در حالت ذخیره، فضا) بیشتری می‌خواهد.", "3", low=1, high=10, env="max_concurrent"),
    "stream_total": Spec("اتصال هم‌زمان دانلود (کل)", "چند دریافتِ بدون ذخیره هم‌زمان به کاربران فرستاده شود؛ بیشتر از "
                         "آن پیام «کمی بعد دوباره» (کد 503) می‌گیرد.", "32", "32", 1, 500),
    "stream_per_link": Spec("اتصال هم‌زمان هر لینک", "هر لینک چند اتصال هم‌زمان داشته باشد (مدیر دانلودها چند تکه را "
                            "موازی می‌گیرد).", "8", "8", 1, 64),
    "save_files": Spec("ذخیره‌ی فایل روی سرور", "خاموش (پیش‌فرض): فایل هم‌زمان از تلگرام خوانده و به کاربر فرستاده "
                       "می‌شود و چیزی روی دیسک نوشته نمی‌شود. روشن: فایل اول روی Volume ذخیره می‌شود.",
                       "خاموش", "0", 0, 1, switch=True),
    "max_queue_jobs": Spec("سقف صف دانلود", "تعداد کل دانلودهای در صف و در حال اجرا؛ بیشتر از آن کاربر پیام "
                           "«سرور شلوغ است» می‌گیرد.", "20", "20", 1, 500),
    "download_timeout_minutes": Spec("مهلت هر دانلود (دقیقه)", "اگر دریافت فایل بیشتر از این طول بکشد متوقف "
                                     "می‌شود.", "30", "30", 1, 600),
    "retry_count": Spec("تلاش دوباره پس از خطا", "پس از خطای موقت (مثل قطعی شبکه) چند بار دوباره امتحان شود.",
                        "2", "2", 0, 5),
    "max_active_links": Spec("سقف لینک فعال هر کاربر", "لینک‌های فعال و دانلودهای جاری هر کاربر با هم.",
                             "20", "20", 1, 1000),
    "referral_enabled": Spec("دعوت دوستان و پورسانت", "روشن یا خاموش بودن لینک دعوت و پورسانت.", "روشن", "1", 0, 1,
                             switch=True),
    "ref_levels": Spec("درصد پورسانت هر سطح", "درصد معرف مستقیم، سپس معرفِ معرف و …؛ با ویرگول جدا کن. خالی یعنی "
                       "بدون درصد.", "10,5"),
    "ref_fixed": Spec("پورسانت ثابت هر خرید", "مبلغ ثابتی که علاوه بر درصد به معرف مستقیم می‌رسد.", "5000",
                      "0", 0, 10 ** 12),
    "ref_min_purchase": Spec("حداقل خرید برای پورسانت", "خرید کمتر از این پورسانت ندارد.", "50000", "0", 0, 10 ** 12),
    "ref_max": Spec("سقف پورسانت هر خرید", "بیشترین پورسانت هر نفر از یک خرید. صفر یعنی بدون سقف.", "100000",
                    "0", 0, 10 ** 12),
    "ref_first_only": Spec("پورسانت فقط برای اولین خرید", "اگر روشن باشد فقط اولین خرید هر کاربر پورسانت دارد.",
                           "خاموش", "0", 0, 1, switch=True),
    "ref_plans": Spec("پلن‌های دارای پورسانت", "کد پلن‌هایی که پورسانت دارند، با ویرگول. خالی یعنی همه.", "10g,20g"),
    "ref_hold_days": Spec("روزهای انتظار تسویه", "پورسانت پس از چند روز قابل برداشت می‌شود.", "7", "0", 0, 365),
    "cost_percent": Spec("درصد هزینه‌ی سرویس", "پیش از محاسبه‌ی پورسانت این درصد از مبلغ خرید کم می‌شود.", "20",
                         "0", 0, 100),
    "min_withdraw": Spec("حداقل برداشت", "کاربر کمتر از این مبلغ نمی‌تواند برداشت کند.", "100000", "0", 0, 10 ** 12),
}


# اعلان‌ها: کلید = (عنوان، پیش‌فرض). هر کدام یک تنظیم notif_<کلید> است.
EVENTS = {
    "purchase": ("خرید موفق (رسید)", "1"), "renewal": ("تمدید موفق (رسید)", "1"),
    "sub_expiring": ("نزدیک شدن به پایان اشتراک", "1"), "sub_expired": ("پایان اشتراک", "1"),
    "quota": ("اتمام حجم اشتراک", "1"), "topup_ok": ("تأیید پرداخت و افزایش کیف پول", "1"),
    "topup_no": ("رد پرداخت", "1"), "wallet": ("اصلاح کیف پول و بازپرداخت", "1"),
    "withdraw_new": ("ثبت درخواست برداشت (به مدیران)", "1"), "withdraw_done": ("نتیجه‌ی برداشت (به کاربر)", "1"),
    "ticket_new": ("ثبت تیکت و پیام کاربر (به مدیران)", "1"), "ticket_reply": ("پاسخ تیکت (به کاربر)", "1"),
    "download_done": ("اتمام دانلود (پیام جدا)", "0"), "download_error": ("خطای دانلود (پیام جدا)", "0"),
}
SPECS.update({f"notif_{k}": Spec(f"اعلان {title}", "با روشن بودن، این اعلان فرستاده می‌شود.", "روشن", default, 0, 1,
                                 switch=True) for k, (title, default) in EVENTS.items()})

# دسته‌های صفحه‌ی تنظیمات (اعلان‌ها صفحه‌ی خودشان را دارند)
GROUPS = (
    ("🏠 عمومی", ("maintenance", "maintenance_message", "open_public", "support", "currency", "rate_per_minute", "flood_suspend_minutes",
                "max_bots_per_user",
                "error_reports")),
    ("📥 دانلود و لینک", ("save_files", "free_daily_mb", "max_file_mb", "public_ttl_hours", "private_ttl_minutes",
                          "private_max_downloads", "max_concurrent", "stream_total", "stream_per_link", "max_queue_jobs", "download_timeout_minutes",
                          "retry_count", "max_active_links")),
    ("🎁 دعوت و پورسانت", ("referral_enabled", "ref_levels", "ref_fixed", "ref_min_purchase", "ref_max",
                            "ref_first_only", "ref_plans", "ref_hold_days", "cost_percent", "min_withdraw")),
    ("💳 پرداخت و شارژ", ("card_number", "card_holder", "payment_info", "payment_rules", "min_topup",
                           "max_topup")),
)

# مقصد پول کاربران و گزارش خطا؛ فقط مالک
OWNER_ONLY = ("card_number", "card_holder", "payment_info", "error_reports")


def title_of(key):
    return SPECS[key].title if key in SPECS else key


def levels(text):
    try:
        return [int(x) for x in text.split(",") if x.strip()]
    except ValueError:
        raise core.UserError("درصدها را با ویرگول بنویس. مثال: 10,5")


def validate(key, value):
    """مقدار تمیزشده، یا UserError."""
    spec = SPECS.get(key)
    if not spec:
        raise core.UserError("تنظیم ناشناخته")
    value = str(value).strip()
    if not value:
        return ""
    if spec.switch and value not in ("0", "1"):
        raise core.UserError("فقط روشن یا خاموش")
    if key == "card_number":
        digits = "".join(str(int(c)) if c.isdecimal() else c for c in value if c not in " -")
        if not (digits.isdecimal() and len(digits) == 16):
            raise core.UserError("شماره‌ی کارت باید ۱۶ رقم باشد.")
        return "-".join(digits[i:i + 4] for i in range(0, 16, 4))
    if len(value) > 1000 and key in ("payment_rules", "payment_info", "card_holder"):
        raise core.UserError("متن بیش از ۱۰۰۰ حرف است.")
    if key == "maintenance_message" and len(value) > 200:
        raise core.UserError("متن بیش از ۲۰۰ حرف است.")
    if key == "ref_levels":
        parts = levels(value)
        if any(p < 0 for p in parts) or sum(parts) > 100:
            raise core.UserError("مجموع درصدها باید بین ۰ و ۱۰۰ باشد.")
    if spec.low is not None:
        if not value.isdecimal() or not spec.low <= int(value) <= spec.high:
            raise core.UserError(f"عدد نامعتبر؛ بازه‌ی مجاز {spec.low} تا {spec.high}. مثال: {spec.example}")
        value = str(int(value))
    return value
