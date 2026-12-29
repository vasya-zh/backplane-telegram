"""Small per-grant checkpoints. Never store or replay a prompt."""

import json
import random
import time

from .access import Revoked, check_access


def backoff(attempt):
    return random.uniform(0.7, 1.0) * min(30, 2 ** min(attempt, 5))


class Journal:
    def __init__(self, store, uid, machine="@here"):
        self.store, self.uid = store, uid
        self.machine = machine
        self.generation = store.generation(uid)
        self.selection = {}
        self.pending = None
        self.last = None
        with store.db:
            store.db.execute("INSERT OR IGNORE INTO state(uid) VALUES(?)", (uid,))
        selection, pending, last, updated = store.db.execute(
            "SELECT selection,pending,last_update,updated FROM state WHERE uid=?", (uid,)
        ).fetchone()
        if machine != "@here":
            with store.db:
                store.db.execute("INSERT OR IGNORE INTO machines(uid,machine) VALUES(?,?)", (uid, machine))
            selection, pending = store.db.execute(
                "SELECT selection,pending FROM machines WHERE uid=? AND machine=?", (uid, machine)
            ).fetchone()
        if selection:
            self.selection = json.loads(selection)
        if pending:
            self.pending = json.loads(pending)
        # Telegram may assign a random next ID after a week without updates.
        if updated and time.time() - updated < 7 * 86400:
            self.last = last

    def write(self, columns, *values):
        check_access()
        with self.store.db:
            table = "state" if self.machine == "@here" else "machines"
            target = (self.uid,) if table == "state" else (self.uid, self.machine)
            where = "uid=?" if table == "state" else "uid=? AND machine=?"
            result = self.store.db.execute(
                f"UPDATE {table} SET {columns} WHERE {where} AND EXISTS "
                "(SELECT 1 FROM users WHERE uid=? AND generation=?)",
                (*values, *target, self.uid, self.generation))
            if not result.rowcount:
                raise Revoked()

    def claim(self, number):
        if self.last is not None and number <= self.last:
            return False
        self.write("last_update=?,updated=?", number, int(time.time()))
        self.last = number
        return True

    def select(self, project, thread, defaults):
        value = dict(project=project, thread=thread, defaults=defaults)
        if self.selection != value:
            self.write("selection=?", json.dumps(value))
            self.selection = value

    def save(self):
        self.write("pending=?", json.dumps(self.pending) if self.pending else None)

    def begin(self, thread, client):
        self.pending = dict(thread=thread, client=client, since=int(time.time()), sent=[], sending=None)
        self.save()

    def reserve(self, key):
        if key in self.pending["sent"] or self.pending["sending"] == key:
            return False
        self.pending["sending"] = key
        self.save()
        return True

    def delivered(self):
        self.pending["sent"].append(self.pending["sending"])
        self.pending["sending"] = None
        self.save()

    def finish(self):
        self.pending = None
        self.save()


def history_events(data, client):
    """Stop at another user's message. Never cross into another turn."""
    events = []
    found = False
    for entry in data["entries"]:
        if entry.get("agentOnly") or entry.get("live"):
            continue
        if entry.get("kind") == "user":
            if found:
                events.append(("turn", "idle"))
                return events
            found = client in (entry.get("id"), entry.get("clientId"))
        elif found and entry.get("kind") == "assistant":
            events.append(("assistant", entry))
        elif found and entry.get("kind") == "ask" and isinstance(entry.get("ask"), dict):
            if entry["ask"].get("state") == "open":
                events.append(("ask", entry["ask"]))
    if not found:
        return None
    state = data["thread"].get("state")
    if state in ("idle", "failed"):
        events.append(("turn", state))
    return events
