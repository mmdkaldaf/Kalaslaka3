"""دانلود Streaming: لینک فوری، قطع و ادامه، درخواست هم‌زمان، خطای وسط دریافت و Restart."""
import os, asyncio, unittest
from types import SimpleNamespace as NS
from unittest import mock

import aiohttp
from aiohttp.test_utils import TestServer, TestClient

import test_platform as tp
import sarfix_app as a
import sarfix_bots as bots
import sarfix_downloads as downloads
import sarfix_stream as stream

DATA = tp.base.DATA
HALF = len(DATA) // 2


class Telegram(tp.base.Reader):
    """نیمه‌ی اول فایل را می‌نویسد و تا release منتظر می‌ماند؛ fail یعنی همان‌جا قطع شود."""

    def __init__(self):
        super().__init__()
        self.downloads, self.fail = 0, None
        self.half, self.release = asyncio.Event(), asyncio.Event()

    async def download_media(self, msg, file, progress_callback=None):
        self.downloads += 1
        with open(file, "wb") as f:
            f.write(DATA[:HALF])
            f.flush()
            self.half.set()
            await self.release.wait()
            if self.fail:
                raise self.fail
            f.write(DATA[HALF:])
        return file


class Streaming(tp.Engine):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.reader = self.tg = Telegram()
        self.http = TestClient(TestServer(a.make_web_app()))
        await self.http.start_server()
        self.patches.append(mock.patch.object(stream, "POLL", 0.02))
        self.patches[-1].start()

    async def asyncTearDown(self):
        await downloads.shutdown()
        await self.http.close()
        stream.CLOSING = False
        await super().asyncTearDown()

    async def start(self, uid=5, msg=5):
        """درخواست کاربر؛ لینکی که پیش از پایان دریافت فرستاده شده برمی‌گردد."""
        before = len(tp.FakeTelegram.calls)
        await self.link(uid, msg, wait=False)
        for _ in range(250):
            for _, _, p in tp.FakeTelegram.calls[before:]:
                text = str(p.get("text", ""))
                if "/d/" in text:
                    return "/d/" + text.split("/d/")[1].split()[0]
            await asyncio.sleep(0.02)
        self.fail("no link")

    async def open(self, url, **headers):
        return await self.http.get(url, headers=headers)

    def link_row(self):
        return self.s.one("SELECT * FROM links ORDER BY id DESC")

    async def test_link_at_once_with_full_size_then_disconnect_and_resume(self):
        url = await self.start()
        self.assertEqual(self.jobs()[0]["status"], "running")
        r = await self.open(url)
        self.assertEqual((r.status, int(r.headers["Content-Length"]), r.headers["Accept-Ranges"]),
                         (200, len(DATA), "bytes"))
        first = await r.content.readexactly(1000)
        r.close()  # اینترنت کاربر قطع شد
        await asyncio.sleep(0.1)
        self.tg.release.set()
        await self.settle()
        self.assertEqual((self.jobs()[0]["status"], self.link_row()["state"]), ("done", "ready"))
        r = await self.open(url, Range="bytes=1000-", **{"If-Range": r.headers["ETag"]})
        self.assertEqual((r.status, r.headers["Content-Range"]), (206, f"bytes 1000-{len(DATA) - 1}/{len(DATA)}"))
        self.assertEqual(first + await r.read(), DATA)
        self.assertEqual(tuple(self.used()), (len(DATA), 0))

    async def test_range_ahead_of_server_waits_for_bytes(self):
        url = await self.start()
        r = await self.open(url, Range=f"bytes={HALF + 10}-")
        self.assertEqual(r.status, 206)
        body = asyncio.create_task(r.read())
        await asyncio.sleep(0.1)
        self.assertFalse(body.done())
        self.tg.release.set()
        self.assertEqual(await body, DATA[HALF + 10:])

    async def test_two_users_one_telegram_download(self):
        one, two = await self.start(5), await self.start(6)
        self.assertNotEqual(one, two)
        bodies = [asyncio.create_task((await self.open(url)).read()) for url in (one, two)]
        await asyncio.sleep(0.1)
        self.tg.release.set()
        self.assertEqual(await asyncio.gather(*bodies), [DATA, DATA])
        await self.settle()
        self.assertEqual(self.tg.downloads, 1)
        self.assertEqual([j["status"] for j in self.jobs()], ["done", "done"])
        self.assertEqual(tuple(self.used()), (2 * len(DATA), 0))  # هر کاربر یک بار
        third = await self.link(7)  # فایل موجود: بدون دریافت دوباره
        self.assertIn("/d/", third)
        self.assertEqual(self.tg.downloads, 1)

    async def test_same_user_twice_is_one_link_and_one_charge(self):
        self.s.set_plan("free", "concurrency", 3)
        one = await self.start()
        self.assertEqual(await self.start(), one)
        self.tg.release.set()
        await self.settle()
        self.assertIn(one.split("/d/")[1], await self.link())
        self.assertEqual((self.tg.downloads, tuple(self.used())), (1, (len(DATA), 0)))
        self.assertEqual(self.s.one("SELECT COUNT(*) c FROM links")["c"], 1)

    async def test_one_of_two_cancels_and_the_other_continues(self):
        one, two = await self.start(5), await self.start(6)
        self.assertTrue(await downloads.cancel(self.jobs()[0]["id"]))
        self.assertEqual((await self.open(one)).status, 410)
        self.assertTrue(os.path.exists(stream.part(self.link_row()["path"])))  # کاربر دوم هنوز لازمش دارد
        self.tg.release.set()
        self.assertEqual(await (await self.open(two)).read(), DATA)
        await self.settle()
        self.assertEqual((self.tg.downloads, tuple(self.used())), (1, (len(DATA), 0)))

    async def test_cancel_after_opening_the_link_is_still_charged(self):
        url = await self.start()
        r = await self.open(url)
        await r.content.readexactly(HALF)
        self.assertTrue(await downloads.cancel(self.jobs()[0]["id"]))
        with self.assertRaises(aiohttp.ClientPayloadError):
            await r.read()
        await asyncio.sleep(0.1)
        self.assertEqual(tuple(self.used()), (len(DATA), 0))
        self.assertFalse(os.path.exists(stream.part(self.link_row()["path"])))

    async def test_error_in_the_middle_is_never_a_complete_file(self):
        self.s.set_setting("retry_count", "0")
        self.tg.fail = ConnectionError("cut")
        url = await self.start()
        r = await self.open(url)
        await r.content.readexactly(HALF)
        before = len(tp.FakeTelegram.calls)
        self.tg.release.set()
        with self.assertRaises(aiohttp.ClientPayloadError):
            await r.read()
        await self.settle()
        said = "\n".join(str(p.get("text", "")) for _, _, p in tp.FakeTelegram.calls[before:])
        self.assertIn("دیگر کار نمی‌کند", said)
        again = await self.open(url)
        self.assertEqual(again.status, 410)
        self.assertIn("کامل نشد", await again.text())
        row = self.link_row()
        self.assertEqual((row["state"], os.path.exists(row["path"]), os.path.exists(stream.part(row["path"]))),
                         ("failed", False, False))
        self.assertEqual((self.jobs()[0]["status"], tuple(self.used()), a.INFLIGHT), ("failed", (0, 0), {}))

    async def test_transient_error_retries_and_the_open_download_finishes(self):
        tg = self.tg

        async def flaky(msg, file, progress_callback=None):
            tg.downloads += 1
            with open(file, "wb") as f:
                f.write(DATA[:HALF] if tg.downloads == 1 else DATA)
            if tg.downloads == 1:
                await tg.release.wait()
                raise ConnectionError("cut")
            return file

        tg.download_media = flaky
        url = await self.start()
        r = await self.open(url)
        first = await r.content.readexactly(HALF)
        tg.release.set()
        self.assertEqual(first + await r.read(), DATA)
        await self.settle()
        self.assertEqual((tg.downloads, self.jobs()[0]["status"], tuple(self.used())), (2, "done", (len(DATA), 0)))

    async def test_long_floodwait_fails_with_persian_message(self):
        from telethon.errors import FloodWaitError
        self.tg.fail = FloodWaitError(None, 3600)
        url = await self.start()
        before = len(tp.FakeTelegram.calls)
        self.tg.release.set()
        await self.settle()
        self.assertIn("3600", str(tp.FakeTelegram.calls[before:]))
        self.assertEqual((self.tg.downloads, (await self.open(url)).status, tuple(self.used())), (1, 410, (0, 0)))

    async def test_restart_keeps_the_link_and_charges_once(self):
        url = await self.start()
        r = await self.open(url)
        first = await r.content.readexactly(1000)
        await downloads.shutdown()
        with self.assertRaises(aiohttp.ClientPayloadError):
            await r.read()
        self.s.recover(a.CFG.files_dir)
        self.assertEqual(self.link_row()["state"], "fetching")
        self.assertFalse(os.path.exists(stream.part(self.link_row()["path"])))
        self.reader = tg = Telegram()
        tg.release.set()
        await downloads.resume()
        await self.settle()
        r = await self.open(url, Range="bytes=1000-")
        self.assertEqual(first + await r.read(), DATA)
        self.assertEqual((self.jobs()[0]["status"], tuple(self.used())), ("done", (len(DATA), 0)))

    async def test_concurrent_downloads_are_limited_but_the_link_is_instant(self):
        self.s.set_setting("max_concurrent", "1")
        await self.start(5, 5)
        self.tg.msg.document = NS(id=2)  # فایل دیگر
        url = await self.start(6, 6)  # نوبت دریافت ندارد، ولی لینک دارد
        await asyncio.sleep(0.1)
        self.assertEqual(self.tg.downloads, 1)
        self.tg.release.set()
        self.assertEqual(await (await self.open(url)).read(), DATA)
        await self.settle()
        self.assertEqual(self.tg.downloads, 2)

    async def test_blocked_user_and_protected_content(self):
        url = await self.start()
        self.s.block(5)
        self.assertEqual((await self.open(url)).status, 410)
        self.tg.msg.noforwards = True  # فایل در حال دریافت هم بررسی هر درخواست را دور نمی‌زند
        self.assertIn("محافظت", await self.link(6))
        self.assertEqual(self.s.one("SELECT COUNT(*) c FROM links")["c"], 1)


for _name in [n for n in dir(tp.Engine) if n.startswith("test_") and n not in Streaming.__dict__]:
    setattr(Streaming, _name, None)  # تست‌های کلاس پایه دوباره اجرا نشوند

if __name__ == "__main__":
    unittest.main(defaultTest="Streaming")
