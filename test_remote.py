"""حالت پیش‌فرض: Stream مستقیم از تلگرام، بدون ذخیره روی دیسک، با Range."""
import os, asyncio, unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest import mock

import aiohttp
from aiohttp.test_utils import TestServer, TestClient

import test_platform as tp
import sarfix_app as a
import sarfix_bots as bots
import sarfix_downloads as downloads
import sarfix_remote as remote
import sarfix_stream as stream

DATA = bytes(range(256)) * 6000  # حدود ۱.۵ مگابایت: چند تکه‌ی ۵۱۲ کیلوبایتی
MB = 1024 ** 2


class Telegram(tp.base.Reader):
    def __init__(self):
        super().__init__()
        self.offsets, self.fail_after, self.failures, self.dead_from = [], None, 0, len(DATA)
        self.msg.file.size = len(DATA)

    async def download_media(self, *args, **kwargs):
        raise AssertionError("stream mode must not download to disk")

    def iter_download(self, media, offset=0, request_size=0, file_size=None, dc_id=None):
        assert offset % request_size == 0
        self.offsets.append(offset)

        async def chunks():
            for n, at in enumerate(range(offset, len(DATA), request_size)):
                if self.failures and n == self.fail_after:
                    self.failures -= 1
                    raise ConnectionError("cut")
                if at >= self.dead_from:
                    raise ConnectionError("dead")
                yield DATA[at:at + request_size]

        return chunks()


class Remote(tp.Engine):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.reader = self.tg = Telegram()
        self.http = TestClient(TestServer(a.make_web_app()))
        await self.http.start_server()
        more = [mock.patch.object(a.CFG, "save_to_disk", False), mock.patch.object(remote, "BACKOFF", 0),
                # هیچ فضای آزادی نیست؛ حالت Stream نباید اهمیت بدهد
                mock.patch.object(a.shutil, "disk_usage", lambda p: NS(free=0, total=0))]
        [p.start() for p in more]
        self.patches += more

    async def asyncTearDown(self):
        await self.http.close()
        self.assertEqual(remote.ACTIVE, {})
        await super().asyncTearDown()

    async def url(self, uid=5, msg=5):
        said = await self.link(uid, msg)
        self.assertIn("/d/", said)
        return "/d/" + said.split("/d/")[1].split()[0]

    async def get(self, url, **headers):
        return await self.http.get(url, headers=headers)

    def row(self):
        return self.s.one("SELECT * FROM links ORDER BY id DESC")

    async def test_full_download_writes_nothing_and_charges_once(self):
        url = await self.url()
        self.assertEqual((self.jobs()[0]["status"], self.row()["state"], self.tg.offsets), ("done", "ready", []))
        r = await self.get(url)
        self.assertEqual((r.status, int(r.headers["Content-Length"]), r.headers["Accept-Ranges"]),
                         (200, len(DATA), "bytes"))
        self.assertEqual(await r.read(), DATA)
        self.assertEqual(os.listdir(a.CFG.files_dir), [])
        self.assertEqual(await self.url(), url)  # همان لینک
        self.assertEqual(tuple(self.used()), (len(DATA), 0))

    async def test_ranges(self):
        url = await self.url()
        n = len(DATA)
        for header, first, stop in (("bytes=0-99", 0, 100), (f"bytes={MB + 7}-", MB + 7, n), ("bytes=-500", n - 500, n),
                                    ("bytes=524287-524288", 524287, 524289)):
            r = await self.get(url, Range=header)
            self.assertEqual((r.status, r.headers["Content-Range"]), (206, f"bytes {first}-{stop - 1}/{n}"), header)
            self.assertEqual(await r.read(), DATA[first:stop], header)
        self.assertEqual(self.tg.offsets, [0, MB, n // (MB // 2) * (MB // 2), 0])
        self.assertEqual((await self.get(url, Range=f"bytes={n}-")).status, 416)
        head = await self.http.head(url)
        self.assertEqual((head.status, int(head.headers["Content-Length"]), len(self.tg.offsets)), (200, n, 4))

    async def test_telegram_cut_resumes_from_the_same_byte(self):
        url = await self.url()
        self.tg.fail_after, self.tg.failures = 1, 1
        self.assertEqual(await (await self.get(url)).read(), DATA)
        self.assertEqual(self.tg.offsets, [0, MB // 2])

    async def test_persistent_failure_is_never_a_complete_file(self):
        url = await self.url()
        self.tg.dead_from = 0
        self.assertEqual((await self.get(url)).status, 503)  # پیش از سرآیندها
        self.tg.dead_from = MB // 2
        r = await self.get(url)
        with self.assertRaises(aiohttp.ClientPayloadError):
            await r.read()

    async def test_failed_open_does_not_use_up_a_download(self):
        url = await self.url()
        self.tg.fail_after, self.tg.failures = 0, 99
        await self.get(url)
        self.assertEqual(self.row()["downloads"], 0)

    async def test_protected_changed_or_blocked_is_refused(self):
        url = await self.url()
        self.tg.msg.noforwards = True
        self.assertEqual((await self.get(url)).status, 410)
        self.tg.msg.noforwards = False
        self.tg.msg.document = NS(id=999)
        self.assertEqual((await self.get(url)).status, 410)
        self.s.block(5)
        self.assertEqual((await self.get(url)).status, 410)
        self.assertEqual(self.tg.offsets, [])

    async def test_uploaded_file_is_read_through_the_bot(self):
        tg = self.tg
        tg.msg.peer_id = NS(user_id=5)

        @asynccontextmanager
        async def bot_reader(bot_id):
            yield tg

        with mock.patch.object(bots, "bot_reader", bot_reader):
            await downloads.enqueue(self.mother.bot, 0, 5, downloads.upload_info(5))
            await self.settle()
            row = self.row()
            url = a.link_url(row, a.CFG, self.s)
            r = await self.get("/d/" + url.split("/d/")[1])
            self.assertEqual(await r.read(), DATA)
            tg.msg.peer_id = NS(user_id=6)
            self.assertEqual((await self.get("/d/" + url.split("/d/")[1])).status, 410)

    async def test_restart_cleans_old_files_but_keeps_links_database_and_sessions(self):
        with mock.patch.object(a.CFG, "save_to_disk", True), \
                mock.patch.object(a.shutil, "disk_usage", lambda p: NS(free=10 ** 10)):
            self.tg.download_media = tp.base.Reader.download_media.__get__(self.tg)
            self.tg.msg.file.size = len(tp.base.DATA)
            url = await self.url()
        path = self.row()["path"]
        self.assertTrue(os.path.exists(path))
        for name in (stream.part(path), os.path.join(a.CFG.files_dir, "half.part")):
            with open(name, "wb") as f:
                f.write(b"x")
        keep = [os.path.join(a.CFG.data, n) for n in ("readers.json.test", "x.session")]
        for name in keep:
            open(name, "w").close()
        before = self.s.one("SELECT COUNT(*) c FROM links")["c"]
        self.s.recover(a.CFG.files_dir)
        a.sweep()
        self.assertEqual(os.listdir(a.CFG.files_dir), [])
        self.assertTrue(all(map(os.path.exists, keep)))
        self.assertEqual(self.s.one("SELECT COUNT(*) c FROM links")["c"], before)
        self.tg.msg.file.size = len(tp.base.DATA)
        # لینک قدیمی حالا مستقیم از تلگرام خوانده می‌شود
        self.tg.iter_download = lambda *_, **__: _once(tp.base.DATA)
        self.assertEqual(await (await self.get(url)).read(), tp.base.DATA)
        for name in keep:
            os.remove(name)


async def _once(data):
    yield data


for _name in [n for n in dir(tp.Engine) if n.startswith("test_") and n not in Remote.__dict__]:
    setattr(Remote, _name, None)  # تست‌های کلاس پایه دوباره اجرا نشوند

if __name__ == "__main__":
    unittest.main(defaultTest="Remote")
