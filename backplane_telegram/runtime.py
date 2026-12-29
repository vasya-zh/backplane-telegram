"""Local process control. No listener and no signals to arbitrary PIDs."""

import asyncio
import os
import signal
import sys

from . import autostart
from .access import AccessError, SERVICE, vault


def interactive():
    return bool(sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty())


def running(store):
    try:
        with store.exclusive():
            return False
    except AccessError:
        return True


def state(store):
    if not running(store):
        return "stopped"
    row = store.db.execute("SELECT pid,phase,stop FROM runtime").fetchone()
    if not row:
        return "setup or pairing"
    pid, phase, stop = row
    return f"{'stopping' if stop else phase} (PID {pid})"


async def stop(store):
    if not running(store):
        print("Already stopped.")
        return
    with store.db:
        if not store.db.execute("UPDATE runtime SET stop=1").rowcount:
            raise AccessError("Cancel setup or pairing in the original terminal.")
    for _ in range(60):
        await asyncio.sleep(.2)
        if not running(store):
            print("Stopped.")
            return
    raise AccessError("Stop requested. Check status again shortly.")


def phase(store, value):
    with store.db:
        store.db.execute("UPDATE runtime SET phase=?", (value,))


async def supervise(store, operation):
    with store.db:
        store.db.execute("DELETE FROM runtime")
        store.db.execute("INSERT INTO runtime VALUES(?, 'connecting', 0)", (os.getpid(),))
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(operation)
    if os.name != "nt":
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        while not task.done():
            await asyncio.wait([task], timeout=.5)
            if store.db.execute("SELECT stop FROM runtime").fetchone()[0]:
                return
        if not task.cancelled():
            return task.result()
    finally:
        if os.name != "nt":
            loop.remove_signal_handler(signal.SIGTERM)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        with store.db:
            store.db.execute("DELETE FROM runtime")


def login_job(store, action, *, debug=False):
    if action == "enable":
        config = store.config()
        if not config or config[2] != "vault" or not store.users():
            raise AccessError("Complete setup with a saved token before enabling autostart.")
    result = autostart.manage(action, debug=True) if debug else autostart.manage(action)
    if action != "status":
        with store.db:
            store.db.execute("UPDATE config SET autostart=?", (int(action == "enable"),))
    print("Autostart", result)


def offer_login(store):
    if store.config()[2] == "vault" and input("Start at login? [y/N] ").strip().lower() in ("y", "yes"):
        try:
            login_job(store, "enable")
        except AccessError as exc:
            print(exc)
            print("Setup saved. You can enable autostart later.")


def reset(store):
    if not interactive() or input("Remove local accounts, saved token, login job and state? Type RESET: ") != "RESET":
        raise AccessError("Reset cancelled.")
    config = store.config()
    if config:
        if store.db.execute("SELECT autostart FROM config").fetchone()[0]:
            login_job(store, "disable")
        if config[2] == "vault":
            backend = vault()
            if backend.get_password(SERVICE, str(config[0])) is not None:
                backend.delete_password(SERVICE, str(config[0]))
    with store.db:
        store.db.execute("DELETE FROM users")
        store.db.execute("DELETE FROM config")
        store.db.execute("DELETE FROM runtime")
    print("Local bridge reset. Backplane projects and Telegram bot unchanged.")
