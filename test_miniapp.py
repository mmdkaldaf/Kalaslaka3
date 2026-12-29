"""تست مینی‌اپ: امضای initData، دسترسی، و همان Handlerهای ربات پشت صفحه‌های وب (Bot API ساختگی)."""
import hashlib
import hmac
import json
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

import test_ui as ui  # Bot API ساختگی و ابزارهای BotFlow
import sarfix_bots as bots
import sarfix_commands as cmds
import sarfix_miniapp as miniapp
import sarfix_texts as tx
import sarfix_config as config

base = ui.base
MOTHER = "111111:" + "M" * 35
USER = 500
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def init_data(uid, token=MOTHER, age=0, **extra):
    """همان امضایی که تلگرام می‌سازد."""
    pairs = {"auth_date": str(int(time.time()) - age), "query_id": "q",
             "user": json.dumps({"id": uid, "first_name": "نام", "username": f"u{uid}"}), **extra}
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


def buttons(page):
    return [x for message in page["screen"] for row in message["buttons"] for x in row]


def text_of(page):
    return "\n".join(message["text"] for message in page["screen"])


class Signature(unittest.TestCase):
    def test_only_fresh_data_signed_by_this_bot(self):
        good = init_data(USER)
        self.assertEqual(miniapp.verify(good, MOTHER)["id"], USER)
        self.assertIsNone(miniapp.verify(good, base.CHILD_TOKEN))
        self.assertIsNone(miniapp.verify(good.replace("500", "1"), MOTHER))
        self.assertIsNone(miniapp.verify(init_data(USER, age=miniapp.MAX_AGE + 60), MOTHER))
        self.assertIsNone(miniapp.verify(init_data(USER, age=-3600), MOTHER))
        for junk in ("", "hash=1", "user=%7B%7D", good + "&hash=%D8%A7", "a"):
            self.assertIsNone(miniapp.verify(junk, MOTHER), junk)


class MiniFlow(ui.UiFlow):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.client = TestClient(TestServer(base.a.make_web_app()))
        await self.client.start_server()
        self.s.set_setting("rate_per_minute", "1000")

    async def asyncTearDown(self):
        await self.client.close()
        await super().asyncTearDown()

    async def api(self, action, uid=USER, body=None, status=200, bot=0, token=MOTHER, auth=None, data=None):
        headers = {"X-Init-Data": init_data(uid, token) if auth is None else auth}
        response = await self.client.post(f"/app/api/{action}?bot={bot}", headers=headers,
                                          **({"data": data} if data is not None else {"json": body or {}}))
        self.assertEqual(response.status, status, await response.text())
        return await response.json() if status == 200 else None

    async def open(self, tab, uid=USER, **kwargs):
        return await self.api("open", uid, {"tab": tab}, **kwargs)

    async def tap(self, page, match, uid=USER, **kwargs):
        """دکمه‌ای که data یا متنش match دارد زده می‌شود."""
        for message in page["screen"]:
            for row in message["buttons"]:
                for item in row:
                    if item.get("data", "").startswith(match) or item["text"] == match:
                        return await self.api("press", uid, {"msg": message["id"], "data": item["data"]}, **kwargs)
        self.fail(f"no button {match}: {buttons(page)}")

    def sent(self, method, chat_id):
        return [p for _, name, p in base.FakeTelegram.calls if name == method and str(p.get("chat_id")) == str(chat_id)]


for name in [n for n in dir(ui.UiFlow) if n.startswith("test_")]:
    setattr(MiniFlow, name, None)


class Access(MiniFlow):
    async def test_page_is_public_but_data_needs_signature(self):
        page = await self.client.get("/app")
        self.assertEqual(page.status, 200)
        self.assertIn('dir="rtl"', await page.text())
        for path, kind in (("/app/app.js", "javascript"), ("/app/app.css", "css")):
            response = await self.client.get(path)
            self.assertEqual(response.status, 200)
            self.assertIn(kind, response.content_type)
        self.assertEqual((await self.client.get("/app/sarfix_config.py")).status, 404)
        for auth in ("", "user=1", init_data(config.OWNER_ID, base.CHILD_TOKEN)):
            await self.api("open", body={"tab": "admin"}, auth=auth, status=401)
        await self.api("open", body={"tab": "account"}, bot=99, status=404)
        await self.api("open", body={"tab": "/admin"}, status=400)

    async def test_pages_come_from_the_bot_and_stay_out_of_the_chat(self):
        page = await self.open("tutorial")
        self.assertIn(tx.t("tut.home"), text_of(page))
        self.assertEqual([t["id"] for t in page["tabs"]], ["tutorial", "account", "plans"])
        page = await self.tap(page, "tut:download:1")
        self.assertIn(tx.t("tut.download_1"), text_of(page))
        self.assertNotIn("home", [x.get("data") for x in buttons(page)])
        account = await self.open("account")
        self.assertIn(str(USER), text_of(account))
        self.assertFalse(self.sent("sendMessage", USER))
        self.assertFalse(self.sent("editMessageText", USER))

    async def test_only_buttons_on_the_screen_can_be_pressed(self):
        page = await self.open("account")
        msg = page["screen"][0]["id"]
        for data in ("adm:staff", "fin:adjy:1", "pay:1:0::x"):
            await self.api("press", body={"msg": msg, "data": data}, status=409)
        await self.api("press", uid=501, body={"msg": msg, "data": "plans"}, status=409)
        await self.api("text", body={"text": "100"}, status=409)  # ربات منتظر چیزی نیست
        form = FormData()
        form.add_field("file", PNG, filename="r.png")
        await self.api("file", data=form, status=409)

    async def test_bot_gates_apply(self):
        self.s.block(USER)
        page = await self.open("account")
        self.assertIn("مسدود", text_of(page))
        self.s.db.execute("DELETE FROM blocks")
        self.s.set_setting("maintenance", "1")
        page = await self.open("plans")
        self.assertIn(self.s.setting("maintenance_message"), text_of(page))
        self.s.set_setting("maintenance", "0")
        self.s.set_setting("open_public", "0")
        self.assertIn("باز نیست", text_of(await self.open("account")))

    async def test_phone_check_is_asked_in_the_chat(self):
        self.s.set_setting("require_phone", "1")
        with mock.patch.object(config, "fernet", config.fernet or object()):
            page = await self.open("account")
        self.assertEqual(buttons(page), [])
        self.assertTrue(page["notes"])
        self.assertIn("request_contact", json.dumps(self.sent("sendMessage", USER)[-1]["reply_markup"]))

    async def test_forced_join_blocks_the_app(self):
        import sarfix_join as join
        join.save(config.OWNER_ID, [{"id": -100, "title": "کانال", "url": "https://t.me/x", "on": True}], "t")
        with mock.patch.object(join, "joined", mock.AsyncMock(return_value=False)):
            page = await self.open("plans")
        self.assertEqual([x["text"] for x in buttons(page)],
                         [tx.t("btn.join_channel", title="کانال"), tx.t("btn.join_check")])

    async def test_disabled_button_and_hidden_command_behave_as_in_bot(self):
        import sarfix_off as off
        off.turn(config.OWNER_ID, "menu.account", True, "فعلاً بسته است")
        self.assertIn("فعلاً بسته است", text_of(await self.open("account")))


class Money(MiniFlow):
    async def test_buy_uses_bot_rules_once(self):
        plan_id = base.plan(self.s, price=1000)
        base.fund(self.s, 0, USER, 1500)
        page = await self.open("plans")
        page = await self.tap(page, f"buy:{plan_id}")
        confirm = page
        page = await self.tap(page, "pay:")
        self.assertIn(tx.t("wallet.bought"), text_of(page))
        self.assertEqual(self.s.balance(0, USER), 500)
        self.assertEqual(len(self.s.active_subs(0, USER)), 1)
        await self.tap(confirm, "pay:", status=409)  # همان صفحه‌ی تأیید دوباره پول کم نمی‌کند
        self.assertEqual(self.s.balance(0, USER), 500)
        self.assertTrue(self.sent("sendMessage", USER))  # رسید خرید مثل همیشه در گفتگو می‌ماند

    async def test_wallet_topup_with_receipt_photo(self):
        self.s.set_setting("card_number", "6037-9911-0000-0000")
        self.s.set_setting("card_holder", "علی")
        page = await self.open("wallet")
        page = await self.tap(page, "w:top")
        self.assertEqual(page["input"], {"text": True, "file": False})
        page = await self.api("text", body={"text": "۱۰۰,۰۰۰"})
        page = await self.tap(page, "w:m:card:")
        self.assertIn("6037-9911-0000-0000", text_of(page))
        page = await self.tap(page, "w:paid:")
        self.assertEqual(page["input"], {"text": True, "file": True})
        form = FormData()
        form.add_field("file", PNG, filename="r.png", content_type="image/png")
        form.add_field("note", "پیگیری 123456")
        page = await self.api("file", data=form)
        topup = self.s.one("SELECT * FROM topups")
        self.assertEqual((topup["status"], topup["amount"], topup["receipt_type"]), ("pending", 100000, "photo"))
        self.assertIsNone(page["input"])
        self.assertTrue(self.sent("sendPhoto", config.OWNER_ID))  # رسید برای مدیر مالی
        self.assertEqual(self.s.balance(0, USER), 0)


class Admin(MiniFlow):
    async def test_admin_is_only_for_staff(self):
        await self.open("admin", status=403)
        page = await self.open("admin", uid=config.OWNER_ID)
        self.assertIn("پنل مدیریت", text_of(page))
        self.assertIn("admin", [t["id"] for t in page["tabs"]])
        expected = [x.callback_data for row in bots.admin_home(config.OWNER_ID)[1].inline_keyboard for x in row]
        self.assertEqual([x["data"] for x in buttons(page)], expected)

    async def test_owner_works_the_panel_with_buttons_and_text(self):
        self.s.seen(0, USER)
        owner = config.OWNER_ID
        page = await self.open("admin", uid=owner)
        page = await self.tap(page, "adm:users", uid=owner)
        page = await self.tap(page, "p:find", uid=owner)
        self.assertEqual(page["input"], {"text": True, "file": False})
        page = await self.api("text", uid=owner, body={"text": str(USER)})
        page = await self.tap(page, f"adm:u:0:{USER}", uid=owner)
        page = await self.tap(page, "adm:blk:", uid=owner)
        self.assertTrue(self.s.is_blocked(0, USER))

    async def test_role_limits_and_demotion_apply_at_once(self):
        self.s.set_role(50, "support", config.OWNER_ID)
        page = await self.open("admin", uid=50)
        data = [x["data"] for x in buttons(page)]
        self.assertNotIn("fin:home", data)
        self.assertNotIn("adm:staff", data)
        self.s.remove_admin(50, config.OWNER_ID)
        stale = await self.tap(page, data[0], uid=50)  # صفحه‌ی باز، پس از عزل کاری نمی‌کند
        self.assertEqual(text_of(stale), text_of(page))
        await self.open("admin", uid=50, status=403)


class Child(MiniFlow):
    async def test_child_bot_has_its_own_signature_and_no_admin(self):
        await self.say(self.mother, 100, f"/newbot {base.CHILD_TOKEN}")
        bot_id = self.s.one("SELECT id FROM bots")["id"]
        await self.open("account", bot=bot_id, status=401)  # امضای ربات مادر برای فرزند پذیرفته نیست
        page = await self.open("account", uid=config.OWNER_ID, bot=bot_id, token=base.CHILD_TOKEN)
        self.assertNotIn("admin", [t["id"] for t in page["tabs"]])
        await self.open("admin", uid=config.OWNER_ID, bot=bot_id, token=base.CHILD_TOKEN, status=403)


class Entry(MiniFlow):
    async def test_menu_button_opens_the_app_only_over_https(self):
        await cmds.sync(self.mother, 0)
        self.assertFalse([1 for _, name, _ in base.FakeTelegram.calls if name == "setChatMenuButton"])
        with mock.patch.object(bots.CFG, "base_url", "https://example.test"):
            await cmds.sync(self.mother, 0)
        button = next(p for _, name, p in base.FakeTelegram.calls if name == "setChatMenuButton")
        self.assertIn("https://example.test/app?bot=0", json.dumps(button))


if __name__ == "__main__":
    unittest.main()
