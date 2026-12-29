"""ارسال مستقیم فایل فورواردشده از تلگرام بدون دیسک — Range، ادامه، خطا، سقف‌ها و محافظت."""
import os, asyncio, unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest import mock

import aiohttp
from aiohttp.test_utils import TestServer, TestClient
from telethon import TelegramClient, functions, types
from telethon.sessions import StringSession

import test_platform as tp
import sarfix_app as a
import sarfix_bots as bots
import sarfix_downloads as downloads
import sarfix_relay as relay
import sarfix_stream as stream

DATA = tp.base.DATA
STEP = 64 * 1024  # قطعه‌ی کوچک تا چند قطعه و مرزها آزموده شوند
BOT_READER = bots.bot_reader  # نسخه‌ی واقعی؛ Engine آن را ساختگی می‌کند


class Telegram(tp.base.Reader):
    """iter_download ساختگی با همان قرارداد: قطعه‌ها از offset مضرب request_size."""

    def __init__(self):
        super().__init__(uid=5)
        self.lookups, self.running, self.peak = 0, 0, 0
        self.offsets, self.fail_at, self.failures, self.gate, self.served = [], None, 0, None, 0

    async def get_messages(self, ent, ids):
        self.lookups += 1
        return await super().get_messages(ent, ids)

    async def iter_download(self, target, *, offset, request_size, file_size):
        assert offset % request_size == 0 and file_size == len(DATA)
        self.offsets.append(offset)
        for pos in range(offset, len(DATA), request_size):
            if self.fail_at is not None and pos >= self.fail_at and self.failures:
                self.failures -= 1
                raise ConnectionError("cut")
            if self.gate and pos >= STEP:
                await self.gate.wait()
            self.running += 1
            self.peak = max(self.peak, self.running)
            await asyncio.sleep(0.005)
            self.running -= 1
            self.served += 1
            yield DATA[pos:pos + request_size]


class Relay(tp.Engine):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.reader = self.tg = Telegram()
        relay._found.clear()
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

    async def url(self, uid=5, file=1):
        out = await self.link(uid, file)
        self.assertIn("/d/", out)
        return "/d/" + out.split("/d/")[-1].split()[0]

    async def get(self, url, method="GET", **headers):
        r = await self.http.request(method, url, headers=headers)
        return r.status, await r.read(), r.headers

    def row(self):
        return self.s.one("SELECT * FROM links ORDER BY id DESC")

    def files(self):
        return os.listdir(a.CFG.files_dir)

    async def test_link_is_instant_and_nothing_touches_disk(self):
        url = await self.url()
        self.assertEqual((self.jobs()[0]["status"], self.row()["state"], tuple(self.used())),
                         ("done", "ready", (len(DATA), 0)))
        self.assertEqual((self.tg.offsets, self.files()), ([], []))  # هنوز چیزی از تلگرام خوانده نشده
        status, body, headers = await self.get(url)
        self.assertEqual((status, body, headers["Content-Length"], headers["Accept-Ranges"]),
                         (200, DATA, str(len(DATA)), "bytes"))
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(self.files(), [])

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

    async def test_parallel_ranges_share_one_lookup_and_resume_after_disconnect(self):
        url = await self.url()
        looked = self.tg.lookups
        self.tg.gate = asyncio.Event()
        r = await self.http.get(url)
        first = await r.content.readexactly(1000)
        other = asyncio.create_task(self.get(url, Range=f"bytes={2 * STEP}-"))
        await asyncio.sleep(0.1)
        self.assertEqual(self.tg.lookups - looked, 1)
        self.tg.gate.set()
        self.assertEqual((await other)[1], DATA[2 * STEP:])
        r.close()  # اینترنت کاربر قطع شد
        status, body, _ = await self.get(url, Range="bytes=1000-")
        self.assertEqual((status, first + body), (206, DATA))

    async def test_concurrent_telegram_fetches_follow_the_setting(self):
        urls = [await self.url(file=n) for n in (1, 2, 3)]
        self.s.set_setting("max_concurrent", "1")
        self.tg.peak = 0
        got = await asyncio.gather(*(self.get(u) for u in urls))
        self.assertEqual([g[1] for g in got], [DATA] * 3)
        self.assertEqual(self.tg.peak, 1)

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
        url = await self.url()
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
        mine = await self.url(5, 1)
        theirs = await self.url(6, 2)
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

    async def test_unavailable_source_does_not_count_a_download(self):
        url = await self.url()
        msg, self.tg.msg = self.tg.msg, None
        self.assertEqual((await self.get(url))[0], 410)  # پیام پاک شده
        self.tg.msg = msg
        relay._found.clear()

        @asynccontextmanager
        async def down(bot_id):
            raise ConnectionError("down")
            yield

        with mock.patch.object(bots, "bot_reader", down):
            status, _, headers = await self.get(url)
        self.assertEqual((status, headers["Retry-After"], self.row()["downloads"]), (503, "10", 0))
        self.assertEqual((await self.get(url))[:2], (200, DATA))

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
        self.tg.docs = dict.fromkeys(self.tg.docs, 99)
        self.assertEqual((await self.get(url))[0], 410)

    async def test_same_user_again_is_one_link_one_charge(self):
        one = await self.url()
        self.assertEqual(await self.url(), one)
        self.assertEqual((self.s.one("SELECT COUNT(*) c FROM links")["c"], tuple(self.used())), (1, (len(DATA), 0)))
        self.assertEqual((await self.get(one))[1], DATA)

    async def test_forwarded_file_over_20mb_streams_through_the_bots_own_session(self):
        """مسیر کامل با bot_reader واقعی: ورود با توکن ربات، پیام، و Range از انتهای فایل بزرگ."""
        big = os.urandom(21 * tp.MB + 123)
        tg = Telegram()
        tg.msg.file.size, tg.msg.file.name = len(big), "فیلم.mp4"
        tg.data = big
        logins = []

        class Client:
            def __init__(self, *args, **kwargs):
                self.on = False

            def is_connected(self):
                return self.on

            async def start(self, bot_token):
                logins.append(bot_token)
                self.on = True

            async def disconnect(self):
                self.on = False

            get_messages = tg.get_messages

            async def iter_download(self, target, *, offset, request_size, file_size):
                assert offset % request_size == 0 and file_size == len(big)
                tg.offsets.append(offset)
                for pos in range(offset, len(big), request_size):
                    yield big[pos:pos + request_size]

        self.s.set_plan("free", "volume_bytes", 100 * tp.MB)
        self.reader = tg
        with mock.patch.object(bots, "bot_reader", BOT_READER), mock.patch.object(bots, "TelegramClient", Client), \
                mock.patch.object(relay, "CHUNK", 512 * 1024):
            url = await self.url()
            start = 20 * tp.MB + 7
            status, body, headers = await self.get(url, Range=f"bytes={start}-")
            self.assertEqual((status, body, headers["Content-Range"]),
                             (206, big[start:], f"bytes {start}-{len(big) - 1}/{len(big)}"))
            self.assertEqual(tg.offsets[-1], 20 * tp.MB)
            self.assertEqual((await self.get(url))[:2], (200, big))
            await bots.close_reader(0)
        self.assertEqual((logins, self.files()), ([self.mother.bot.token], []))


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
        source = relay.TelegramFile("k", size, None, None, a.Gate(lambda: 3), 1)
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
