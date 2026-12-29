"""Local authorization and credential storage. No message content is persisted."""

import os
import secrets
import sqlite3
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

SERVICE = "backplane-telegram"


class AccessError(Exception):
    """Fixed diagnostic safe for the local terminal."""


class Revoked(Exception):
    pass


# asyncio copies the current context into album, delivery and progress tasks.
grant = ContextVar("grant", default=None)


def check_access():
    current = grant.get()
    if current is not None:
        store, user, generation = current
        if store.generation(user) != generation:
            raise Revoked()


def data_dir():
    if sys.platform == "win32":
        root = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not root.is_absolute():
        raise AccessError("Invalid local data directory.")
    return root / SERVICE


def vault():
    # Select a native backend explicitly. Never accept a plaintext plugin.
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring as Backend
        elif sys.platform == "darwin":
            from keyring.backends.macOS import Keyring as Backend
        else:
            from keyring.backends.SecretService import Keyring as Backend
        return Backend()
    except Exception:
        raise AccessError("Unlock the OS credential vault and retry.") from None


def save_token(bot_id, token):
    try:
        backend = vault()
        backend.set_password(SERVICE, str(bot_id), token)
        if backend.get_password(SERVICE, str(bot_id)) != token:
            raise AccessError()
    except Exception:
        raise AccessError("Could not save credentials in the OS vault.") from None


def load_token(bot_id):
    try:
        token = vault().get_password(SERVICE, str(bot_id))
        if token:
            return token
    except Exception:
        pass
    raise AccessError("Unlock your OS vault or run setup again.")


class Store:
    def __init__(self, path=None):
        self.path = path or data_dir()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            self.path.chmod(0o700)
        self.db = sqlite3.connect(self.path / "state.sqlite3")
        if self.db.execute("PRAGMA user_version").fetchone()[0] > 2:
            self.db.close()
            raise AccessError("Local state requires a newer bridge version.")
        self.db.execute("PRAGMA foreign_keys=ON")
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS config(
                slot INTEGER PRIMARY KEY CHECK(slot=1), bot INTEGER, home TEXT, storage TEXT)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS users(
                uid INTEGER PRIMARY KEY, generation TEXT NOT NULL)""")

            self.db.execute("""CREATE TABLE IF NOT EXISTS state(
                uid INTEGER PRIMARY KEY REFERENCES users(uid) ON DELETE CASCADE,
                selection TEXT, pending TEXT, last_update INTEGER, updated INTEGER)""")
            self.db.execute("CREATE TABLE IF NOT EXISTS runtime(pid INTEGER,phase TEXT,stop INTEGER)")
            columns = {r[1] for r in self.db.execute("PRAGMA table_info(config)")}
            if "autostart" not in columns:
                self.db.execute("ALTER TABLE config ADD COLUMN autostart INTEGER NOT NULL DEFAULT 0")
            if "multi" not in columns:
                self.db.execute("ALTER TABLE config ADD COLUMN multi INTEGER NOT NULL DEFAULT 0")
            self.db.execute("""CREATE TABLE IF NOT EXISTS machines(
                uid INTEGER REFERENCES users(uid) ON DELETE CASCADE, machine TEXT NOT NULL,
                selection TEXT, pending TEXT, current INTEGER DEFAULT 0, PRIMARY KEY(uid,machine))""")
            self.db.execute("PRAGMA user_version=2")

    def close(self):
        self.db.close()

    def config(self):
        return self.db.execute("SELECT bot,home,storage FROM config WHERE slot=1").fetchone()

    def users(self):
        return [r[0] for r in self.db.execute("SELECT uid FROM users ORDER BY uid")]

    def multi(self):
        return bool(self.db.execute("SELECT 1 FROM config WHERE multi=1").fetchone())

    def generation(self, uid):
        row = self.db.execute("SELECT generation FROM users WHERE uid=?", (uid,)).fetchone()
        return row[0] if row else None

    def authorize(self, uid, config=None):
        if type(uid) is not int or not 0 < uid < 2**52:
            raise AccessError("Invalid Telegram user ID.")
        with self.db:
            if config:
                # A new setup always requires fresh local approval. Do not inherit old access.
                self.db.execute("DELETE FROM users")
                self.db.execute("""INSERT INTO config(slot,bot,home,storage) VALUES(1,?,?,?)
                    ON CONFLICT(slot) DO UPDATE SET bot=excluded.bot,home=excluded.home,
                    storage=excluded.storage,multi=0""", config)
            self.db.execute("INSERT OR REPLACE INTO users VALUES(?,?)",
                            (uid, secrets.token_hex(16)))

    def revoke(self, uid):
        with self.db:
            return self.db.execute("DELETE FROM users WHERE uid=?", (uid,)).rowcount

    @contextmanager
    def exclusive(self):
        # Advisory OS locks are released even if the poller crashes.
        with (self.path / "poll.lock").open("a+b") as handle:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise AccessError("Stop the bridge or pairing session first (Ctrl+C).") from None
            yield
