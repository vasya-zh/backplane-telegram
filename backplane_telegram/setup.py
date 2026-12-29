"""Local-only pairing wizard. Secrets are displayed only in the interactive terminal."""

import asyncio
import logging
import re
import secrets
import time
import warnings
from collections import Counter
from contextlib import closing
from getpass import GetPassWarning, getpass
from pathlib import Path

from telegram import Bot, InputProfilePhotoStatic
from telegram.error import InvalidToken, Conflict, NetworkError, TelegramError

from . import runtime
from .access import AccessError, Store, load_token, save_token, vault
from .bridge import authorized_message, serve
from .diagnostics import event
from .hub import HubError, resolve_home, session
from .recovery import backoff


class Pairing:
    def __init__(self):
        self.code = secrets.token_urlsafe(24)
        self.until = time.monotonic() + 300
        self.failures = Counter()

    def valid(self):
        return bool(self.code) and time.monotonic() < self.until and self.failures.total() < 20

    def request(self, update):
        if not self.valid():
            return None
        msg = update.message
        if not msg or not msg.from_user or not isinstance(msg.text, str):
            return None
        user = msg.from_user
        if not authorized_message(update, user.id, 0, time.time()) or self.failures[user.id] >= 5:
            return None
        command, _, supplied = msg.text.strip().partition(" ")
        if command not in ("/start", "/pair") or not supplied:
            return None
        if not supplied.isascii() or not secrets.compare_digest(supplied, self.code):
            self.failures[user.id] += 1
            return None
        return user

    def confirm(self, user):
        print(f"Account {ascii(user.full_name)} · @{ascii(user.username)} · ID {user.id}")
        answer = input("Grant full bridge access to this ID? Type YES to allow: ")
        ok = answer == "YES" and self.valid()
        self.code = None
        if ok:
            return user.id
        raise AccessError("Pairing declined or expired. No access granted.")


async def pair(bot):
    challenge = Pairing()
    print("Private pairing link and code expire in 5 minutes. Do not share them.")
    print(f"https://t.me/{bot.username}?start={challenge.code}")
    print(f"Or send this in the bot's private chat: /pair {challenge.code}")
    offset = None
    try:
        async with asyncio.timeout(300):
            while challenge.valid():
                updates = await bot.get_updates(offset=offset, timeout=15, allowed_updates=["message"])
                for update in updates:
                    offset = update.update_id + 1
                    user = challenge.request(update)
                    if user:
                        return challenge.confirm(user)
    except TimeoutError:
        pass
    finally:
        challenge.code = None
    raise AccessError("Pairing expired or attempt limit reached. Start again locally.")


def read_token():
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        token = getpass("Personal BotFather token (hidden): ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise AccessError("Invalid bot token format.")
    return token


async def verify_hub(home):
    home = resolve_home(home)
    async with session(home) as hub:
        choices = await hub.choices()
        await hub.models()
        print("Hub", ascii(hub.version), "· data/1")
        providers = choices.get("provider", [])
        for provider in providers:
            settings = await hub.choices(provider=provider)
            print(ascii(provider), "·", len(list(filter(None, settings.get("model", [])))), "models")
        if not providers:
            print("No enabled agents. Sign in through Backplane before sending prompts.")
        return home


async def profile_defaults(bot, *, restore=False):
    failed = []
    try:
        if restore or (await bot.get_user_profile_photos(bot.id, limit=1)).total_count == 0:
            photo = Path(__file__).with_name("backplane.jpg").read_bytes()
            await bot.set_my_profile_photo(InputProfilePhotoStatic(photo))
            print("Backplane avatar installed.")
    except (OSError, TelegramError):
        failed.append("avatar")
    if not restore:
        try:
            if (await bot.get_my_short_description()).short_description == "":
                await bot.set_my_short_description("Independent, self-hosted Telegram bridge for Backplane.")
                print("About added.")
        except TelegramError:
            failed.append("About")
        try:
            if (await bot.get_my_description()).description == "":
                await bot.set_my_description(
                    "Talk to your Backplane agents, send images and answer questions from Telegram. "
                    "This independent bridge is for paired accounts only. Send /start to open the menu.")
                print("Description added.")
        except TelegramError:
            failed.append("description")
    if failed:
        print("Could not verify or update the following profile fields:", ", ".join(failed))
    return not failed


async def edit_profile(store, restore):
    config = store.config()
    if not config:
        raise AccessError("Run setup first.")
    bot_id, _, storage = config
    if storage != "vault" and not runtime.interactive():
        raise AccessError("Token prompt requires an interactive terminal.")
    token = load_token(bot_id) if storage == "vault" else read_token()
    async with Bot(token) as bot:
        if bot.id != bot_id:
            raise AccessError("Bot identity mismatch.")
        await identify(bot)
        if not await profile_defaults(bot, restore=restore):
            raise AccessError("Check the bot profile in Telegram before retrying.")
        print("Profile ready.")


async def configure(store, home):
    if store.config():
        print("Setup replaces the local allowlist with one freshly confirmed account.")
        if input("Type RESET to continue or use the pair command to add a user: ") != "RESET":
            raise AccessError("Setup cancelled.")
    print("Open @BotFather in Telegram. Use /newbot and disable groups via /setjoingroups.")
    print("If the token leaks, use /revoke in @BotFather and repeat setup.")
    token = read_token()
    async with Bot(token) as bot:
        await identify(bot)
        if store.config() and store.config()[0] != bot.id:
            raise AccessError("Different bot. Use the original bot for this installation.")
        uid = await pair(bot)
        while True:
            try:
                home = await verify_hub(home)
                break
            except HubError:
                home = input("Hub unavailable. Trusted Backplane home folder (Enter cancels): ").strip()
                if not home:
                    raise AccessError("Setup cancelled.") from None
        storage = "vault"
        try:
            save_token(bot.id, token)
        except AccessError:
            print("Credential vault unavailable. No plaintext token file will be created.")
            if input("Prompt for the token at every launch instead? Type YES: ") != "YES":
                raise AccessError("Setup cancelled.") from None
            storage = "prompt"
        store.authorize(uid, (bot.id, str(home), storage))
        await profile_defaults(bot)
        print("Setup complete.")
        return token


async def identify(bot):
    # Bot.__aenter__ validates the token using getMe.
    if (await bot.get_webhook_info()).url:
        raise AccessError("A webhook is configured. Use a dedicated polling bot.")
    if not isinstance(bot.username, str) or not re.fullmatch(r"[a-zA-Z0-9_]+", bot.username):
        raise AccessError("Invalid Telegram bot identity.")
    print(f"Connected to @{bot.username} · https://t.me/{bot.username}")


async def connect(store, token, bot_id, home):
    attempt = 0
    while True:
        try:
            async with Bot(token) as bot:
                if bot.id != bot_id:
                    raise AccessError("Bot identity mismatch.")
                await identify(bot)
                runtime.phase(store, "running")
                event("telegram.ready", users=len(store.users()))
                print("Ready. Send /start privately. Ctrl+C stops the bridge.")
                return await serve(bot, store, home)
        except NetworkError as exc:
            event("telegram.connect_failed", attempt=attempt, error=exc)
            runtime.phase(store, "waiting for Telegram")
            await asyncio.sleep(backoff(attempt))
            attempt += 1


async def diagnose(store, home, doctor):
    print("Bridge", runtime.state(store))
    config = store.config()
    print("Setup", "configured" if config else "required", "· authorized users", len(store.users()))
    try:
        print("Vault", type(vault()).__name__)
    except AccessError:
        print("Vault unavailable")
    if config and config[2] == "vault":
        try:
            async with Bot(load_token(config[0])) as bot:
                if bot.id != config[0]:
                    raise AccessError("Bot identity mismatch.")
                await identify(bot)
        except (AccessError, TelegramError):
            print("Telegram authentication or connectivity failed. Check vault, network and token.")
    else:
        print("Telegram check skipped. No saved token.")
    async with session(home or (config and config[1])) as hub:
        await doctor(hub)


async def command(args, doctor=None):
    logging.disable(logging.CRITICAL)
    try:
        with closing(Store()) as store:
            if args.command == "setup" and (args.profile or args.restore_avatar):
                return await edit_profile(store, args.restore_avatar)
            if args.command == "doctor":
                return await diagnose(store, args.home, doctor)
            if args.command == "status":
                print("Bridge", runtime.state(store))
                print("Authorized users", len(store.users()), "· pending deliveries",
                      store.db.execute("SELECT (SELECT COUNT(*) FROM state WHERE pending IS NOT NULL) + "
                                       "(SELECT COUNT(*) FROM machines WHERE pending IS NOT NULL)").fetchone()[0])
                print("Linked machines", "enabled" if store.multi() else "disabled")
                return
            if args.command == "machines":
                if args.action != "status":
                    with store.exclusive(), store.db:
                        if not store.config():
                            raise AccessError("Run setup first.")
                        store.db.execute("UPDATE config SET multi=?", (args.action == "enable",))
                        if args.action == "disable":
                            store.db.execute("UPDATE machines SET current=0")
                print("Linked machines", "enabled for all paired users" if store.multi() else "disabled")
                return
            if args.command == "stop":
                return await runtime.stop(store)
            if args.command == "autostart":
                return runtime.login_job(store, args.action, debug=args.debug_log)
            if args.command == "users":
                print("Authorized Telegram user IDs")
                print(*store.users(), sep="\n")
                return
            if args.command == "revoke":
                print("Access revoked." if store.revoke(args.user_id) else "ID not authorized.")
                return
            with store.exclusive():
                if args.command == "reset":
                    return runtime.reset(store)
                with store.db:
                    store.db.execute("DELETE FROM runtime")
                first = args.command == "start" and not store.config()
                if (first or args.command in ("setup", "pair")) and not runtime.interactive():
                    raise AccessError("Use setup and pair in a private interactive terminal.")
                if args.command == "setup":
                    await configure(store, args.home)
                    runtime.offer_login(store)
                    print("Run backplane-telegram start to connect.")
                    return
                token = await configure(store, args.home) if first else None
                if first:
                    runtime.offer_login(store)
                config = store.config()
                if not config:
                    raise AccessError("Run backplane-telegram setup first.")
                bot_id, home, storage = config
                if not first and args.command == "start" and args.home and (
                        not home or resolve_home(args.home) != Path(home)):
                    raise AccessError("Run --home PATH setup to pair with a different Hub.")
                if storage != "vault" and not runtime.interactive():
                    raise AccessError("Token prompt requires an interactive terminal.")
                if not token:
                    token = load_token(bot_id) if storage == "vault" else read_token()
                if args.command == "pair":
                    async with Bot(token) as bot:
                        if bot.id != bot_id:
                            raise AccessError("Bot identity mismatch.")
                        await identify(bot)
                        store.authorize(await pair(bot))
                        print("User authorized. Restart the bridge.")
                        return
                if not store.users():
                    raise AccessError("No authorized users. Run pair locally.")
                await runtime.supervise(store, connect(store, token, bot_id, home))
    except (HubError, AccessError) as exc:
        event("startup.failed", error=exc)
        raise
    except InvalidToken as exc:
        event("telegram.invalid_token", error=exc)
        raise AccessError("Invalid Telegram token. Run setup again.") from None
    except Conflict as exc:
        event("telegram.conflict", error=exc)
        raise AccessError("Another process is polling this bot.") from None
    except TelegramError as exc:
        event("telegram.error", error=exc)
        raise AccessError("Telegram unavailable. Check network and bot configuration.") from None
    except Exception as exc:
        event("startup.exception", error=exc)
        raise AccessError("Bridge stopped. Check local storage, terminal and configuration.") from None
