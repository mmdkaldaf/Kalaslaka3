"""تست مرحله‌ی دهم: بررسی متغیرها، آزمایش Migration روی کپی، نظارت، آمادگی، صفحه‌ی استقرار،
و اجرای واقعی پردازه (شروع تا SIGTERM) با Bot API ساختگی."""
import asyncio, os, signal, socket, sqlite3, subprocess, sys, tempfile, time, unittest
from unittest import mock

import test_platform as tp
import test_security as ts
from cryptography.fernet import Fernet
from aiohttp import web
from aiohttp.test_utils import TestServer
import sarfix_app as a
import sarfix_bots as bots
import sarfix_deploy as deploy
import sarfix_migrations as migrations
import sarfix_panel as panel
import smoke_test
import sarfix_config as config

HERE = os.path.dirname(os.path.abspath(__file__))
GOOD = {"BOT_TOKEN": "1:x", "OWNER_ID": "1", "API_ID": "2", "API_HASH": "h",
        "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(), "PUBLIC_BASE_URL": "https://x.example"}


class Environment(unittest.TestCase):
    def test_good_environment_is_silent(self):
        self.assertEqual(deploy.check_env(GOOD), ([], []))

    def test_missing_and_malformed_values_are_named_not_printed(self):
        errors, warnings = deploy.check_env({"OWNER_ID": "secretvalue", "TOKEN_ENCRYPTION_KEY": "badkey123",
                                             "PUBLIC_BASE_URL": "http://x.example"})
        text = " ".join(errors + warnings)
        for name in ("BOT_TOKEN", "API_ID", "API_HASH", "OWNER_ID", "TOKEN_ENCRYPTION_KEY", "https"):
            self.assertIn(name, text)
        self.assertNotIn("secretvalue", text)
        self.assertNotIn("badkey123", text)

    def test_railway_without_volume_warns(self):
        env = dict(GOOD, RAILWAY_ENVIRONMENT_ID="e")
        self.assertIn("Volume", deploy.check_env(env)[1][0])
        self.assertEqual(deploy.check_env(dict(env, RAILWAY_VOLUME_MOUNT_PATH="/data"))[1], [])

    def test_check_command_migrates_a_copy_only(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "sarfix.db")
        with mock.patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:8]):
            old = tp.platform.Platform(path)
            old.set_setting("open_public", "1")
            old.db.close()
        with open(path, "rb") as f:
            before = f.read()
        self.assertEqual(deploy.dry_run(path), (8, 13))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(folder), ["sarfix.db"])
        self.assertEqual(ts.version(path), 8)

    def run_check(self, folder, **env):
        base = {k: v for k, v in os.environ.items() if k not in GOOD}
        return subprocess.run([sys.executable, os.path.join(HERE, "sarfix_app.py"), "--check"], cwd=folder,
                              env={**base, **env}, capture_output=True, text=True, timeout=60)

    @unittest.skipIf(os.path.isdir("/data"), "روی ماشینی با /data اجرا نمی‌شود")
    def test_check_exits_without_creating_a_database(self):
        folder = tempfile.mkdtemp()
        result = self.run_check(folder, **GOOD)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(os.listdir(folder), [])
        result = self.run_check(folder, **dict(GOOD, BOT_TOKEN=""))
        self.assertEqual(result.returncode, 1)
        self.assertIn("BOT_TOKEN", result.stdout)
        self.assertNotIn("Traceback", result.stdout + result.stderr)


class Workers(unittest.IsolatedAsyncioTestCase):
    async def test_dead_worker_is_restarted(self):
        runs = []

        async def worker():
            runs.append(1)
            if len(runs) == 1:
                raise RuntimeError("boom")
            await asyncio.sleep(60)

        supervisor = deploy.Supervisor(interval=0.01)
        with self.assertLogs("sarfix.deploy", "ERROR"):
            supervisor.start("w", worker)
            supervisor.watch()
            await asyncio.sleep(0.1)
        self.assertEqual((len(runs), supervisor.status()), (2, {"w": (True, 1)}))
        await supervisor.stop()
        self.assertEqual(supervisor.status(), {})


class Page(ts.Flow):
    async def test_health_waits_for_polling(self):
        web_client = await self.web()
        with mock.patch.dict(deploy.STATE, mother=self.mother):  # initialize شده ولی polling ندارد
            self.assertEqual((await web_client.get("/")).status, 503)
        self.assertEqual((await web_client.get("/")).status, 200)

    async def test_owner_sees_deploy_page_and_every_button_answers(self):
        owner = config.OWNER_ID
        page = panel.deploy_view()
        self.assertIn(f"{len(migrations.MIGRATIONS)} از {len(migrations.MIGRATIONS)}", page[0])
        data = [button.callback_data for row in page[1] for button in row]
        self.assertEqual(data, ["p:depurl", "p:dep", "adm:home"])
        self.assertIn("p:dep", [x.callback_data for row in panel.home_buttons(owner) for x in row])
        with mock.patch.object(a.CFG, "base_url", ""):
            for item in data:
                text, buttons = await self.press(self.mother, owner, item)
                self.assertTrue(buttons, item)
                self.assertNotIn("خطا", text, item)

    async def test_non_owner_is_refused(self):
        self.s.db.execute("INSERT INTO admins (user_id, role, permissions, added_by, created_at, updated_at) "
                          "VALUES (50, 'admin', 'system.backup,reports.view', 1, 0, 0)")
        for data in ("p:dep", "p:depurl"):
            self.assertIn("مجوز", (await self.press(self.mother, 50, data))[0])
        self.assertNotIn("p:dep", [x.callback_data for row in panel.home_buttons(50) for x in row])

    async def test_public_check_reports_reachability(self):
        server = TestServer(a.make_web_app())
        await server.start_server()
        self.addAsyncCleanup(server.close)
        url = str(server.make_url("")).rstrip("/")
        with mock.patch.object(a.CFG, "base_url", url):
            self.assertTrue((await panel.public_check()).startswith("✅"))
        with mock.patch.object(a.CFG, "base_url", url + "/nowhere"):
            self.assertIn("404", await panel.public_check())
        results = await asyncio.to_thread(smoke_test.run, url)
        self.assertEqual([ok for _, ok, _ in results], [True, True])

    async def test_failed_child_bot_is_started_again(self):
        await self.child()
        await bots.stop_child(1)
        await bots.start_children()
        self.assertIn(1, bots.CHILDREN)


RUNNER = """
import asyncio, sys
from unittest import mock
import test_platform as tp
import sarfix_bots as bots

class Slow(tp.FakeTelegram):
    async def do_request(self, url, *args, **kwargs):
        if url.endswith("getUpdates"):
            await asyncio.sleep(0.2)
        return await super().do_request(url, *args, **kwargs)

with mock.patch("telegram._bot.HTTPXRequest", Slow), mock.patch("telegram.ext._applicationbuilder.HTTPXRequest", Slow):
    bots.run()
print("clean exit")
"""


class Process(unittest.TestCase):
    def test_starts_healthy_and_stops_cleanly_on_sigterm(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        folder = tempfile.mkdtemp()
        env = {**os.environ, **GOOD, "PORT": str(port), "PYTHONPATH": HERE, "BOT_TOKEN": "111111:" + "M" * 35}
        out = os.path.join(folder, "out.log")
        with open(out, "w") as sink:
            process = subprocess.Popen([sys.executable, "-c", RUNNER], cwd=folder, env=env,
                                       stdout=sink, stderr=subprocess.STDOUT)
        try:
            status = 0
            for _ in range(150):
                status = smoke_test.fetch(f"http://127.0.0.1:{port}/")[0]
                if status == 200 or process.poll() is not None:
                    break
                time.sleep(0.2)
            with open(out) as f:
                self.assertEqual(status, 200, f.read())
            process.send_signal(signal.SIGTERM)
            code = process.wait(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
        with open(out) as f:
            text = f.read()
        self.assertEqual(code, 0, text)
        self.assertIn("clean exit", text)
        self.assertNotIn("Traceback", text)


if __name__ == "__main__":
    unittest.main()
