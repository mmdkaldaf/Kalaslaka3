"""Reader خصوصی: مجوز کانال، رد غیرمجاز، عدم افشای Session، سهمیه، FLOOD_WAIT و برگشت Migration."""
import json, logging, os, sqlite3, tempfile, unittest
from contextlib import asynccontextmanager
from unittest import mock

import test_app as base
import test_platform as tp
import sarfix_app as a
import sarfix_bots as bots
import sarfix_core as core
import sarfix_migrations as migrations
import reader_setup_bot as rs
from telethon.crypto import AuthKey
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession, SQLiteSession

CHAT = 5675326155
INFO = core.parse_link(f"https://t.me/c/{CHAT}/2")


def session_string():
    s = StringSession()
    s.set_dc(2, "149.154.167.51", 443)
    s.auth_key = AuthKey(os.urandom(256))
    return s.save()


class Client:
    """TelegramClient ساختگی برای افزودن Reader."""
    me = base.NS(id=4242, bot=False, first_name="علی")

    def __init__(self, session, api_id, api_hash):
        pass

    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def is_user_authorized(self):
        return True

    async def get_me(self):
        return self.me


def admin_channel(**kw):
    c = base.channel(CHAT, **kw)
    c.creator = True
    return c


class Access(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base.reset()
        a.READER_INTERVAL = 0
        self.s = a.STORE
        for table in ("grants", "channel_permissions", "reader_flood", "reader_state", "audit"):
            self.s.db.execute(f"DELETE FROM {table}")
        self.opened = []

    async def fetch(self, member, uid=7, labels=("reader1", "reader2"), bot_id=0):
        @asynccontextmanager
        async def reader(label):
            self.opened.append(label)
            yield member

        return await a.process_with_readers(INFO, uid, list(labels), a.CFG, self.s, reader, rs._resolve,
                                            bot_id=bot_id)

    def used(self):
        return self.s.db.execute("SELECT TOTAL(used_bytes + reserved_bytes) FROM quota").fetchone()[0]

    def audit(self):
        return [r["detail"] for r in self.s.q("SELECT * FROM audit WHERE action = 'private_request' ORDER BY id")]

    async def refused(self, message, **kw):
        with self.assertRaisesRegex(a.UserError, message):
            await self.fetch(base.Member(admin_channel()), **kw)
        self.assertEqual((self.opened, self.used()), ([], 0))
        self.assertIn("رد:", self.audit()[-1])

    async def test_unregistered_channel_is_refused_even_for_owner(self):
        await self.refused("تأیید نشده", uid=rs.OWNER_ID)

    async def test_channel_without_reader_disabled_or_removed_reader(self):
        self.s.grant(CHAT, -1, 1)
        await self.refused("Reader تعیین نشده")
        self.s.bind_channel(CHAT, -1, "reader1", 1)
        await self.refused("غیرفعال یا حذف", labels=["reader2"])
        self.s.forget_reader("reader1")  # برچسب دوباره‌استفاده‌شده کانال را به ارث نمی‌برد
        await self.refused("Reader تعیین نشده")

    async def test_disabled_permission_refuses_and_revokes_links(self):
        self.s.grant(CHAT, -1, 1, "reader1")
        res = await self.fetch(base.Member(base.channel(CHAT)))
        self.s.set_channel_active(CHAT, -1, False, 1)
        self.assertEqual(self.s.link(res["link_id"])["revoked"], 1)
        self.assertFalse(self.s.is_granted(CHAT, 0))
        self.opened.clear()
        with self.assertRaises(a.UserError):
            await self.fetch(base.Member(base.channel(CHAT)))
        self.assertEqual(self.opened, [])
        self.s.set_channel_active(CHAT, -1, True, 1)
        self.assertEqual(self.s.reader_for(CHAT, 0), "reader1")

    async def test_bot_specific_grant_uses_its_own_reader_and_quota_is_counted_once(self):
        self.s.grant(CHAT, -1, 1, "reader1")
        self.s.grant(CHAT, 0, 1, "reader2")
        for _ in range(2):
            await self.fetch(base.Member(base.channel(CHAT)))
        self.assertEqual((set(self.opened), self.used()), ({"reader2"}, len(base.DATA)))
        self.assertIn("نتیجه=ok", self.audit()[-1])

    async def test_protected_needs_reader_to_be_channel_admin(self):
        self.s.grant(CHAT, -1, 1, "reader1")
        with self.assertRaisesRegex(a.UserError, "ادمین"):
            await self.fetch(base.Member(base.channel(CHAT, noforwards=True)))
        self.assertEqual(self.used(), 0)
        res = await self.fetch(base.Member(admin_channel(noforwards=True)))
        self.assertEqual((res["size"], self.used()), (len(base.DATA), len(base.DATA)))

    async def test_protected_public_link_is_still_refused_for_admin_reader(self):
        with self.assertRaisesRegex(a.UserError, "محافظت"):
            await base.run(ent=base.NS(broadcast=True, noforwards=True, creator=True))

    async def test_flood_wait_cools_the_reader_down(self):
        self.s.grant(CHAT, -1, 1, "reader1")

        class Flood(base.Member):
            async def get_messages(inner, ent, ids):
                raise FloodWaitError(None, capture=600)

        with self.assertRaises(FloodWaitError):
            await self.fetch(Flood(admin_channel()))
        self.assertGreater(self.s.flood_left("reader1"), 500)
        self.opened.clear()
        with self.assertRaises(FloodWaitError):
            await self.fetch(base.Member(admin_channel()))
        self.assertEqual((self.opened, self.used()), ([], 0))

    async def test_rate_limit_queue_is_bounded(self):
        a.READER_INTERVAL = 100
        self.addCleanup(a._next_use.clear)
        await a.throttle("x")
        with self.assertRaisesRegex(a.UserError, "زیاد"):
            await a.throttle("x")


class Sessions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(rs.save, {})
        rs.save({})

    async def test_added_session_is_encrypted_everywhere_and_never_logged(self):
        session = session_string()
        with mock.patch.object(rs, "TelegramClient", Client), self.assertLogs(level="DEBUG") as logs:
            logging.getLogger("t").debug("start")
            label = await rs.add_session(session)
            with self.assertRaises(ValueError) as again:
                await rs.add_session(session)
        row = a.STORE.one("SELECT * FROM readers WHERE label = ?", label)
        self.assertEqual(rs.fernet.decrypt(row["enc"].encode()).decode(), session)
        with open(rs.FILE, encoding="utf-8") as f:
            mirror = f.read()
        audit = str([tuple(r) for r in a.STORE.q("SELECT * FROM audit")])
        for text in (mirror, str(tuple(row)), audit, "\n".join(logs.output), str(again.exception)):
            self.assertNotIn(session, text)

    async def test_invalid_session_error_does_not_echo_it(self):
        with self.assertRaises(ValueError) as e:
            await rs.add_session("1SECRETsecret")
        self.assertNotIn("SECRET", str(e.exception))

    def test_session_file_is_converted(self):
        path = os.path.join(tempfile.mkdtemp(), "r.session")
        s = SQLiteSession(path)
        s.set_dc(2, "149.154.167.51", 443)
        s.auth_key = AuthKey(os.urandom(256))
        s.save()
        expected = StringSession.save(s)
        s.close()
        with open(path, "rb") as f:
            self.assertEqual(rs.session_from_file(f.read()), expected)
        with self.assertRaises(ValueError):
            rs.session_from_file(b"not a session")

    def test_env_session_is_usable_but_never_stored(self):
        with mock.patch.dict(os.environ, {"SESSION_STRING": "plain-env-session"}):
            self.assertIn("reader_env", rs.load())
            rs.save(rs.load())
        self.assertEqual(a.STORE.stored_readers(), {})


class Panel(tp.BotFlow):
    async def put(self, uid, button, text):
        await self.press(self.mother, uid, button)
        return await self.say(self.mother, uid, text)

    async def test_add_reader_channel_and_toggle_from_panel(self):
        session = session_string()
        self.addCleanup(rs.save, {})
        rs.save({})
        with mock.patch.object(rs, "TelegramClient", Client):
            await self.press(self.mother, 1, "p:rdadd")
            out = await self.say(self.mother, 1, session)
        self.assertIn("reader1", out)
        self.assertNotIn(session, out)
        self.assertIn("deleteMessage", [c[1] for c in tp.FakeTelegram.calls])
        out = await self.put(1, "p:chadd", f"https://t.me/c/{CHAT}/7")
        self.assertIn("Reader: reader1", out)
        key = f"{CHAT}:-1"
        await self.press(self.mother, 1, f"p:chon:{key}:0")
        self.assertFalse(self.s.is_granted(CHAT, 0))
        await self.press(self.mother, 1, f"p:chon:{key}:1")
        self.assertTrue(self.s.is_granted(CHAT, 0))

        @asynccontextmanager
        async def reader(label=None):
            yield base.Member(base.channel(CHAT, noforwards=True))

        with mock.patch.object(rs, "reader", reader):
            self.assertIn("ادمین نیست", (await self.press(self.mother, 1, f"p:chtest:{key}"))[0])
        self.s.set_role(50, "admin", 1)
        self.assertIn("مجوز", (await self.press(self.mother, 50, "p:rdadd"))[0])


class Upgrade(unittest.TestCase):
    def test_v13_is_idempotent_keeps_grants_and_can_go_back(self):
        path = os.path.join(tempfile.mkdtemp(), "u.db")
        with mock.patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:12]):
            old = tp.platform.Platform(path)
            old.db.execute("INSERT INTO grants VALUES (55, -1, 1, 1)")
            old.db.close()
        for _ in range(2):
            new = tp.platform.Platform(path)
            self.assertEqual([(c["chat_id"], c["active"], c["reader"]) for c in new.channels()], [(55, 1, None)])
            new.db.close()
        self.assertTrue(os.path.exists(path + ".before-v13"))
        self.assertTrue(migrations.downgrade_v13(path))
        self.assertFalse(migrations.downgrade_v13(path))
        db = sqlite3.connect(path)
        self.assertEqual((db.execute("PRAGMA user_version").fetchone()[0],
                          db.execute("SELECT chat_id FROM grants").fetchall()), (12, [(55,)]))
        db.close()
        tp.platform.Platform(path).db.close()  # دوباره بالا می‌رود

    def test_readers_json_is_imported_once_and_single_reader_takes_old_channels(self):
        s = tp.fresh()
        s.grant(55, -1, 1)
        with open(rs.FILE, "w", encoding="utf-8") as f:
            json.dump({"reader1": {"enc": "E", "id": 9, "added": 1}}, f)
        self.addCleanup(setattr, rs, "DB", a.STORE)
        self.addCleanup(os.remove, rs.FILE)
        rs.use_db(s)
        rs.use_db(s)
        self.assertEqual((list(rs.load()), s.reader_for(55, 0)), (["reader1"], "reader1"))


for _name in [n for n in vars(tp.BotFlow) if n.startswith("test_")]:
    setattr(Panel, _name, None)
del tp.BotFlow

if __name__ == "__main__":
    unittest.main(verbosity=2)
