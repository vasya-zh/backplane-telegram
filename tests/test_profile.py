import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from telegram.error import TelegramError

from backplane_telegram.access import AccessError
from backplane_telegram.setup import command, profile_defaults


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.bot = AsyncMock()
        self.bot.id = 42
        self.bot.get_user_profile_photos.return_value.total_count = 0
        self.bot.get_my_description.return_value.description = ""
        self.bot.get_my_short_description.return_value.short_description = ""

    async def test_empty(self):
        self.assertTrue(await profile_defaults(self.bot))
        self.bot.get_user_profile_photos.assert_awaited_once_with(42, limit=1)
        photo = self.bot.set_my_profile_photo.await_args.args[0].photo
        self.assertTrue(photo.input_file_content.startswith(b"\xff\xd8"))
        self.bot.set_my_short_description.assert_awaited_once()
        self.bot.set_my_description.assert_awaited_once()

    async def test_custom(self):
        self.bot.get_user_profile_photos.return_value.total_count = 1
        self.bot.get_my_description.return_value.description = "Custom"
        self.bot.get_my_short_description.return_value.short_description = "About"
        await profile_defaults(self.bot)
        self.bot.set_my_profile_photo.assert_not_awaited()
        self.bot.set_my_description.assert_not_awaited()
        self.bot.set_my_short_description.assert_not_awaited()

    async def test_check_failed(self):
        self.bot.get_user_profile_photos.side_effect = TelegramError("private")
        self.bot.set_my_description.side_effect = TelegramError("private")
        self.assertFalse(await profile_defaults(self.bot))
        self.bot.set_my_profile_photo.assert_not_awaited()
        self.bot.set_my_short_description.assert_awaited_once()
        self.assertNotIn("private", self.output.getvalue())

    async def test_restore_while_running(self):
        store = Mock()
        store.config.return_value = (42, "", "vault")
        self.bot.username = "test_bot"
        self.bot.get_webhook_info.return_value.url = ""
        with (patch("backplane_telegram.setup.logging.disable"),
              patch("backplane_telegram.setup.Store", return_value=store),
              patch("backplane_telegram.setup.load_token", return_value="token"),
              patch("backplane_telegram.setup.Bot") as client):
            client.return_value.__aenter__.return_value = self.bot
            args = SimpleNamespace(command="setup", profile=False, restore_avatar=True)
            self.bot.id = 43
            with self.assertRaises(AccessError):
                await command(args)
            self.bot.set_my_profile_photo.assert_not_awaited()
            self.bot.id = 42
            await command(args)
        self.bot.set_my_profile_photo.assert_awaited_once()
        self.bot.set_my_description.assert_not_awaited()
        self.bot.set_my_short_description.assert_not_awaited()
        store.authorize.assert_not_called()
        store.exclusive.assert_not_called()
