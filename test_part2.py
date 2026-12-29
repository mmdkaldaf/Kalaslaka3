"""تست‌های پارت ۲ (مرحله‌های ۵ تا ۸) با همان Bot API ساختگیِ test_platform."""
import asyncio, os, unittest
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
            f.truncate(msg.file.size)  # به اندازه‌ی حجم اعلامی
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
            self.assertIn("/d/", await self.send_file(self.mother, 5, size=20 * tp.MB))  # پیش‌فرض: بدون دیسک
            self.s.set_setting("save_files", "1")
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


class Bots(Flow):
    async def press(self, application, uid, data):
        self.n += 1
        before = len(tp.FakeTelegram.calls)
        update = {"update_id": self.n, "callback_query": {
            "id": "1", "chat_instance": "1", "data": data,
            "from": {"id": uid, "is_bot": False, "first_name": "u"},
            "message": {"message_id": 1, "date": 1, "chat": {"id": uid, "type": "private"}, "text": "x"}}}
        await application.process_update(Update.de_json(update, application.bot))
        calls = tp.FakeTelegram.calls[before:]
        return ("\n".join(str(p.get("text", "")) for _, _, p in calls),
                [c for _, _, p in calls for c in tp.callbacks(p)])

    async def create(self, uid=100):
        await self.press(self.mother, uid, "mb:new")
        await self.say(self.mother, uid, f"Use this token to access the HTTP API:\n{tp.CHILD_TOKEN}\nKeep it safe")

    async def test_button_flow_validates_and_deletes_token(self):
        text, buttons = await self.press(self.mother, 100, "mb:new")
        self.assertIn("@BotFather", text)
        self.assertIn("home", buttons)
        self.assertIn("mb:list", buttons)
        self.assertIn("توکن نامعتبر", await self.say(self.mother, 100, "not a token"))
        before = len(tp.FakeTelegram.calls)
        out = await self.say(self.mother, 100, tp.CHILD_TOKEN)  # پرسش پس از خطا باز مانده
        self.assertIn("روشن است", out)
        self.assertIn("deleteMessage", [c[1] for c in tp.FakeTelegram.calls[before:]])
        self.assertNotIn(tp.CHILD_TOKEN, self.s.bot(1)["token_enc"])
        self.assertIn(1, bots.CHILDREN)

    async def test_panel_edits_welcome_name_price_and_power(self):
        await self.create()
        text, buttons = await self.press(self.mother, 100, "mb:v:1")
        for data in ("mb:name:1", "mb:wel:1", "mb:price:1", "mb:t:1", "mb:del:1", "mb:list", "home"):
            self.assertIn(data, buttons)
        await self.press(self.mother, 100, "mb:wel:1")
        await self.say(self.mother, 100, "سلام https://t.me/name/1")  # لینک در خوش‌آمد دانلود حساب نمی‌شود
        self.assertEqual(self.s.bot(1)["welcome"], "سلام https://t.me/name/1")
        await self.press(self.mother, 100, "mb:name:1")
        await self.say(self.mother, 100, "اسم تازه")
        self.assertIn((222222, "setMyName", {"name": "اسم تازه"}), tp.FakeTelegram.calls)
        pid = tp.plan(self.s)
        base_price = self.s.plan(pid)["price"]
        await self.press(self.mother, 100, f"mb:pp:1:{pid}")
        self.assertIn("قیمت پایه", await self.say(self.mother, 100, str(base_price - 1)))
        await self.say(self.mother, 100, str(base_price + 5))
        self.assertEqual(self.s.price_for(1, self.s.plan(pid)), base_price + 5)
        await self.press(self.mother, 100, "mb:t:1")
        await tp.asyncio.sleep(0.2)
        self.assertEqual((self.s.bot(1)["active"], 1 in bots.CHILDREN), (0, False))
        await self.press(self.mother, 100, "mb:t:1")
        self.assertEqual((self.s.bot(1)["active"], 1 in bots.CHILDREN), (1, True))

    async def test_others_cannot_manage_and_delete_needs_confirmation(self):
        await self.create()
        for data in ("mb:v:1", "mb:t:1", "mb:delok:1", "mb:wel:1"):
            self.assertIn("حساب تو نیست", (await self.press(self.mother, 5, data))[0], data)
        child = bots.CHILDREN[1]
        self.assertEqual((await self.press(child, 100, "mb:delok:1"))[1], [])  # حذف فقط در ربات مادر
        text, buttons = await self.press(self.mother, 100, "mb:del:1")
        self.assertIn("حذف شود", text)
        self.assertIn("mb:delok:1", buttons)
        self.assertEqual(self.s.bot(1)["deleted"], 0)
        await self.press(self.mother, 100, "mb:delok:1")
        row = self.s.bot(1)
        self.assertEqual((row["deleted"], row["active"], row["token_enc"]), (1, 0, ""))
        self.assertNotIn(1, bots.CHILDREN)
        self.assertEqual(self.s.my_bots(100), [])
        self.assertIn("حساب تو نیست", (await self.press(self.mother, 100, "mb:t:1"))[0])
        await bots.start_children()
        self.assertNotIn(1, bots.CHILDREN)
        await self.create(uid=7)  # فرد دیگر نمی‌تواند ربات حذف‌شده را تصاحب کند
        self.assertEqual(self.s.bot(1)["owner_id"], 100)
        await self.create()
        self.assertEqual((self.s.bot(1)["deleted"], 1 in bots.CHILDREN), (0, True))


class Account(Bots):
    for _name in [n for n in dir(Bots) if n.startswith("test_")]:
        locals()[_name] = None

    def test_jalali_dates(self):
        import calendar, sarfix_core as core
        for gregorian, jalali in (((2021, 3, 21), "1400/01/01"), ((2024, 3, 20), "1403/01/01"),
                                  ((2025, 3, 20), "1403/12/30"), ((2025, 3, 21), "1404/01/01"),
                                  ((2026, 12, 27), "1405/10/06")):
            self.assertEqual(core.jalali(calendar.timegm((*gregorian, 12, 0, 0))), jalali)
        self.assertEqual(core.jalali(calendar.timegm((2025, 3, 20, 22, 0, 0)), 210), "1404/01/01")

    async def test_account_page_and_optional_phone(self):
        await self.say(self.mother, 5, "/start")
        await self.say(self.mother, 6, "/start ref5")
        tp.fund(self.s, 0, 5, 700)
        text, buttons = await self.press(self.mother, 5, "acc:me")
        for part in ("شناسه: 5", "کد معرف: ref5", "ثبت نشده", "زیرمجموعه: 1", "کاربر عادی", "700", "تاریخ ثبت‌نام: 1"):
            self.assertIn(part, text)
        for data in ("acc:phone", "w:pays", "home"):
            self.assertIn(data, buttons)
        await self.press(self.mother, 5, "acc:phone")
        contact = {"phone_number": "989121111111", "first_name": "u"}
        self.assertIn("خودت", await self.send(self.mother, 5, {"contact": {**contact, "user_id": 6}}))
        self.assertIsNone(self.s.user(0, 5)["phone"])
        out = await self.send(self.mother, 5, {"contact": {**contact, "user_id": 5}})
        self.assertIn("+989121111111", out)
        self.assertEqual(self.s.user(0, 5)["phone"], "+989121111111")
        await self.press(self.mother, 5, "acc:nophone")
        self.assertIsNone(self.s.user(0, 5)["phone"])
        self.assertIn("ثبت نشد", await self.say(self.mother, 5, "🏠 منوی اصلی"))


class TopUp(Bots):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.s.set_setting("card_number", "6037-9911-2222-3333")
        self.s.set_setting("card_holder", "علی رضایی")

    async def invoice(self, amount=50000, uid=5, app=None):
        app = app or self.mother
        await self.say(app, uid, "/start")
        await self.press(app, uid, "w:top")
        screen = await self.say(app, uid, str(amount))
        self.assertIn("روش", screen)
        return await self.press(app, uid, f"w:m:card:{amount}")

    def status(self, tid=1):
        return self.s.one("SELECT status FROM topups WHERE id = ?", tid)["status"]

    async def test_full_flow_with_photo_receipt_and_no_double_charge(self):
        screen, buttons = await self.invoice()
        for part in ("6037-9911-2222-3333", "علی رضایی", "۳۰ دقیقه", "رسید"):
            self.assertIn(part, screen)
        for data in ("w:paid:1", "w:cx:1", "w:home", "home"):
            self.assertIn(data, buttons)
        self.assertEqual(self.status(), "waiting")
        await self.press(self.mother, 1, "fin:ty:1:1")  # بدون رسید قابل تأیید نیست
        self.assertEqual(self.s.balance(0, 5), 0)
        await self.press(self.mother, 5, "w:paid:1")
        await self.send_file(self.mother, 5, photo=[{"file_id": "p", "file_unique_id": "pu",
                                                  "width": 1, "height": 1}])
        self.assertEqual(self.status(), "pending")
        self.assertIn("fin:tr:1", (await self.press(self.mother, 1, "fin:t:1"))[1])
        tp.FakeTelegram.calls.clear()
        await self.press(self.mother, 1, "fin:tr:1")
        self.assertIn("sendPhoto", [c[1] for c in tp.FakeTelegram.calls])
        await self.press(self.mother, 1, "fin:ty:1:1")
        await self.press(self.mother, 1, "fin:ty:1:1")
        await self.press(self.mother, 1, "rc:ok:1")
        self.assertEqual(self.s.balance(0, 5), 50000)
        self.assertTrue(any(str(c[2].get("chat_id")) == "5" and "تأیید شد" in c[2].get("text", "")
                            for c in tp.FakeTelegram.calls))

    async def test_reject_notifies_and_does_not_charge(self):
        await self.invoice()
        await self.press(self.mother, 5, "w:paid:1")
        await self.say(self.mother, 5, "TRK-100")
        tp.FakeTelegram.calls.clear()
        await self.press(self.mother, 1, "fin:ty:1:0")
        self.assertEqual((self.status(), self.s.balance(0, 5)), ("rejected", 0))
        self.assertTrue(any(str(c[2].get("chat_id")) == "5" and "رد شد" in c[2].get("text", "")
                            for c in tp.FakeTelegram.calls))

    async def test_limits_and_deadline(self):
        self.s.set_setting("min_topup", "10000")
        self.s.set_setting("max_topup", "90000")
        await self.say(self.mother, 5, "/start")
        await self.press(self.mother, 5, "w:top")
        for bad in ("9999", "90001"):
            self.assertIn("حداقل: 10,000", await self.say(self.mother, 5, bad))
        self.assertIn("روش", await self.say(self.mother, 5, "10000"))
        self.assertIn("خارج از بازه", (await self.press(self.mother, 5, "w:m:card:5"))[0])
        await self.press(self.mother, 5, "w:m:card:10000")
        self.s.db.execute("UPDATE topups SET expires_at = 1")
        self.assertIn("مهلت", (await self.press(self.mother, 5, "w:paid:1"))[0])
        self.assertEqual(self.status(), "expired")

    async def test_receipt_reuse_and_foreign_invoice_rejected(self):
        await self.invoice()
        await self.press(self.mother, 5, "w:paid:1")
        await self.say(self.mother, 5, "TRK-7")
        await self.invoice(uid=6)
        await self.press(self.mother, 6, "w:paid:1")
        self.assertEqual(self.status(), "pending")
        await self.press(self.mother, 6, "w:paid:2")
        self.assertIn("قبلاً", await self.say(self.mother, 6, "TRK-7"))
        self.assertEqual(self.status(2), "waiting")

    async def test_child_bot_receipt_and_settings_owner_only(self):
        await self.create()
        child = bots.CHILDREN[1]
        await self.invoice(app=child)
        await self.press(child, 5, "w:paid:1")
        await self.send_file(child, 5)
        tp.FakeTelegram.calls.clear()
        await self.press(self.mother, 1, "fin:tr:1")
        self.assertIn("sendDocument", [c[1] for c in tp.FakeTelegram.calls])
        import sarfix_panel as panel
        import sarfix_core as core
        for key in ("card_number", "card_holder", "payment_info"):
            with self.assertRaises(core.UserError):
                panel.may_set(70, key)
        with self.assertRaises(core.UserError):
            self.s.set_setting("card_number", "123")


for _name in [n for n in dir(Bots) if n.startswith("test_")]:
    setattr(TopUp, _name, None)


class Receipts(TopUp):
    PHOTO = [{"file_id": "p", "file_unique_id": "pu", "width": 1, "height": 1}]

    def to_admin(self, method):
        return [p for _, name, p in tp.FakeTelegram.calls if name == method and str(p.get("chat_id")) == "1"]

    async def test_admin_gets_photo_with_user_and_amount(self):
        await self.invoice()
        await self.press(self.mother, 5, "w:paid:1")
        out = await self.send_file(self.mother, 5, photo=self.PHOTO)
        self.assertIn("رسید ثبت شد", out)
        self.assertNotIn("/d/", out)
        caption = self.to_admin("sendPhoto")[0]["caption"]
        for part in ("50,000", "شناسه: 5", "کاربر: u"):
            self.assertIn(part, caption)

    async def test_image_without_paid_button_or_after_restart_is_a_receipt(self):
        await self.invoice()
        self.mother.user_data[5].clear()
        out = await self.send_file(self.mother, 5, document={"file_id": "d", "file_unique_id": "du",
                                                              "mime_type": "image/png", "file_name": "s.png"})
        self.assertNotIn("/d/", out)
        self.assertEqual(self.status(), "pending")
        self.assertEqual(len(self.to_admin("sendDocument")), 1)

    async def test_other_files_and_users_without_invoice_still_get_links(self):
        with mock.patch.object(downloads.rs, "load", lambda: {}):
            await self.say(self.mother, 6, "/start")
            self.assertIn("/d/", await self.send_file(self.mother, 6, photo=self.PHOTO))
            await self.invoice()
            self.assertIn("/d/", await self.send_file(self.mother, 5))  # سند غیرتصویری بدون «پرداخت کردم»
        self.assertEqual(self.status(), "waiting")

    async def test_same_caption_from_two_users_is_not_a_duplicate(self):
        for uid, unique in ((5, "a"), (6, "b")):
            await self.invoice(uid=uid)
            await self.send_file(self.mother, uid, caption="رسید",
                                 photo=[{**self.PHOTO[0], "file_unique_id": unique}])
        self.assertEqual((self.status(1), self.status(2)), ("pending", "pending"))

    async def test_album_does_not_turn_into_links(self):
        await self.invoice()
        await self.send_file(self.mother, 5, media_group_id="g", photo=self.PHOTO)
        self.assertNotIn("/d/", await self.send_file(self.mother, 5, media_group_id="g", photo=self.PHOTO))

    async def test_delivery_failure_is_logged_and_request_kept(self):
        from telegram.error import Forbidden
        await self.invoice()
        with mock.patch.object(type(self.mother.bot), "send_photo", side_effect=Forbidden("blocked")), \
                self.assertLogs("sarfix.finance", "ERROR"):
            await self.send_file(self.mother, 5, photo=self.PHOTO)
        self.assertEqual(self.status(), "pending")
        self.assertTrue(any("ارسال نشد" in p.get("text", "") for p in self.to_admin("sendMessage")))


class Decisions(Receipts):
    async def pending(self):
        await self.invoice()
        tp.FakeTelegram.calls.clear()
        await self.send_file(self.mother, 5, photo=self.PHOTO)

    def told(self, uid):
        return [p.get("text", "") for p in self.to(uid, "sendMessage")]

    def to(self, uid, method):
        return [p for _, name, p in tp.FakeTelegram.calls if name == method and str(p.get("chat_id")) == str(uid)]

    async def test_buttons_under_receipt_approve_once(self):
        await self.pending()
        self.assertEqual(tp.callbacks(self.to_admin("sendPhoto")[0]), ["rc:ok:1", "rc:no:1"])
        for uid in (5, 70):  # کاربر عادی و مدیرِ بدون مجوز مالی
            self.s.set_role(70, "support", 1)
            await self.press(self.mother, uid, "rc:ok:1")
        self.assertEqual(self.status(), "pending")
        await self.press(self.mother, 1, "rc:ok:1")
        await self.press(self.mother, 1, "rc:ok:1")
        await self.press(self.mother, 1, "rc:nr:1")
        self.assertEqual((self.status(), self.s.balance(0, 5)), ("approved", 50000))
        self.assertEqual(sum("تأیید شد" in t for t in self.told(5)), 1)

    async def test_reject_with_reason(self):
        await self.pending()
        await self.press(self.mother, 1, "rc:no:1")
        await self.press(self.mother, 1, "rc:why:1")
        await self.say(self.mother, 1, "مبلغ با رسید نمی‌خواند")
        self.assertEqual((self.status(), self.s.balance(0, 5)), ("rejected", 0))
        self.assertTrue(any("دلیل: مبلغ با رسید نمی‌خواند" in t for t in self.told(5)))

    async def test_cancelled_reason_keeps_receipt_pending_and_commands_are_gone(self):
        await self.pending()
        await self.press(self.mother, 1, "rc:why:1")
        await self.press(self.mother, 1, "rc:stop:1")
        await self.say(self.mother, 1, "سلام")
        await self.say(self.mother, 1, "/ok_topup 1")
        self.assertEqual(self.status(), "pending")


for _name in [n for n in Receipts.__dict__ if n.startswith("test_")]:
    setattr(Decisions, _name, None)
class Revoke(Flow):
    async def test_revoke_by_button_needs_permission_and_confirmation(self):
        await self.say(self.mother, 5, "/start")
        with mock.patch.object(downloads.rs, "load", lambda: {}):
            await self.send_file(self.mother, 5)
        usable = lambda: downloads.usable(1)
        self.assertIn("adm:rv:1", (await self.press(self.mother, 1, "adm:dj:1"))[1])
        await self.press(self.mother, 5, "adm:rvy:1")  # کاربر عادی
        await self.say(self.mother, 1, "/revoke 1")
        self.assertIn("adm:rvy:1", (await self.press(self.mother, 1, "adm:rv:1"))[1])
        self.assertTrue(usable())
        tp.FakeTelegram.calls.clear()
        await self.press(self.mother, 5, "rep:1")
        report = next(p for _, n, p in tp.FakeTelegram.calls if n == "sendMessage" and str(p["chat_id"]) == "1")
        self.assertEqual(tp.callbacks(report), ["adm:rv:1"])
        self.assertIn("باطل و فایل حذف شد", (await self.press(self.mother, 1, "adm:rvy:1"))[0])
        self.assertFalse(usable())
        self.assertIn("قبلاً", (await self.press(self.mother, 1, "adm:rvy:1"))[0])


for _name in [n for n in dir(TopUp) if n.startswith("test_") and n in TopUp.__dict__]:
    setattr(Receipts, _name, None)


class Maintenance(tp.BotFlow):
    async def test_users_get_the_editable_message_and_staff_keep_working(self):
        self.s.set_setting("maintenance", "1")
        self.assertIn("در حال تعمیر", await self.say(self.mother, 5, "/start"))
        self.s.set_setting("maintenance_message", "ساعت ۱۸ برمی‌گردیم")
        self.assertEqual(await self.say(self.mother, 5, "/account"), "ساعت ۱۸ برمی‌گردیم")
        self.assertNotIn("برمی‌گردیم", await self.say(self.mother, 1, "/account"))
        self.s.set_role(50, "admin", 1)
        self.assertNotIn("برمی‌گردیم", await self.say(self.mother, 50, "/account"))
        self.s.set_setting("maintenance", "0")
        self.assertIn("شناسه: 5", await self.say(self.mother, 5, "/account"))


for _name in [n for n in dir(tp.BotFlow) if n.startswith("test_")]:
    setattr(Maintenance, _name, None)


class AntiSpam(tp.BotFlow):
    def replies(self, uid):
        return [p["text"] for _, n, p in tp.FakeTelegram.calls if n == "sendMessage" and p.get("chat_id") == uid]

    async def test_flood_is_warned_once_then_suspended_and_can_be_unblocked(self):
        self.s.set_setting("rate_per_minute", "3")
        for _ in range(3 + bots.FLOOD + 10):
            await self.say(self.mother, 5, "/account")
        await self.settle()
        await asyncio.sleep(0.05)
        self.assertEqual(sum("درخواست‌ها زیاد است" in t for t in self.replies(5)), 1)
        self.assertEqual(sum("تعلیق شده" in t for t in self.replies(5)), 0)  # بی‌پاسخ می‌ماند
        self.assertTrue(self.s.suspended_until(0, 5))
        self.assertTrue(any("اسپم" in t for t in self.replies(1)))
        await self.press(self.mother, 1, "adm:blk:0:5:0")
        self.assertFalse(self.s.is_blocked(0, 5))

    async def test_staff_are_never_limited(self):
        self.s.set_setting("rate_per_minute", "1")
        for _ in range(bots.FLOOD + 5):
            await self.say(self.mother, 1, "/account")
        self.assertFalse(self.s.is_blocked(0, 1))


for _name in [n for n in dir(tp.BotFlow) if n.startswith("test_")]:
    setattr(AntiSpam, _name, None)


class Stats(tp.BotFlow):
    async def test_dashboard_numbers(self):
        await self.say(self.mother, 5, "/start")
        self.s.db.execute("INSERT INTO jobs (bot_id, user_id, day, status, bytes, created_at) "
                          "VALUES (0, 5, 'd', 'done', 2048, 1)")  # قدیمی: فقط در «کل»
        text, _ = await self.press(self.mother, 1, "p:dash")
        for part in ("کاربران: 2", "فعال امروز: 2 · فعال ۳۰ روز: 2", "دانلود ۳۰ روز: 0 · کل: 1",
                     "فضای پرشده‌ی Volume", "کل: 0 "):
            self.assertIn(part, text)


for _name in [n for n in dir(tp.BotFlow) if n.startswith("test_")]:
    setattr(Stats, _name, None)


class Backup(tp.BotFlow):
    def documents(self):
        return [p for _, n, p in tp.FakeTelegram.calls if n == "sendDocument"]

    async def test_owner_gets_encrypted_file_and_restores_it(self):
        import sarfix_backup as backup
        await self.say(self.mother, 5, "/start")
        name, data = backup.pack(bots.backup())
        self.assertNotIn(b"SQLite format", data)
        self.assertNotIn(bots.rs.BOT_TOKEN.encode(), data)
        await self.say(self.mother, 6, "/start")
        self.assertIn("کاربران: 1", backup.inspect(data))
        await backup.restore(data, 1)
        self.assertIsNotNone(self.s.user(0, 5))
        self.assertIsNone(self.s.user(0, 6))  # بعد از پشتیبان ساخته شده بود
        with self.assertRaises(Exception):
            backup.inspect(b"junk")

    async def test_daily_run_sends_to_owner_once(self):
        await bots.backup_once()
        sent = self.documents()
        self.assertEqual([p["chat_id"] for p in sent], [bots.rs.OWNER_ID])
        self.assertTrue(self.s.one("SELECT 1 FROM audit WHERE action = 'backup_auto'"))

    async def test_button_under_the_backup_file_opens_a_new_message(self):
        original = tp.FakeTelegram.do_request

        async def on_document(fake, url, method, request_data=None, **kwargs):
            if url.endswith("/editMessageText"):  # پیامِ دکمه فایل است و متن ندارد
                return 400, b'{"ok": false, "description": "Bad Request: there is no text in the message to edit"}'
            return await original(fake, url, method, request_data, **kwargs)

        with mock.patch.object(tp.FakeTelegram, "do_request", on_document):
            await self.press(self.mother, 1, "p:rst")
        self.assertIn(".backup", [p for _, n, p in tp.FakeTelegram.calls if n == "sendMessage"][-1]["text"])

    async def test_restore_screens_are_owner_only(self):
        self.s.set_role(50, "admin", 1)
        self.s.db.execute("UPDATE admins SET permissions = 'system.backup' WHERE user_id = 50")
        await self.press(self.mother, 50, "p:rst")
        self.assertNotIn("p_restore", str(self.mother.user_data.get(50)))
        text, _ = await self.press(self.mother, 1, "p:rst")
        self.assertIn(".backup", text)


for _name in [n for n in dir(tp.BotFlow) if n.startswith("test_")]:
    setattr(Backup, _name, None)


if __name__ == "__main__":
    unittest.main()
