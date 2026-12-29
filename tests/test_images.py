import json
import unittest
from unittest.mock import patch

from telegram.error import TelegramError

from backplane_telegram.bridge import Bridge
from backplane_telegram.images import MAX_BYTES, ImageError, decode, validate
from test_bridge import incoming, event, turn, conversation, reply

import base64
import struct
import zlib
from unittest.mock import AsyncMock


def png():
    def block(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    header = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + b"\x00\x33\xff" * 64) * 64
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", header)
            + block(b"IDAT", zlib.compress(pixels)) + block(b"IEND", b""))


PNG = png()
DOC = dict(file_id="file", file_unique_id="unique", file_size=len(PNG),
           mime_type="image/png", file_name="../../private.png")


def fake_bot():
    bot = AsyncMock()
    bot.token = "fake"
    bot.base_file_url = "https://api.telegram.org/file/botfake"
    remote = bot.get_file.return_value
    remote.file_path = bot.base_file_url + "/documents/file_5.png"
    remote.file_size = len(PNG)
    remote.download_as_bytearray.return_value = bytearray(PNG)
    return bot


def message(number=1, **fields):
    return incoming(number, text=None, document=DOC, **fields)


def setup_hub(session, *events):
    hub = conversation(event("user", id="prompt"), *events)
    hub.features.update(["images", "replyImages"])
    session.return_value.__aenter__.return_value = hub
    return hub


def encoded():
    return dict(data=base64.b64encode(PNG).decode(), mime="image/png", bytes=len(PNG))


class Codec(unittest.TestCase):
    def test_roundtrip(self):
        image = decode(encoded(), 1)
        self.assertEqual((image.data, image.filename), (PNG, "reply-1.png"))

    def test_bad_image(self):
        for result in [{}, dict(encoded(), data="invalid!"), dict(encoded(), mime="image/jpeg"),
                       dict(encoded(), bytes=1), dict(encoded(), data="YWJjZA==")]:
            with self.assertRaises(ImageError):
                decode(result, 1)
        with self.assertRaises(ImageError):
            validate(PNG[:-1], "image/png")

    def test_limit(self):
        with self.assertRaises(ImageError):
            validate(b"x" * (MAX_BYTES + 1), "image/png")


@patch("backplane_telegram.bridge.ALBUM_WAIT", 0)
@patch("backplane_telegram.bridge.session")
class Transfers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = fake_bot()
        self.bridge = Bridge(self.bot, 42, None, "a")
        self.bridge.started -= 3

    async def test_access_first(self, session):
        for n, args in enumerate([{"sender": 8}, {"chat": 8}, {"kind": "group"}, {"date": 1}]):
            await self.bridge.accept(message(n, **args))
        self.assertIsNone(self.bridge.active)
        self.bot.get_file.assert_not_called()
        session.assert_not_called()

    async def test_bad_file(self, session):
        for n, changes in enumerate([dict(file_size=0), dict(file_size=MAX_BYTES+1),
                                     dict(mime_type="text/plain")]):
            await self.bridge.accept(incoming(n, text=None, document=dict(DOC, **changes)))
            await self.bridge.active
        self.bot.get_file.assert_not_called()
        session.assert_not_called()

    async def test_local_path_rejected(self, session):
        remote = self.bot.get_file.return_value
        remote.file_path = "C:/private.png"
        await self.bridge.accept(message())
        await self.bridge.active
        remote.download_as_bytearray.assert_not_called()
        session.assert_not_called()

    async def test_invalid_download(self, session):
        self.bot.get_file.return_value.download_as_bytearray.return_value = b"x" * len(PNG)
        await self.bridge.accept(message())
        await self.bridge.active
        session.assert_not_called()

    async def test_captionless_document(self, session):
        hub = setup_hub(session, turn("idle"))
        with patch("builtins.open", side_effect=AssertionError("unexpected file access")):
            await self.bridge.accept(message())
            await self.bridge.active
        sent = json.loads(hub.socket.send.call_args.args[0])["p"]
        self.assertEqual((sent["thread"], sent["text"]), ("a", ""))
        image, = sent["attachments"]
        self.assertEqual(image["name"], "image-1.png")
        self.assertEqual(base64.b64decode(image["data"]), PNG)

    async def test_photo(self, session):
        hub = setup_hub(session, turn("idle"))
        data = b"\xff\xd8\xff" + bytes(32) + b"\xff\xd9"
        remote = self.bot.get_file.return_value
        remote.download_as_bytearray.return_value = data
        remote.file_size = len(data)
        photos = [dict(file_id=str(n), file_unique_id=str(n), width=n, height=n,
                       file_size=len(data)) for n in (200, 80)]
        await self.bridge.accept(incoming(text=None, photo=photos, caption="read this"))
        await self.bridge.active
        self.bot.get_file.assert_awaited_once_with("200")
        sent = json.loads(hub.socket.send.call_args.args[0])["p"]
        self.assertEqual(sent["text"], "read this")
        self.assertEqual(sent["attachments"][0]["mime"], "image/jpeg")

    async def test_album(self, session):
        hub = setup_hub(session, turn("idle"))
        for n in (1, 2):
            await self.bridge.accept(message(n, media_group_id="g", caption=str(n)))
        await self.bridge.active
        await self.bridge.accept(message(3, media_group_id="g"))
        sent = json.loads(hub.socket.send.call_args.args[0])["p"]
        self.assertEqual(len(sent["attachments"]), 2)
        self.assertEqual(sent["text"], "1\n2")
        session.assert_called_once()

    async def test_oversized_album(self, session):
        for n in range(5):
            await self.bridge.accept(message(n, media_group_id="g"))
        await self.bridge.active
        self.bot.get_file.assert_not_called()
        session.assert_not_called()

    async def test_reply_bound_to_entry(self, session):
        hub = setup_hub(session, dict(event("assistant", images=["bad"], id="o"), thread="b"),
                        event("assistant", images=["path.png"], id="ok"), turn("idle"),
                        reply(4, **encoded()))
        await self.bridge.accept(incoming())
        await self.bridge.active
        request = json.loads(hub.socket.send.call_args.args[0])
        self.assertEqual(request["m"], "message.image")
        self.assertEqual(request["p"], {"entry": "ok", "path": "path.png"})
        self.bot.send_document.assert_awaited_once_with(chat_id=42, document=PNG, filename="reply-1.png")

    async def test_delivery_failure(self, session):
        setup_hub(session, event("assistant", images=["p"], id="m"), reply(4, **encoded()),
                  turn("idle"))
        self.bot.send_document.side_effect = TelegramError("sensitive")
        await self.bridge.accept(incoming())
        await self.bridge.active
        self.bot.send_document.assert_awaited_once()
        self.assertIn("delivery failed", self.bot.send_message.call_args.kwargs["text"])

    async def test_missing_feature(self, session):
        hub = setup_hub(session, turn("idle"))
        hub.features.clear()
        await self.bridge.accept(message())
        await self.bridge.active
        hub.socket.send.assert_not_called()
        self.assertNotIn("message.send", str(hub.socket.send.call_args_list))

    async def test_sdk_file_transfer(self, session):
        import httpx
        from telegram import Bot
        from telegram.request import HTTPXRequest

        setup_hub(session, event("assistant", images=["p"], id="m"), reply(4, **encoded()),
                  turn("idle"))
        uploads = []

        async def handler(request):
            method = request.url.path.split("/")[-1]
            if method == "getMe":
                result = {"id": 111, "first_name": "Test", "is_bot": True, "username": "demo_bot"}
            elif method == "getFile":
                result = dict(DOC, file_path="documents/file_5.png")
            elif method == "file_5.png":
                return httpx.Response(200, content=PNG)
            elif method == "sendDocument":
                uploads.append(request.content)
                result = message().message.to_dict()
            else:
                self.fail(method)
            return httpx.Response(200, json={"ok": True, "result": result})

        request = HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(handler)})
        poll = HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(handler)})
        async with Bot("111:fake", request=request, get_updates_request=poll) as bot:
            bridge = Bridge(bot, 42, None, "a")
            bridge.started -= 2
            await bridge.accept(message())
            await bridge.active
        self.assertEqual(len(uploads), 1)
        self.assertIn(PNG, uploads[0])
        self.assertIn(b"reply-1.png", uploads[0])
        self.assertNotIn(b"private.png", uploads[0])
