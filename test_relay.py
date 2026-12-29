"""حالت پیش‌فرض: ارسال مستقیم از تلگرام بدون دیسک — Range، ادامه، خطا، مجوز و پاکسازی فایل‌های قبلی."""
import os, asyncio, unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest import mock

import aiohttp
from aiohttp.test_utils import TestServer, TestClient
from telethon import TelegramClient, functions, types
from telethon.sessions import StringSession

import test_platform as tp
import test_part2 as part2
import sarfix_app as a
import sarfix_bots as bots
import sarfix_downloads as downloads
import sarfix_relay as relay
import sarfix_stream as stream
import reader_setup_bot as rs

DATA = tp.base.DATA
STEP = 64 * 1024  # قطعه‌ی کوچک تا چند قطعه و مرزها آزموده شوند


class Telegram(tp.base.Reader):
    """iter_download ساختگی با همان قرارداد: قطعه‌ها از offset مضرب request_size."""

    def __init__(self):
        super().__init__()
        self.offsets, self.fail_at, self.failures, self.gate, self.served = [], None, 0, None, 0

    async def download_media(self, msg, file, progress_callback=None):
        raise AssertionError("در حالت پیش‌فرض نباید فایلی روی دیسک دانلود شود")

    async def iter_download(self, target, *, offset, request_size, file_size):
        assert offset % request_size == 0 and file_size == len(DATA)
        self.offsets.append(offset)
        for pos in range(offset, len(DATA), request_size):
            if self.fail_at is not None and pos >= self.fail_at and self.failures:
                self.failures -= 1
                raise ConnectionError("cut")
            if self.gate and pos >= STEP:
                await self.gate.wait()
            self.served += 1
            yield DATA[pos:pos + request_size]


class Relay(tp.Engine):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.s.set_setting("save_files", "")  # پیش‌فرض
        self.reader = self.tg = Telegram()
        relay._found.clear()
        relay._pool.clear()
        relay.ACTIVE.clear()
        self.http = TestClient(TestServer(a.make_web_app()))
        await self.http.start_server()
        more = [mock.patch.object(relay, "CHUNK", STEP), mock.patch.object(stream, "BACKOFF", 0)]
        [p.start() for p in more]
        self.patches += more

    async def asyncTearDown(self):
        await downloads.shutdown()
        await self.http.close()
        stream.CLOSING = False
        await super().asyncTearDown()

    async def url(self, uid=5, msg=5):
        out = await self.link(uid, msg)
        self.assertIn("/d/", out)
        return "/d/" + out.split("/d/")[-1].split()[0]

    async def get(self, url, method="GET", **headers):
        r = await self.http.request(method, url, headers=headers)
        return r.status, await r.read(), r.headers

    def row(self):
        return self.s.one("SELECT * FROM links ORDER BY id DESC")

    def files(self):
        return os.listdir(a.CFG.files_dir)

    async def test_default_link_is_instant_and_nothing_touches_disk(self):
        self.assertFalse(a.saving_files())
        with mock.patch.object(a.shutil, "disk_usage", lambda p: NS(free=0)):  # دیسک پر مهم نیست
            url = await self.url()
        self.assertEqual((self.jobs()[0]["status"], self.row()["state"], tuple(self.used())),
                         ("done", "ready", (len(DATA), 0)))
        self.assertEqual((self.tg.offsets, self.files()), ([], []))  # هنوز چیزی از تلگرام خوانده نشده
        status, body, headers = await self.get(url)
        self.assertEqual((status, body, headers["Content-Length"], headers["Accept-Ranges"]),
                         (200, DATA, str(len(DATA)), "bytes"))
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual((self.files(), relay._pool), ([], {}))  # اتصال Reader هم بسته شده

    async def test_ranges(self):
        url = await self.url()
        size = len(DATA)
        for header, first, stop in (("bytes=0-0", 0, 1), ("bytes=100-199", 100, 200),
                                    (f"bytes={STEP - 1}-{STEP}", STEP - 1, STEP + 1),
                                    (f"bytes={3 * STEP + 7}-", 3 * STEP + 7, size),
                                    ("bytes=-100", size - 100, size), ("bytes=10-99999999", 10, size)):
            status, body, headers = await self.get(url, Range=header)
            self.assertEqual((status, body, headers["Content-Range"], headers["Content-Length"]),
                             (206, DATA[first:stop], f"bytes {first}-{stop - 1}/{size}", str(stop - first)), header)
            self.assertEqual(self.tg.offsets[-1], first - first % STEP)  # فقط از همان‌جا خوانده می‌شود
        before = len(self.tg.offsets)
        status, _, headers = await self.get(url, Range=f"bytes={size}-")
        self.assertEqual((status, headers["Content-Range"]), (416, f"bytes */{size}"))
        status, body, headers = await self.get(url, "HEAD")
        self.assertEqual((status, body, headers["Content-Length"]), (200, b"", str(size)))
        self.assertEqual(len(self.tg.offsets), before)

    async def test_parallel_ranges_share_one_reader_and_resume_after_disconnect(self):
        url = await self.url()
        opened = len(self.calls)
        self.tg.gate = asyncio.Event()
        r = await self.http.get(url)
        first = await r.content.readexactly(1000)
        other = asyncio.create_task(self.get(url, Range=f"bytes={2 * STEP}-"))
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.calls) - opened, 1)
        self.tg.gate.set()
        self.assertEqual((await other)[1], DATA[2 * STEP:])
        r.close()  # اینترنت کاربر قطع شد
        status, body, _ = await self.get(url, Range="bytes=1000-")
        self.assertEqual((status, first + body), (206, DATA))

    async def held(self, url):
        """دریافتی که وسط کار مانده و جایش را نگه داشته."""
        r = await self.http.get(url)
        await r.content.readexactly(STEP)
        return r

    async def freed(self):
        for _ in range(100):
            if not relay.ACTIVE:
                return
            await asyncio.sleep(0.02)
        self.fail(f"slots not released: {relay.ACTIVE}")

    async def test_connections_per_link_are_capped_and_refusal_costs_nothing(self):
        self.assertEqual((self.s.setting("stream_per_link"), self.s.setting("stream_total")), ("8", "32"))
        self.s.set_setting("stream_per_link", "2")
        self.s.grant(77, 0, 1)
        url = "/d/" + (await self.say(self.mother, 5, "https://t.me/c/77/5")).split("/d/")[-1].split()[0]
        self.tg.gate = asyncio.Event()
        one = await self.held(url)
        two = await self.held(url)
        used = self.row()["downloads"]
        status, _, headers = await self.get(url)
        self.assertEqual((status, headers["Retry-After"], self.row()["downloads"]), (503, "10", used))
        self.assertEqual((await self.get(url, "HEAD"))[0], 200)  # HEAD جا نمی‌گیرد
        one.close()
        self.tg.gate.set()
        self.assertEqual(await two.read(), DATA[STEP:])
        await self.freed()
        self.assertEqual((await self.get(url, Range="bytes=5-"))[:2], (206, DATA[5:]))

    async def test_total_connections_are_capped_across_links(self):
        self.s.set_setting("stream_total", "1")
        mine = await self.url(5, 5)
        theirs = await self.url(6, 6)
        self.tg.gate = asyncio.Event()
        one = await self.held(mine)
        self.assertEqual((await self.get(theirs))[0], 503)
        one.close()  # قطع کاربر هم جا را پس می‌دهد
        self.tg.gate.set()
        await self.freed()
        self.assertEqual((await self.get(theirs))[:2], (200, DATA))

    async def test_failed_source_releases_its_slot(self):
        self.s.set_setting("stream_total", "1")
        url = await self.url()
        msg, self.tg.msg = self.tg.msg, None
        self.assertEqual((await self.get(url))[0], 410)
        self.tg.msg = msg
        relay._found.clear()
        self.assertEqual(relay.ACTIVE, {})
        self.assertEqual((await self.get(url))[:2], (200, DATA))

    async def test_error_in_the_middle_continues_from_the_same_byte(self):
        url = await self.url()
        self.tg.fail_at, self.tg.failures = 2 * STEP, 1
        self.assertEqual((await self.get(url))[:2], (200, DATA))
        self.assertEqual(self.tg.offsets, [0, 2 * STEP])

    async def test_permanent_error_is_never_a_complete_file(self):
        url = await self.url()
        self.tg.fail_at, self.tg.failures = 2 * STEP, 99
        r = await self.http.get(url)
        got = await r.content.readexactly(2 * STEP)
        with self.assertRaises(aiohttp.ClientPayloadError):
            await r.read()
        self.tg.failures = 0  # بعداً ادامه می‌دهد
        self.assertEqual(got + (await self.get(url, Range=f"bytes={2 * STEP}-"))[1], DATA)

    async def test_unavailable_source_does_not_spend_a_private_download(self):
        self.s.grant(77, 0, 1)
        url = "/d/" + (await self.say(self.mother, 5, "https://t.me/c/77/5")).split("/d/")[-1].split()[0]
        msg = self.tg.msg
        self.tg.msg = None
        self.assertEqual((await self.get(url))[0], 410)  # پیام پاک شده
        self.tg.msg = msg
        relay._found.clear()

        @asynccontextmanager
        async def down(label=None):
            raise ConnectionError("down")
            yield

        with mock.patch.object(rs, "reader", down):
            status, _, headers = await self.get(url)
        self.assertEqual((status, headers["Retry-After"], self.row()["downloads"]), (503, "10", 0))
        self.assertEqual((await self.get(url))[:2], (200, DATA))
        self.assertEqual((await self.get(url))[0], 200)
        self.assertEqual((await self.get(url))[0], 410)  # سقف دو دریافت

    async def test_protection_revocation_and_block_are_checked_on_every_fetch(self):
        url = await self.url()
        self.tg.msg.noforwards = True
        status, body, _ = await self.get(url)
        self.assertEqual(status, 410)
        self.assertIn("محافظت", body.decode())
        self.tg.msg.noforwards = False
        self.tg.gate = asyncio.Event()
        r = await self.http.get(url)
        await r.content.readexactly(STEP)
        self.s.block(5)
        self.tg.gate.set()
        with self.assertRaises(aiohttp.ClientPayloadError):
            await r.read()
        self.assertEqual((await self.get(url))[0], 410)

    async def test_link_expiring_mid_transfer_still_finishes(self):
        url = await self.url()
        self.tg.gate = asyncio.Event()
        r = await self.held(url)
        self.s.db.execute("UPDATE links SET expires_at = 1")
        a.sweep()
        self.assertEqual(self.row()["deleted"], 1)
        self.tg.gate.set()
        self.assertEqual(await r.read(), DATA[STEP:])
        self.assertIn((await self.get(url))[0], (404, 410))

    async def test_changed_media_is_refused(self):
        url = await self.url()
        self.tg.msg.document = NS(id=99)
        self.assertEqual((await self.get(url))[0], 410)

    async def test_same_user_again_is_one_link_one_charge(self):
        one = await self.url()
        self.assertEqual(await self.url(), one)
        self.assertEqual((self.s.one("SELECT COUNT(*) c FROM links")["c"], tuple(self.used())), (1, (len(DATA), 0)))
        self.assertEqual((await self.get(one))[1], DATA)

    async def test_old_files_are_deleted_and_old_links_keep_working(self):
        self.s.set_setting("save_files", "1")  # لینکی که نسخه‌ی قبل روی دیسک ساخته
        saver = tp.base.Reader()
        self.reader = saver
        url = await self.url()
        self.assertTrue(os.path.exists(self.row()["path"]))
        for name in ("abc.part", "orphan.part.bin", "leftover"):
            open(os.path.join(a.CFG.files_dir, name), "wb").close()
        keep = [os.path.join(a.CFG.data, n) for n in ("readers.json", "sarfix.db", "sarfix.db.before-v1")]
        made = [p for p in keep if not os.path.exists(p)]
        for p in made:
            open(p, "wb").close()
        self.s.set_setting("save_files", "")
        self.reader = self.tg
        self.assertEqual(a.sweep(), (0, 4))
        self.s.recover(a.CFG.files_dir)
        self.assertEqual(self.files(), [])
        self.assertTrue(all(os.path.exists(p) for p in keep))
        self.assertEqual((await self.get(url, Range="bytes=5-"))[:2], (206, DATA[5:]))
        self.assertEqual(tuple(self.used()), (len(DATA), 0))
        for p in made:
            os.remove(p)

    async def test_disk_download_interrupted_by_the_deploy_finishes_without_disk(self):
        self.s.set_setting("save_files", "1")
        started = asyncio.Event()

        class Slow(tp.base.Reader):
            async def download_media(self, msg, file, progress_callback=None):
                with open(file, "wb") as f:
                    f.write(DATA[:10])
                started.set()
                await asyncio.sleep(30)

        self.reader = Slow()
        await self.link(5, wait=False)
        await asyncio.wait_for(started.wait(), 5)
        await downloads.shutdown()
        self.s.set_setting("save_files", "")
        self.reader = self.tg
        self.s.recover(a.CFG.files_dir)
        a.sweep()
        await downloads.resume()
        await self.settle()
        url = a.link_url(self.row())
        self.assertEqual((self.jobs()[0]["status"], self.row()["state"], tuple(self.used()), self.files()),
                         ("done", "ready", (len(DATA), 0), []))
        self.assertEqual((await self.get(url.replace(a.CFG.base_url, "")))[1], DATA)

    async def test_sent_file_streams_through_the_bot(self):
        part2.FILES.clear()
        msg = NS(id=1, peer_id=NS(user_id=5), photo=None, document=True, noforwards=False,
                 file=NS(size=len(DATA), name="فیلم.mp4", ext=".mp4"))
        tg = self.tg

        class Bot:
            async def get_messages(self, ent, ids):
                return msg

            iter_download = tg.iter_download

        @asynccontextmanager
        async def bot_reader(bot_id):
            yield Bot()

        with mock.patch.object(bots, "bot_reader", bot_reader):
            self.n += 1
            update = {"update_id": self.n, "message": {
                "message_id": self.n, "date": 1, "chat": {"id": 5, "type": "private"},
                "from": {"id": 5, "is_bot": False, "first_name": "u"},
                "document": {"file_id": "f", "file_unique_id": "u"}}}
            await self.mother.process_update(tp.Update.de_json(update, self.mother.bot))
            await self.settle()
            text = "\n".join(str(p.get("text", "")) for _, _, p in tp.FakeTelegram.calls)
            url = "/d/" + text.split("/d/")[-1].split()[0]
            self.assertEqual((await self.get(url, Range="bytes=7-"))[:2], (206, DATA[7:]))
        self.assertEqual(self.files(), [])


class RealTelethon(unittest.IsolatedAsyncioTestCase):
    """iter_download خود Telethon؛ فقط پاسخ سرور ساختگی است و قواعد upload.getFile بررسی می‌شوند."""

    async def asyncSetUp(self):
        self.blob = os.urandom(3 * relay.CHUNK + 1234)
        self.client = TelegramClient(StringSession(), 1, "x")

        async def call(sender, request, ordered=False, flood_sleep_threshold=None):
            self.assertIsInstance(request, functions.upload.GetFileRequest)
            offset, limit = request.offset, request.limit
            self.assertEqual((offset % 4096, limit % 4096, 1024 ** 2 % limit), (0, 0, 0))
            self.assertEqual(offset // 1024 ** 2, (offset + limit - 1) // 1024 ** 2)
            return types.upload.File(types.storage.FileUnknown(), 0, self.blob[offset:offset + limit])

        self.client._call = call

    async def read(self, msg, offset, size):
        source = relay.TelegramFile("k", size, [], None, a.Gate(lambda: 3), 1, None)
        source.client, source.msg = self.client, msg
        return b"".join([bytes(c) async for c in source.chunks(offset)])

    async def test_document_from_any_offset(self):
        size = len(self.blob)
        document = types.Document(id=1, access_hash=2, file_reference=b"r", date=None, mime_type="a/b",
                                  size=size, dc_id=0, attributes=[])
        msg = NS(photo=None, document=document)
        for offset in (0, 1, relay.CHUNK, relay.CHUNK + 4097, 2 * relay.CHUNK - 1, size - 1):
            self.assertEqual(await self.read(msg, offset, size), self.blob[offset:], offset)

    async def test_photo_uses_the_largest_size(self):
        photo = types.Photo(id=1, access_hash=2, file_reference=b"r", date=None, dc_id=0, sizes=[
            types.PhotoSizeProgressive("y", 10, 10, [100, len(self.blob)]), types.PhotoSize("m", 5, 5, 50)])
        target, options = relay.location(NS(photo=photo, document=None))
        self.assertEqual((target.thumb_size, options), ("y", {"dc_id": 0}))
        self.assertEqual(await self.read(NS(photo=photo), 10, len(self.blob)), self.blob[10:])


for _name in [n for n in dir(tp.Engine) if n.startswith("test_") and n not in Relay.__dict__]:
    setattr(Relay, _name, None)  # تست‌های کلاس پایه دوباره اجرا نشوند

if __name__ == "__main__":
    unittest.main(defaultTest=["Relay", "RealTelethon"])
