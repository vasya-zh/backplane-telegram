import asyncio
import io
import plistlib
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from backplane_telegram import autostart, runtime
from backplane_telegram.access import AccessError, Store, data_dir


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.root)))
        self.enterContext(redirect_stdout(io.StringIO()))

    async def test_external_stop(self):
        stopped = asyncio.Event()
        ready = asyncio.Event()

        async def service():
            try:
                runtime.phase(self.store, "running")
                ready.set()
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def start():
            with self.store.exclusive():
                await runtime.supervise(self.store, service())

        process = asyncio.create_task(start())
        with closing(Store(self.root)) as other:
            await asyncio.wait_for(ready.wait(), 3)
            self.assertIn("running", runtime.state(other))
            await runtime.stop(other)
            await process
            self.assertTrue(stopped.is_set())
            self.assertEqual(runtime.state(other), "stopped")

    def test_autostart_requires_vault(self):
        self.store.authorize(42, (11, None, "prompt"))
        with patch.object(autostart, "manage") as manage, self.assertRaises(AccessError):
            runtime.login_job(self.store, "enable")
        manage.assert_not_called()

    def test_login_opt_in(self):
        self.store.authorize(42, (11, None, "vault"))
        with patch("builtins.input", return_value=""), patch.object(autostart, "manage") as manage:
            runtime.offer_login(self.store)
            manage.assert_not_called()

    def test_reset(self):
        project = self.root / "example.kicad_pro"
        project.write_text("unchanged")
        self.store.authorize(42, (11, str(self.root), "vault"))
        with (patch.object(runtime, "interactive", return_value=True),
              patch("builtins.input", return_value="RESET"),
              patch.object(runtime, "vault") as vault,
              patch.object(autostart, "manage", return_value="enabled") as job):
            runtime.login_job(self.store, "enable")
            runtime.reset(self.store)
            job.assert_called_with("disable")
            vault.return_value.delete_password.assert_called_once_with("backplane-telegram", "11")
        self.assertIsNone(self.store.config())
        self.assertFalse(self.store.users())
        self.assertEqual(project.read_text(), "unchanged")

    def test_schema_upgrade(self):
        directory = self.root / "legacy"
        directory.mkdir()
        with closing(sqlite3.connect(directory / "state.sqlite3")) as db:
            db.executescript("""CREATE TABLE config(slot INTEGER PRIMARY KEY, bot INTEGER,
                            home TEXT, storage TEXT);
                            INSERT INTO config VALUES(1,11,NULL,'vault');""")
        with closing(Store(directory)) as upgraded:
            self.assertEqual(upgraded.config(), (11, None, "vault"))
            self.assertEqual(upgraded.db.execute("SELECT autostart FROM config").fetchone()[0], 0)

    def test_install_paths(self):
        self.assertTrue(data_dir().is_absolute())
        self.assertEqual(data_dir().name, "backplane-telegram")
        path = "/home/User Name/50% $quoted/bin/python"
        unit = autostart.unit(path).decode()
        self.assertIn('50%% $$quoted', unit)
        self.assertIn('start --background', unit)
        parsed = plistlib.loads(autostart.launch_agent(path))
        self.assertEqual(parsed["ProgramArguments"], [path, *autostart.FLAGS])
        self.assertTrue(parsed["RunAtLoad"])

    def test_reject_foreign_service(self):
        directory = self.root / "systemd/user"
        directory.mkdir(parents=True)
        other = directory / "backplane-telegram.service"
        other.write_text("unrelated")
        with (patch.object(autostart.sys, "platform", "linux"),
              patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.root)}),
              self.assertRaises(AccessError)):
            autostart.manage("disable")
        self.assertEqual(other.read_text(), "unrelated")

    def test_systemd(self):
        with (patch.object(autostart.sys, "platform", "linux"),
              patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.root)}),
              patch.object(autostart, "execute") as execute):
            self.assertEqual(autostart.manage("enable"), "enabled")
            execute.assert_called_with(["systemctl", "--user", "enable", "backplane-telegram.service"])
            self.assertEqual(autostart.manage("disable"), "disabled")
            execute.assert_called_with(["systemctl", "--user", "disable", "backplane-telegram.service"])
            self.assertFalse((self.root / "systemd/user/backplane-telegram.service").exists())
