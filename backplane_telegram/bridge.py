"""One owner, one active task. Controls stay available while the agent runs."""

import asyncio
import time
from collections import deque
from enum import Enum
from contextlib import aclosing

from telegram.error import Conflict, InvalidToken, NetworkError, RetryAfter, TelegramError

from .access import Revoked, check_access, grant
from .controls import COMMANDS, Controls
from .diagnostics import event as audit, trace
from .hub import HubError, Rejected, ThreadBusy, Unsupported, ready, session
from .machines import HERE, Unavailable, remote_id, require_online, verify
from .recovery import Journal, backoff, history_events
from .images import MAX_COUNT, ImageError, Picture, decode, download

ALBUM_WAIT = 1.2


class End(Enum):
    IDLE = "Backplane · Idle"
    FAILED = "Backplane · Failed"


def authorized_message(update, owner, started, now):
    msg = update.message
    if not msg or not msg.from_user or not msg.chat or not msg.date:
        return None
    if (msg.chat.type != "private" or msg.chat.id != owner or msg.from_user.id != owner
            or msg.from_user.is_bot or msg.sender_chat or msg.forward_origin or msg.via_bot
            or msg.business_connection_id or msg.edit_date):
        return None
    if not max(started, now - 60) <= msg.date.timestamp() <= now + 5:
        return None
    if msg.photo or msg.document or msg.media_group_id:
        if msg.caption is not None and (not isinstance(msg.caption, str) or len(msg.caption) > 1024
                                        or "\0" in msg.caption):
            return None
        return msg
    if not isinstance(msg.text, str) or not 1 <= len(msg.text) <= 4096 or "\0" in msg.text:
        return None
    return msg if msg.text.strip() else None


def chunks(text, limit=4096):
    """Split at paragraph or word boundaries within 4096 UTF-16 units."""
    start = units = 0
    boundary = None
    for i, char in enumerate(text):
        width = 2 if ord(char) > 65535 else 1
        if units + width > limit:
            end = boundary if boundary and boundary > start + 1024 else i
            yield text[start:end]
            start = end
            units = len(text[start:i].encode("utf-16-le")) // 2
        if char.isspace():
            boundary = i + 1
        units += width
    if start < len(text):
        yield text[start:]


async def stream(hub, thread, sub, text, attachments, journal, project):
    if journal and journal.pending:
        item = journal.pending
        audit("recovery.begin", thread=thread, count=len(item["sent"]))
        if thread != item["thread"]:
            raise HubError("Wrong recovery thread.")
        data = await hub.history(thread, limit=100)
        if remote_id(thread):
            verify(data["thread"], journal.machine)
        events = history_events(data, item["client"]) if data["thread"].get("project") == project else None
        if events is None or time.time() - item["since"] > 86400:
            audit("recovery.unresolved", thread=thread)
            yield "lost", "Delivery uncertain. Check Backplane. Your request was not repeated."
            return
        if item["sending"]:
            yield "notice", "A previous Telegram delivery is uncertain. Check Backplane for missing content."
            journal.delivered()
        for event in events:
            yield event
            if event[0] == "turn":
                return
        client = item["client"]
        resume = True
    else:
        audit("prompt.submit", thread=thread, project=project, size=len(text), count=len(attachments))
        sent = await hub.send(thread, text, attachments, journal=journal, project=project)
        client = sent.get("id")
        audit("prompt.ack", thread=thread, entry=client)
        if not isinstance(client, str) or not client:
            raise HubError("Missing message ID.")
        if journal:
            journal.pending["client"] = client
            journal.save()
        resume = False
    attachments = None
    if not remote_id(thread):
        async for event in hub.events(thread, sub, after=client, resume=resume):
            yield event
        return
    # A linked Hub mirrors snapshots. A fast turn can start and finish between two
    # snapshots, leaving no "working -> idle" push. Read only our own client ID.
    while True:
        await asyncio.sleep(2)
        data = await hub.history(thread, limit=32)
        verify(data["thread"], journal.machine)
        if data["thread"].get("project") != project:
            raise Unavailable("Conversation moved.")
        events = history_events(data, client)
        if events is None:
            if time.time() - journal.pending["since"] > 45:
                yield "lost", "No matching message in the mirror. Check Backplane before retrying."
                return
            continue
        for kind, value in events:
            yield kind, value
            if kind == "turn":
                return


async def responses(home, thread, text, attachments=(), journal=None, project=None):
    async with session(home) as hub:
        if attachments and "images" not in hub.features:
            yield "This Hub does not support image uploads. Nothing sent."
            return
        sub = 0 if remote_id(thread) else (await hub.call("subscribe", topic="thread", thread=thread)).get("sub")
        if type(sub) is not int:
            raise HubError("Invalid subscription.")
        events = stream(hub, thread, sub, text, attachments, journal, project)
        attachments = None
        image_count = 0
        seen = set()
        async for kind, value in events:
            if kind in ("notice", "lost"):
                yield value
                if kind == "lost":
                    journal.finish()
                continue
            if kind == "turn":
                audit("hub.turn", thread=thread, state=value)
            if kind == "assistant":
                value["text"] = hub.safe_text(value.get("text", ""))
                key = value.get("id")
                if not isinstance(key, str) or not key or key in seen:
                    continue
                if len(seen) >= 100:
                    raise HubError("Reply limit reached.")
                paths = value.get("images", [])
                if not value["text"].strip() and not paths:
                    continue
                seen.add(key)
                audit("hub.assistant", thread=thread, entry=key, size=len(value["text"]), count=len(paths) if isinstance(paths, list) else 0)
                if value["text"].strip() and (not journal or journal.reserve("text:" + key)):
                    yield value["text"]
                    if journal:
                        journal.delivered()
                if not paths:
                    continue
                if remote_id(thread) or "replyImages" not in hub.features or not isinstance(paths, list):
                    yield "Image unavailable. Check Backplane."
                    continue
                for path in paths:
                    if image_count >= MAX_COUNT:
                        if image_count == MAX_COUNT:
                            yield "More images available in Backplane."
                            image_count += 1
                        break
                    if not isinstance(path, str) or not path or len(path) > 4096:
                        continue
                    image_count += 1
                    try:
                        result = await hub.call("message.image", entry=key, path=path)
                        picture = decode(result, image_count)
                        del result
                        if not journal or journal.reserve(f"image:{key}:{image_count}"):
                            yield picture
                            if journal:
                                journal.delivered()
                    except (ImageError, Rejected) as exc:
                        audit("hub.image_failed", error=exc, thread=thread)
                        yield "Image unavailable. Check Backplane."
            elif kind == "ask":
                yield value
            elif kind == "turn" and value in ("idle", "failed"):
                if value == "failed":
                    yield "Agent failed. Check Backplane."
                elif not seen:
                    yield "Finished without a text reply. Check Backplane."
                if journal:
                    journal.finish()
                yield End.IDLE if value == "idle" else End.FAILED
                return


class Bridge:
    def __init__(self, bot, owner, home, thread, project=None, *, machine=HERE, fleet=None):
        self.machine, self.fleet = machine, fleet
        valid = (isinstance(thread, str) and thread and "~" not in thread if machine == HERE
                 else fleet is not None and remote_id(thread))
        if type(owner) is not int or owner <= 0 or (thread is not None and not valid):
            raise ValueError("Invalid owner or thread")
        self.bot, self.owner = bot, owner
        self.home, self.thread = home, thread
        self.project = project
        self.journal = None
        self.queue = deque()
        self.routing = False
        self.inflight = set()
        self.controls = Controls(self)
        self.clicks = deque()
        self.started = int(time.time()) + 1
        self.offset = None
        self.rate = deque()
        self.active = None
        self.album = None
        self.closed_groups = deque(maxlen=64)

    @property
    def prefix(self):
        if self.fleet is None:
            return ""
        return "🖥 " + ("Local" if self.machine == HERE else "Linked · " + self.machine) + "\n"

    async def reply(self, text):
        prefix = self.prefix
        if isinstance(self.bot.token, str) and self.bot.token in prefix + text:
            prefix = ""
            text = "Sensitive reply withheld."
        for part in chunks(text, 4096 - len(prefix.encode("utf-16-le")) // 2):
            if part.strip():
                check_access()
                await self.bot.send_message(chat_id=self.owner, text=prefix + part,
                                            disable_web_page_preview=True)
                audit("telegram.sent", kind="text", size=len(part), thread=self.thread)

    async def forward(self, text, media):
        # Serialize sends from all paired accounts sharing a thread, including the idle check.
        target = self.thread
        if target in self.inflight:
            await self.reply("Another bridge request is active here. Use /queue or /status.")
            return
        self.inflight.add(target)
        try:
            await self._forward(text, media)
        finally:
            self.inflight.discard(target)

    async def _forward(self, text, media):
        attempt = 0
        while True:
            try:
                await self.transfer(text, media)
                return
            except ThreadBusy as exc:
                meta = exc.history["thread"]
                audit("prompt.busy", state=meta.get("state"), waiting=meta.get("waiting"), thread=self.thread)
                if meta.get("state") == "asking" or meta.get("waiting"):
                    await self.reply("Message not sent. Backplane needs your decision first.")
                    return await self.controls.pending(exc.history)
                return await self.reply("Thread busy. Message not sent. Use /queue followed by text or /status.")
            except Unavailable:
                if self.journal and self.journal.pending:
                    self.journal.finish()
                return await self.reply("Machine offline or changed. Check /machines and /status.")
            except Rejected:
                if self.journal and self.journal.pending:
                    self.journal.finish()
                return await self.reply("Hub declined the operation. Check the thread before retrying.")
            except (HubError, NetworkError, TimeoutError) as exc:
                audit("delivery.interrupted", error=exc, attempt=attempt, thread=self.thread)
                if not self.journal or not self.journal.pending:
                    return await self.reply("Hub busy or delivery uncertain. Check Backplane before retrying.")
                # Reconnect only to read history. Never repeat an ambiguous write.
                if attempt == 0:
                    try:
                        await self.reply("Connection interrupted. Checking Backplane history…")
                    except TelegramError:
                        pass
                if attempt >= 12:
                    await self.reply("Recovery paused. Check Backplane before sending another prompt.")
                    self.journal.finish()
                    return
                await asyncio.sleep(backoff(attempt))
                check_access()
                attempt += 1
                text, media = "", []
                if not self.journal.pending:
                    return

    async def transfer(self, text, media):
        async with asyncio.timeout(600):
            answers = responses(self.home, self.thread, text, await download(self.bot, media),
                                self.journal, self.project if self.journal or self.project == "" else None)
            async with aclosing(answers):
                async for answer in answers:
                    if isinstance(answer, End):
                        self.outcome = answer.value
                    elif isinstance(answer, dict):
                        if not await self.controls.approval(answer, refresh=self.machine == HERE) and not self.journal:
                            return
                    elif isinstance(answer, Picture):
                        try:
                            check_access()
                            await self.bot.send_document(chat_id=self.owner, document=answer.data,
                                                         filename=answer.filename,
                                                         **({"caption": self.prefix.strip()} if self.fleet else {}))
                            audit("telegram.sent", kind="document", size=len(answer.data), thread=self.thread)
                        except TelegramError as exc:
                            audit("telegram.image_failed", error=exc)
                            await self.reply("Image delivery failed. Check Backplane.")
                    else:
                        await self.reply(answer)

    async def deliver(self, batch):
        started = time.monotonic()
        audit("delivery.start", thread=self.thread, count=len(batch))
        try:
            first = batch[0]
            if first.media_group_id:
                # Telegram sends one update per item, without an album-end event.
                while len(batch) <= MAX_COUNT:
                    count = len(batch)
                    await asyncio.sleep(ALBUM_WAIT)
                    if count == len(batch):
                        break
                self.closed_groups.append(first.media_group_id)
                self.album = None
                batch.sort(key=lambda msg: msg.message_id)
            if first.photo or first.document or first.media_group_id:
                text = "\n".join(msg.caption for msg in batch if msg.caption)
                media = batch
            else:
                text, media = first.text.strip(), []
            if text.startswith("/") and not media:
                await self.controls.run("start")
            elif not self.thread:
                await self.reply("Select /projects or create a chat with /new first.")
            else:
                self.outcome = "Check Backplane · /status"
                progress = asyncio.create_task(self.progress())
                try:
                    await self.forward(text, media)
                except ImageError as exc:
                    audit("image.rejected", error=exc)
                    await self.reply(str(exc))
                finally:
                    progress.cancel()
                    await asyncio.gather(progress, return_exceptions=True)
        except Revoked:
            return
        except TelegramError as exc:
            audit("telegram.send_failed", error=exc)
            print("Telegram delivery failed. Check the conversation locally.")
        except Exception as exc:
            audit("delivery.exception", error=exc)
            # Never include exception text: SDK errors may contain credentials.
            print("Request failed. Check Backplane before retrying.")
        finally:
            audit("delivery.end", elapsed_ms=int((time.monotonic() - started) * 1000))

    async def progress(self):
        await asyncio.sleep(8)
        check_access()
        indicator = await self.bot.send_message(chat_id=self.owner, text=self.prefix + "Backplane · Working…")
        try:
            while True:
                await asyncio.sleep(5)
                check_access()
                await self.bot.send_chat_action(chat_id=self.owner, action="typing")
        finally:
            check_access()
            await indicator.edit_text(self.prefix + self.outcome)

    async def control(self, command=None, query=None, *, name=None):
        try:
            if query:
                await self.controls.click(query)
            else:
                if command not in COMMANDS and command not in (
                        "start", "help", "projects", "threads", "new", "settings", "status", "stop",
                        "newproject", "mascot", "machines"):
                    return await self.reply("Unknown command. Use /start.")
                if command == "newproject":
                    return await self.controls.run(command, name)
                await self.controls.run(command)
        except Unavailable:
            await self.reply("Machine offline or destination uncertain. Refresh /machines or /projects.")
        except Unsupported:
            await self.reply("Unavailable on this Hub.")
        except Rejected:
            await self.reply("Backplane declined this operation. Check /status.")
        except HubError as exc:
            audit("menu.hub_error", error=exc)
            await self.reply("Hub unavailable or result uncertain. Check Backplane before retrying.")
        except Revoked:
            return
        except TelegramError as exc:
            audit("menu.send_failed", error=exc)
            print("Telegram menu delivery failed.")
        except Exception as exc:
            audit("menu.exception", error=exc)
            print("Menu operation failed. Check Backplane.")

    async def queue_command(self, command, text):
        if command == "cancel":
            audit("queue.cancel", queued=len(self.queue))
            self.queue.clear()
            return await self.reply("Queued prompts cancelled. Use /stop for a running task.")
        if not text or not self.thread:
            return await self.reply("Select a thread, then use /queue followed by your prompt.")
        if len(self.queue) >= 3:
            return await self.reply("Queue full. Use /cancel to clear waiting prompts.")
        self.queue.append((time.monotonic() + 300, self.project, self.thread, text))
        audit("queue.add", thread=self.thread, queued=len(self.queue))
        await self.reply(f"Queued for this thread ({len(self.queue)}/3). Expires in five minutes. /cancel")

    async def drain(self):
        while self.queue and self.queue[0][0] <= time.monotonic():
            self.queue.popleft()
            audit("queue.expired")
            await self.reply("A queued prompt expired.")
        if not self.queue or self.controls.busy() or self.thread in self.inflight:
            return
        item = self.queue[0]
        deadline, project, thread, text = item
        if (self.project, self.thread) != (project, thread):
            return
        async with session(self.home) as hub:
            meta = (await hub.history(thread, limit=1))["thread"]
            verify(meta, self.machine)
        check_access()
        if (self.routing or not self.queue or self.queue[0] is not item or self.controls.busy()
                or thread in self.inflight
                or (self.project, self.thread) != (project, thread)
                or time.monotonic() >= deadline or meta.get("project") != project
                or not ready(meta)):
            return
        self.queue.popleft()
        with trace():
            audit("queue.dispatch", thread=thread, queued=len(self.queue))
            self.active = asyncio.create_task(self.background(text))

    async def background(self, text):
        try:
            await self.forward(text, [])
        except (Revoked, TelegramError, HubError):
            return

    async def maintain(self):
        next_check = 0
        while True:
            await asyncio.sleep(3)
            try:
                check_access()
                await self.drain()
                if time.monotonic() >= next_check:
                    next_check = time.monotonic() + 15
                    await self.controls.check_pending()
            except Revoked:
                self.queue.clear()
                await self.shutdown()
                return
            except (HubError, TelegramError) as exc:
                audit("monitor.error", error=exc, interval=60)
                continue

    async def accept(self, update):
        number = update.update_id
        if type(number) is not int or number < 0 or (self.offset is not None and number < self.offset):
            return
        self.offset = number + 1
        now = time.time()
        query = update.callback_query
        if query:
            if not query.from_user or query.from_user.id != self.owner:
                return
            while self.clicks and self.clicks[0] <= now - 60:
                self.clicks.popleft()
            if len(self.clicks) < 40:
                self.clicks.append(now)
                await self.control(query=query)
            else:
                audit("callback.rate_limit")
            return
        msg = authorized_message(update, self.owner, self.started, now)
        if msg is None or msg.media_group_id in self.closed_groups:
            audit("telegram.ignored")
            return
        kind = "album" if msg.media_group_id else "photo" if msg.photo else "document" if msg.document else "text"
        audit("telegram.received", kind=kind, thread=self.thread, busy=self.controls.busy())
        if isinstance(self.bot.token, str) and self.bot.token in (msg.text or msg.caption or ""):
            return
        if self.album and self.album[0].media_group_id == msg.media_group_id:
            if len(self.album) <= MAX_COUNT:
                self.album.append(msg)
            return
        # A user's rate limits cover all linked machines.
        while self.rate and self.rate[0] <= now - 60:
            self.rate.popleft()
        if len(self.rate) >= 10:
            audit("telegram.rate_limit")
            return
        self.rate.append(now)
        parent = msg.reply_to_message
        if (self.fleet and parent and parent.from_user and parent.from_user.id == self.bot.id
                and not ((parent.text or parent.caption or "") + "\n").startswith(self.prefix)
                and not (parent.text or "").startswith(self.controls.NAME_PROMPT)):
            return await self.reply("Reply belongs to another or unknown machine. Check /machines.")
        if self.machine != HERE and (msg.photo or msg.document or msg.media_group_id):
            if msg.media_group_id:
                self.closed_groups.append(msg.media_group_id)
            return await self.reply("Linked machines accept text only. Image and caption were not sent.")
        if (parent and parent.from_user and parent.from_user.id == self.bot.id
                and not (msg.text or "").strip().startswith("/")
                and (parent.text or "").startswith(self.controls.NAME_PROMPT)):
            if not msg.text or not self.controls.consume_prompt(parent.message_id):
                return await self.reply("Use /project followed by a folder name.")
            return await self.control("newproject", name=msg.text.strip())
        if msg.text and msg.text.strip().startswith("/") and not msg.media_group_id:
            command = msg.text.strip().split()[0][1:].split("@")[0].lower()
            audit("telegram.command", action=command)
            if command in ("project", "newproject"):
                parts = msg.text.strip().split(maxsplit=1)
                return await self.control("newproject", name=parts[1] if len(parts) == 2 else None)
            if command in ("queue", "cancel"):
                return await self.queue_command(command, msg.text.strip().partition(" ")[2].strip())
            if command not in ("start", "help") or self.controls.busy():
                await self.control(command)
                return
        if self.active and not self.active.done():
            if msg.media_group_id:
                self.closed_groups.append(msg.media_group_id)
            await self.reply("Busy. This message was not queued. Use /queue followed by text or /stop.")
            return
        batch = [msg]
        if msg.media_group_id:
            self.album = batch
        self.active = asyncio.create_task(self.deliver(batch))

    async def poll(self):
        try:
            await poll(self.bot, self.accept)
        finally:
            await self.shutdown()

    async def shutdown(self):
        if self.active:
            self.active.cancel()
            await asyncio.gather(self.active, return_exceptions=True)


async def poll(bot, handle):
    delay, offset = 1, None
    while True:
        try:
            updates = await bot.get_updates(offset=offset, timeout=25, limit=10,
                                            allowed_updates=["message", "callback_query"])
            audit("telegram.poll_ok", interval=300)
            delay = 1
            for update in updates:
                offset = update.update_id + 1
                await handle(update)
        except (InvalidToken, Conflict) as exc:
            audit("telegram.poll_stopped", error=exc)
            raise
        except RetryAfter as exc:
            audit("telegram.retry_after", error=exc)
            wait = exc.retry_after
            await asyncio.sleep(wait.total_seconds() if hasattr(wait, "total_seconds") else wait)
        except NetworkError as exc:
            audit("telegram.poll_failed", error=exc, attempt=delay)
            await asyncio.sleep(backoff(delay - 1))
            delay = min(delay + 1, 6)


class Fleet:
    """One foreground machine per user. Each destination owns its own tasks and buttons."""

    def __init__(self, create):
        self.create = create
        self.items = {}
        self.current = HERE
        self.rate = deque()
        self.clicks = deque()

    def get(self, machine):
        if machine not in self.items:
            self.items[machine] = self.create(machine, self)
            self.items[machine].rate = self.rate
            self.items[machine].clicks = self.clicks
            self.items[machine].closed_groups = self.items[HERE].closed_groups
        return self.items[machine]

    async def switch(self, hub, machine):
        await require_online(hub, machine)
        old = self.items[self.current]
        if old.album:
            return await old.reply("Wait for the album to finish before switching.")
        dest = self.get(machine)
        history = None
        if dest.thread:
            try:
                history = await hub.history(dest.thread, limit=1)
                meta = history["thread"]
                verify(meta, machine)
                if meta.get("project") != dest.project or meta.get("archived"):
                    history = None
            except (Rejected, Unavailable):
                history = None
            if not history:
                if dest.controls.busy() or dest.queue:
                    return await old.reply("Saved chat changed during a task. Check Backplane.")
                dest.project = dest.thread = None
                dest.journal.select(None, None, dest.controls.defaults)
        text = "Selected · " + ((meta.get("title") or "Chat") if history else "Choose /projects or /new")
        await dest.reply(text)
        check_access()
        db = dest.journal.store.db
        with db:
            db.execute("UPDATE machines SET current=(machine=?) WHERE uid=?", (machine, dest.owner))
        self.current = machine
        old.controls.buttons.clear()
        old.controls.prompt = None
        if history:
            await dest.controls.summary(meta)
            await dest.controls.pending(history)
        else:
            await dest.controls.browse(hub, "projects")


async def serve(bot, store, home):
    started = int(time.time()) + 1
    bridges = {}
    inflight = set()
    requests = deque()
    workers = []
    all_bridges = []

    def create(uid, machine, fleet):
        journal = Journal(store, uid, machine)
        saved = journal.selection
        bridge = Bridge(bot, uid, home, saved.get("thread"), saved.get("project"), machine=machine, fleet=fleet)
        bridge.journal = journal
        bridge.inflight = inflight
        bridge.controls.defaults = saved.get("defaults", {})
        bridge.started = started
        all_bridges.append(bridge)
        token = grant.set((store, uid, journal.generation))
        try:
            if journal.pending:
                bridge.active = asyncio.create_task(bridge.background(""))
            workers.append(asyncio.create_task(bridge.maintain()))
        finally:
            grant.reset(token)
        return bridge

    for uid in store.users():
        if store.multi():
            fleet = Fleet(lambda machine, group, uid=uid: create(uid, machine, group))
            bridge = fleet.get(HERE)
            for name, current in store.db.execute(
                    "SELECT machine,current FROM machines WHERE uid=? AND (current OR pending IS NOT NULL)", (uid,)):
                fleet.get(name)
                if current:
                    fleet.current = name
        else:
            bridge = create(uid, HERE, None)
        bridges[uid] = (bridge.journal.generation, bridge)

    async def route(update):
        user = update.effective_user
        if not user or user.is_bot or user.id not in bridges:
            audit("access.denied", interval=30)
            return
        generation, local = bridges[user.id]
        bridge = local.fleet.items[local.fleet.current] if local.fleet else local
        if generation is None or store.generation(user.id) != generation:
            return
        now = time.monotonic()
        while requests and requests[0] <= now - 60:
            requests.popleft()
        if len(requests) >= 120:
            audit("access.rate_limit", interval=30)
            return
        requests.append(now)
        token = grant.set((store, user.id, generation))
        try:
            bridge.routing = True
            with trace():
                if local.journal.claim(update.update_id):
                    audit("update.accepted", actor=user.id, thread=bridge.thread)
                    await bridge.accept(update)
                    bridge.journal.select(bridge.project, bridge.thread, bridge.controls.defaults)
                else:
                    audit("update.duplicate")
        except Revoked:
            pass
        finally:
            bridge.routing = False
            grant.reset(token)

    try:
        await poll(bot, route)
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await asyncio.gather(*(b.shutdown() for b in all_bridges))
