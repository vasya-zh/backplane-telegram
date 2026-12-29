import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backplane_telegram.hub import Hub, HubError, Unsupported, discover, session
from backplane_telegram.__main__ import smoke


def reply(number, **result):
    return {"t": "reply", "ok": True, "id": number, "result": result}


def fake(*frames):
    socket = AsyncMock()
    socket.recv.side_effect = [json.dumps(f) for f in frames]
    return Hub(socket)


def event(kind, **kwargs):
    return dict(t="d", k="entry", thread="a", sub=1, entry=dict(kind=kind, **kwargs))


class Connection(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "hub.lock").write_text("123 3800 flock")
        (self.root / "token").write_text("dummy")

    def test_bad_lock(self):
        for value in ["", "1 65536 flock", "0 1 flock", "1 example.com:80 flock"]:
            (self.root / "hub.lock").write_text(value)
            with self.assertRaises(HubError):
                discover(self.root)

    def test_bad_token(self):
        (self.root / "token").write_text("dummy\ninjected")
        with self.assertRaises(HubError):
            discover(self.root)

    @patch("backplane_telegram.hub.LoopbackConnection")
    async def test_auth(self, connect):
        connect.return_value.__aenter__.return_value = fake(
            dict(t="hello", proto="data/1", version="test", features=["picker"])).socket
        async with session(self.root) as hub:
            self.assertEqual(hub.features, {"picker"})
        self.assertEqual(connect.call_args.args[0], "ws://127.0.0.1:3800/ws?data=1&enc=json")
        options = connect.call_args.kwargs
        self.assertIsNone(options["proxy"])
        self.assertEqual(options["additional_headers"]["Authorization"], "Bearer dummy")

    @patch("backplane_telegram.hub.LoopbackConnection", side_effect=OSError("dummy"))
    async def test_disconnect(self, connect):
        with self.assertRaises(HubError) as caught:
            async with session(self.root):
                self.fail()
        self.assertNotIn("dummy", str(caught.exception))
        connect.assert_called_once()


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_protocol(self):
        with self.assertRaises(Unsupported):
            await fake(dict(t="hello", proto="data/2")).handshake()

    async def test_missing_features(self):
        hub = fake()
        for method in (hub.models, hub.choices):
            with self.assertRaises(Unsupported):
                await method()
        hub.socket.send.assert_not_called()

    async def test_pagination(self):
        hub = fake(reply(1, projects=[dict(id="p")], next="x"), reply(2, projects=[], next=None))
        self.assertEqual([p async for p in hub.listing("projects")], [{"id": "p"}])
        self.assertEqual(json.loads(hub.socket.send.call_args.args[0]),
                         {"id": 2, "m": "projects.list", "p": {"before": "x"}})

    async def test_catalog(self):
        options = [dict(value="one", ok=True), dict(value="two", ok=False), dict(value="three")]
        sections = [dict(action=a, choices=options) for a in ("effort", "model")]
        hub = fake(reply(1, models={"new": options}), reply(2, picker=dict(sections=sections)))
        hub.features.update(["models", "picker"])
        self.assertEqual((await hub.models())["new"], options)
        self.assertEqual(await hub.choices(provider="new"), {"effort": ["one"], "model": ["one"]})

    async def test_malformed(self):
        for frame in [None, [], {}, reply(2), reply(True), dict(t="reply", id=1, ok=True)]:
            with self.assertRaises(HubError):
                await fake(frame).call("models.list")

    async def test_rejection(self):
        hub = fake(dict(t="reply", ok=False, id=1, error="secret"))
        with self.assertRaises(HubError) as caught:
            await hub.call("models.list")
        self.assertNotIn("secret", str(caught.exception))

    async def test_busy_or_wrong_thread(self):
        for thread in [dict(id="a", state="working"), dict(id="b", state="idle"),
                       dict(id="a", state="asking")]:
            hub = fake(reply(1, thread=thread, entries=[]))
            with self.assertRaises(HubError):
                await hub.send("a", "hello")
            hub.socket.send.assert_awaited_once()

    async def test_send_and_interleaving(self):
        hub = fake(reply(1, thread=dict(id="a", state="idle"), entries=[]),
                   {"t": "hb"}, event("tool"), event("assistant", live=True, text="partial"),
                   event("assistant", agentOnly=True, text="private"),
                   dict(event("assistant", text="other"), thread="b"),
                   event("assistant", text="posted"), reply(2, entry=dict(id="m")))
        await hub.send("a", "hello")
        sent = json.loads(hub.socket.send.call_args.args[0])
        self.assertEqual(sent["m"], "message.send")
        self.assertEqual(len(sent["p"]["clientId"]), 32)
        kind, entry = await anext(hub.events("a", 1))
        self.assertEqual((kind, entry["text"]), ("assistant", "posted"))

    async def test_approval_and_turn(self):
        hub = fake(event("ask", ask=dict(state="open", id="ask1")),
                   dict(t="d", sub=1, thread="a", k="turn", state="idle"))
        events = hub.events("a", 1)
        self.assertEqual((await anext(events))[0], "ask")
        self.assertEqual(await anext(events), ("turn", "idle"))
        hub.socket.send.assert_not_called()

    async def test_no_model_substitution(self):
        hub = fake(reply(1, picker=dict(sections=[])))
        hub.features.update(["picker", "chats"])
        with self.assertRaises(HubError):
            await smoke(hub, "unavailable", "model")
        hub.socket.send.assert_awaited_once()
