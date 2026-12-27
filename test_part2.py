"""تست‌های پارت ۲ (مرحله‌های ۵ تا ۸) با همان Bot API ساختگیِ test_platform."""
import os, unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_platform as tp
from telegram import Update
import sarfix_app as a
import sarfix_bots as bots
import sarfix_downloads as downloads

FILES = {}  # (توکن، شماره‌ی پیام) -> پیام ساختگی MTProto


class FakeClient:
    """به‌جای TelegramClientِ واردشده با توکن ربات."""

    def __init__(self, *args, **kwargs):
        self.token = None

    def is_connected(self):
        return bool(self.token)

    async def start(self, bot_token):
        self.token = bot_token

    async def disconnect(self):
        self.token = None

    async def get_messages(self, ent, ids):
        assert ent is None
        return FILES.get((self.token, ids))

    async def download_media(self, msg, file, progress_callback=None):
        with open(file, "wb") as f:
            f.write(tp.base.DATA)
        return file


class Flow(tp.BotFlow):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        FILES.clear()
        self.patches.append(mock.patch.object(bots, "TelegramClient", FakeClient))
        self.patches[-1].start()

    async def asyncTearDown(self):
        for bot_id in list(bots._mtproto):
            await bots.close_reader(bot_id)
        await super().asyncTearDown()

    async def send(self, application, uid, content, wait=True):
        self.n += 1
        message = {"message_id": self.n, "date": 1, "chat": {"id": uid, "type": "private"},
                   "from": {"id": uid, "is_bot": False, "first_name": "u"}, **content}
        before, old = len(tp.FakeTelegram.calls), set(bots.RUNNING)
        await application.process_update(Update.de_json({"update_id": self.n, "message": message}, application.bot))
        if wait:
            await self.settle(set(bots.RUNNING) - old)
        return "\n".join(str(p.get("text", "")) for _, _, p in tp.FakeTelegram.calls[before:])

    async def send_file(self, application, uid, size=None, owner=None, noforwards=False, **content):
        """فایل از کاربر؛ نسخه‌ی MTProto همان پیام هم ثبت می‌شود."""
        FILES[(application.bot.token, self.n + 1)] = NS(
            id=self.n + 1, peer_id=NS(user_id=owner or uid), photo=None, document=True, noforwards=noforwards,
            file=NS(size=size or len(tp.base.DATA), name="فیلم.mp4", ext=".mp4"))
        content = content or {"document": {"file_id": "f", "file_unique_id": "u"}}
        return await self.send(application, uid, content)


for _name in [n for n in dir(tp.BotFlow) if n.startswith("test_")]:
    setattr(Flow, _name, None)  # تست‌های کلاس پایه دوباره اجرا نشوند


class Files(Flow):
    def used(self, uid):
        return self.s.one("SELECT COALESCE(SUM(used_bytes + reserved_bytes), 0) s FROM quota WHERE user_id = ?", uid)["s"]

    async def test_sent_or_forwarded_file_gets_link_without_reader(self):
        kinds = ({"document": {"file_id": "f", "file_unique_id": "u"}},
                 {"audio": {"file_id": "f", "file_unique_id": "u", "duration": 1}},
                 {"voice": {"file_id": "f", "file_unique_id": "u", "duration": 1}},
                 {"photo": [{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}]},
                 {"video": {"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1, "duration": 1},
                  "forward_origin": {"type": "hidden_user", "sender_user_name": "x", "date": 1}})
        with mock.patch.object(downloads.rs, "load", lambda: {}):
            for content in kinds:
                out = await self.send_file(self.mother, 5, **content)
                self.assertIn("/d/", out, content)
        self.assertEqual(self.used(5), len(tp.base.DATA) * len(kinds))
        link = self.s.one("SELECT * FROM links ORDER BY id DESC")
        self.assertEqual((link["scope"], link["user_id"], link["max_downloads"]), ("upload", 5, None))
        self.assertGreater(link["expires_at"], link["created_at"])
        self.assertEqual(downloads.source(self.s.job(self.s.history(0, 5)[0]["id"])), "فایل ارسالی")

    async def test_large_file_within_limit_and_over_limit(self):
        self.s.set_plan("free", "volume_bytes", 500 * tp.MB)
        with mock.patch.object(a.shutil, "disk_usage", lambda p: NS(free=10 ** 10)):
            self.assertIn("/d/", await self.send_file(self.mother, 5, size=100 * tp.MB))  # بالای 20MB
            self.assertIn("سقف مجاز", await self.send_file(self.mother, 5, size=5000 * tp.MB))
        with mock.patch.object(a.shutil, "disk_usage", lambda p: NS(free=tp.MB)):
            self.assertIn("فضای سرور", await self.send_file(self.mother, 5, size=30 * tp.MB))

    async def test_protected_and_foreign_messages_are_refused(self):
        document = {"file_id": "f", "file_unique_id": "u"}
        out = await self.send_file(self.mother, 5, document=document, has_protected_content=True)
        self.assertIn("محافظت‌شده", out)
        self.assertEqual(self.s.history(0, 5), [])
        self.assertIn("محافظت‌شده", await self.send_file(self.mother, 5, noforwards=True))
        self.assertIn("فایل پیدا نشد", await self.send_file(self.mother, 5, owner=6))
        self.assertIsNone(self.s.one("SELECT 1 FROM links"))
        self.assertEqual(self.used(5), 0)

    async def test_quota_exhausted_and_retry_uses_same_message(self):
        self.s.set_plan("free", "volume_bytes", 0)
        self.assertIn("سهمیه", await self.send_file(self.mother, 5))
        job = self.s.job(self.s.history(0, 5)[0]["id"])
        self.assertTrue(downloads.can_retry(job))
        self.assertEqual(downloads.info_of(job), downloads.upload_info(job["msg_id"]))

    async def test_child_bot_file_uses_child_token_and_is_tenant_scoped(self):
        await self.say(self.mother, 100, f"/newbot {tp.CHILD_TOKEN}")
        child = bots.CHILDREN[1]
        self.assertIn("/d/", await self.send_file(child, 5))
        self.assertEqual(bots._mtproto[1].token, tp.CHILD_TOKEN)
        self.assertEqual(self.s.one("SELECT bot_id FROM links")["bot_id"], 1)
        await bots.stop_child(1)
        self.assertNotIn(1, bots._mtproto)


if __name__ == "__main__":
    unittest.main()
