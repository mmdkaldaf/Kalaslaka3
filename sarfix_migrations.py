# -*- coding: utf-8 -*-
"""SARFIX — ساختار دیتابیس و Migration.

قانون‌ها: Migrationها فقط افزایشی‌اند (ستون/جدول/Trigger تازه) تا کد نسخه‌ی قبل روی دیتابیس تازه هم کار کند
و بازگشت = Deploy قبلی. هر نسخه در یک تراکنش اجرا می‌شود و پیش از آن، از دیتابیسِ دارای داده نسخه‌ی
پشتیبانِ بررسی‌شده گرفته می‌شود. اگر پشتیبان سالم نباشد هیچ تغییری اعمال نمی‌شود."""
import logging, os, sqlite3

log = logging.getLogger("sarfix.migrations")

V1 = """
ALTER TABLE links ADD COLUMN bot_id INTEGER NOT NULL DEFAULT 0;
ALTER TABLE links ADD COLUMN chat_id INTEGER;
CREATE TABLE bots (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL, tg_id INTEGER NOT NULL UNIQUE,
  username TEXT NOT NULL, token_enc TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  banned INTEGER NOT NULL DEFAULT 0, welcome TEXT, created_at INTEGER NOT NULL);
CREATE TABLE users (bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL, referrer_id INTEGER,
  created_at INTEGER NOT NULL, PRIMARY KEY (bot_id, user_id));
CREATE TABLE blocks (bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (bot_id, user_id));
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE plans (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
  volume_bytes INTEGER, days INTEGER, price INTEGER, max_downloads INTEGER, max_file_bytes INTEGER,
  concurrency INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 0);
INSERT INTO plans (code, title, active) VALUES ('free', 'رایگان', 1);
INSERT INTO plans (code, title, volume_bytes) VALUES ('10g', '۱۰ گیگابایت', 10737418240),
  ('20g', '۲۰ گیگابایت', 21474836480), ('50g', '۵۰ گیگابایت', 53687091200), ('100g', '۱۰۰ گیگابایت', 107374182400);
CREATE TABLE bot_prices (bot_id INTEGER NOT NULL, plan_id INTEGER NOT NULL, price INTEGER NOT NULL,
  PRIMARY KEY (bot_id, plan_id));
CREATE TABLE ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  account TEXT NOT NULL CHECK (account IN ('wallet','earnings')), amount INTEGER NOT NULL, kind TEXT NOT NULL,
  ref TEXT NOT NULL, idem TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL);
CREATE INDEX ledger_owner ON ledger (bot_id, user_id, account);
CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TABLE topups (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  amount INTEGER NOT NULL, note TEXT, status TEXT NOT NULL DEFAULT 'pending', created_at INTEGER NOT NULL);
CREATE TABLE subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  plan_id INTEGER NOT NULL, volume_bytes INTEGER NOT NULL, used_bytes INTEGER NOT NULL DEFAULT 0,
  reserved_bytes INTEGER NOT NULL DEFAULT 0, max_downloads INTEGER, downloads INTEGER NOT NULL DEFAULT 0,
  reserved_count INTEGER NOT NULL DEFAULT 0, max_file_bytes INTEGER, concurrency INTEGER NOT NULL DEFAULT 1,
  expires_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'active');
CREATE TABLE purchases (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  plan_id INTEGER NOT NULL, price INTEGER NOT NULL, discount_code TEXT, sub_id INTEGER, idem TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'paid', created_at INTEGER NOT NULL);
CREATE TABLE discounts (code TEXT PRIMARY KEY, percent INTEGER NOT NULL CHECK (percent BETWEEN 1 AND 100),
  max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0);
CREATE TABLE withdrawals (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  amount INTEGER NOT NULL, destination TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at INTEGER NOT NULL);
CREATE TABLE grants (chat_id INTEGER NOT NULL, bot_id INTEGER NOT NULL, approved_by INTEGER NOT NULL,
  created_at INTEGER NOT NULL, PRIMARY KEY (chat_id, bot_id));
CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  day TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'running', free INTEGER NOT NULL DEFAULT 0,
  bytes INTEGER NOT NULL DEFAULT 0, filename TEXT, created_at INTEGER NOT NULL);
CREATE TABLE broadcasts (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, send_at INTEGER NOT NULL,
  reported INTEGER NOT NULL DEFAULT 0);
CREATE TABLE deliveries (broadcast_id INTEGER NOT NULL, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', PRIMARY KEY (broadcast_id, bot_id, user_id));
CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, actor INTEGER NOT NULL, action TEXT NOT NULL,
  detail TEXT NOT NULL, created_at INTEGER NOT NULL);
"""

# جدول‌هایی که bot_id دارند؛ مقدار True یعنی -1 (همه‌ی ربات‌ها) هم مجاز است.
TENANT_TABLES = {"users": False, "ledger": False, "subscriptions": False, "purchases": False, "jobs": False,
                 "topups": False, "withdrawals": False, "bot_prices": False, "links": False,
                 "grants": True, "blocks": True}


def _tenant_triggers():
    """جداسازی Tenant در خود دیتابیس: ردیف برای ربات ناموجود ساخته نمی‌شود و به ربات دیگری منتقل نمی‌شود."""
    sql = []
    for table, shared in TENANT_TABLES.items():
        allowed = "(0, -1)" if shared else "(0)"
        unknown = (f"NEW.bot_id NOT IN {allowed} AND NOT EXISTS (SELECT 1 FROM bots WHERE id = NEW.bot_id)")
        sql.append(f"CREATE TRIGGER {table}_tenant_insert BEFORE INSERT ON {table} WHEN {unknown} "
                   "BEGIN SELECT RAISE(ABORT, 'unknown tenant'); END;")
        # مقدار ۰ (پیش‌فرض ستون) یک بار قابل تغییر است: کد نسخه‌ی قبل links.bot_id را پس از INSERT می‌نویسد
        moved = "OLD.bot_id != 0 AND NEW.bot_id != OLD.bot_id" if table == "links" else "NEW.bot_id != OLD.bot_id"
        sql.append(f"CREATE TRIGGER {table}_tenant_update BEFORE UPDATE OF bot_id ON {table} "
                   f"WHEN ({moved}) OR ({unknown}) BEGIN SELECT RAISE(ABORT, 'tenant is immutable'); END;")
    sql.append("CREATE TRIGGER bots_no_delete BEFORE DELETE ON bots "
               "BEGIN SELECT RAISE(ABORT, 'bots are disabled, not deleted'); END;")
    return "\n".join(sql)


V2 = """
CREATE TABLE settings_log (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, old_value TEXT,
  new_value TEXT NOT NULL, actor INTEGER NOT NULL, created_at INTEGER NOT NULL);
""" + _tenant_triggers()

V3 = """
ALTER TABLE users ADD COLUMN first_name TEXT;
ALTER TABLE users ADD COLUMN username TEXT;
ALTER TABLE users ADD COLUMN last_seen INTEGER;
ALTER TABLE users ADD COLUMN notify INTEGER NOT NULL DEFAULT 1;
ALTER TABLE users ADD COLUMN note TEXT;
CREATE TABLE admins (user_id INTEGER PRIMARY KEY, role TEXT NOT NULL, permissions TEXT NOT NULL,
  added_by INTEGER NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
"""

# صف دانلود ماندگار. status همان مقدارهای قبلی می‌ماند (running = در صف یا در حال دریافت؛ phase جدا)
# تا کد نسخه‌ی قبل روی همین دیتابیس کار کند.
V4 = "".join(f"ALTER TABLE jobs ADD COLUMN {c};\n" for c in (
    "chat TEXT", "msg_id INTEGER", "private INTEGER", "link_id INTEGER", "error TEXT", "received INTEGER",
    "total INTEGER", "attempts INTEGER NOT NULL DEFAULT 0", "started_at INTEGER", "finished_at INTEGER",
    "status_msg INTEGER", "phase TEXT")) + """
CREATE INDEX jobs_status ON jobs (status, id);
CREATE TABLE reader_state (label TEXT PRIMARY KEY, disabled INTEGER NOT NULL DEFAULT 0, last_used INTEGER,
  last_ok INTEGER, last_error TEXT, error_at INTEGER);
"""

# سیستم مالی: فقط ستون تازه. ردیف‌های قدیمی دفترکل NULL می‌مانند (دفترکل ویرایش‌پذیر نیست).
V5 = "".join(f"ALTER TABLE {t} ADD COLUMN {c};\n" for t, c in (
    ("ledger", "note TEXT"), ("ledger", "actor INTEGER"), ("ledger", "related_id INTEGER"),
    ("topups", "decided_by INTEGER"), ("topups", "decided_at INTEGER"),
    ("withdrawals", "decided_by INTEGER"), ("withdrawals", "decided_at INTEGER"),
    ("purchases", "refunded_by INTEGER"), ("purchases", "refunded_at INTEGER"),
    ("plans", "description TEXT"), ("plans", "sort INTEGER NOT NULL DEFAULT 0"),
    ("plans", "deleted INTEGER NOT NULL DEFAULT 0")))

# سیستم رشد: فقط جدول تازه. کدهای قبلی به codes کپی می‌شوند و جدول discounts دست‌نخورده می‌ماند،
# تا کد نسخه‌ی قبل هرگز کدهای نوع تازه (مثلاً اعتبار هدیه) را تخفیف درصدی نخواند.
V6 = """
CREATE TABLE campaigns (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, starts_at INTEGER NOT NULL,
  ends_at INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_by INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE codes (code TEXT PRIMARY KEY, name TEXT, kind TEXT NOT NULL
  CHECK (kind IN ('percent','amount','credit','volume','days')), value INTEGER NOT NULL, max_uses INTEGER NOT NULL,
  legacy_uses INTEGER NOT NULL DEFAULT 0, per_user INTEGER, starts_at INTEGER, ends_at INTEGER, min_amount INTEGER,
  plans TEXT, bots TEXT, active INTEGER NOT NULL DEFAULT 1, deleted INTEGER NOT NULL DEFAULT 0, campaign_id INTEGER,
  agent_bot INTEGER, agent_user INTEGER, created_by INTEGER, created_at INTEGER);
INSERT INTO codes (code, kind, value, max_uses, legacy_uses) SELECT code, 'percent', percent, max_uses, uses FROM discounts;
CREATE TABLE code_uses (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, bot_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL, purchase_id INTEGER, benefit INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'used',
  created_at INTEGER NOT NULL);
CREATE INDEX code_uses_code ON code_uses (code, status);
CREATE TABLE agents (bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  percent INTEGER, message TEXT, requested_at INTEGER NOT NULL, decided_by INTEGER, decided_at INTEGER,
  PRIMARY KEY (bot_id, user_id));
""" + "".join(
    f"CREATE TRIGGER {t}_tenant_insert BEFORE INSERT ON {t} WHEN NEW.bot_id != 0 AND NOT EXISTS "
    "(SELECT 1 FROM bots WHERE id = NEW.bot_id) BEGIN SELECT RAISE(ABORT, 'unknown tenant'); END;\n"
    f"CREATE TRIGGER {t}_tenant_update BEFORE UPDATE OF bot_id ON {t} WHEN NEW.bot_id != OLD.bot_id "
    "BEGIN SELECT RAISE(ABORT, 'tenant is immutable'); END;\n" for t in ("code_uses", "agents"))

# پنل مدیریت: فقط جدول هزینه‌ها
V7 = """
CREATE TABLE expenses (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, amount INTEGER NOT NULL,
  actor INTEGER NOT NULL, created_at INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
"""

# پشتیبانی: تیکت، پیام همگانی کامل و اعلان‌ها. فقط جدول و ستون تازه.
V8 = """
CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  category TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', priority INTEGER NOT NULL DEFAULT 0, assignee INTEGER,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, closed_at INTEGER);
CREATE INDEX tickets_status ON tickets (status, id);
CREATE INDEX tickets_user ON tickets (bot_id, user_id);
CREATE TABLE ticket_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL, author INTEGER NOT NULL,
  staff INTEGER NOT NULL DEFAULT 0, internal INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, media_type TEXT,
  file_id TEXT, file_bot INTEGER, created_at INTEGER NOT NULL);
CREATE INDEX ticket_messages_ticket ON ticket_messages (ticket_id, id);
CREATE TABLE notices (key TEXT PRIMARY KEY, created_at INTEGER NOT NULL);
CREATE TABLE broadcast_files (broadcast_id INTEGER NOT NULL, bot_id INTEGER NOT NULL, file_id TEXT NOT NULL,
  PRIMARY KEY (broadcast_id, bot_id));
""" + "".join(f"ALTER TABLE {t} ADD COLUMN {c};\n" for t, c in (
    ("broadcasts", "media_type TEXT"), ("broadcasts", "button_text TEXT"), ("broadcasts", "button_url TEXT"),
    ("broadcasts", "stopped INTEGER NOT NULL DEFAULT 0"), ("broadcasts", "created_by INTEGER"),
    ("broadcasts", "created_at INTEGER"), ("deliveries", "error TEXT"))) + (
    "CREATE TRIGGER tickets_tenant_insert BEFORE INSERT ON tickets WHEN NEW.bot_id != 0 AND NOT EXISTS "
    "(SELECT 1 FROM bots WHERE id = NEW.bot_id) BEGIN SELECT RAISE(ABORT, 'unknown tenant'); END;\n"
    "CREATE TRIGGER tickets_tenant_update BEFORE UPDATE OF bot_id ON tickets WHEN NEW.bot_id != OLD.bot_id "
    "BEGIN SELECT RAISE(ABORT, 'tenant is immutable'); END;\n")

# امنیت و کیفیت: تعلیق موقت و ثبت خطا. فقط ستون و جدول تازه.
# کد نسخه‌ی قبل ستون until را نمی‌خواند؛ در بازگشت، کاربر تعلیق‌شده مسدود می‌ماند (به سمت بسته).
V9 = """
ALTER TABLE blocks ADD COLUMN until INTEGER;
CREATE TABLE errors (id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, kind TEXT NOT NULL,
  place TEXT NOT NULL, bot_id INTEGER NOT NULL DEFAULT 0, job_id INTEGER, created_at INTEGER NOT NULL);
""" + (
    "CREATE TRIGGER errors_tenant_insert BEFORE INSERT ON errors WHEN NEW.bot_id != 0 AND NOT EXISTS "
    "(SELECT 1 FROM bots WHERE id = NEW.bot_id) BEGIN SELECT RAISE(ABORT, 'unknown tenant'); END;\n"
    "CREATE TRIGGER errors_tenant_update BEFORE UPDATE OF bot_id ON errors WHEN NEW.bot_id != OLD.bot_id "
    "BEGIN SELECT RAISE(ABORT, 'tenant is immutable'); END;\n")

# متن‌ها و چیدمانی که مالک عوض کرده؛ نبودن ردیف = پیش‌فرض کد.
V10 = """
CREATE TABLE ui_texts (key TEXT PRIMARY KEY, value TEXT NOT NULL, actor INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE ui_menu (menu TEXT NOT NULL, key TEXT NOT NULL, position INTEGER NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (menu, key));
"""

# پارت ۲ (فقط افزایشی)
V11 = """
ALTER TABLE bots ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN phone TEXT;
ALTER TABLE topups ADD COLUMN method TEXT;
ALTER TABLE topups ADD COLUMN expires_at INTEGER;
ALTER TABLE topups ADD COLUMN paid_at INTEGER;
ALTER TABLE topups ADD COLUMN receipt_type TEXT;
ALTER TABLE topups ADD COLUMN receipt_file TEXT;
ALTER TABLE topups ADD COLUMN receipt_uid TEXT;
"""

# دانلود Streaming: وضعیت فایل هر لینک (fetching / ready / failed)، نسل توکن و این‌که لینک باز شده یا نه.
V12 = """
ALTER TABLE links ADD COLUMN state TEXT NOT NULL DEFAULT 'ready';
ALTER TABLE links ADD COLUMN gen INTEGER;
ALTER TABLE links ADD COLUMN opened INTEGER NOT NULL DEFAULT 0;
CREATE INDEX links_path ON links (path);
"""

# Reader خصوصی: نشست‌ها (رمزشده) در دیتابیس و اتصال هر کانال مجاز به یک Reader. فقط جدول تازه.
# grants همچنان «مجوز فعال» است؛ مجوز غیرفعال از آن برداشته می‌شود تا کد نسخه‌ی قبل هم آن را رد کند.
V13 = """
CREATE TABLE IF NOT EXISTS readers (label TEXT PRIMARY KEY, enc TEXT NOT NULL, tg_id INTEGER, name TEXT,
  added_at INTEGER);
CREATE TABLE IF NOT EXISTS reader_flood (label TEXT PRIMARY KEY, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS channel_permissions (chat_id INTEGER NOT NULL, bot_id INTEGER NOT NULL, reader TEXT,
  title TEXT, updated_by INTEGER NOT NULL, updated_at INTEGER NOT NULL, PRIMARY KEY (chat_id, bot_id));
INSERT OR IGNORE INTO channel_permissions (chat_id, bot_id, updated_by, updated_at)
  SELECT chat_id, bot_id, approved_by, created_at FROM grants;
"""
V13_DOWN = """
DROP TABLE IF EXISTS channel_permissions;
DROP TABLE IF EXISTS reader_flood;
DROP TABLE IF EXISTS readers;
"""

# زمان اولین /start؛ کاربران فعلی «قبلاً شروع‌کرده» حساب می‌شوند. فقط ستون‌های تازه.
V14 = """
ALTER TABLE users ADD COLUMN started_at INTEGER;
ALTER TABLE users ADD COLUMN greeted_at INTEGER;
ALTER TABLE users ADD COLUMN phone_enc TEXT;
ALTER TABLE users ADD COLUMN consent_at INTEGER;
ALTER TABLE users ADD COLUMN ads_off INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN gone_at INTEGER;
ALTER TABLE deliveries ADD COLUMN sent_at INTEGER;
CREATE TABLE join_stats (chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, asked_at INTEGER NOT NULL,
  joined_at INTEGER, PRIMARY KEY (chat_id, user_id));
UPDATE users SET started_at = created_at, greeted_at = created_at;
"""

MIGRATIONS = [V1, V2, V3, V4, V5, V6, V7, V8, V9, V10, V11, V12, V13, V14]


def _has_data(db):
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                       "AND name NOT LIKE 'sqlite_%'")]
    return any(db.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() for t in tables)


def verified_copy(db, target):
    """کپی سازگار از دیتابیس باز؛ پس از integrity_check جای فایل مقصد می‌نشیند."""
    tmp = target + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    copy = sqlite3.connect(tmp)
    try:
        db.backup(copy)
        result = copy.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        copy.close()
    if result != "ok":
        raise RuntimeError(f"backup integrity check failed: {target}")
    os.replace(tmp, target)


def migrate(db, path):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version < len(MIGRATIONS) and path != ":memory:" and _has_data(db):
        verified_copy(db, f"{path}.before-v{len(MIGRATIONS)}")
        log.info("database backup before migration: %s.before-v%s", os.path.basename(path), len(MIGRATIONS))
    if version > len(MIGRATIONS):  # بازگشت به کد قدیمی‌تر؛ Migrationها افزایشی‌اند
        log.warning("database version %s is newer than this code (%s)", version, len(MIGRATIONS))
    for number, script in enumerate(MIGRATIONS[version:], version + 1):
        try:
            db.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
            if path != ":memory:":
                log.info("database migrated to version %s", number)
        except Exception:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


def downgrade_v13(path):
    """برگشت نسخه‌ی ۱۳ به ۱۲ (سرویس باید خاموش باشد). اجرای دوباره کاری نمی‌کند.
    پیش از آن پشتیبان `.before-down-v13` ساخته می‌شود؛ کد فعلی دیگر از Reader استفاده نمی‌کند."""
    db = sqlite3.connect(path, isolation_level=None)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] != 13:
            return False
        verified_copy(db, f"{path}.before-down-v13")
        db.executescript(f"BEGIN;\n{V13_DOWN}\nPRAGMA user_version = 12;\nCOMMIT;")
        return True
    finally:
        db.close()


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "--down-v13" or not os.path.isfile(sys.argv[2]):
        sys.exit("usage: python sarfix_migrations.py --down-v13 /data/sarfix.db")
    print("downgraded to 12" if downgrade_v13(sys.argv[2]) else "nothing to do")
