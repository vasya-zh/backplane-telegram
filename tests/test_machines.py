import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backplane_telegram.access import Store
from backplane_telegram.bridge import Bridge, Fleet, serve
from backplane_telegram.hub import HubError
from backplane_telegram.machines import HERE, Unavailable, belongs, target, visible
from backplane_telegram.recovery import Journal
from test_bridge import incoming
from test_controls import callback, ASK
from test_protocol import fake, reply


CHIPS = [{"value": "", "away": False}, {"value": HERE, "away": False},
         {"value": "Office", "away": False}]
MARK = dict(name="Office", away=False)
REMOTE = dict(id="L~thread", project="L~board", title="Example", state="idle", mark=MARK)
PROJECT = dict(id="L~board", title="Board", mark=MARK)


def linked(*frames):
    h = fake(*frames)
    h.features.update({"machines", "picker"})
    return h


class Machines(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.root)))
        self.store.authorize(42, (88, None, "vault"))
        self.bot = AsyncMock()
        self.bot.token = "bot-token"
        self.bot.id = 88
        self.bot.send_message.return_value.message_id = 5

        def create(name, fleet):
            b = Bridge(self.bot, 42, None, None, machine=name, fleet=fleet)
            b.started -= 3
            b.journal = Journal(self.store, 42, name)
            return b

        self.fleet = Fleet(create)
        self.local = self.fleet.get(HERE)
        self.remote = self.fleet.get("Office")
        self.remote.project, self.remote.thread = "L~board", "L~thread"
        self.remote.journal.select("L~board", "L~thread", {"provider": "codex"})

    def test_isolated_recovery_and_revocation(self):
        self.assertFalse(self.store.multi())
        self.local.journal.select("board", "thread", {"provider": "claude"})
        self.local.journal.begin("thread", "local")
        self.remote.journal.begin("L~thread", "remote")
        with closing(Store(self.root)) as store:
            self.assertEqual(Journal(store, 42).pending["client"], "local")
            self.assertEqual(Journal(store, 42, "Office").pending["client"], "remote")
            self.assertEqual(Journal(store, 42, "Office").selection["defaults"]["provider"], "codex")
        self.store.revoke(42)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM machines").fetchone()[0], 0)

    def test_merged_and_disappearing_filter(self):
        row = dict(id="shared", marks=[MARK], newOn=[{"value": "shared"},
                                                     {"value": "L~board", "away": False}])
        self.assertEqual(target(row, "Office"), "L~board")
        self.assertEqual(target(row, HERE), "shared")
        self.assertIsNone(target(row, "Other"))
        self.assertFalse(visible(dict(id="local"), "Office"))
        self.assertFalse(visible(PROJECT, HERE))
        self.assertFalse(belongs(REMOTE, "Other"))
        row["newOn"].append({"value": "W~other", "away": False})
        self.assertIsNone(target(row, "Office"))

    async def test_unlinked_or_away(self):
        for chips in ([], [dict(value="Office", away=True)]):
            h = linked(reply(1, machines=chips))
            with self.assertRaises(Unavailable):
                await self.fleet.switch(h, "Office")
            self.assertEqual(self.fleet.current, HERE)

    async def test_switch_while_busy_preserves_queues_and_isolates_buttons(self):
        self.local.thread, self.local.project = "t", "p"
        await self.local.queue_command("queue", "local work")
        await self.local.controls.approval(ASK)
        key = next(iter(self.local.controls.buttons))
        self.local.active = asyncio.create_task(asyncio.sleep(100))
        try:
            h = linked(reply(1, machines=CHIPS), reply(2, thread=REMOTE, entries=[]))
            await self.fleet.switch(h, "Office")
            self.assertFalse(self.local.active.done())
            self.assertFalse(self.remote.queue)
            self.assertEqual(self.local.queue[0][-1], "local work")
            self.assertFalse(self.local.controls.buttons)
            q = callback(key)
            await self.remote.controls.click(q)
            self.assertIn("Expired", q.answer.await_args.args[0])
            self.assertEqual(self.fleet.current, "Office")
            self.assertIn("Office", self.bot.send_message.await_args.kwargs["text"])
        finally:
            self.local.active.cancel()
            await asyncio.gather(self.local.active, return_exceptions=True)

    async def test_standalone_refuses_remote(self):
        h = linked()
        with self.assertRaises(HubError):
            await h.send("L~thread", "test", journal=self.local.journal)
        h.socket.send.assert_not_called()

    async def test_mascot_bound_to_selected_machine(self):
        cats = [dict(uber=True, thread="cat"), dict(uber=True, thread="L~cat", mark=MARK)]
        h = linked(reply(1, bots=cats), reply(2, bots=cats), reply(3, bots=cats))
        h.features.add("bots")
        self.assertEqual(await h.mascot(), "cat")
        self.assertEqual((await h.mascot_info("Office"))["thread"], "L~cat")
        self.assertIsNone(await h.mascot_info("Work"))

    async def test_all_parts_labeled(self):
        await self.remote.reply("x" * 8000)
        self.assertEqual(self.bot.send_message.await_count, 2)
        for call in self.bot.send_message.await_args_list:
            text = call.kwargs["text"]
            self.assertTrue(text.startswith(self.remote.prefix))
            self.assertLessEqual(len(text.encode("utf-16-le")), 8192)

    async def test_wrong_machine_or_attachments_never_sent(self):
        h = linked(reply(1, machines=CHIPS),
                   reply(2, thread=dict(REMOTE, mark=dict(name="Other", away=False)), entries=[]))
        with self.assertRaises(Unavailable):
            await h.send("L~thread", "test", journal=self.remote.journal, project="L~board")
        self.assertEqual(h.socket.send.await_count, 2)
        self.assertIsNone(self.remote.journal.pending)
        await self.remote.accept(incoming(text=None, photo=[dict(file_id="i", file_unique_id="j",
                                                               width=1, height=2)], caption="test"))
        self.bot.get_file.assert_not_called()
        self.assertIsNone(self.remote.active)

    async def test_mirrored_reply_and_idle(self):
        entries = [dict(kind="assistant", id="old", text="old answer"), dict(kind="user", id="client"),
                   dict(kind="assistant", id="out", text="new answer")]
        h = linked(reply(1, machines=CHIPS), reply(2, thread=REMOTE, entries=[]),
                   reply(3, entry=dict(id="client")), reply(4, thread=REMOTE, entries=entries))
        with patch("backplane_telegram.bridge.session") as session, patch("backplane_telegram.bridge.asyncio.sleep"):
            session.return_value.__aenter__.return_value = h
            await self.remote.forward("test", [])
        self.bot.send_message.assert_awaited_once()
        self.assertIn("Office\nnew answer", self.bot.send_message.await_args.kwargs["text"])
        calls = [json.loads(c.args[0]) for c in h.socket.send.await_args_list]
        self.assertEqual([x["p"]["thread"] for x in calls if x["m"] == "message.send"], ["L~thread"])
        self.assertIsNone(self.remote.journal.pending)

    async def test_no_local_approval_for_remote_thread(self):
        self.fleet.current = "Office"
        await self.remote.controls.approval(ASK)
        self.assertFalse(self.remote.controls.buttons)
        await self.remote.controls.approval(dict(ASK, id="W~ask"))
        self.assertFalse(self.remote.controls.buttons)
        await self.remote.controls.approval(dict(ASK, id="L~ask"))
        self.assertTrue(self.remote.controls.buttons)

    async def test_restored_selection_routes_per_user(self):
        self.store.authorize(7)
        self.store.db.execute("UPDATE config SET multi=1")
        self.store.db.execute("UPDATE machines SET current=1 WHERE uid=42")
        seen = []

        async def poll(bot, handle):
            await handle(incoming(1))
            await handle(incoming(1, sender=7, chat=7))
            await handle(incoming(1))

        async def accept(bridge, update):
            seen.append((bridge.owner, bridge.machine, bridge.thread))

        with patch("backplane_telegram.bridge.poll", poll), patch.object(Bridge, "accept", accept):
            await serve(self.bot, self.store, None)
        self.assertEqual(seen, [(42, "Office", "L~thread"), (7, HERE, None)])

    async def test_remote_creation_uses_link_and_verifies_history(self):
        section = lambda key, value: dict(action=key, choices=[dict(ok=True, value=value)])
        picker = dict(sections=[section("provider", "claude"), section("model", "m")])
        meta = dict(REMOTE, provider="claude", model="m", runtime="approval-required")
        h = linked(reply(1, machines=CHIPS), reply(2, projects=[PROJECT]), reply(3, picker=picker),
                   reply(4, picker=picker), reply(5, thread=REMOTE), reply(6, thread=meta, entries=[]))
        await self.remote.controls.create(h, "L~board", dict(provider="claude", model="m"))
        calls = [json.loads(c.args[0]) for c in h.socket.send.await_args_list]
        self.assertEqual(calls[2]["p"]["on"], "L")
        self.assertEqual(calls[4]["p"]["project"], "L~board")
        self.assertEqual(calls[4]["p"]["permission"], "ask")
        self.assertEqual(self.remote.controls.defaults["model"], "m")
