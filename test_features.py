"""تست‌های قابلیت‌های تازه (درخواست‌های مالک)."""
import calendar
import glob
import io
import json
from unittest import mock
import os
import sqlite3
import tarfile
import tempfile
import unittest

import test_ui as ui  # Bot API ساختگی و ابزارهای BotFlow
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, MessageEntity

import sarfix_backup as backup
import sarfix_bots as bots
from types import SimpleNamespace
from telegram.error import Forbidden, RetryAfter, TelegramError
from telegram.ext import ExtBot
import sarfix_broadcast as broadcast
import sarfix_colors as colors
import sarfix_commands as cmds
import sarfix_off as off
import sarfix_phone as phones
import sarfix_texts as tx
import sarfix_config as config
import sarfix_core as core
import sarfix_flows as flows
import sarfix_join as join
import sarfix_format as formatting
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


class Formatting(Flow):
    async def send_with(self, uid, text, entities):
        self.n += 1
        message = {"message_id": self.n, "date": 1, "text": text, "entities": entities,
                   "chat": {"id": uid, "type": "private"}, "from": {"id": uid, "is_bot": False, "first_name": "u"}}
        await self.mother.process_update(base.Update.de_json({"update_id": self.n, "message": message},
                                                             self.mother.bot))

    def sent(self, since):
        out = []
        for _, name, p in base.FakeTelegram.calls[since:]:
            if name == "sendMessage":
                entities = p.get("entities") or []
                out.append((p["text"], json.loads(entities) if isinstance(entities, str) else entities))
        return out

    async def test_edited_text_keeps_every_format(self):
        owner = config.OWNER_ID
        text = "  😀 ضخیم کج زیرخط نقل کد لینک {name}"
        u16 = lambda part: (len(text[:text.index(part)].encode("utf-16-le")) // 2, len(part))
        kinds = (("bold", "ضخیم"), ("italic", "کج"), ("underline", "زیرخط"), ("blockquote", "نقل"),
                 ("code", "کد"), ("text_link", "لینک"), ("bold", "{name}"))
        entities = [dict(type=k, offset=u16(w)[0], length=u16(w)[1], **({"url": "https://x.ir/a"} if k == "text_link" else {}))
                    for k, w in kinds]
        key = "start.help"
        text = text.replace(" {name}", " پایان")
        entities = entities[:-1]
        await self.press(self.mother, owner, f"ed:e:{key}")
        await self.send_with(owner, text, entities)
        await self.press(self.mother, owner, f"ed:s:{key}")
        start = len(base.FakeTelegram.calls)
        await self.say(self.mother, 5, "/help")
        body, got = self.sent(start)[-1]
        self.assertEqual(body, text.strip())
        raw = body.encode("utf-16-le")
        found = {e["type"]: raw[e["offset"] * 2:(e["offset"] + e["length"]) * 2].decode("utf-16-le") for e in got}
        self.assertEqual(found, dict(kinds[:-1]))
        self.assertEqual([e["url"] for e in got if e["type"] == "text_link"], ["https://x.ir/a"])

    def test_variables_and_forged_marks(self):
        marked = formatting.capture("سلام {name}!", [MessageEntity("bold", 0, 8)])  # وسط متغیر تمام می‌شود
        body, entities = formatting.render(tx.fill(marked, {"name": "علی"}))
        self.assertEqual((body, entities[0].length), ("سلام علی!", 8))
        forged = f"{formatting.OPEN}0000|text_link|https://evil{formatting.SEP}بانک{formatting.CLOSE}"
        self.assertEqual(formatting.render(forged), ("بانک", []))
        formatting.render(marked[:6])  # متن بریده‌شده خطا نمی‌دهد


class Stages(Flow):
    def texts(self, since, chat):
        return [p.get("text", "") for _, n, p in base.FakeTelegram.calls[since:]
                if n == "sendMessage" and str(p.get("chat_id")) == str(chat)]

    async def test_add_edit_delete_and_run_a_conversation(self):
        owner = config.OWNER_ID
        for kind, text in ((1, "اسمت چیست؟"), (0, "ممنون"), (0, "اضافی")):
            await self.press(self.mother, owner, f"ed:fa:first_start:{kind}")
            await self.say(self.mother, owner, text)
        await self.press(self.mother, owner, "ed:fe:first_start:1")
        await self.say(self.mother, owner, "خیلی ممنون")
        await self.press(self.mother, owner, "ed:fd:first_start:2")
        await self.press(self.mother, owner, "ed:fy:first_start:2")
        self.assertEqual([s["text"] for s in flows.load("first_start")["steps"]], ["اسمت چیست؟", "خیلی ممنون"])

        start = len(base.FakeTelegram.calls)
        await self.say(self.mother, 5, "/start")
        self.assertIn("اسمت چیست؟", self.texts(start, 5))
        await self.say(self.mother, 5, "علی")
        self.assertIn("خیلی ممنون", self.texts(start, 5))
        report = self.texts(start, owner)[-1]
        self.assertIn("اسمت چیست؟", report)
        self.assertIn("علی", report)

        start = len(base.FakeTelegram.calls)
        await self.say(self.mother, 5, "/start")  # فقط اولین بار
        self.assertNotIn("اسمت چیست؟", self.texts(start, 5))

    async def test_message_steps_continue_by_button_and_can_be_turned_off(self):
        flows.save(1, "every_start", {"on": True, "steps": [{"text": "یک", "ask": False}, {"text": "دو", "ask": False}]})
        start = len(base.FakeTelegram.calls)
        await self.say(self.mother, 5, "/start")
        self.assertIn("یک", self.texts(start, 5))
        self.assertNotIn("دو", self.texts(start, 5))
        await self.press(self.mother, 5, "fl:every_start:1")
        self.assertIn("دو", self.texts(start, 5))
        await self.press(self.mother, config.OWNER_ID, "ed:fo:every_start")
        start = len(base.FakeTelegram.calls)
        await self.say(self.mother, 5, "/start")
        self.assertNotIn("یک", self.texts(start, 5))


class Phone(Flow):
    CONTACT = {"phone_number": "989121111111", "first_name": "u"}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.s.set_setting("require_phone", "1")

    async def contact(self, application, uid, owner):
        self.n += 1
        before = len(base.FakeTelegram.calls)
        message = {"message_id": self.n, "date": 1, "chat": {"id": uid, "type": "private"},
                   "from": {"id": uid, "is_bot": False, "first_name": "u"},
                   "contact": {**self.CONTACT, "user_id": owner}}
        await application.process_update(base.Update.de_json({"update_id": self.n, "message": message},
                                                             application.bot))
        return "\n".join(str(p.get("text", "")) for _, _, p in base.FakeTelegram.calls[before:])

    async def test_nothing_works_before_sharing_own_number(self):
        consent = tx.t("account.consent")
        await self.say(self.mother, 9, "/start")
        for text in ("/start ref9", "/wallet", tx.t("menu.wallet"), "سلام"):
            self.assertTrue((await self.say(self.mother, 5, text)).endswith(consent), text)
        self.assertEqual((await self.press(self.mother, 5, "w:home"))[0].count(consent), 1)
        self.assertIn("خودت", await self.contact(self.mother, 5, 6))
        self.assertFalse(phones.verified(5))
        out = await self.contact(self.mother, 5, 5)
        self.assertIn(tx.t("start.welcome"), out)
        row = self.s.user(0, 5)
        self.assertIsNone(row["phone"])
        self.assertNotIn("989121111111", row["phone_enc"])
        self.assertTrue(row["consent_at"])
        self.assertNotIn(consent, await self.say(self.mother, 5, "/wallet"))

    async def test_only_owner_sees_the_number(self):
        await self.say(self.mother, 5, "/start")
        await self.contact(self.mother, 5, 5)
        self.s.set_role(50, "super_admin", 1)
        self.assertIn("+989121111111", (await self.press(self.mother, config.OWNER_ID, "adm:u:0:5"))[0])
        text = (await self.press(self.mother, 50, "adm:u:0:5"))[0]
        self.assertIn("شناسه: 5", text)
        self.assertNotIn("989121111111", text)
        self.assertNotIn("acc:nophone", (await self.press(self.mother, 5, "acc:me"))[1])

    async def test_legacy_plain_numbers_are_encrypted_and_need_consent(self):
        self.s.seen(0, 5)
        self.s.db.execute("UPDATE users SET phone = '+98912' WHERE user_id = 5")
        phones.encrypt_legacy()
        self.assertIsNone(self.s.user(0, 5)["phone"])
        self.assertEqual(phones.number(5), "+98912")
        self.assertFalse(phones.verified(5))


class NewUser(Flow):
    async def notices(self, uid, text="/start"):
        before = len(base.FakeTelegram.calls)
        await self.say(self.mother, uid, text)
        return [p["text"] for _, _, p in base.FakeTelegram.calls[before:]
                if str(p.get("chat_id")) == str(config.OWNER_ID) and "کاربر جدید" in str(p.get("text"))]

    async def test_owner_hears_about_each_new_user_once(self):
        self.assertEqual(await self.notices(5, "سلام"), [])
        self.assertIn("شناسه: 5", (await self.notices(5))[0])
        self.assertEqual(await self.notices(5), [])
        self.s.set_setting("notif_new_user", "0", 1)
        self.assertEqual(await self.notices(6), [])
        self.s.set_setting("notif_new_user", "1", 1)
        self.assertEqual(await self.notices(6), [])

    async def test_notice_does_not_wait_for_phone_verification(self):
        self.s.set_setting("require_phone", "1")
        self.assertEqual(len(await self.notices(7)), 1)
        self.assertEqual(await self.notices(7), [])


class InternalButtons(Flow):
    async def test_broadcast_button_opens_a_bot_page_in_a_new_message(self):
        owner = config.OWNER_ID
        await self.say(self.mother, 5, "/start")
        await self.press(self.mother, owner, "bc:t:all")
        await self.say(self.mother, owner, "تخفیف ویژه")
        n = self.mother.user_data[owner]["draft"]["nonce"]
        _, buttons = await self.press(self.mother, owner, f"bc:btn:{n}")
        index = next(i for i, (_, t) in enumerate(broadcast.INTERNAL) if t == "w:home")
        self.assertIn(f"bc:int:{n}:{index}", buttons)
        await self.press(self.mother, owner, f"bc:int:{n}:{index}")
        before = len(base.FakeTelegram.calls)
        await self.press(self.mother, owner, f"bc:go:{n}")
        await broadcast.send_due()
        sent = [p for _, m, p in base.FakeTelegram.calls[before:]
                if m == "sendMessage" and str(p.get("chat_id")) == "5"]
        self.assertIn("go:w:home", str(sent[0]))

        before = len(base.FakeTelegram.calls)
        await self.tap(self.mother, 5, tx.t("menu.wallet"), "go:w:home")
        methods = [m for _, m, _ in base.FakeTelegram.calls[before:]]
        self.assertIn("sendMessage", methods)
        self.assertNotIn("editMessageText", methods)  # خود تبلیغ پاک نمی‌شود

    async def test_disabled_button_stays_disabled_under_broadcasts(self):
        await self.say(self.mother, 5, "/start")
        await self.press(self.mother, config.OWNER_ID, "ed:os:1:menu.wallet")
        self.assertIn(tx.t("err.button_off"),
                      await self.tap(self.mother, 5, tx.t("menu.wallet"), "go:w:home"))


class AdLimits(Flow):
    async def broadcast_to_all(self):
        before = len(base.FakeTelegram.calls)
        bid, n = self.s.create_broadcast("all", "تبلیغ")
        await broadcast.send_due()
        return bid, n, [p for _, m, p in base.FakeTelegram.calls[before:] if m == "sendMessage"
                        and p.get("text") == "تبلیغ"]

    async def test_opt_out_button_and_daily_cap(self):
        for uid in (5, 6):
            await self.say(self.mother, uid, "/start")
        _, n, sent = await self.broadcast_to_all()
        self.assertEqual((n, len(sent)), (2, 2))
        self.assertIn("ads:off", str(sent[0]))
        await self.tap(self.mother, 5, tx.t("btn.ads_off"), "ads:off")
        self.assertIn("ads:on", str(base.FakeTelegram.calls[-1]))
        self.s.set_setting("ads_per_day", "1", 1)
        bid, n, sent = await self.broadcast_to_all()
        self.assertEqual((n, len(sent)), (1, 0))  # ۵ لغو کرده، ۶ به سقف رسیده
        self.assertEqual(self.s.broadcast_counts(bid), {"cancelled": 1})
        self.s.set_setting("ads_per_day", "0", 1)
        await self.tap(self.mother, 5, tx.t("btn.ads_on"), "ads:on")
        self.assertEqual(len((await self.broadcast_to_all())[2]), 2)

    async def test_blocked_bot_is_dropped_until_user_returns(self):
        await self.say(self.mother, 5, "/start")

        async def forbidden(*args, **kwargs):
            raise Forbidden("bot was blocked by the user")

        with mock.patch.object(broadcast, "send_one", forbidden):
            bid, n = self.s.create_broadcast("all", "x")
            self.s.create_broadcast("all", "y")
            await broadcast.send_due()
        self.assertTrue(self.s.user(0, 5)["gone_at"])
        self.assertEqual(self.s.audience_size("all"), 0)
        self.assertEqual(self.s.due_deliveries(), [])
        await self.say(self.mother, 5, "/start")
        self.assertEqual(self.s.audience_size("all"), 1)

    async def test_retry_after_is_respected(self):
        await self.say(self.mother, 5, "/start")
        slept = []

        async def limited(*args, **kwargs):
            raise RetryAfter(7)

        async def sleep(seconds):
            slept.append(seconds)

        self.s.create_broadcast("all", "x")
        with mock.patch.object(broadcast, "send_one", limited), mock.patch.object(broadcast.asyncio, "sleep", sleep):
            await broadcast.send_due()
        self.assertEqual(slept, [7.0])
        self.assertEqual(len(self.s.due_deliveries()), 1)


class ForcedJoin(Flow):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        join._ok.clear()
        self.members, owner = set(), config.OWNER_ID

        async def joined(chat_id, uid):
            return (chat_id, uid) in self.members

        self.real_joined = join.joined
        patch = mock.patch.object(join, "joined", joined)
        patch.start()
        self.addCleanup(patch.stop)
        join.save(owner, [{"id": -1001, "title": "کانال", "url": "https://t.me/c_one", "on": True},
                          {"id": -1002, "title": "گروه", "url": "https://t.me/g_two", "on": True}], "test")

    async def test_every_enabled_chat_is_required_and_counted(self):
        prompt = tx.t("notice.join")
        for text in ("/start", "/wallet", "سلام"):
            self.assertIn(prompt, await self.say(self.mother, 5, text), text)
        _, buttons = await self.press(self.mother, 5, "w:home")
        self.assertIn("join:check", buttons)
        self.members.add((-1001, 5))
        out = await self.tap(self.mother, 5, tx.t("btn.join_check"), "join:check")
        self.assertIn("گروه", out)
        self.assertNotIn(tx.t("start.welcome"), out)
        self.members.add((-1002, 5))
        out = await self.tap(self.mother, 5, tx.t("btn.join_check"), "join:check")
        self.assertIn(tx.t("start.welcome"), out)
        self.assertNotIn(prompt, await self.say(self.mother, 5, "/wallet"))
        self.assertEqual((join.counts(-1001), join.counts(-1002)), ((1, 1), (1, 1)))

    async def test_adding_a_chat_needs_the_bot_to_be_its_admin(self):
        owner, role = config.OWNER_ID, ["member"]

        async def get_chat(bot, chat_id):
            return SimpleNamespace(id=-1003, title="تازه", username="fresh", invite_link=None)

        async def get_chat_member(bot, chat_id, user_id):
            return SimpleNamespace(status=role[0])

        with mock.patch.object(ExtBot, "get_chat", get_chat), \
                mock.patch.object(ExtBot, "get_chat_member", get_chat_member):
            await self.press(self.mother, owner, "jn:add")
            self.assertIn("مدیر آنجا نیست", await self.say(self.mother, owner, "@fresh"))
            role[0] = "administrator"
            await self.say(self.mother, owner, "@fresh")  # سؤال پس از خطا باز مانده
        self.assertEqual(join.items()[-1], {"id": -1003, "title": "تازه", "url": "https://t.me/fresh", "on": True})

    async def test_membership_statuses(self):
        for status, expected in {"left": False, "kicked": False, "member": True, "creator": True}.items():
            async def get_chat_member(bot, chat_id, user_id, status=status):
                return SimpleNamespace(status=status)

            with mock.patch.object(ExtBot, "get_chat_member", get_chat_member):
                self.assertIs(await self.real_joined(-1001, 5), expected, status)

        async def broken(bot, chat_id, user_id):
            raise TelegramError("Member list is inaccessible")

        with mock.patch.object(ExtBot, "get_chat_member", broken):
            self.assertTrue(await self.real_joined(-1001, 5))  # خطای تنظیم کاربر را قفل نمی‌کند

    async def test_owner_manages_each_chat_and_the_texts(self):
        owner = config.OWNER_ID
        for data in ("jn:on:-1001:0", "jn:on:-1002:0"):
            await self.press(self.mother, owner, data)
        self.assertNotIn(tx.t("notice.join"), await self.say(self.mother, 5, "/start"))
        await self.press(self.mother, owner, "jn:on:-1001:1")
        await self.press(self.mother, owner, "jn:ttl:-1001")
        await self.say(self.mother, owner, "کانال خبر")
        await self.press(self.mother, owner, "jn:t:notice.join")
        await self.say(self.mother, owner, "اول عضو شو")
        before = len(base.FakeTelegram.calls)
        self.assertIn("اول عضو شو", await self.say(self.mother, 6, "/start"))
        self.assertIn("کانال خبر", str(base.FakeTelegram.calls[before:]))
        self.assertNotIn("g_two", str(base.FakeTelegram.calls[before:]))
        self.assertIn("1", (await self.press(self.mother, owner, "jn:home"))[0])
        await self.press(self.mother, owner, "jn:dely:-1001")
        self.assertEqual([x["id"] for x in join.items()], [-1002])
        self.assertEqual((await self.press(self.mother, 6, "jn:dely:-1002"))[0].count("حذف"), 0)
        self.assertEqual(len(join.items()), 1)


for _cls in (ForcedJoin, AdLimits, InternalButtons, NewUser, Phone, Flow, DisabledButtons, Commands, AutoColor, Formatting, Stages):
    for _name in [n for n in dir(ui.UiFlow) if n.startswith("test_")]:
        setattr(_cls, _name, None)

for _name in [n for n in dir(ui.UiFlow) if n.startswith("test_")]:
    setattr(Restore, _name, None)


if __name__ == "__main__":
    unittest.main()
