"""تست سرتاسری: اتصال MTProto ساختگیِ ربات + سرور aiohttp واقعی روی سوکت (بدون تلگرام)."""
import os, tempfile, time, unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest import mock

_tmp = tempfile.mkdtemp()
os.environ.update(BOT_TOKEN="1:test", OWNER_ID="1", API_ID="1", API_HASH="x",
                  TOKEN_ENCRYPTION_KEY="A" * 43 + "=", PUBLIC_BASE_URL="http://placeholder")
os.chdir(_tmp)

from aiohttp.test_utils import TestServer, TestClient
import sarfix_app as a
import sarfix_bots as bots
import sarfix_config as config
import sarfix_core as core
import sarfix_relay as relay

DATA = os.urandom(300_000)


class Reader:
    """خود ربات از راه MTProto. peers و docs: برای هر شماره‌ی پیام، فرستنده و شناسه‌ی فایل."""

    def __init__(self, noforwards=False, name="نمونه.bin", ext=".bin", uid=1, data=DATA):
        self.data, self.peers, self.docs = data, {}, {}
        self.msg = NS(photo=None, document=NS(id=1), noforwards=noforwards,
                      file=NS(size=len(data), name=name, ext=ext))
        self.uid = uid

    async def get_messages(self, ent, ids):
        assert ent is None
        if self.msg is None:
            return None
        msg = NS(**vars(self.msg), id=ids, peer_id=NS(user_id=self.peers.get(ids, self.uid)))
        if ids in self.docs:
            msg.document = NS(id=self.docs[ids])
        return msg

    async def iter_download(self, target, *, offset, request_size, file_size):
        for pos in range(offset, len(self.data), request_size):
            yield self.data[pos:pos + request_size]

    async def download_media(self, *args, **kwargs):
        raise AssertionError("هیچ فایلی نباید روی دیسک دانلود شود")


async def run(uid=1, reader=None, msg_id=5, bot_id=0):
    """همان کاری که صف دانلود برای یک فایل فورواردشده انجام می‌دهد."""
    reader = reader or Reader(uid=uid)

    @asynccontextmanager
    async def cm():
        yield reader

    job = a.STORE.new_job(bot_id, uid, core.quota_day(time.time(), a.CFG.reset_hour, a.CFG.tz_min))
    a.STORE.set_job(job, chat="@upload", msg_id=msg_id, private=0)
    return await a.process_file(msg_id, uid, a.CFG, a.STORE, cm, bot_id=bot_id, job_id=job)


def reset():
    """هر تست از صفر: فایل‌ها و لینک‌های تست قبلی دوباره استفاده نشوند."""
    for table in ("quota", "links", "jobs"):
        a.STORE.db.execute(f"DELETE FROM {table}")
    relay._found.clear()
    relay.ACTIVE.clear()
    for entry in os.scandir(a.CFG.files_dir):
        os.remove(entry.path)


class E2E(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        reset()
        self.reader = Reader()

        @asynccontextmanager
        async def bot_reader(bot_id):
            yield self.reader

        patch = mock.patch.object(bots, "bot_reader", bot_reader)
        patch.start()
        self.addCleanup(patch.stop)
        self.http = TestClient(TestServer(a.make_web_app()))
        await self.http.start_server()

    async def asyncTearDown(self):
        await self.http.close()

    async def run_file(self, **kw):
        return await run(reader=self.reader, **kw)

    async def get(self, res, method="GET", **headers):
        r = await self.http.request(method, res["url"].replace("http://placeholder", ""), headers=headers)
        return r.status, await r.read(), r.headers

    def used(self, uid):
        day = core.quota_day(time.time(), a.CFG.reset_hour, a.CFG.tz_min)
        return a.CFG.free_daily - a.STORE.remaining(uid, day, a.CFG.free_daily)

    async def test_instant_link_streams_without_disk_and_charges_once(self):
        res = await self.run_file()
        self.assertEqual((res["size"], res["max"], self.used(1)), (len(DATA), None, len(DATA)))
        status, body, headers = await self.get(res)
        self.assertEqual((status, body), (200, DATA))
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual((await self.get(res, Range="bytes=100-199"))[:2], (206, DATA[100:200]))
        self.assertEqual((await self.get(res, "HEAD"))[0], 200)
        self.assertEqual((await self.run_file())["link_id"], res["link_id"])
        self.assertEqual((self.used(1), os.listdir(a.CFG.files_dir)), (len(DATA), []))

    async def test_expired_revoked_forged(self):
        res = await self.run_file()
        self.reader.docs[6] = 2
        res2 = await self.run_file(msg_id=6)
        a.STORE.db.execute("UPDATE links SET expires_at = 1 WHERE id = ?", (res["link_id"],))
        a.STORE.revoke(res2["link_id"])
        self.assertEqual((await self.get(res))[0], 410)
        self.assertEqual((await self.get(res2))[0], 410)
        for row in a.STORE.expired_links():
            a.purge(row)
        self.assertEqual((await self.get(res))[0], 404)
        self.assertEqual((await self.get({"url": "/d/bad.token"}))[0], 404)

    async def test_old_telegram_link_downloads_are_closed(self):
        res = await self.run_file()
        a.STORE.db.execute("UPDATE jobs SET chat = 'name' WHERE link_id = ?", (res["link_id"],))
        status, body, _ = await self.get(res)
        self.assertEqual(status, 410)
        self.assertIn("فوروارد", body.decode())

    async def test_refusals_cost_nothing(self):
        protected, foreign, gone = Reader(noforwards=True), Reader(uid=2), Reader()
        gone.msg = None
        text, unsized = Reader(), Reader()
        text.msg.document = None
        unsized.msg.file.size = None
        for reader in (protected, foreign, gone, text, unsized):
            with self.assertRaises(a.UserError):
                await run(reader=reader)
        self.assertEqual((self.used(1), a.STORE.one("SELECT COUNT(*) c FROM links")["c"]), (0, 0))

    async def test_reader_sessions_are_purged_and_nothing_else(self):
        a.STORE.seen(0, 5)
        a.STORE.post(0, 5, "wallet", 700, "topup", "purge", "purge")
        a.STORE.db.execute("INSERT INTO readers (label, enc) VALUES ('reader1', 'secret')")
        a.STORE.db.execute("INSERT OR REPLACE INTO reader_state (label) VALUES ('reader1')")
        os.makedirs(os.path.join(a.CFG.data, "backups"), exist_ok=True)
        paths = [os.path.join(a.CFG.data, n) for n in
                 ("readers.json", "readers.json.tmp", os.path.join("backups", "readers.json.bak"))]
        for path in paths:
            with open(path, "w") as f:
                f.write("secret")
        a.purge_readers()
        a.purge_readers()  # تکرارش بی‌اثر است
        self.assertFalse(any(os.path.exists(p) for p in paths))
        for table in ("readers", "reader_state", "reader_flood"):
            self.assertIsNone(a.STORE.one(f"SELECT 1 FROM {table}"))
        self.assertEqual((a.STORE.balance(0, 5), a.STORE.user(0, 5)["user_id"]), (700, 5))

    async def test_recover_removes_orphans_only(self):
        res = await self.run_file()
        orphan = os.path.join(a.CFG.files_dir, "partial")
        open(orphan, "wb").close()
        a.STORE.reserve(1, "2000-01-01", 5, 10)
        a.STORE.recover(a.CFG.files_dir)
        self.assertFalse(os.path.exists(orphan))
        self.assertEqual(a.STORE.remaining(1, "2000-01-01", 10), 10)
        self.assertEqual((await self.get(res))[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
