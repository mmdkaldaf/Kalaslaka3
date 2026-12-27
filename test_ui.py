"""تست رابط کاربری: منوی دستورها، پنل فارسی، ویرایش متن و دکمه، آموزش."""
import asyncio
import json
import logging
import unittest

import test_platform as base  # Bot API ساختگی
import sarfix_bots as bots
import sarfix_commands as cmds
import sarfix_settings as conf
import sarfix_texts as tx
import reader_setup_bot as rs


def menus(calls):
    """(نام متد، chat_id یا نوع scope، دستورها) برای فراخوانی‌های منو."""
    out = []
    for _, name, p in calls:
        if name in ("setMyCommands", "deleteMyCommands"):
            scope = p.get("scope") or {}
            out.append((name, scope.get("chat_id", scope.get("type")),
                        [c["command"] for c in p.get("commands", [])]))
    return out


class UiFlow(base.BotFlow):
    def calls(self, since=0):
        return base.FakeTelegram.calls[since:]

    async def press(self, application, uid, data):
        self.n += 1
        query = {"id": str(self.n), "chat_instance": "1", "data": data,
                 "from": {"id": uid, "is_bot": False, "first_name": "u"},
                 "message": {"message_id": 1, "date": 1, "chat": {"id": uid, "type": "private"}, "text": "x"}}
        before = len(base.FakeTelegram.calls)
        await application.process_update(base.Update.de_json({"update_id": self.n, "callback_query": query},
                                                             application.bot))
        new = base.FakeTelegram.calls[before:]
        return ("\n".join(str(p.get("text", "")) for _, _, p in new),
                [d for _, _, p in new for d in base.callbacks(p)])


# تست‌های BotFlow دوباره اجرا نشوند؛ فقط ابزارهایش لازم است
for name in [n for n in dir(base.BotFlow) if n.startswith("test_")]:
    setattr(UiFlow, name, None)


class Commands(UiFlow):
    async def test_menu_is_scoped_by_role(self):
        self.s.set_role(50, "support", 1)
        await cmds.sync(self.mother, 0)
        found = menus(self.calls())
        default = next(c for n, scope, c in found if scope == "default")
        self.assertIn("start", default)
        for hidden in ("admin", "set", "addreader", "ban", "welcome"):
            self.assertNotIn(hidden, default)
        owner = next(c for n, scope, c in found if scope == rs.OWNER_ID)
        self.assertTrue({"admin", "set", "addreader", "ban", "addadmin"} <= set(owner))
        support = next(c for n, scope, c in found if scope == 50)
        self.assertIn("admin", support)
        self.assertIn("finduser", support)
        for hidden in ("ban", "set", "addreader", "ok_topup"):
            self.assertNotIn(hidden, support)
        self.assertLessEqual(len(owner), 100)

    async def test_removed_admin_loses_menu_and_child_owner_gets_one(self):
        self.s.set_role(50, "support", 1)
        before = len(self.calls())
        await self.press(self.mother, 1, "adm:delok:50")
        self.assertIn(("deleteMyCommands", 50, []), menus(self.calls(before)))
        await self.say(self.mother, 100, f"/newbot {base.CHILD_TOKEN}")
        # تنظیم ربات با دکمه است؛ دستورهای تایپی فقط میان‌بر بی‌منو می‌مانند
        self.assertFalse([c for _, _, c in menus(self.calls(before)) if {"welcome", "price", "newbot"} & set(c)])
        self.assertEqual(cmds.commands_for(1, 100), list(cmds.USER))
        self.assertEqual(cmds.commands_for(1, 5), list(cmds.USER))

    async def test_staff_commands_are_checked_in_code_too(self):
        self.s.set_role(50, "support", 1)
        for need, name, _ in cmds.STAFF:
            self.assertEqual(await self.say(self.mother, 5, f"/{name} 1 1 1"), "", name)
            if need and not bots.can(50, need):
                self.assertIn("مجوز", await self.say(self.mother, 50, f"/{name} 1 1 1"), name)
        for name, _ in cmds.OWNER:
            self.assertNotIn("✅", await self.say(self.mother, 50, f"/{name} 1"), name)


class Panel(UiFlow):
    async def test_setting_page_explains_and_switches_toggle(self):
        text, buttons = await self.press(self.mother, 1, "p:st:referral_enabled")
        self.assertIn("مقدار فعلی: ✅ روشن", text)
        self.assertIn("مثال:", text)
        self.assertTrue({"p:sw:referral_enabled:1", "p:sw:referral_enabled:0", "adm:home"} <= set(buttons))
        text, buttons = await self.press(self.mother, 1, "p:sw:referral_enabled:0")
        self.assertIn("مقدار فعلی: ❌ خاموش", text)
        self.assertIn("p:sd:referral_enabled", buttons)
        await self.press(self.mother, 1, "p:sd:referral_enabled")
        self.assertEqual(self.s.setting("referral_enabled"), "1")

    async def test_value_is_typed_on_the_page_and_cancel_forgets_it(self):
        await self.press(self.mother, 1, "p:st:retry_count")
        self.assertIn("بازه", await self.say(self.mother, 1, "99"))
        self.assertIn("ذخیره شد", await self.say(self.mother, 1, "4"))
        await self.press(self.mother, 1, "p:st:retry_count")
        await self.press(self.mother, 1, "p:sg:1")  # انصراف
        await self.say(self.mother, 1, "1")
        self.assertEqual(self.s.setting("retry_count"), "4")

    async def test_no_internal_names_in_panel(self):
        """هیچ صفحه‌ی پنل نام کلید تنظیم، متغیر محیطی یا «- یعنی» ندارد."""
        self.s.set_setting("retry_count", "3", 1)
        self.s.audit(1, "set", "retry_count")
        names = list(conf.SPECS) + ["TOKEN_ENCRYPTION_KEY", "PUBLIC_BASE_URL", "- یعنی", "max_file_mb"]
        seen, queue, everything = set(), ["adm:home"], []
        while queue:
            data = queue.pop()
            if data in seen or not data.startswith(("adm:home", "p:", "gr:", "nt:home", "fin:", "adm:audit")) \
                    or data.startswith(("p:sd", "p:sw", "p:depurl")) \
                    or data.split(":")[1].endswith("y"):  # تأییدهای حذف و مانند آن
                continue
            seen.add(data)
            text, more = await self.press(self.mother, 1, data)
            everything.append(text)
            queue += more
            if data != "adm:home":
                self.assertIn("adm:home", more, data)
        for name in names:
            self.assertFalse([t for t in everything if name in t], name)
        self.assertTrue({"p:st:payment_info", "fin:plans", "gr:set", "p:dep", "p:sec"} <= seen)


class Editor(UiFlow):
    async def test_owner_edits_previews_saves_and_resets_a_text(self):
        key = "dl.not_link"
        text, buttons = await self.press(self.mother, 1, f"ed:k:{key}")
        self.assertIn(tx.TEXTS[key][2], text)
        self.assertTrue({f"ed:e:{key}", f"ed:v:{key}", "adm:home"} <= set(buttons))
        await self.press(self.mother, 1, f"ed:e:{key}")
        preview = await self.say(self.mother, 1, "لینک بفرست: https://t.me/name/5")  # متن لینک‌دار دانلود نمی‌شود
        self.assertIn("پیش‌نمایش", preview)
        self.assertIsNone(self.s.ui_text(key))
        await self.press(self.mother, 1, f"ed:s:{key}")
        self.assertEqual(await self.say(self.mother, 9, "سلام"), "لینک بفرست: https://t.me/name/5")
        await self.press(self.mother, 1, f"ed:ry:{key}")
        self.assertEqual(await self.say(self.mother, 9, "سلام"), tx.TEXTS[key][2])

    async def test_variables_are_checked_and_filled(self):
        await self.press(self.mother, 1, "ed:e:wallet.topup_sent")
        self.assertIn("متغیر ناشناخته", await self.say(self.mother, 1, "ثبت شد {amount}"))
        await self.say(self.mother, 1, "واریز {number} ثبت شد")
        await self.press(self.mother, 1, "ed:s:wallet.topup_sent")
        self.assertEqual(tx.t("wallet.topup_sent", number=4), "واریز 4 ثبت شد")
        self.assertEqual(tx.t("wallet.topup_sent", number="{number}"), "واریز {number} ثبت شد")

    async def test_edited_error_text_is_shown(self):
        self.s.set_ui_text("err.invite_link", "این لینک دعوت است؛ لینک پیام بفرست.", 1)
        self.assertEqual(await self.say(self.mother, 9, "https://t.me/+abcdefghijk"),
                         "❌ این لینک دعوت است؛ لینک پیام بفرست.")

    async def test_only_owner_may_edit(self):
        self.s.set_role(50, "admin", 1)
        self.assertNotIn("ed:home", (await self.press(self.mother, 50, "adm:home"))[1])
        for data in ("ed:home", "ed:ry:dl.not_link", "ed:h:main:0"):
            await self.press(self.mother, 50, data)
        self.assertEqual(self.s.ui_menu("main"), {})

    async def test_menu_rename_order_and_hide(self):
        await self.press(self.mother, 1, "ed:e:menu.help")
        self.assertIn("همین اسم", tx.problem("menu.help", "💰 کیف پول"))
        await self.say(self.mother, 1, "❓ کمک")
        await self.press(self.mother, 1, "ed:s:menu.help")
        await self.press(self.mother, 1, "ed:dn:main:0")
        await self.press(self.mother, 1, "ed:h:main:2")
        keyboard = [[k.text for k in row] for row in bots.menu(0, 9).keyboard]
        flat = [x for row in keyboard for x in row]
        self.assertEqual(flat[:2], ["📦 اشتراک من", "⬇️ دانلود"])
        self.assertNotIn("💰 کیف پول", flat)
        self.assertIn("❓ کمک", flat)
        for label in ("❓ کمک", "📖 راهنما"):  # صفحه‌کلید قدیمی هم کار می‌کند
            self.assertIn("/account", await self.say(self.mother, 9, label))
        await self.press(self.mother, 1, "ed:mr:main")
        self.assertIn("💰 کیف پول", [k.text for row in bots.menu(0, 9).keyboard for k in row])

    async def test_inline_menu_can_be_hidden(self):
        self.assertIn("g:gift", (await self.press(self.mother, 9, "w:home"))[1])
        order = [k for k, _ in tx.layout("wallet")]
        await self.press(self.mother, 1, f"ed:h:wallet:{order.index('btn.gift')}")
        self.assertNotIn("g:gift", (await self.press(self.mother, 9, "w:home"))[1])


class Guide(UiFlow):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.s.set_setting("rate_per_minute", "1000", 1)  # این تست‌ها صفحه‌های زیادی باز می‌کنند

    async def test_welcome_and_every_tutorial_step(self):
        self.assertIn("📚 آموزش", await self.say(self.mother, 9, "/start"))
        self.assertIn("📚 آموزش", [k.text for row in bots.menu(0, 9).keyboard for k in row])
        _, topics = await self.press(self.mother, 9, "tut:home")
        self.assertEqual(len([d for d in topics if d.startswith("tut:")]), len(tx.TUTORIAL))
        for topic, (_, steps) in tx.TUTORIAL.items():
            for number, body in enumerate(steps, 1):
                text, buttons = await self.press(self.mother, 9, f"tut:{topic}:{number}")
                self.assertIn(f"قدم {number} از {len(steps)}", text)
                self.assertIn(body, text)
                self.assertTrue({"tut:home", "home"} <= set(buttons), buttons)
        self.assertIn("آموزش", await self.say(self.mother, 9, "/tutorial"))

    async def test_user_pages_have_back_and_main_menu(self):
        for data in ("w:home", "w:tx:0", "w:subs", "plans", "acc:me", "acc:prefs", "tk:home", "dl:list:0", "g:agency",
                     "g:invite", "w:wd"):
            text, buttons = await self.press(self.mother, 9, data)
            self.assertIn("home", buttons, data)
        for name in ("download", "sub", "wallet", "invite", "agency", "history", "account", "prefs", "help",
                     "support", "tutorial", "mybots"):
            self.assertIn(f"m:{name}", (await self.press(self.mother, 9, "home"))[1])
            text, buttons = await self.press(self.mother, 9, f"m:{name}")
            self.assertTrue(text, name)
            self.assertIn("home", buttons, name)

    async def test_main_menu_cancels_pending_input(self):
        self.s.set_setting("payment_info", "کارت", 1)
        await self.press(self.mother, 9, "w:top")
        await self.press(self.mother, 9, "home")
        self.assertIn("t.me/name/123", await self.say(self.mother, 9, "100000"))

    async def test_errors_say_how_to_fix(self):
        for key in tx.SOLUTIONS:
            self.assertIn("💡", tx.TEXTS[f"err.{key}"][2], key)
        reply = await self.say(self.mother, 9, "https://t.me/+abcdefghijk")
        self.assertIn("💡", reply)
        self.assertIn("Copy Link", reply)


class Search(base.BotFlow):
    def found(self, uid, query, bot_id=0):
        import sarfix_search as search
        return [data for _, data in search.search(bot_id, uid, query)]

    async def test_persian_typo_and_finglish(self):
        await self.say(self.mother, 5, "/start")
        for query in ("کیف پول", "کيف بول", "kife pool", "kif pul"):
            self.assertEqual(self.found(5, query)[0], "m:wallet", query)
        for query, data in (("poshtibani", "m:support"), ("tarikhche", "m:history"), ("دعوت", "m:invite")):
            self.assertEqual(self.found(5, query)[0], data, query)
        self.assertEqual(self.found(5, "qwerty"), [])

    async def test_only_allowed_entries(self):
        await self.say(self.mother, 5, "/start")
        self.s.set_role(50, "support", 1)
        for query in ("backup", "داشبورد", "karbaran", "resid", "شماره کارت"):
            self.assertFalse([d for d in self.found(5, query) if d.startswith(("p:", "adm:", "fin:"))], query)
        self.assertEqual(self.found(1, "backup"), ["p:bk"])
        self.assertIn("adm:users:all:0", self.found(50, "karbaran"))
        self.assertNotIn("p:bk", self.found(50, "backup"))
        self.assertNotIn("p:st:card_number", self.found(50, "شماره کارت"))

    async def test_button_flow(self):
        await self.say(self.mother, 5, "/start")
        self.assertIn("دنبال چه هستی", await self.say(self.mother, 5, "🔎 جستجو"))
        base.FakeTelegram.calls.clear()
        await self.say(self.mother, 5, "kife pool")
        data = base.callbacks(base.FakeTelegram.calls[-1][2])
        self.assertEqual(data[0], "m:wallet")
        self.assertIn("موجودی", (await self.press(self.mother, 5, "m:wallet"))[0])


for _name in [n for n in dir(base.BotFlow) if n.startswith("test_")]:
    setattr(Search, _name, None)


class Colors(base.BotFlow):
    def styles(self):
        """{متن: رنگ} دکمه‌های آخرین پیامِ کیبورددار."""
        markup = next(p["reply_markup"] for _, _, p in reversed(base.FakeTelegram.calls) if p.get("reply_markup"))
        markup = json.loads(markup) if isinstance(markup, str) else markup
        return {b["text"]: b.get("style") for row in markup.get("keyboard") or markup["inline_keyboard"] for b in row}

    async def test_owner_colors_menu_page_and_panel_buttons(self):
        await self.say(self.mother, 1, "/start")
        self.assertEqual(set(self.styles().values()), {None})
        await self.press(self.mother, 1, "ed:cs:success:menu.wallet")
        await self.press(self.mother, 1, "ed:cs:primary:btn.renew")
        await self.press(self.mother, 1, "ed:cn")
        await self.say(self.mother, 1, "امنیت")  # بدون ایموجی هم همان دکمه است
        await self.press(self.mother, 1, "ed:cs:danger:=")
        await self.say(self.mother, 5, "/start")
        self.assertEqual(self.styles()["💰 کیف پول"], "success")
        self.assertIsNone(self.styles()["📖 راهنما"])
        await self.press(self.mother, 1, "adm:home")
        self.assertEqual(self.styles()["🔒 امنیت"], "danger")
        import sarfix_colors as colors
        self.assertEqual(colors.matcher()("🔁 تمدید طلایی"), "primary")
        await self.press(self.mother, 1, "ed:cs::menu.wallet")
        await self.say(self.mother, 5, "/start")
        self.assertIsNone(self.styles()["💰 کیف پول"])

    async def test_only_the_owner(self):
        self.s.set_role(50, "admin", 1)
        await self.press(self.mother, 50, "ed:cs:danger:menu.wallet")
        import sarfix_colors as colors
        self.assertEqual(colors.chosen(), [])


for _name in [n for n in dir(base.BotFlow) if n.startswith("test_")]:
    setattr(Colors, _name, None)


class ErrorReports(base.BotFlow):
    async def report(self, secret):
        import sarfix_reports as reports
        reports.install()
        log = logging.getLogger("sarfix.test")
        for _ in range(3):
            try:
                raise KeyError(secret)
            except KeyError:
                log.exception("boom %s", secret, extra={"code": "E7"})
        await self.settle()
        await asyncio.sleep(0.05)
        logging.getLogger("sarfix").handlers.clear()
        return [p for _, n, p in base.FakeTelegram.calls if n == "sendMessage" and "خطای ربات" in p["text"]]

    async def test_owner_gets_one_report_without_secrets(self):
        sent = await self.report(bots.rs.BOT_TOKEN)
        self.assertEqual([p["chat_id"] for p in sent], [bots.rs.OWNER_ID])
        for part in ("KeyError", "test_ui.py", "E7"):
            self.assertIn(part, sent[0]["text"])
        self.assertNotIn(bots.rs.BOT_TOKEN, json.dumps(sent[0]))

    async def test_can_be_switched_off(self):
        self.s.set_setting("error_reports", "0")
        self.assertEqual(await self.report("x"), [])


for _name in [n for n in dir(base.BotFlow) if n.startswith("test_")]:
    setattr(ErrorReports, _name, None)


if __name__ == "__main__":
    unittest.main()
