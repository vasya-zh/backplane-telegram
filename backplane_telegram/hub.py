"""Single-consumer data/1 session. Never replay a write after losing a reply."""

import asyncio
import json
import logging
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus, WebSocketException

from .access import check_access
from .diagnostics import event, tracing


class HubError(Exception):
    """Safe for local diagnostic output."""


class ThreadBusy(HubError):
    def __init__(self, history):
        super().__init__("Thread is not idle.")
        self.history = history


class Rejected(HubError):
    """The Hub explicitly rejected a request on a healthy socket."""


class Unsupported(HubError):
    pass


class LoopbackConnection(connect):
    def process_redirect(self, exc):
        # A redirect could send our Authorization header to a different host.
        return exc


def resolve_home(home=None):
    if home is None:
        home = os.getenv("BACKPLANE_HOME")
    if home is None:
        home = next((p for p in (Path.home() / "Documents/backplane-workspace",
                                 Path.home() / ".backplane") if (p / "hub.lock").is_file()), None)
    if not home:
        raise HubError("Set BACKPLANE_HOME to the running Hub's home.")
    return Path(home).expanduser().resolve()


def discover(home=None):
    try:
        root = resolve_home(home)
        pid, port, marker = (root / "hub.lock").read_text("ascii").split()
        token = (root / "token").read_text("ascii").strip()
        if (marker == "flock" and int(pid) > 0 and 0 < int(port) <= 65535
                and token and token.isprintable() and not any(c.isspace() for c in token)):
            return int(port), token
    except (ValueError, OSError):
        pass
    raise HubError("Check Hub home, hub.lock and token permissions.")


@asynccontextmanager
async def session(home=None):
    check_access()
    port, token = discover(home)
    logger = logging.Logger("private-websocket")
    logger.addHandler(logging.NullHandler())
    try:
        async with LoopbackConnection(
            f"ws://127.0.0.1:{port}/ws?data=1&enc=json", proxy=None,
            additional_headers={"Authorization": f"Bearer {token}", "X-Backplane-Client": "native"},
            logger=logger, open_timeout=6, close_timeout=2, max_size=12 << 20, max_queue=4,
        ) as socket:
            hub = Hub(socket, token)
            async with asyncio.timeout(8):
                await hub.handshake()
            yield hub
    except InvalidStatus as exc:
        event("hub.refused", error=exc)
        if exc.response.status_code in (401, 403):
            raise HubError("Hub authentication refused.") from None
        raise HubError("Hub refused WebSocket upgrade.") from None
    except (OSError, WebSocketException, TimeoutError) as exc:
        event("hub.disconnect", error=exc)
        raise HubError("Connection lost or timed out. Check history before retrying.") from None


def ready(meta):
    # A stopped turn can be reported as failed on the next history read.
    # Only a new request is allowed here. Never retry the previous turn.
    return (meta.get("state") in ("idle", "failed") and not meta.get("waiting")
            and not meta.get("archived"))


def rows(value):
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise HubError("Malformed Hub list.")
    return value


class Hub:
    def __init__(self, socket, token=None):
        self._token = token
        self.socket = socket
        self.serial = 0
        self.pending = deque()
        self.features = set()

    async def frame(self):
        raw = await self.socket.recv()
        if isinstance(raw, str):
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict) and isinstance(obj.get("t"), str):
                    return obj
            except (ValueError, RecursionError):
                pass
        raise HubError("Invalid Hub frame.")

    async def handshake(self):
        hello = await self.frame()
        if hello["t"] != "hello" or hello.get("proto") != "data/1":
            raise Unsupported("Expected Backplane data/1.")
        flags = hello.get("features", [])
        version = hello.get("version")
        if (not isinstance(flags, list) or not all(isinstance(f, str) for f in flags)
                or not isinstance(version, str)):
            raise HubError("Invalid Hub hello.")
        self.features = set(flags)
        self.version = version
        event("hub.connected", hub_version=version, count=len(flags), interval=300)

    def require(self, feature):
        if feature not in self.features:
            raise Unsupported(f"Missing Hub capability: {feature}")

    async def call(self, method, **params):
        check_access()
        started = time.monotonic()
        try:
            result = await self._request(method, params)
        except Exception as exc:
            event("hub.rpc_failed", method=method, thread=params.get("thread"),
                  ms=int((time.monotonic() - started) * 1000), error=exc)
            raise
        if tracing() or method != "thread.entries":
            event("hub.rpc", method=method, thread=params.get("thread"),
                  ms=int((time.monotonic() - started) * 1000))
        return result

    async def _request(self, method, params):
        self.serial += 1
        async with asyncio.timeout(15):
            await self.socket.send(json.dumps({"id": self.serial, "m": method, "p": params}))
            while True:
                frame = await self.frame()
                if frame["t"] == "d":
                    if len(self.pending) >= 128:
                        raise HubError("Event backlog full. Check history.")
                    self.pending.append(frame)
                if frame["t"] != "reply":
                    continue
                if type(frame.get("id")) is not int or frame["id"] != self.serial:
                    raise HubError("Unexpected Hub reply ID.")
                if frame.get("ok") is False:
                    raise Rejected(f"Hub rejected {method}.")
                if frame.get("ok") is not True or not isinstance(frame.get("result"), dict):
                    raise HubError("Invalid Hub result.")
                if self._token and self._token in json.dumps(frame["result"], ensure_ascii=False):
                    raise HubError("Sensitive Hub result withheld.")
                return frame["result"]

    async def listing(self, kind, **params):
        if kind not in ("projects", "threads"):
            raise ValueError("Invalid listing")
        for _ in range(100):
            page = await self.call(kind + ".list", **params)
            for item in rows(page.get(kind)):
                if not isinstance(item.get("id"), str) or not item["id"]:
                    raise HubError("Missing Hub ID.")
                yield item
            cursor = page.get("next")
            if cursor is None:
                return
            if not isinstance(cursor, str) or not cursor or cursor == params.get("before"):
                raise HubError("Invalid page cursor.")
            params["before"] = cursor
        raise HubError("Too many pages.")

    async def models(self):
        self.require("models")
        catalog = (await self.call("models.list")).get("models")
        if not isinstance(catalog, dict):
            raise HubError("Invalid model catalog.")
        return {name: rows(options) for name, options in catalog.items()}

    async def choices(self, **selection):
        self.require("picker")
        picker = (await self.call("thread.picker", **selection)).get("picker")
        if not isinstance(picker, dict):
            raise HubError("Invalid picker.")
        result = {}
        for section in rows(picker.get("sections")):
            action = section.get("action")
            if action in ("provider", "model", "effort", "runtime", "speed"):
                result[action] = [c["value"] for c in rows(section.get("choices"))
                                  if c.get("ok") is True and isinstance(c.get("value"), str)]
        return result

    async def history(self, thread, **page):
        data = await self.call("thread.entries", thread=thread, **page)
        meta = data.get("thread")
        if not isinstance(meta, dict) or meta.get("id") != thread:
            raise HubError("Unexpected thread.")
        if tracing():
            event("hub.history", thread=thread, state=meta.get("state"), waiting=meta.get("waiting"))
        rows(data.get("entries"))
        return data

    async def mascot_info(self, machine="@here"):
        from .machines import belongs
        self.require("bots")
        bots = rows((await self.call("bots.list")).get("bots"))
        matches = [bot for bot in bots if bot.get("uber") is True and bot.get("thread")
                   and belongs({"id": bot["thread"], "mark": bot.get("mark")}, machine)]
        if len(matches) != 1:
            return None
        return matches[0]

    async def mascot(self):
        info = await self.mascot_info()
        return info["thread"] if info else None

    async def send(self, thread, text, attachments=(), *, journal=None, project=None):
        from .machines import HERE, remote_id, require_online, verify
        machine = getattr(journal, "machine", HERE)
        if machine != HERE:
            if not remote_id(thread) or attachments or project is None:
                raise HubError("Invalid linked request.")
            await require_online(self, machine)
        elif "~" in thread:
            raise HubError("Expected local thread.")
        if attachments:
            self.require("images")
        if not text.strip() and not attachments:
            raise HubError("Expected text or an attachment.")
        if project == "":
            mascot = await self.mascot_info(machine)
            if not mascot or thread != mascot["thread"]:
                raise HubError("Mascot changed. Reopen /mascot.")
        history = await self.history(thread, limit=1)
        meta = history["thread"]
        verify(meta, machine)
        if project is not None and meta.get("project") != project:
            raise HubError("Thread changed project.")
        if not ready(meta):
            raise ThreadBusy(history)
        params = {"thread": thread, "text": text, "clientId": uuid4().hex}
        if attachments:
            params["attachments"] = attachments
        if journal:
            journal.begin(thread, params["clientId"])
        try:
            result = await self.call("message.send", **params)
        except Rejected:
            if journal:
                journal.finish()
            raise
        if not isinstance(result.get("entry"), dict):
            raise HubError("Uncertain delivery. Check history.")
        return result["entry"]

    def safe_text(self, text):
        if not isinstance(text, str) or (self._token and self._token in text):
            raise HubError("Sensitive or malformed reply withheld.")
        return text

    async def events(self, thread, sub, *, after=None, resume=False):
        ready = resume or after is None
        while True:
            frame = self.pending.popleft() if self.pending else await self.frame()
            if frame["t"] != "d" or frame.get("thread") != thread or frame.get("sub") != sub:
                continue
            if ready and frame.get("k") == "turn" and isinstance(frame.get("state"), str):
                yield "turn", frame["state"]
            if frame.get("k") == "entry":
                item = frame.get("entry")
                if not isinstance(item, dict) or item.get("live") or item.get("agentOnly"):
                    continue
                if after is not None and item.get("kind") == "user":
                    if ready and item.get("id") != after:
                        raise HubError("Another prompt entered this conversation.")
                    ready = item.get("id") == after
                if not ready:
                    continue
                if item.get("kind") == "assistant" and "text" not in item and item.get("images"):
                    item["text"] = ""
                if item.get("kind") == "assistant" and isinstance(item.get("text"), str):
                    if self._token and self._token in item["text"]:
                        raise HubError("Sensitive reply withheld.")
                    yield "assistant", item
                if item.get("kind") == "ask" and isinstance(item.get("ask"), dict):
                    if item["ask"].get("state") == "open":
                        self.safe_text(json.dumps(item["ask"]))
                        yield "ask", item["ask"]
