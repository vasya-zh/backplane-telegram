import asyncio
import io
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from telegram.error import Conflict

from backplane_telegram.access import (AccessError, Revoked, Store, check_access, grant,
                                      load_token, save_token)
from backplane_telegram.bridge import Bridge, serve
from backplane_telegram.hub import Hub
from backplane_telegram.setup import Pairing, configure, pair
from test_bridge import incoming


class PairTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.p = Pairing()
        self.enterContext(redirect_stdout(io.StringIO()))

    def send(self, **kw):
        return self.p.request(incoming(text="/start " + self.p.code, **kw))

    def test_expiry(self):
        self.p.until = 0
        self.assertIsNone(self.send())

    def test_context(self):
        for opts in (dict(sender=7), dict(kind="group"), dict(chat=1), dict(edit_date=1)):
            self.assertIsNone(self.send(**opts))
        self.assertIsNone(self.p.request(incoming(text="/start")))

    def test_per_sender(self):
        for _ in range(5):
            self.p.request(incoming(text="/pair bad"))
        self.assertIsNone(self.send())
        self.assertEqual(self.send(sender=5, chat=5).id, 5)

    def test_global(self):
        for i in range(1, 21):
            self.p.request(incoming(sender=i, chat=i, text="/start bad"))
        self.assertIsNone(self.send())

    def test_manual_single_use(self):
        msg = incoming(text="/pair " + self.p.code)
        self.assertIsNone(Pairing().request(msg))
        with patch("builtins.input", return_value="YES"):
            self.assertEqual(self.p.confirm(self.p.request(msg)), 42)
        self.assertIsNone(self.p.request(msg))

    def test_confirm_required(self):
        user = self.send()
        with patch("builtins.input", return_value=""), self.assertRaises(AccessError):
            self.p.confirm(user)
        self.assertFalse(self.p.valid())

    def test_expiry_during_confirmation(self):
        user = self.send()
        self.p.until = 0
        with patch("builtins.input", return_value="YES"), self.assertRaises(AccessError):
            self.p.confirm(user)

    async def test_poll_private_link(self):
        bot = AsyncMock()
        bot.username = "test_bot"
        bot.get_updates.return_value = [incoming(text="/start"), incoming(2, text="/start "+self.p.code)]
        with patch("backplane_telegram.setup.Pairing", return_value=self.p), patch(
                "builtins.input", return_value="YES"):
            self.assertEqual(await pair(bot), 42)
        self.assertFalse(self.p.valid())
        bot.send_message.assert_not_called()


class StorageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.root)))
        self.other = self.enterContext(closing(Store(self.root)))

    def test_default_deny_and_revocation(self):
        self.assertIsNone(self.store.generation(1))
        self.store.authorize(42, (11, None, "vault"))
        self.assertEqual(self.other.users(), [42])
        self.assertEqual(self.other.config(), (11, None, "vault"))
        self.other.authorize(55)
        self.assertEqual(self.store.users(), [42, 55])
        self.other.revoke(42)
        self.assertIsNone(self.store.generation(42))
        self.assertEqual(self.store.users(), [55])

    def test_exclusive(self):
        with self.store.exclusive():
            with self.assertRaises(AccessError), self.other.exclusive():
                self.fail("Duplicate poller")
        with self.other.exclusive():
            self.assertFalse(self.other.users())

    def test_vault_redaction(self):
        with patch("backplane_telegram.access.vault", side_effect=RuntimeError("test-secret")):
            for fn, args in [(load_token, (11,)), (save_token, (11, "test-secret"))]:
                with self.assertRaises(AccessError) as error:
                    fn(*args)
                self.assertNotIn("test-secret", str(error.exception))

    async def test_revoke_queued(self):
        self.store.authorize(42)
        key = grant.set((self.store, 42, self.store.generation(42)))
        socket = AsyncMock()
        try:
            task = asyncio.create_task(Hub(socket).call("message.send", thread="t"))
            self.other.revoke(42)
            self.store.authorize(42)
            with self.assertRaises(Revoked):
                await task
            socket.send.assert_not_called()
        finally:
            grant.reset(key)

    async def test_revoke_approval_and_output(self):
        self.store.authorize(42)
        key = grant.set((self.store, 42, self.store.generation(42)))
        bridge = Bridge(AsyncMock(), 42, None, "t", "p")
        try:
            check_access()
            self.other.revoke(42)
            with self.assertRaises(Revoked):
                await bridge.controls.click(Mock())
            with self.assertRaises(Revoked):
                await bridge.reply("private")
            bridge.bot.send_message.assert_not_called()
        finally:
            grant.reset(key)

    async def test_dispatch(self):
        self.store.authorize(42)
        self.store.authorize(22)
        bot = AsyncMock()
        bot.get_updates.side_effect = [(incoming(sender=10, chat=10), incoming(2),
                                        incoming(3, sender=22, chat=22)), Conflict("end")]
        owners = []

        async def record(bridge, update):
            owners.append(bridge.owner)
            check_access()

        with patch.object(Bridge, "accept", record), self.assertRaises(Conflict):
            await serve(bot, self.store, None)
        self.assertEqual(owners, [42, 22])

    async def test_setup_credentials(self):
        output = io.StringIO()
        bot = AsyncMock()
        bot.id = 11
        bot.username = "personal_bot"
        bot.get_webhook_info.return_value = SimpleNamespace(url="")
        backend = Mock()
        backend.get_password.return_value = "test-secret"
        with (patch("backplane_telegram.setup.Bot") as client,
              patch("backplane_telegram.setup.read_token", return_value="test-secret"),
              patch("backplane_telegram.setup.pair", return_value=42),
              patch("backplane_telegram.setup.verify_hub", return_value=self.root),
              patch("backplane_telegram.access.vault", return_value=backend),
              redirect_stdout(output)):
            client.return_value.__aenter__.return_value = bot
            await configure(self.store, None)
            self.assertEqual(load_token(11), "test-secret")
        self.assertEqual(self.other.users(), [42])
        self.assertEqual(self.other.config(), (11, str(self.root), "vault"))
        self.assertNotIn("test-secret", output.getvalue())
        self.assertNotIn(b"test-secret", (self.root / "state.sqlite3").read_bytes())



    async def test_saved_restart(self):
        from backplane_telegram.setup import command
        self.store.authorize(42, (11, None, "vault"))
        bot = AsyncMock()
        bot.id, bot.username = 11, "test_bot"
        bot.get_webhook_info.return_value = SimpleNamespace(url="")
        with (patch("backplane_telegram.access.data_dir", return_value=self.root),
              patch("backplane_telegram.setup.Bot") as client,
              patch("backplane_telegram.setup.load_token", return_value="11:private"),
              patch("backplane_telegram.setup.read_token") as prompt,
              patch("backplane_telegram.setup.serve") as serve_bot,
              patch("backplane_telegram.setup.logging.disable"),
              redirect_stdout(io.StringIO()) as out):
            client.return_value.__aenter__.return_value = bot
            await command(SimpleNamespace(command="start", home=None))
            prompt.assert_not_called()
            serve_bot.assert_awaited_once()
            self.assertNotIn("11:private", out.getvalue())

    async def test_explicit_fallback(self):
        bot = AsyncMock()
        bot.id, bot.username = 11, "test_bot"
        bot.get_webhook_info.return_value = SimpleNamespace(url="")
        with (patch("backplane_telegram.setup.Bot") as client,
              patch("backplane_telegram.setup.read_token", return_value="test-secret"),
              patch("backplane_telegram.setup.pair", return_value=42),
              patch("backplane_telegram.setup.verify_hub", return_value=self.root),
              patch("backplane_telegram.setup.save_token", side_effect=AccessError()),
              patch("builtins.input", side_effect=["", "YES"]),
              redirect_stdout(io.StringIO())):
            client.return_value.__aenter__.return_value = bot
            with self.assertRaises(AccessError):
                await configure(self.store, None)
            self.assertIsNone(self.store.config())
            await configure(self.store, None)
        self.assertEqual(self.store.config(), (11, str(self.root), "prompt"))
        self.assertNotIn(b"test-secret", (self.root / "state.sqlite3").read_bytes())
