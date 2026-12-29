import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from telegram import Update
from telegram.error import Conflict

from backplane_telegram.bridge import Bridge, chunks
from test_protocol import fake, event, reply


def incoming(number=1, sender=42, chat=42, kind="private", **fields):
    message = {"message_id": number, "date": int(time.time()), "text": "hello",
               "chat": {"id": chat, "type": kind},
               "from": {"id": sender, "first_name": "A", "is_bot": False}}
    message.update(fields)
    return Update.de_json({"update_id": number, "message": message}, None)


def turn(state):
    return dict(t="d", k="turn", sub=1, thread="a", state=state)


def conversation(*events):
    return fake(reply(1, sub=1), reply(2, thread=dict(id="a", state="idle"), entries=[]),
                reply(3, entry=dict(id="prompt")), *events)


class Text(unittest.TestCase):
    def test_splitting(self):
        for text in ["a" * 4096, "😃" * 5000, "a b\n" * 4000, "word " * 2000 + "尾"]:
            parts = list(chunks(text))
            self.assertEqual("".join(parts), text)
            self.assertTrue(all(0 < len(s.encode("utf-16-le")) <= 8192 for s in parts))


@patch("backplane_telegram.bridge.session")
class Telegram(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = AsyncMock()
        self.bridge = Bridge(self.bot, 42, None, "a")
        self.bridge.started -= 5

    async def test_access_before_hub(self, session):
        for n, params in enumerate([
            dict(sender=88), dict(chat=88), dict(kind="group"), dict(kind="supergroup"),
            dict(text=" "), dict(text=None), dict(text="x" * 4097), dict(date=1),
            dict(edit_date=int(time.time())), {"from": None},
            dict(forward_origin={"type": "hidden_user", "sender_user_name": "X", "date": 1}),
            dict(date=int(time.time()) - 10),
        ]):
            await self.bridge.accept(incoming(n, **params))
        await self.bridge.accept(Update(77))
        self.assertIsNone(self.bridge.active)
        self.bot.send_message.assert_not_called()
        session.assert_not_called()

    async def test_roundtrip(self, session):
        hub = conversation(event("assistant", id="earlier", text="old"), turn("idle"),
                           event("user", id="prompt"), turn("working"), event("tool"),
                           event("assistant", id="out", text="answer"),
                           event("assistant", id="out", text="answer"), turn("idle"))
        session.return_value.__aenter__.return_value = hub
        await self.bridge.accept(incoming())
        await self.bridge.active
        await self.bridge.accept(incoming())
        session.assert_called_once()
        self.assertEqual(hub.socket.send.await_count, 3)
        self.assertIn('"text": "hello"', hub.socket.send.call_args.args[0])
        self.bot.send_message.assert_awaited_once_with(chat_id=42, text="answer",
                                                       disable_web_page_preview=True)

    async def test_foreign_prompt(self, session):
        session.return_value.__aenter__.return_value = conversation(
            event("user", id="prompt"), event("user", id="other"),
            event("assistant", id="out", text="unrelated"))
        await self.bridge.accept(incoming())
        await self.bridge.active
        self.assertIn("uncertain", self.bot.send_message.call_args.kwargs["text"])

    async def test_no_automatic_approval(self, session):
        hub = conversation(event("user", id="prompt"), event("ask", ask=dict(state="open")))
        session.return_value.__aenter__.return_value = hub
        await self.bridge.accept(incoming())
        await self.bridge.active
        self.assertEqual(hub.socket.send.await_count, 3)
        self.assertIn("Approval", self.bot.send_message.call_args.kwargs["text"])

    async def test_help_local(self, session):
        await self.bridge.accept(incoming(text="/start"))
        await self.bridge.active
        session.assert_not_called()
        self.bot.send_message.assert_awaited_once()

    async def test_busy(self, session):
        self.bridge.active = asyncio.create_task(asyncio.sleep(0))
        await self.bridge.accept(incoming())
        await self.bridge.active
        session.assert_not_called()
        self.assertIn("Busy", self.bot.send_message.call_args.kwargs["text"])

    async def test_poll_offset(self, session):
        self.bot.get_updates.side_effect = [(incoming(8, sender=7),), Conflict("stop")]
        with self.assertRaises(Conflict):
            await self.bridge.poll()
        self.assertEqual(self.bot.get_updates.call_args.kwargs["offset"], 9)
        session.assert_not_called()

    async def test_secrets(self, session):
        self.bot.token = "bot-secret"
        await self.bridge.accept(incoming(text="bot-secret"))
        session.assert_not_called()
        await self.bridge.reply("echo bot-secret")
        self.assertNotIn("bot-secret", self.bot.send_message.call_args.kwargs["text"])
        hub = conversation(event("user", id="prompt"), event("assistant", id="out", text="hub-secret"))
        hub._token = "hub-secret"
        session.return_value.__aenter__.return_value = hub
        await self.bridge.accept(incoming(2))
        await self.bridge.active
        self.assertNotIn("hub-secret", str(self.bot.send_message.call_args_list))

    async def test_rate(self, session):
        for number in range(12):
            await self.bridge.accept(incoming(number, text="/help"))
            await self.bridge.active
        self.assertEqual(self.bot.send_message.await_count, 10)
        session.assert_not_called()


class Polling(unittest.IsolatedAsyncioTestCase):
    @patch("backplane_telegram.bridge.session")
    async def test_bot_api(self, session):
        from urllib.parse import parse_qs

        import httpx
        from telegram import Bot
        from telegram.request import HTTPXRequest

        session.return_value.__aenter__.return_value = conversation(
            event("user", id="prompt"), event("assistant", id="out", text="response"), turn("idle"))
        delivered = asyncio.Event()
        sent = []

        async def handler(request):
            method = request.url.path.split("/")[-1]
            data = parse_qs(request.content.decode())
            if method == "getMe":
                result = {"id": 111, "first_name": "Test", "is_bot": True, "username": "demo_bot"}
            elif method == "getUpdates":
                if "offset" in data:
                    self.assertEqual(data["offset"], ["3"])
                    await delivered.wait()
                    return httpx.Response(409, json={"ok": False, "description": "stop"})
                result = [incoming(1, sender=7).to_dict(), incoming(2).to_dict()]
            elif method == "sendMessage":
                sent.append((data["chat_id"], data["text"]))
                delivered.set()
                result = incoming().message.to_dict()
            else:
                self.fail(method)
            return httpx.Response(200, json={"ok": True, "result": result})

        def transport():
            return HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(handler)})

        async with Bot("111:fake", request=transport(), get_updates_request=transport()) as bot:
            bridge = Bridge(bot, 42, None, "a")
            bridge.started -= 2
            with self.assertRaises(Conflict):
                await asyncio.wait_for(bridge.poll(), 4)
        self.assertEqual(sent, [(["42"], ["response"])])
        session.assert_called_once()
