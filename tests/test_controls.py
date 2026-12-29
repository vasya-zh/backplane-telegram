import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from backplane_telegram.bridge import Bridge
from backplane_telegram.controls import approval_options, config, page
from test_bridge import incoming

META = dict(id="t", project="p", state="idle", provider="agent", model="m",
            effort="small", runtime="approval-required", title="Test")
ASK = dict(id="request", state="open", kind="approval", question="Write file?",
           options=[dict(id="accept", label="Allow"), dict(id="session", label="Always"),
                    dict(id="decline", label="Decline")])


def callback(key, user=42, chat=42, kind="private", message=5):
    return NS(data=key, message=NS(message_id=message, from_user=NS(id=88),
                                   chat=NS(type=kind, id=chat)),
              from_user=NS(id=user, is_bot=False), answer=AsyncMock())


class ControlsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = AsyncMock()
        self.bot.id = 88
        self.bot.token = "secret-token"
        self.bot.send_message.return_value.message_id = 5
        self.b = Bridge(self.bot, 42, None, "t", "p")
        self.b.started -= 2
        self.c = self.b.controls
        self.session = self.enterContext(patch("backplane_telegram.controls.session"))
        self.h = self.session.return_value.__aenter__.return_value
        self.h.mascot_info.return_value = None
        self.h.history.return_value = {"thread": META.copy(), "entries": []}
        self.h.choices.return_value = dict(provider=["agent", "second"], model=["m", "other"],
                                           effort=["small", "big"], runtime=["approval-required", "auto"])

    def key(self, action):
        return next(key for key, btn in self.c.buttons.items() if btn.action[0] == action)

    async def approval(self):
        self.h.history.return_value["entries"] = [dict(kind="ask", ask=ASK)]
        await self.c.approval(ASK)
        return self.key("answer")

    async def test_authorize_callbacks(self):
        key = await self.approval()
        for bad in [dict(user=9), dict(chat=9), dict(kind="group"), dict(message=7)]:
            await self.c.click(callback(key, **bad))
        self.session.assert_not_called()
        self.assertIn(key, self.c.buttons)

    async def test_one_shot(self):
        key = await self.approval()
        self.assertNotIn("request", key)
        self.assertLessEqual(len(key), 64)
        self.assertEqual(len(self.c.buttons), 2)
        await self.c.click(callback(key))
        await self.c.click(callback(key))
        await self.c.approval(ASK)
        self.assertFalse(self.c.buttons)
        self.h.call.assert_awaited_once_with("ask.answer", ask="request", answer="accept")

    async def test_expired(self):
        key = await self.approval()
        self.c.buttons[key].expires = 0
        await self.c.click(callback(key))
        self.session.assert_not_called()

    async def test_changed_request(self):
        key = await self.approval()
        self.h.history.return_value["entries"][0]["ask"] = dict(ASK, question="Different")
        await self.c.click(callback(key))
        self.h.call.assert_not_called()

    async def test_wrong_context(self):
        key = await self.approval()
        self.b.thread = "new"
        await self.c.click(callback(key))
        self.b.thread, self.b.project = "t", "other"
        await self.c.click(callback(key))
        self.session.assert_not_called()

    async def test_no_session_grants(self):
        self.assertEqual([x[-1] for x in approval_options(ASK)], ["accept", "decline"])
        for ask in [dict(ASK, state="answered"), dict(ASK, proposal={}), dict(ASK, kind="input")]:
            self.assertFalse(approval_options(ask))

    async def test_busy_and_stop(self):
        self.b.active = asyncio.create_task(asyncio.sleep(0))
        self.h.history.return_value["thread"]["state"] = "working"
        await self.c.run("model")
        self.session.assert_not_called()
        await self.b.accept(incoming(text="/stop"))
        await self.b.active
        self.h.call.assert_awaited_once_with("turn.interrupt", thread="t")

    async def test_busy_hub(self):
        self.h.history.return_value["thread"]["state"] = "working"
        await self.c.run("pick", "model", "other", config(META))
        self.h.call.assert_not_called()

    async def test_unsupported(self):
        for field, value in [("model", "unknown"), ("effort", "other"), ("runtime", "auto")]:
            await self.c.run("pick", field, value, config(META))
        self.h.call.assert_not_called()

    async def test_provider_confirmation(self):
        await self.c.run("pick", "provider", "second", config(META))
        self.h.call.assert_not_called()
        await self.c.click(callback(self.key("confirm")))
        self.h.call.assert_awaited_once_with("thread.pick", thread="t", action="provider", value="second")

    async def test_stale_settings(self):
        await self.c.run("effort")
        self.h.history.return_value["thread"]["model"] = "other"
        await self.c.click(callback(self.key("pick")))
        self.h.call.assert_not_called()

    async def test_creation(self):
        selected = dict(provider="agent", model="m", effort="small")
        self.h.call.return_value = dict(thread=dict(id="new"))
        self.h.history.return_value["thread"]["id"] = "new"
        await self.c.run("draft", "p", selected)
        self.h.call.assert_not_called()
        await self.c.click(callback(self.key("create")))
        self.h.call.assert_awaited_once_with("thread.create", project="p", permission="ask", **selected)
        self.assertEqual(self.b.thread, "new")
        self.assertEqual(self.h.choices.call_args.kwargs, {"provider": "agent", "model": "m"})

    async def test_incompatible_model(self):
        self.h.choices.side_effect = [dict(provider=["agent"]), dict(model=["other"])]
        await self.c.run("create", "p", dict(provider="agent", model="m"))
        self.h.call.assert_not_called()

    async def test_unauthorized_command(self):
        await self.b.accept(incoming(sender=7, text="/new"))
        self.session.assert_not_called()
        self.bot.send_message.assert_not_called()

    async def test_stale_menu(self):
        await self.c.run("start")
        key = self.key("projects")
        await self.c.run("start")
        self.session.reset_mock()
        await self.c.click(callback(key))
        self.session.assert_not_called()

    async def test_no_cross_project_select(self):
        await self.c.run("select", "other", "t")
        self.assertEqual((self.b.project, self.b.thread), ("p", "t"))

    async def test_pagination(self):
        data = [(str(i), "pick", i) for i in range(13)]
        middle = page(data, 1, ("model",))
        self.assertEqual(middle[0][0][-1], 6)
        self.assertEqual([button[-1] for button in middle[-1]], [0, 2])

    async def test_native_callback(self):
        from telegram import Bot, Update

        bot = Bot("88:fake")
        await self.c.run("start")
        key = self.key("settings")
        update = Update.de_json({"update_id": 25, "callback_query": {
            "id": "q", "chat_instance": "chat", "data": key,
            "from": {"id": 42, "first_name": "A", "is_bot": False},
            "message": {"message_id": 5, "date": 123, "text": "Menu",
                        "chat": {"id": 42, "type": "private"},
                        "from": {"id": 88, "first_name": "B", "is_bot": True}}}}, bot)
        with patch.object(Bot, "answer_callback_query", new_callable=AsyncMock) as answer:
            await self.b.accept(update)
            answer.assert_awaited_once()
        self.h.history.assert_awaited_once_with("t", limit=1)
        self.assertIn("Agent", self.bot.send_message.call_args.kwargs["text"])

    async def test_live_approval_stream(self):
        from test_bridge import conversation, event, turn
        self.b.thread = "a"
        socket = conversation(event("user", id="prompt"), event("ask", ask=ASK),
                              event("assistant", id="answer", text="continued"), turn("idle"))
        with patch("backplane_telegram.bridge.session") as session:
            session.return_value.__aenter__.return_value = socket
            await self.b.accept(incoming())
            await self.b.active
        self.assertIn("Approval required", self.bot.send_message.call_args_list[0].kwargs["text"])
        self.assertEqual(self.bot.send_message.call_args.kwargs["text"], "continued")
        self.h.call.assert_not_called()


class SnapshotQuestionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = AsyncMock()
        self.bot.id = 88
        self.bot.token = "secret-token"
        self.bot.send_message.return_value.message_id = 5
        self.b = Bridge(self.bot, 42, None, "t", "p")
        self.c = self.b.controls
        self.session = self.enterContext(patch("backplane_telegram.controls.session"))
        self.h = self.session.return_value.__aenter__.return_value
        self.restore = "Restore to before this turn"
        self.keep = "Keep this turn's changes"
        self.ask = dict(id="snap-id", state="open", kind="input", head="The agent asks",
                        question="This turn removed a large part of the design. Restore snapshot?",
                        allowOther=True, options=[dict(id=v, label=v) for v in (self.restore, self.keep)])
        self.data = {"thread": dict(META, state="asking", waiting=1),
                     "entries": [dict(kind="ask", ask=self.ask)]}
        self.h.history.return_value = self.data

    def choice(self, name):
        return next(key for key, btn in self.c.buttons.items() if btn.action[-1] == name)

    async def test_select_blocked_thread_and_confirm(self):
        await self.c.run("select", "p", "t")
        sent = self.bot.send_message.call_args.kwargs
        self.assertIn(self.ask["question"], sent["text"])
        self.assertEqual([row[0].text for row in sent["reply_markup"].inline_keyboard],
                         [self.restore, self.keep])
        await self.c.click(callback(self.choice(self.keep)))
        self.h.call.assert_not_called()
        confirm = self.choice(self.keep)
        await self.c.click(callback(confirm))
        await self.c.click(callback(confirm))
        self.h.call.assert_awaited_once_with("ask.answer", ask="snap-id", answer=self.keep)

    async def test_restore_cancelled_at_desktop(self):
        await self.c.run("status")
        await self.c.click(callback(self.choice(self.restore)))
        self.data["entries"].clear()
        await self.c.click(callback(self.choice(self.restore)))
        self.h.call.assert_not_called()

    async def test_changed_question_on_confirm(self):
        await self.c.run("settings")
        await self.c.click(callback(self.choice(self.restore)))
        self.data["entries"][0]["ask"] = dict(self.ask, question="Different snapshot")
        await self.c.click(callback(self.choice(self.restore)))
        self.h.call.assert_not_called()

    async def test_waiting_message_not_posted(self):
        from test_protocol import fake, reply
        h = fake(reply(1, sub=1), reply(2, **self.data))
        with patch("backplane_telegram.bridge.session") as session:
            session.return_value.__aenter__.return_value = h
            await self.b.forward("hello", [])
        self.assertNotIn("message.send", str(h.socket.send.call_args_list))
        self.assertIn("Message not sent", self.bot.send_message.call_args_list[0].kwargs["text"])
        self.assertIn(self.ask["question"], self.bot.send_message.call_args.kwargs["text"])

    async def test_late_question_after_idle_once(self):
        await self.c.check_pending()
        await self.c.check_pending()
        self.bot.send_message.assert_awaited_once()
        self.h.call.assert_not_called()

    async def test_other_thread_ignored(self):
        self.data["thread"]["id"] = "other"
        await self.c.check_pending()
        self.bot.send_message.assert_not_called()

    async def test_multiselect_kept_local(self):
        self.ask["multi"] = True
        await self.c.check_pending()
        self.assertFalse(self.c.buttons)
        self.assertIn(self.ask["question"], self.bot.send_message.call_args.kwargs["text"])

    async def test_descriptions_visible_and_revalidated(self):
        self.ask["options"] = [dict(id="blue", label="Синий", description="Холодный цвет"),
                               dict(id="green", label="Зелёный", description="Цвет листьев")]
        await self.c.check_pending()
        text = self.bot.send_message.await_args.kwargs["text"]
        self.assertIn("Синий — Холодный цвет", text)
        self.assertIn("Зелёный — Цвет листьев", text)
        await self.c.click(callback(self.choice("blue")))
        self.assertIn("Синий — Холодный цвет", self.bot.send_message.await_args.kwargs["text"])
        self.h.history.return_value["entries"][0]["ask"] = dict(
            self.ask, options=[dict(self.ask["options"][0], description="Changed"), self.ask["options"][1]])
        await self.c.click(callback(self.choice("blue")))
        self.h.call.assert_not_called()

    def test_description_limits(self):
        for value in (True, {}, "🟦" * 2000):
            self.ask["options"][0]["description"] = value
            self.assertEqual(approval_options(self.ask), [])
