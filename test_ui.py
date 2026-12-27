"""تست رابط کاربری: منوی دستورها، پنل فارسی، ویرایش متن و دکمه، آموزش."""
import unittest

import test_platform as base  # Bot API ساختگی
import sarfix_bots as bots
import sarfix_commands as cmds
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
        found = menus(self.calls(before))
        child_owner = next(c for n, scope, c in found if scope == 100 and "welcome" in c)
        self.assertNotIn("admin", child_owner)
        self.assertEqual(cmds.commands_for(1, 5), list(cmds.USER))

    async def test_staff_commands_are_checked_in_code_too(self):
        self.s.set_role(50, "support", 1)
        for need, name, _ in cmds.STAFF:
            self.assertEqual(await self.say(self.mother, 5, f"/{name} 1 1 1"), "", name)
            if need and not bots.can(50, need):
                self.assertIn("مجوز", await self.say(self.mother, 50, f"/{name} 1 1 1"), name)
        for name, _ in cmds.OWNER:
            self.assertNotIn("✅", await self.say(self.mother, 50, f"/{name} 1"), name)


if __name__ == "__main__":
    unittest.main()
