"""تست مرحله‌ی نهم: امنیت لینک و لاگ، خطا با کد پیگیری، تعلیق، هم‌زمانی، یکپارچگی و بازیابی.
هندلرهای واقعی با همان Bot API ساختگی test_platform اجرا می‌شوند (بدون شبکه و بدون تلگرام واقعی)."""
import asyncio, logging, os, sqlite3, tempfile, threading, time, unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_platform as tp  # محیط، fresh و Bot API ساختگی
from aiohttp.test_utils import TestServer, TestClient
import sarfix_app as a
import sarfix_bots as bots
import sarfix_core as core
import sarfix_downloads as downloads
import sarfix_migrations as migrations
import sarfix_panel as panel
import sarfix_platform as platform
import sarfix_config as config


def version(path):
    db = sqlite3.connect(path)
    try:
        return db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()


def add_file_link(store, uid=5, bot_id=0, maximum=None):
    """لینک یک فایل ارسالیِ ۳ بایتی؛ منبعش پیامی است که base.Reader ساختگی برمی‌گرداند."""
    token, th = core.make_token(a.CFG.secret)
    job = store.new_job(bot_id, uid, "2000-01-01")
    msg = NS(id=job, photo=None, document=NS(id=job), file=NS(size=3))
    path = os.path.join(a.CFG.files_dir, a.file_key(msg, bot_id, uid))
    lid = store.add_link(th, uid, path, "s.bin", 3, "upload", 3600, maximum, bot_id=bot_id)
    store.set_job(job, chat="@upload", msg_id=job, private=0, link_id=lid)
    store.finish_job(job, "done", 3, "s.bin")
    return token, lid


class Flow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = tp.BotFlow.asyncSetUp
    asyncTearDown = tp.BotFlow.asyncTearDown
    say = tp.BotFlow.say
    settle = tp.BotFlow.settle
    press = tp.BotFlow.press
    use_bot = tp.BotFlow.use_bot
    forward = tp.BotFlow.forward
    child = tp.SupportFlow.child

    async def web(self):
        client = TestClient(TestServer(a.make_web_app()))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client


class Links(Flow):
    async def test_blocked_user_and_banned_bot_links_are_closed(self):
        web = await self.web()
        self.use_bot()
        self.reader = tp.base.Reader(uid=5, data=b"abc")

        async def get_messages(ent, ids):
            self.reader.docs[ids] = ids
            return await tp.base.Reader.get_messages(self.reader, ent, ids)

        self.reader.get_messages = get_messages
        await self.say(self.mother, 5, "/start")
        token, _ = add_file_link(self.s)
        response = await web.get(f"/d/{token}")
        self.assertEqual((response.status, await response.read()), (200, b"abc"))
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.headers["Content-Security-Policy"], "default-src 'none'")

        self.s.block(5)
        self.assertEqual((await web.get(f"/d/{token}")).status, 410)
        self.s.block(5, blocked=False)
        self.assertEqual((await web.get(f"/d/{token}")).status, 200)
        self.s.block(5, until=int(time.time()) - 1)  # تعلیقِ تمام‌شده
        self.assertEqual((await web.get(f"/d/{token}")).status, 200)

        await self.child()
        child_token, _ = add_file_link(self.s, bot_id=1)
        self.assertEqual((await web.get(f"/d/{child_token}")).status, 200)
        await bots.set_ban(1, 1, 1)
        self.assertEqual((await web.get(f"/d/{child_token}")).status, 410)

    async def test_health_reports_database_failure(self):
        web = await self.web()
        self.assertEqual((await web.get("/")).status, 200)
        broken = tp.fresh()
        broken.db.close()
        with mock.patch.object(a, "STORE", broken), self.assertLogs("sarfix", "ERROR"):
            self.assertEqual((await web.get("/")).status, 503)


class Errors(Flow):
    async def test_forged_button_is_answered_with_tracking_code(self):
        for data in ("p:rep:nothing:30", "ta:l:nothing:0"):
            before = len(tp.FakeTelegram.calls)
            with self.assertLogs("sarfix.bots", "ERROR"):
                text, _ = await self.press(self.mother, 1, data)
            self.assertIn("answerCallbackQuery", [n for _, n, _ in tp.FakeTelegram.calls[before:]], data)
            self.assertRegex(text, r"کد پیگیری: E\d+")
        rows = self.s.q("SELECT * FROM errors ORDER BY id")
        self.assertEqual([(r["category"], r["kind"]) for r in rows], [("internal", "KeyError")] * 2)
        self.assertEqual(rows[0]["place"], "دکمه p:rep")
        shown, _ = await self.press(self.mother, 1, "p:secerr:0")
        self.assertIn(f"E{rows[0]['id']}", shown)

    async def test_huge_number_is_rejected_without_crash(self):
        out = await self.say(self.mother, 1, "/refund 999999999999999999999999")
        self.assertIn("دستور نادرست", out)

    async def test_error_table_is_bounded_and_codes_stay_unique(self):
        with mock.patch.object(platform, "MAX_ERRORS", 3):
            codes = [bots.record_error(ValueError("secret text"), "x") for _ in range(6)]
        self.assertEqual(len(set(codes)), 6)
        rows = self.s.q("SELECT * FROM errors")
        self.assertEqual(len(rows), 3)
        self.assertNotIn("secret text", str([dict(r) for r in rows]))  # متن خطا ذخیره نمی‌شود

    async def test_categories(self):
        from telegram.error import BadRequest, Forbidden, TimedOut
        from telethon.errors import RPCError
        for error, category in ((BadRequest("x"), "telegram"), (Forbidden("x"), "telegram"),
                                (TimedOut(), "network"), (RPCError(None, "x"), "telegram"),
                                (sqlite3.OperationalError(), "database"), (PermissionError(), "storage"),
                                (ConnectionResetError(), "network"), (TypeError(), "internal")):
            self.assertEqual(bots.error_category(error), category, error)

    async def test_unexpected_download_failure_shows_code(self):
        async def boom(*args, **kwargs):
            raise ZeroDivisionError("internal detail")

        self.use_bot()
        with mock.patch.object(a, "process_file", boom), self.assertLogs("sarfix", "ERROR"):
            out = await self.forward(self.mother, 5)
        row = self.s.one("SELECT * FROM errors")
        self.assertIn(f"کد پیگیری: E{row['id']}", out)
        self.assertEqual((row["kind"], row["job_id"]), ("ZeroDivisionError", 1))
        self.assertNotIn("internal detail", out)
        self.assertNotIn("E", self.s.job(1)["error"])  # گزارش خطاها همچنان گروه‌بندی می‌شود

    async def test_failed_automatic_backup_notifies_owner(self):
        with mock.patch.object(bots, "backup", side_effect=OSError("disk full")), \
                self.assertLogs("sarfix.bots", "ERROR"):
            await bots.backup_once()
        sent = [p for _, n, p in tp.FakeTelegram.calls if n == "sendMessage"]
        self.assertEqual(sent[-1]["chat_id"], config.OWNER_ID)
        self.assertIn("کد پیگیری: E1", sent[-1]["text"])
        self.assertEqual(self.s.one("SELECT category FROM errors")[0], "storage")


class Suspension(Flow):
    async def test_suspend_from_profile_then_expire(self):
        await self.say(self.mother, 5, "/start")
        _, buttons = await self.press(self.mother, 1, "adm:u:0:5")
        self.assertIn("adm:sus:0:5:1", buttons)
        self.assertIn("adm:sus:0:5:7", buttons)
        text, buttons = await self.press(self.mother, 1, "adm:sus:0:5:7")
        self.assertIn("وضعیت: تعلیق تا", text)
        self.assertNotIn("adm:sus:0:5:1", buttons)
        self.assertAlmostEqual(self.s.suspended_until(0, 5), time.time() + 7 * 86400, delta=60)
        self.assertIn("تعلیق شده", await self.say(self.mother, 5, "/account"))
        self.assertEqual([r["user_id"] for r in self.s.list_users("blocked", 0, 10)[0]], [5])

        self.s.db.execute("UPDATE blocks SET until = ?", (int(time.time()) - 1,))  # زمان گذشت
        self.assertIn("شناسه: 5", await self.say(self.mother, 5, "/account"))
        self.assertEqual(self.s.list_users("blocked", 0, 10)[1], 0)
        self.s.block(5)  # مسدودی دائمی روی ردیف تعلیق قدیمی
        self.assertTrue(self.s.is_blocked(0, 5))
        self.assertIsNone(self.s.suspended_until(0, 5))

    async def test_suspension_cannot_shorten_permanent_block_or_touch_owner(self):
        await self.say(self.mother, 5, "/start")
        await self.say(self.mother, 1, "/start")
        self.s.block(5)
        self.assertIn("دائمی", (await self.press(self.mother, 1, "adm:sus:0:5:1"))[0])
        self.assertIsNone(self.s.suspended_until(0, 5))
        self.s.set_role(50, "admin", 1)
        self.assertIn("نمی‌توانی", (await self.press(self.mother, 50, "adm:sus:0:1:1"))[0])
        self.assertIn("نامعتبر", (await self.press(self.mother, 1, "adm:sus:0:5:999"))[0])
        self.assertFalse(self.s.is_blocked(0, 1))

    async def test_suspension_needs_permission(self):
        await self.say(self.mother, 5, "/start")
        self.s.set_role(50, "support", 1)
        if "useconfig.block" in self.s.permissions(50):
            self.s.toggle_permission(50, "useconfig.block", 1)
        self.assertIn("مجوز", (await self.press(self.mother, 50, "adm:sus:0:5:1"))[0])
        self.assertFalse(self.s.is_blocked(0, 5))


class SecurityPage(Flow):
    async def test_owner_only_and_never_shows_secrets(self):
        self.s.set_role(50, "admin", 1)
        _, buttons = await self.press(self.mother, 50, "adm:home")
        self.assertNotIn("p:sec", buttons)
        for data in ("p:sec", "p:secint", "p:secrt", "p:secerr:0"):
            self.assertIn("مجوز", (await self.press(self.mother, 50, data))[0], data)
        _, buttons = await self.press(self.mother, 1, "adm:home")
        self.assertIn("p:sec", buttons)
        text, buttons = await self.press(self.mother, 1, "p:sec")
        self.assertIn("کلید رمزنگاری", text)
        self.assertNotIn("TOKEN_ENCRYPTION_KEY", text)
        for secret in (config.KEY, config.BOT_TOKEN):
            self.assertNotIn(secret, text)
        self.assertEqual({d for d in buttons if d.startswith("p:sec")}, {"p:secint", "p:secrt", "p:secerr:0", "p:sec"})

    async def test_restore_drill(self):
        with mock.patch.object(bots, "BACKUP_DIR", tempfile.mkdtemp()):
            self.assertIn("هنوز پشتیبانی نیست", (await self.press(self.mother, 1, "p:secrt"))[0])
            await self.say(self.mother, 5, "/start")
            tp.fund(self.s, 0, 5, 100)
            path = bots.backup()
            text, _ = await self.press(self.mother, 1, "p:secrt")
            self.assertIn(f"✅ {os.path.basename(path)} سالم است.", text)
            self.assertIn("ردیف دفترکل: 1", text)
            with open(path, "r+b") as fh:
                fh.write(b"not a database" * 100)
            text, _ = await self.press(self.mother, 1, "p:secrt")
            self.assertIn("قابل بازیابی نیست", text)
            self.assertIn("کد پیگیری", text)
        self.assertEqual(self.s.balance(0, 5), 100)  # دیتابیس اصلی دست نخورده

    async def test_restore_drill_reports_damaged_accounts(self):
        with mock.patch.object(bots, "BACKUP_DIR", tempfile.mkdtemp()):
            tp.fund(self.s, 0, 5, 100)
            self.s.db.execute("INSERT INTO ledger (bot_id, user_id, account, amount, kind, ref, idem, created_at) "
                              "VALUES (0, 5, 'wallet', -500, 'adjust', 'bad', 'bad', 1)")
            bots.backup()
            text = panel.restore_drill()
        self.assertIn("ناسازگاری", text)
        self.assertIn("موجودی منفی", text)

    async def test_second_report_of_same_link_is_ignored(self):
        await self.say(self.mother, 5, "/start")
        _, lid = add_file_link(self.s)
        await self.press(self.mother, 5, f"rep:{lid}")
        before = len(tp.FakeTelegram.calls)
        await self.press(self.mother, 5, f"rep:{lid}")
        calls = tp.FakeTelegram.calls[before:]
        self.assertEqual(self.s.one("SELECT COUNT(*) FROM reports")[0], 1)
        self.assertNotIn("sendMessage", [n for _, n, _ in calls])
        self.assertIn("قبلاً", str(calls))

    async def test_ban_of_unknown_bot_fails(self):
        out = await self.say(self.mother, 1, "/ban 99")
        self.assertIn("ربات پیدا نشد", out)
        self.assertIsNone(self.s.one("SELECT 1 FROM audit WHERE action = 'ban'"))

    async def test_rate_limit_memory_is_pruned(self):
        bots._hits.clear()
        bots._pruned[0] = 0
        bots.rate_ok("old", now=1000)
        bots.rate_ok("new", now=2000)
        self.assertEqual(list(bots._hits), ["new"])


class Logs(unittest.TestCase):
    def test_redacts_links_keys_and_sessions_in_tracebacks(self):
        token, _ = core.make_token(a.CFG.secret)
        session = "1BVtsOK" + "q" * 340
        try:
            raise RuntimeError(f"{config.KEY} {session} https://x/d/{token} {tp.CHILD_TOKEN}")
        except RuntimeError:
            import sys
            record = logging.LogRecord("x", 40, "f", 1, "failed", (), sys.exc_info())
        text = bots.Redact().format(record)
        for secret in (config.KEY, session, token, tp.CHILD_TOKEN):
            self.assertNotIn(secret, text)
        self.assertIn("RuntimeError", text)


class Integrity(unittest.TestCase):
    def test_healthy_then_each_problem_is_found(self):
        s = tp.fresh()
        pid = tp.plan(s)
        s.seen(0, 5)
        tp.fund(s, 0, 5, 3000)
        bought = s.buy(0, 5, pid, "k1")
        s.buy(0, 5, pid, "k2")
        s.refund(bought, 1)
        add_file_link(s)
        self.assertEqual(s.integrity_problems(), [])
        s.db.execute("INSERT INTO topups (bot_id, user_id, amount, status, created_at) VALUES (0,5,1,'approved',1)")
        s.db.execute("UPDATE purchases SET status = 'refunded' WHERE idem = 'k2'")
        s.db.execute("INSERT INTO withdrawals (bot_id, user_id, amount, destination, created_at) "
                     "VALUES (0,5,1,'x',1)")
        s.db.execute("UPDATE subscriptions SET reserved_bytes = 5")
        text = "\n".join(s.integrity_problems())
        for title in ("واریز تأییدشده", "بازپرداخت ناقص", "برداشت بدون", "حجم رزروشده"):
            self.assertIn(title, text)
        self.assertEqual(len(s.integrity_problems()), 4)


class Concurrency(unittest.TestCase):
    """دو اتصال جدا به یک فایل دیتابیس = دو پردازه؛ مثلاً لحظه‌ی همپوشانی Deploy."""

    def race(self, work, count=8):
        path = os.path.join(tempfile.mkdtemp(), "c.db")
        first = platform.Platform(path)
        stores = [platform.Platform(path) for _ in range(count)]
        barrier, results, errors = threading.Barrier(count), [], []

        def run(i):
            barrier.wait()
            try:
                results.append(work(stores[i], i))
            except core.UserError:
                results.append(None)
            except Exception as e:
                erroconfig.append(e)

        def go(prepare):
            prepare(first)
            threads = [threading.Thread(target=run, args=(i,)) for i in range(count)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(errors, [])
            return first, results

        return go

    def test_download_limit_holds_across_connections(self):
        for _ in range(5):
            _, th = core.make_token(b"k")
            go = self.race(lambda s, i: s.claim_download(th, True, client=f"ip{i}")[1])
            s, results = go(lambda s: s.add_link(th, 1, "/x", "x", 10, "public_source", 3600, 2))
            self.assertEqual(sorted(results, key=str), [None, None] + ["limit"] * 6)
            self.assertEqual(s.get_link(th)["downloads"], 2)

    def test_same_tracking_code_is_accepted_once(self):
        for _ in range(5):
            go = self.race(lambda s, i: s.request_topup(0, i + 1, 100, "TRK"))
            s, results = go(lambda s: None)
            self.assertEqual(len([r for r in results if r]), 1)
            self.assertEqual(s.one("SELECT COUNT(*) FROM topups")[0], 1)


class UpgradeV9(unittest.TestCase):
    def test_backup_first_then_additive_and_old_block_stays_permanent(self):
        path = os.path.join(tempfile.mkdtemp(), "v8.db")
        with mock.patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:8]):
            old = platform.Platform(path)
        old.db.execute("INSERT INTO blocks (bot_id, user_id) VALUES (-1, 7)")
        old.db.close()
        s = platform.Platform(path)
        self.assertEqual((version(path), version(path + ".before-v14")), (14, 8))
        self.assertTrue(s.is_blocked(0, 7))
        s.db.execute("INSERT OR IGNORE INTO blocks (bot_id, user_id) VALUES (-1, 8)")  # دستور نسخه‌ی قبل
        self.assertTrue(s.is_blocked(0, 8))


if __name__ == "__main__":
    unittest.main()
