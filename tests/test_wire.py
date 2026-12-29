"""Cross the actual data/1 WebSocket and Telegram SDK without using outside services."""

import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
from telegram import Bot, Update
from telegram.error import Conflict
from telegram.request import HTTPXRequest
from websockets.asyncio.server import serve

from backplane_telegram.access import Store
from backplane_telegram.bridge import Bridge, poll
from backplane_telegram.diagnostics import recording
from backplane_telegram.recovery import Journal
from test_bridge import incoming


class WireTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(self.home)))
        self.store.authorize(42)
        self.sent, self.calls, self.history = [], [], []
        self.ready = asyncio.Event()
        self.drop = False
        self.open = False
        self.keep = "Keep this turn's changes"
        self.question = "This turn removed a large part of the design. " * 20
        self.enterContext(patch("backplane_telegram.diagnostics.data_dir", return_value=self.home))
        self.enterContext(recording(True))
        server = await self.enterAsyncContext(serve(self.hub, "127.0.0.1", 0))
        port = server.sockets[0].getsockname()[1]
        (self.home / "hub.lock").write_text(f"1 {port} flock")
        (self.home / "token").write_text("private-hub-token")

        def transport():
            return HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(self.telegram)})

        self.bot = await self.enterAsyncContext(Bot("88:fake", request=transport(),
                                                     get_updates_request=transport()))
        self.bridge = Bridge(self.bot, 42, self.home, "t", "p")
        self.bridge.started -= 2
        self.bridge.journal = Journal(self.store, 42)
        self.bridge.journal.select("p", "t", {})
        self.addAsyncCleanup(self.bridge.shutdown)

    async def telegram(self, request):
        method = request.url.path.split("/")[-1]
        params = parse_qs(request.content.decode())
        if method == "getMe":
            result = dict(id=88, is_bot=True, first_name="Demo", username="test_bot")
        elif method == "sendMessage":
            self.assertEqual(params["chat_id"], ["42"])
            self.sent.append(params)
            result = incoming(len(self.sent)).message.to_dict()
            result["text"] = params["text"][0]
        elif method == "answerCallbackQuery":
            result = True
        else:
            self.fail(method)
        return httpx.Response(200, json=dict(ok=True, result=result))

    async def hub(self, ws):
        self.assertEqual(ws.request.headers["Authorization"], "Bearer private-hub-token")
        await ws.send(json.dumps(dict(t="hello", proto="data/1", version="0.17.2", features=[])))
        async for raw in ws:
            frame = json.loads(raw)
            method, params = frame["m"], frame["p"]
            self.calls.append((method, params))
            if method == "subscribe":
                result = {"sub": 1}
            elif method == "thread.entries":
                entries = self.history.copy()
                if self.open:
                    options = [dict(id=v, label=v, description="Details for " + v)
                               for v in ("Restore to before this turn", self.keep)]
                    ask = dict(id="snap", kind="input", state="open", options=options, question=self.question)
                    entries.append(dict(kind="ask", ask=ask))
                result = dict(thread=dict(id="t", project="p", state="asking" if self.open else "idle",
                                          waiting=int(self.open)), entries=entries)
            elif method == "ask.answer":
                self.open = False
                result = {}
            elif method == "message.send":
                self.history = [dict(id=params["clientId"], kind="user", text=params["text"]),
                                dict(id="a", kind="assistant", text="private answer")]
                self.ready.set()
                if self.drop:
                    await ws.close()
                    return
                result = dict(entry=self.history[0])
            else:
                self.fail(method)
            await ws.send(json.dumps(dict(t="reply", id=frame["id"], ok=True, result=result)))

    def check_logs(self):
        log = next((self.home / "logs").glob("*.jsonl")).read_text(encoding="utf-8")
        for value in ("private-hub-token", "88:fake", "private prompt", "private answer",
                      self.question, self.keep):
            self.assertNotIn(value, log)

    async def click(self, message, row, user=42):
        key = json.loads(self.sent[message-1]["reply_markup"][0])["inline_keyboard"][row][0]["callback_data"]
        query = dict(id="q", chat_instance="x", data=key)
        query["from"] = dict(id=user, is_bot=False, first_name="Owner")
        query["message"] = {"message_id": message, "date": 123, "text": "Question",
                            "chat": {"id": 42, "type": "private"},
                            "from": {"id": 88, "is_bot": True, "first_name": "Demo"}}
        update = Update.de_json(dict(update_id=message+10, callback_query=query), self.bot)
        await self.bridge.controls.click(update.callback_query)

    async def test_snapshot_confirmation_only_once(self):
        self.open = True
        await self.bridge.controls.check_pending()
        await self.bridge.controls.check_pending()
        self.assertEqual(len(self.sent), 1)
        await self.click(1, 1, user=7)
        self.assertEqual(len(self.sent), 1)
        await self.click(1, 1)
        self.assertIn(self.keep, self.sent[-1]["text"][0])
        self.assertIn("Details for " + self.keep, self.sent[-1]["text"][0])
        self.assertTrue(self.open)
        await self.click(2, 0)
        await self.click(2, 0)
        self.assertFalse(self.open)
        self.assertEqual([p for m, p in self.calls if m == "ask.answer"], [dict(ask="snap", answer=self.keep)])
        self.check_logs()

    async def test_disconnect_after_write_before_ack(self):
        self.drop = True
        with patch("backplane_telegram.bridge.backoff", return_value=0):
            await asyncio.wait_for(self.bridge.forward("private prompt", []), 6)
        self.assertEqual(sum(m == "message.send" for m, _ in self.calls), 1)
        self.assertEqual([p["text"][0] for p in self.sent].count("private answer"), 1)
        self.assertIsNone(self.bridge.journal.pending)
        self.check_logs()

    async def test_restart_during_turn(self):
        self.bridge.active = asyncio.create_task(self.bridge.forward("private prompt", []))
        await asyncio.wait_for(self.ready.wait(), 5)
        await self.bridge.shutdown()
        with closing(Store(self.home)) as reopened:
            other = Bridge(self.bot, 42, self.home, "t", "p")
            other.journal = Journal(reopened, 42)
            self.assertIsNotNone(other.journal.pending)
            await asyncio.wait_for(other.forward("", []), 6)
            self.assertIsNone(other.journal.pending)
        self.assertEqual(sum(m == "message.send" for m, _ in self.calls), 1)
        self.assertEqual([p["text"][0] for p in self.sent], ["private answer"])

    async def test_poll_reconnect_keeps_offset(self):
        offsets = []

        async def updates(bot, **kwargs):
            from telegram.error import NetworkError
            offsets.append(kwargs["offset"])
            if len(offsets) == 1:
                return [incoming(12)]
            if len(offsets) == 2:
                raise NetworkError("temporary")
            raise Conflict("end")

        with (patch.object(Bot, "get_updates", updates), patch("backplane_telegram.bridge.backoff", return_value=0),
              self.assertRaises(Conflict)):
            await poll(self.bot, lambda update: asyncio.sleep(0))
        self.assertEqual(offsets, [None, 13, 13])
