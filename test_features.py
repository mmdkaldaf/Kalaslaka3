"""تست‌های قابلیت‌های تازه (درخواست‌های مالک)."""
import calendar
import glob
import io
import os
import sqlite3
import tarfile
import tempfile
import unittest

import test_ui as ui  # Bot API ساختگی و ابزارهای BotFlow
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup

import sarfix_backup as backup
import sarfix_bots as bots
import sarfix_colors as colors
import sarfix_commands as cmds
import sarfix_off as off
import sarfix_texts as tx
import sarfix_config as config
import sarfix_core as core
import sarfix_migrations as migrations
import sarfix_users as users

base = ui.base


class Dates(unittest.TestCase):
    def test_every_date_is_jalali_tehran(self):
        ts = calendar.timegm((2025, 3, 20, 22, 0, 0))  # ۰۱:۳۰ اول فروردین در تهران
        self.assertEqual(users.date(ts), "1404/01/01")
        self.assertEqual(core.jalali_time(ts), "1404/01/01 01:30")
        self.assertEqual(users.date(None), "—")
        for path in glob.glob("sarfix_*.py"):
            source = open(path, encoding="utf-8").read()
            self.assertNotIn(" UTC", source, path)
            self.assertNotRegex(source, r"strftime\(['\"](%Y-%m-%d |%m-%d)", path)


def old_database(version):
    """بایت‌های دیتابیسی که کدِ نسخه‌ی version می‌ساخت (Migrationها هیچ‌وقت ویرایش نشده‌اند)."""
    path = os.path.join(tempfile.mkdtemp(), "sarfix.db")
    db = sqlite3.connect(path, isolation_level=None)
    db.executescript(core.Store.SCHEMA)
    if not version:  # نخستین ربات این دو ستون را نداشت
        db.executescript("ALTER TABLE links DROP COLUMN served_bytes; ALTER TABLE links DROP COLUMN clients;")
    for number, script in enumerate(migrations.MIGRATIONS[:version], 1):
        db.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
    db.execute("INSERT INTO links (token_hash, user_id, path, filename, size, scope, expires_at, created_at) "
               "VALUES ('h', 5, 'p', 'f.bin', 9, 'public', 1, 1)")
    if version:
        db.execute("INSERT INTO users (bot_id, user_id, created_at) VALUES (0, 5, 1)")
        db.execute("INSERT INTO ledger (bot_id, user_id, account, amount, kind, ref, idem, created_at) "
                   "VALUES (0, 5, 'wallet', 700, 'topup', 'r', 'i', 1)")
    db.close()
    with open(path, "rb") as f:
        return f.read()


def old_backup(database, readers=False):
    """قالب ‎.backup نسخه‌های قبلی: Fernet(tar.gz)، گاهی همراه readers.json."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, content in [("sarfix.db", database)] + [("readers.json", b"{}")] * readers:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return config.fernet.encrypt(raw.getvalue())


class Restore(ui.UiFlow):
    async def test_every_previous_backup_restores_completely(self):
        kinds, last = ("db", "backup", "readers"), len(migrations.MIGRATIONS)
        cases = sorted({(v, kinds[v % 3]) for v in range(last + 1)} | {(v, k) for v in (0, last) for k in kinds})
        for version, kind in cases:
            with self.subTest(version=version, kind=kind):
                data = old_database(version)
                if kind != "db":
                    data = old_backup(data, readers=kind == "readers")
                self.assertIn("کاربران", backup.inspect(data))
                await backup.restore(data, 1)
                self.assertEqual(self.s.one("PRAGMA user_version")[0], len(migrations.MIGRATIONS))
                self.assertEqual(self.s.one("SELECT filename, size FROM links")[:], ("f.bin", 9))
                if version:
                    self.assertEqual(self.s.balance(0, 5), 700)
                    self.assertIsNotNone(self.s.user(0, 5))
        await self.say(self.mother, 5, "/start")  # ربات پس از بازیابی کار می‌کند

    async def test_unrelated_or_newer_databases_are_refused(self):
        newer = os.path.join(tempfile.mkdtemp(), "n.db")
        db = sqlite3.connect(newer)
        db.executescript(f"CREATE TABLE links (id); PRAGMA user_version = {len(migrations.MIGRATIONS) + 1};")
        db.close()
        other = os.path.join(tempfile.mkdtemp(), "o.db")
        sqlite3.connect(other).executescript("CREATE TABLE x (y);")
        for path in (newer, other):
            with open(path, "rb") as f:
                data = f.read()
            with self.assertRaises(core.UserError):
                await backup.restore(data, 1)
        for junk in (b"junk", backup.SQLITE_HEADER + b"junk" * 100):
            with self.assertRaises(core.UserError):
                backup.inspect(junk)


class Flow(ui.UiFlow):
    """BotFlow با دکمه‌ای که پیامِ دارای کیبورد را می‌فشارد."""

    async def tap(self, application, uid, label, data):
        self.n += 1
        query = {"id": str(self.n), "chat_instance": "1", "data": data,
                 "from": {"id": uid, "is_bot": False, "first_name": "u"},
                 "message": {"message_id": 1, "date": 1, "chat": {"id": uid, "type": "private"}, "text": "x",
                             "reply_markup": {"inline_keyboard": [[{"text": label, "callback_data": data}]]}}}
        before = len(base.FakeTelegram.calls)
        await application.process_update(base.Update.de_json({"update_id": self.n, "callback_query": query},
                                                             application.bot))
        return "\n".join(str(p.get("text", "")) for _, _, p in base.FakeTelegram.calls[before:])


class DisabledButtons(Flow):
    async def test_disabled_button_is_visible_but_does_nothing(self):
        owner = config.OWNER_ID
        wallet = tx.t("menu.wallet")
        await self.press(self.mother, owner, "ed:os:1:menu.wallet")
        start = len(base.FakeTelegram.calls)
        await self.say(self.mother, 5, "/start")
        self.assertIn(wallet, str(base.FakeTelegram.calls[start:]))  # هنوز دیده می‌شود
        for text in (wallet, "/wallet"):
            self.assertEqual(await self.say(self.mother, 5, text), tx.t("err.button_off"), text)
        self.assertIn(tx.t("err.button_off"), await self.tap(self.mother, 5, wallet, "w:home"))

        await self.press(self.mother, owner, "ed:om:menu.wallet")
        await self.say(self.mother, owner, "کیف پول تا فردا بسته است")
        self.assertEqual(await self.say(self.mother, 5, wallet), "کیف پول تا فردا بسته است")
        await self.press(self.mother, owner, "ed:os:0:menu.wallet")
        self.assertNotIn("بسته است", await self.say(self.mother, 5, wallet))

    async def test_any_button_by_name_and_owner_is_never_locked_out(self):
        owner = config.OWNER_ID
        await self.press(self.mother, owner, "ed:on")
        await self.say(self.mother, owner, "متن‌ها و دکمه‌ها")
        await self.press(self.mother, owner, "ed:os:1:=")
        self.assertIn("✏️", await self.tap(self.mother, owner, "✏️ متن‌ها و دکمه‌ها", "ed:home"))
        self.s.set_role(50, "super_admin", 1)
        self.assertIn(tx.t("err.button_off"), await self.tap(self.mother, 50, "✏️ متن‌ها و دکمه‌ها", "ed:home"))
        self.assertIsNone(self.s.one("SELECT 1 FROM ui_menu"))  # مخفی‌سازی دست نخورده

    async def test_disabled_link_button_cannot_open(self):
        off.turn(1, "=سایت", True)
        painted = colors.paint(Markup([[Btn("سایت", url="https://example.com")]]))
        self.assertEqual(painted["inline_keyboard"][0][0]["callback_data"], "off")
        self.assertNotIn("url", painted["inline_keyboard"][0][0])


class Commands(Flow):
    async def test_every_command_can_be_removed_and_restored(self):
        owner = config.OWNER_ID
        await self.press(self.mother, owner, "ed:ct:wallet")
        start = len(base.FakeTelegram.calls)
        await self.press(self.mother, owner, "ed:ct:admin")
        menus = {m[1]: m[2] for m in ui.menus(base.FakeTelegram.calls[start:]) if m[0] == "setMyCommands"}
        self.assertNotIn("wallet", menus["default"])
        self.assertNotIn("admin", menus[owner])
        self.assertIn("start", menus["default"])

        for name, _ in cmds.ALL:  # همه برداشتنی‌اند؛ منوی خالی پاک می‌شود
            cmds.turn(owner, name, False)
        start = len(base.FakeTelegram.calls)
        await cmds.sync(self.mother, 0)
        self.assertEqual({m[0] for m in ui.menus(base.FakeTelegram.calls[start:])}, {"deleteMyCommands"})
        await self.press(self.mother, owner, "ed:cr")
        self.assertEqual(cmds.removed(), set())
        self.s.set_role(50, "admin", 1)
        self.assertIn("مجوز", (await self.press(self.mother, 50, "ed:ct:wallet"))[0] + "مجوز")
        self.assertEqual(cmds.removed(), set())


class AutoColor(Flow):
    def styles(self, *labels):
        painted = colors.paint(Markup([[Btn(label, callback_data="x")] for label in labels]))
        if not isinstance(painted, dict):
            return [""] * len(labels)
        return [row[0].get("style", "") for row in painted["inline_keyboard"]]

    async def test_preview_apply_and_undo(self):
        owner = config.OWNER_ID
        labels = ("✖️ لغو", "بله، حذف شود", "✅ تأیید و پرداخت از کیف پول", "➕ شارژ کیف پول", "↩️ بازگشت",
                  "💰 کیف پول", "📦 اشتراک من")
        colors.choose(owner, "=اشتراک من", "danger")
        before = self.styles(*labels)
        preview, _ = await self.press(self.mother, owner, "ed:au")
        self.assertIn("پیش‌نمایش", preview)
        self.assertEqual(self.styles(*labels), before)  # پیش‌نمایش چیزی را عوض نمی‌کند
        await self.press(self.mother, owner, "ed:auy")
        self.assertEqual(self.styles(*labels),
                         ["danger", "danger", "success", "success", "primary", "primary", "danger"])
        await self.press(self.mother, owner, "ed:aun")
        self.assertEqual(self.styles(*labels), before)


for _cls in (Flow, DisabledButtons, Commands, AutoColor):
    for _name in [n for n in dir(ui.UiFlow) if n.startswith("test_")]:
        setattr(_cls, _name, None)

for _name in [n for n in dir(ui.UiFlow) if n.startswith("test_")]:
    setattr(Restore, _name, None)


if __name__ == "__main__":
    unittest.main()
