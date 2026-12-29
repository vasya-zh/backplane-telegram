import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backplane_telegram.bridge import Bridge
from backplane_telegram.hub import HubError
from backplane_telegram.projects import destination
from test_bridge import incoming
from test_controls import callback, ASK
from test_protocol import fake, reply


class Projects(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("backplane_telegram.projects.project_root", return_value=self.root))
        bot = AsyncMock()
        bot.token = "bot-token"
        bot.id = 88
        bot.send_message.return_value.message_id = 5
        self.b = Bridge(bot, 42, None, "t", "p")
        self.b.started -= 2
        self.c = self.b.controls
        self.session = self.enterContext(patch("backplane_telegram.controls.session"))
        self.h = self.session.return_value.__aenter__.return_value
        self.h.require = lambda feature: None
        self.h.mascot_info.return_value = None

    def key(self, action):
        return next(key for key, btn in self.c.buttons.items() if btn.action[0] == action)

    def test_names(self):
        for name in ("", " a", ".git", "../escape", "a/b", "a\\b", "C:example", "COM1.txt",
                     "LPT¹", "a.", 'a" task', "a\nrun", "a" * 65, "a\u202eb"):
            self.assertIsNone(destination(name), name)
        self.assertEqual(destination("Плата 2.0"), self.root / "Плата 2.0")

    async def test_confirmation_and_replay(self):
        path = self.root / "New board"
        await self.b.accept(incoming(text="/project New board"))
        self.session.assert_not_called()
        key = self.key("makeproject")
        meta = dict(id="first", project="board", state="idle", runtime="")
        self.h.history.side_effect = [dict(thread=meta), dict(thread=dict(meta, runtime="approval-required"))]

        async def call(method, **params):
            if method == "composer.run":
                self.assertEqual(params, dict(thread="t", text=f'/project "{path.as_posix()}"'))
                path.mkdir()
                return dict(kind="made", thread="first", note="")
            self.assertEqual(method, "thread.pick")
            self.assertEqual(params, dict(thread="first", action="runtime", value="approval-required"))

        async def listing(*args, **kwargs):
            yield dict(id="board", root=str(path))

        self.h.call.side_effect = call
        self.h.listing = listing
        await self.c.click(callback(key))
        await self.c.click(callback(key))
        self.assertEqual(self.h.call.await_count, 2)
        self.assertEqual((self.b.project, self.b.thread), ("board", "first"))

    async def test_expired_or_occupied(self):
        await self.c.run("newproject", "Board")
        key = self.key("makeproject")
        self.c.buttons[key].expires = 0
        await self.c.click(callback(key))
        await self.c.run("newproject", "Board")
        (self.root / "Board").mkdir()
        await self.c.click(callback(self.key("makeproject")))
        self.h.call.assert_not_called()

    async def test_reply_and_cancel(self):
        await self.b.accept(incoming(text="/project"))
        parent = {"message_id": 5, "from": {"id": 88, "is_bot": True, "first_name": "Bridge"},
                  "date": 123, "chat": {"id": 42, "type": "private"}, "text": self.c.NAME_PROMPT}
        await self.b.accept(incoming(2, text="Board", reply_to_message=parent))
        self.assertTrue(self.key("makeproject"))
        await self.c.click(callback(self.key("start")))
        await self.b.accept(incoming(3, text="Board", reply_to_message=parent))
        self.assertIsNone(self.b.active)
        self.h.call.assert_not_called()

    async def test_ambiguous_creation(self):
        await self.c.run("newproject", "Board")
        self.h.call.return_value = {"kind": "exists"}
        with self.assertRaises(HubError):
            await self.c.click(callback(self.key("makeproject")))
        self.assertEqual(self.b.thread, "t")
        self.h.call.assert_awaited_once()

    async def test_mascot_menu_and_question(self):
        self.h.mascot_info.return_value = dict(thread="cat", name="Mia")
        self.h.history.return_value = dict(thread=dict(id="cat", project="", state="asking"),
                                           entries=[dict(kind="ask", ask=ASK)])
        await self.b.accept(incoming(text="/mascot"))
        self.assertEqual((self.b.project, self.b.thread), ("", "cat"))
        self.assertTrue(self.key("answer"))
        self.h.call.assert_not_called()

    async def test_mascot_name_follows_hub(self):
        self.h.mascot_info.return_value = dict(thread="cat", name="Mia")
        self.h.history.return_value = dict(thread=dict(id="cat", project="", state="idle",
                                                       title="Old title"), entries=[])
        await self.c.run("start")
        self.assertEqual(self.b.bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[1][1].text,
                         "🐈 Mia")
        await self.c.click(callback(self.key("mascot")))
        self.assertTrue(self.b.bot.send_message.call_args.kwargs["text"].startswith("🐈 Mia\n"))
        self.h.mascot_info.return_value = dict(thread="cat", name="Луна")
        await self.c.run("status")
        text = self.b.bot.send_message.call_args.kwargs["text"]
        self.assertIn("\n🐈 Луна\n", text)
        self.assertNotIn("Old title", text)

    async def test_menu_offline(self):
        self.h.mascot_info.side_effect = HubError("offline")
        await self.c.run("start")
        self.assertEqual(self.b.bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[1][1].text,
                         "🐈 Mascot")

    async def test_mascot_delivery(self):
        bots = [dict(uber=False, thread="other"), dict(uber=True, thread="cat")]
        h = fake(reply(1, bots=bots), reply(2, thread=dict(id="cat", project="", state="idle"), entries=[]),
                 reply(3, entry=dict(id="posted")))
        h.features.add("bots")
        self.assertEqual(await h.send("cat", "help plan a board", project=""), {"id": "posted"})

    async def test_missing_remote_and_changed_mascot(self):
        for bots in ([], [dict(uber=True, thread="m~cat")], [dict(uber=True, thread="new")],
                     [dict(uber=True, thread="cat")] * 2):
            h = fake(reply(1, bots=bots))
            h.features.add("bots")
            with self.assertRaises(HubError):
                await h.send("cat", "hello", project="")
            self.assertEqual(h.socket.send.await_count, 1)
