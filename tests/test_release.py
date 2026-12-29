import asyncio
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backplane_telegram.access import AccessError, Store
from backplane_telegram.bridge import Bridge
from backplane_telegram.hub import HubError, resolve_home
from backplane_telegram.setup import command
from test_protocol import fake, reply


class ReleaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_thread_reserved_before_first_await(self):
        a = Bridge(AsyncMock(), 1, None, "same", "project")
        b = Bridge(AsyncMock(), 2, None, "same", "project")
        b.inflight = a.inflight
        gate = asyncio.Event()
        async def hold(*args):
            await gate.wait()
        with patch.object(a, "transfer", side_effect=hold), patch.object(b, "transfer") as send:
            first = asyncio.create_task(a.forward("first", []))
            await asyncio.sleep(0)
            try:
                await b.forward("second", [])
                send.assert_not_called()
                b.bot.send_message.assert_awaited_once()
            finally:
                gate.set()
                await first
            self.assertFalse(a.inflight)
            await b.forward("next", [])
            send.assert_awaited_once()

    async def test_sensitive_menu_result(self):
        hub = fake(reply(1, projects=[dict(id="p", title="private-value")]))
        hub._token = "private-value"
        with self.assertRaises(HubError) as error:
            await hub.call("projects.list")
        self.assertNotIn("private-value", str(error.exception))

    async def test_saved_home_cannot_be_overridden_on_start(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            with closing(Store(home)) as store:
                store.authorize(42, (11, str(home), "vault"))
            with (patch("backplane_telegram.access.data_dir", return_value=home),
                  patch("backplane_telegram.setup.logging.disable"),
                  patch("backplane_telegram.setup.load_token") as token,
                  self.assertRaises(AccessError)):
                await command(SimpleNamespace(command="start", home=str(home / "other")))
            token.assert_not_called()
            with patch.dict("os.environ", {"BACKPLANE_HOME": root}):
                self.assertEqual(resolve_home(), home.resolve())
