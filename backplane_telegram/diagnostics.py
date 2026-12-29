"""Opt-in local event log. Never route SDK logs or raw protocol data here."""

import hashlib
import json
import os
import re
import secrets
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .access import AccessError, data_dir

DAYS = 14
MAX_BYTES = 16 << 20
_sink = ContextVar("diagnostics", default=None)
_trace = ContextVar("trace", default=None)
_ACTIONS = set("""start help projects threads new settings status stop agent model effort
newproject makeproject mascot machines switch
permissions queue cancel project select draft create answer review reopen pick confirm""".split())
_METHODS = set("""subscribe message.send message.image projects.list threads.list thread.entries
bots.list composer.run
models.list thread.picker thread.create thread.pick turn.interrupt ask.answer""".split())
_ALLOWED = {
    "action": _ACTIONS,
    "method": _METHODS,
    "state": set("idle working asking failed running connecting ready stopped waiting".split()),
    "kind": set("text photo album document callback assistant ask turn approval input plan user".split()),
}
_NUMBERS = set("""count size ms attempt waiting queued options buttons elapsed_ms
retry_seconds users pending rejected duplicates accepted""".split())
_FLAGS = {"background", "media", "busy", "recovering", "supported", "refresh", "ok"}


def now():
    return datetime.now().astimezone()


class Daily:
    def __init__(self, folder):
        self.folder = folder
        self.day = None
        self.salt = secrets.token_bytes(16)
        self.run = secrets.token_hex(5)
        self.failed = False
        self.last = {}

    def write(self, record):
        current = now()
        day = current.date()
        if day != self.day:
            self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
            if self.folder.is_symlink() or getattr(self.folder, "is_junction", lambda: False)():
                raise OSError()
            cutoff = (day - timedelta(days=DAYS - 1)).isoformat()
            for old in self.folder.glob("bridge-*.jsonl"):
                match = re.fullmatch(r"bridge-(\d{4}-\d\d-\d\d)\.jsonl", old.name)
                if match and match[1] < cutoff and old.is_file() and not old.is_symlink():
                    old.unlink()
            self.day = day
        path = self.folder / f"bridge-{day}.jsonl"
        if path.is_symlink():
            raise OSError()
        line = json.dumps(dict(time=current.isoformat(timespec="milliseconds"), run=self.run,
                               **record), separators=(",", ":")).encode() + b"\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags, 0o600), "ab") as file:
            if os.fstat(file.fileno()).st_size + len(line) <= MAX_BYTES:
                file.write(line)


@contextmanager
def recording(enabled):
    if not enabled:
        yield
        return
    sink = Daily(data_dir() / "logs")
    try:
        try:
            build = version("backplane-telegram")
        except PackageNotFoundError:
            build = "source"
        sink.write({"event": "bridge.start", "build": build, "platform": sys.platform,
                    "python": sys.version.split()[0]})
    except OSError:
        raise AccessError("Cannot create the private diagnostic log.") from None
    token = _sink.set(sink)
    try:
        print("Diagnostic logs:", sink.folder)
        yield
    except Exception as exc:
        event("bridge.error", error=exc)
        raise
    finally:
        event("bridge.stop")
        _sink.reset(token)


@contextmanager
def trace():
    if not _sink.get():
        yield
        return
    token = _trace.set(secrets.token_hex(6))
    try:
        yield
    finally:
        _trace.reset(token)


def event(name, *, error=None, interval=0, **fields):
    """Names are code constants. Allowlist all fields and pseudonymize opaque IDs."""
    sink = _sink.get()
    if not sink or sink.failed:
        return
    if interval:
        current = time.monotonic()
        if current - sink.last.get(name, -interval) < interval:
            return
        sink.last[name] = current
    record = {"event": name}
    if _trace.get():
        record["trace"] = _trace.get()
    for key, value in fields.items():
        if key == "hub_version" and isinstance(value, str) and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", value):
            record[key] = value
        elif key in _ALLOWED and isinstance(value, str):
            record[key] = value if value in _ALLOWED[key] else "unknown"
        elif key in _NUMBERS and type(value) is int:
            record[key] = value
        elif key in _FLAGS and type(value) is bool:
            record[key] = value
        elif key in ("thread", "ask", "actor", "entry", "project") and type(value) in (str, int):
            record[key] = hashlib.blake2s(str(value).encode("utf-8", "replace"),
                                          key=sink.salt, digest_size=6).hexdigest()
    if error is not None:
        record["error"] = type(error).__name__
        tb = error.__traceback__
        frames = []
        while tb:
            code = tb.tb_frame.f_code
            path = Path(code.co_filename)
            if path.parent.name == "backplane_telegram":
                frames.append(f"{path.name}:{code.co_name}:{tb.tb_lineno}")
            tb = tb.tb_next
        if frames:
            record["where"] = frames[-5:]
    try:
        sink.write(record)
    except OSError:
        sink.failed = True
        print("Diagnostic logging stopped. Check storage and permissions.", file=sys.stderr)


def tracing():
    return _trace.get() is not None
