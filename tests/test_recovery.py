import io
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backplane_telegram.access import Store
from backplane_telegram.bridge import Bridge
from backplane_telegram.recovery import Journal, backoff, history_events
from backplane_telegram.setup import command
from test_protocol import fake, reply
from test_bridge import incoming


def history(*entries):
    return dict(thread=dict(id="t", project="p", state="idle"),
                entries=[dict(kind="user", id="c"), *entries])


ANSWER = dict(id="m", kind="assistant", text="private response")


class Recovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.root)))
        self.store.authorize(42)
        self.bot = AsyncMock()
        self.b = Bridge(self.bot, 42, None, "t", "p")
        self.b.started -= 2
        self.j = self.b.journal = Journal(self.store, 42)
        self.j.select("p", "t", {"provider": "agent"})

    def test_restart(self):
        self.assertTrue(self.j.claim(100))
        self.j.begin("t", "c")
        self.j.reserve("text:m")
        self.j.delivered()
        with closing(Store(self.root)) as new:
            j = Journal(new, 42)
            self.assertFalse(j.claim(100))
            self.assertEqual(j.selection, self.j.selection)
            self.assertFalse(j.reserve("text:m"))
            self.assertTrue(j.reserve("text:m2"))
            new.revoke(42)
            self.assertEqual(new.db.execute("SELECT COUNT(*) FROM state").fetchone()[0], 0)

    def test_history_boundaries(self):
        events = history_events(history(ANSWER, dict(kind="user", id="next"),
                                        dict(ANSWER, id="other")), "c")
        self.assertEqual(events, [("assistant", ANSWER), ("turn", "idle")])
        self.assertIsNone(history_events(history(ANSWER), "not-ours"))

    @patch("backplane_telegram.bridge.session")
    async def test_no_blind_replay(self, session):
        self.j.begin("t", "lost")
        hub = fake(reply(1, sub=1), reply(2, **history(ANSWER)))
        session.return_value.__aenter__.return_value = hub
        await self.b.forward("", [])
        self.assertNotIn("message.send", str(hub.socket.send.call_args_list))
        self.assertIn("uncertain", self.bot.send_message.call_args.kwargs["text"])
        self.assertIsNone(self.j.pending)

    @patch("backplane_telegram.bridge.session")
    async def test_recover_once(self, session):
        self.j.begin("t", "c")
        self.j.reserve("text:already")
        self.j.delivered()
        data = history(dict(ANSWER, id="already"), ANSWER, ANSWER)
        hub = fake(reply(1, sub=1), reply(2, **data))
        session.return_value.__aenter__.return_value = hub
        await self.b.forward("", [])
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.bot.send_message.call_args.kwargs["text"], ANSWER["text"])
        self.assertIsNone(self.j.pending)
        self.assertNotIn(ANSWER["text"].encode(), (self.root / "state.sqlite3").read_bytes())

    @patch("backplane_telegram.bridge.session")
    async def test_uncertain_telegram(self, session):
        self.j.begin("t", "c")
        self.j.reserve("text:m")
        hub = fake(reply(1, sub=1), reply(2, **history(ANSWER)))
        session.return_value.__aenter__.return_value = hub
        await self.b.forward("", [])
        self.bot.send_message.assert_awaited_once()
        self.assertIn("uncertain", self.bot.send_message.call_args.kwargs["text"])

    async def test_queue_limits_cancel(self):
        for i in range(4):
            await self.b.accept(incoming(i, text="/queue prompt"))
        self.assertEqual(len(self.b.queue), 3)
        await self.b.accept(incoming(5, text="/cancel"))
        self.assertFalse(self.b.queue)

    async def test_expired_queue(self):
        self.b.queue.append((0, "p", "t", "test"))
        await self.b.drain()
        self.assertFalse(self.b.queue)
        self.assertIsNone(self.b.active)

    @patch("backplane_telegram.bridge.session")
    async def test_queue_binding(self, session):
        await self.b.accept(incoming(text="/queue next"))
        self.b.thread = "other"
        await self.b.drain()
        session.assert_not_called()
        self.b.thread = "t"
        session.return_value.__aenter__.return_value.history.return_value = history()
        with patch.object(self.b, "forward", new_callable=AsyncMock) as forward:
            await self.b.drain()
            await self.b.active
            forward.assert_awaited_once_with("next", [])
        self.assertFalse(self.b.queue)

    @patch("backplane_telegram.bridge.session")
    async def test_no_dispatch_during_navigation(self, session):
        await self.b.accept(incoming(text="/queue next"))
        session.return_value.__aenter__.return_value.history.return_value = history()
        self.b.routing = True
        await self.b.drain()
        self.assertIsNone(self.b.active)
        self.assertEqual(len(self.b.queue), 1)

    def test_backoff(self):
        self.assertLess(backoff(0), backoff(1))
        self.assertLessEqual(backoff(100), 30)

    async def test_queue_after_interrupt_reported_failed(self):
        from test_protocol import event
        from test_bridge import turn

        await self.b.accept(incoming(text="/queue next"))
        failed = dict(id="t", project="p", state="failed", waiting=0)
        stop = fake(reply(1, thread=dict(failed, state="working"), entries=[]), reply(2))
        with patch("backplane_telegram.controls.session") as session:
            session.return_value.__aenter__.return_value = stop
            await self.b.accept(incoming(2, text="/stop"))
        self.assertIn("turn.interrupt", str(stop.socket.send.call_args_list))
        check = fake(reply(1, thread=failed, entries=[]))
        send = fake(reply(1, sub=1), reply(2, thread=failed, entries=[]), reply(3, entry=dict(id="new")),
                    dict(event("user", id="new"), thread="t"),
                    dict(event("assistant", id="answer", text="QUEUE_OK"), thread="t"),
                    dict(turn("idle"), thread="t"))
        with patch("backplane_telegram.bridge.session") as session:
            session.return_value.__aenter__.side_effect = [check, send]
            await self.b.drain()
            self.assertIsNotNone(self.b.active)
            await self.b.active
            await self.b.drain()
        self.assertEqual(str(send.socket.send.call_args_list).count("message.send"), 1)
        self.assertEqual(self.bot.send_message.await_args.kwargs["text"], "QUEUE_OK")
        self.assertFalse(self.j.pending)

    async def test_failed_turn_still_checks_waiting_and_archive(self):
        await self.b.accept(incoming(text="/queue next"))
        for extra in (dict(waiting=1), dict(archived=True)):
            meta = dict(id="t", project="p", state="failed", **extra)
            with patch("backplane_telegram.bridge.session") as session:
                session.return_value.__aenter__.return_value = fake(reply(1, thread=meta, entries=[]))
                await self.b.drain()
            self.assertIsNone(self.b.active)
            self.assertEqual(len(self.b.queue), 1)

    async def test_first_start(self):
        async def first(store, home):
            store.authorize(42, (11, None, "vault"))
            return "11:secret"
        bot = AsyncMock()
        bot.id, bot.username = 11, "example_bot"
        bot.get_webhook_info.return_value = SimpleNamespace(url="")
        with (patch("backplane_telegram.access.data_dir", return_value=self.root),
              patch("backplane_telegram.setup.runtime.interactive", return_value=True),
              patch("backplane_telegram.setup.runtime.offer_login"),
              patch("backplane_telegram.setup.Bot") as client,
              patch("backplane_telegram.setup.logging.disable"),
              patch("backplane_telegram.setup.configure", side_effect=first) as configure,
              patch("backplane_telegram.setup.load_token", return_value="11:secret"),
              patch("backplane_telegram.setup.serve") as serve,
              redirect_stdout(io.StringIO())):
            client.return_value.__aenter__.return_value = bot
            for _ in range(2):
                await command(SimpleNamespace(command="start", home=None))
            configure.assert_awaited_once()
            self.assertEqual(serve.await_count, 2)
