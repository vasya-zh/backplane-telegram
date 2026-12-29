"""One private Telegram conversation. Button data contains only a random handle."""

import asyncio
import secrets
import time
from dataclasses import dataclass

from telegram import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup

from .access import check_access
from .diagnostics import event
from .hub import HubError, ready, rows, session
from .projects import destination, make_project
from .machines import HERE, belongs, creation_target, directory, remote_id, require_online, verify, visible

PAGE = 6
FIELDS = ("provider", "model", "effort", "runtime")
DECISIONS = ("review", "answer", "reopen")
COMMANDS = {"agent": "provider", "model": "model", "effort": "effort", "permissions": "runtime"}
SETTINGS = [[("Agent", "agent"), ("Model", "model")],
            [("Reasoning", "effort"), ("Permissions", "permissions")],
            [("Home", "start")]]


def label(value):
    return " ".join(str(value or "Default").split())[:64]


def mascot_label(info):
    name = info.get("name") if info else None
    return "🐈 " + (label(name)[:62] if isinstance(name, str) and name.strip() else "Mascot")


def main_menu(mascot, bridge):
    menu = [[("Projects", "projects"), ("Threads", "threads")],
            [("New chat", "new"), ("Settings", "settings")],
            [("Status", "status"), ("Stop task", "stop")]]
    if bridge.machine == HERE:
        menu.insert(1, [("New project", "newproject"), (mascot, "mascot")])
    elif mascot != mascot_label(None):
        menu.insert(1, [(mascot, "mascot")])
    menu.append([("🖥 Machines", "machines")])
    return menu


def page(items, number, back):
    start = number * PAGE
    result = [[item] for item in items[start:start + PAGE]]
    nav = []
    if number:
        nav.append(("‹ Previous", *back, number - 1))
    if start + PAGE < len(items):
        nav.append(("Next ›", *back, number + 1))
    return result + ([nav] if nav else [])


def config(meta):
    return tuple(meta.get(key) for key in FIELDS)


def status(meta, project):
    title = label(project) if meta.get("project") == "" else f"{label(project)} / {label(meta.get('title'))}"
    return (f"Backplane · {label(meta.get('state'))}\n"
            f"{title}\n"
            f"Agent · {label(meta.get('provider'))}\nModel · {label(meta.get('model'))}\n"
            f"Reasoning · {label(meta.get('effort'))}\n"
            f"Permissions · {label(meta.get('runtime') or 'Hub default — check locally')}")


def choice_text(choice):
    description = choice.get("description")
    return choice["label"] + (f" — {description}" if description else "")


def question_text(ask):
    details = [choice_text(c) for c in ask["options"] if c.get("description")]
    return ask["question"] + ("\n\n" + "\n".join(details) if details else "")


def approval_options(ask):
    if (ask.get("kind") not in ("approval", "input") or ask.get("state") != "open"
            or not isinstance(ask.get("id"), str) or not ask["id"]
            or not isinstance(ask.get("question"), str) or not ask["question"].strip()
            or len(ask["question"]) > 1700 or "proposal" in ask):
        return []
    choices = rows(ask.get("options", []))
    if ask["kind"] == "input":
        if ask.get("multi") or not 1 <= len(choices) <= 10:
            return []
        ids, labels = set(), set()
        for choice in choices:
            key, title = choice.get("id"), choice.get("label")
            if (not isinstance(key, str) or not key or key == "session" or key in ids
                    or not isinstance(title, str) or not title.strip() or len(title) > 64
                    or label(title) in labels or not isinstance(choice.get("description", ""), str)):
                return []
            ids.add(key)
            labels.add(label(title))
        # Reserve space for the heading, machine name and confirmation prompt.
        if len(question_text(ask).encode("utf-16-le")) // 2 > 3750:
            return []
        return [(v["label"], "review", ask, v["id"]) for v in choices]
    return [(v["label"], "answer", ask, v["id"]) for v in choices
            if v.get("id") in ("accept", "decline") and isinstance(v.get("label"), str)
            and v["label"] and len(v["label"]) < 48]


@dataclass
class Button:
    message: int
    expires: float
    project: str | None
    thread: str | None
    action: tuple


class Controls:
    NAME_PROMPT = "New project · Reply with a folder name"

    def __init__(self, bridge):
        self.b = bridge
        self.buttons = {}
        self.names = {"chats": "Quick chats", "": mascot_label(None)}
        self.prompt = None
        self.defaults = {}
        self.answered = set()
        self.notified = {}

    def busy(self):
        return self.b.active is not None and not self.b.active.done()

    async def show(self, text, layout, *, approval=False, expires=None):
        b = self.b
        text = b.prefix + text
        actions = {}
        keyboard = []
        for row in layout:
            buttons = []
            for title, *action in row:
                key = secrets.token_urlsafe(16)
                actions[key] = tuple(action)
                buttons.append(InlineKeyboardButton(label(title), callback_data=key))
            keyboard.append(buttons)
        if isinstance(b.bot.token, str) and b.bot.token in text + str(keyboard):
            return await b.reply("Sensitive menu withheld.")
        project, thread = b.project, b.thread
        check_access()
        sent = await b.bot.send_message(chat_id=b.owner, text=text,
                                        reply_markup=InlineKeyboardMarkup(keyboard),
                                        disable_web_page_preview=True)
        event("menu.sent", thread=thread, buttons=len(actions))
        now = time.monotonic()
        # Regular navigation must not invalidate an outstanding approval.
        for key, old in list(self.buttons.items()):
            if old.expires <= now or (not approval and old.action[0] not in DECISIONS):
                del self.buttons[key]
        for key, action in actions.items():
            self.buttons[key] = Button(sent.message_id, expires or now + (120 if approval else 300),
                                       project, thread, action)
        while len(self.buttons) > 96:
            del self.buttons[next(iter(self.buttons))]

    async def approval(self, ask, *, refresh=True):
        key = ask.get("id")
        if isinstance(key, str) and key in self.answered:
            return True
        if not isinstance(key, str) or not key:
            await self.b.reply("Approval or input required. Continue in Backplane.")
            return False
        if not refresh and self.notified.get(key) == ask:
            return True
        options = approval_options(ask)
        if self.b.machine == HERE and "~" in key:
            options = []
        if self.b.machine != HERE and (not remote_id(key) or key.split("~")[0] != self.b.thread.split("~")[0]):
            options = []
        event("ask.open", ask=key, kind=ask.get("kind"), thread=self.b.thread,
              options=len(options), supported=bool(options), refresh=refresh)
        if self.b.fleet and self.b.fleet.current != self.b.machine:
            await self.b.reply("Input required. Switch with /machines and open /status.")
        elif not options or self.b.project is None:
            question = ask.get("question")
            detail = question[:3200] if isinstance(question, str) else ""
            await self.b.reply("Backplane needs your input. Continue on the computer.\n\n" + detail)
        else:
            for handle, old in list(self.buttons.items()):
                if old.action[0] in DECISIONS and old.action[1].get("id") == key:
                    del self.buttons[handle]
            heading = "The agent asks" if ask["kind"] == "input" else "Approval required"
            body = question_text(ask) if ask["kind"] == "input" else ask["question"]
            await self.show(f"Backplane · {heading} (2 min)\n\n" + body,
                            [[item] for item in options], approval=True)
        self.notified[key] = ask
        while len(self.notified) > 64:
            del self.notified[next(iter(self.notified))]
        return bool(options and self.b.project is not None)

    async def pending(self, history, *, refresh=True):
        meta = history["thread"]
        if (meta.get("id"), meta.get("project")) != (self.b.thread, self.b.project):
            return
        found = False
        for e in history["entries"]:
            ask = e.get("ask")
            if e.get("kind") == "ask" and isinstance(ask, dict) and ask.get("state") == "open":
                found = True
                await self.approval(ask, refresh=refresh)
        if refresh and not found and (meta.get("state") == "asking" or meta.get("waiting")):
            await self.b.reply("Waiting for your input. No question returned by Hub. Check Backplane.")

    async def check_pending(self):
        b = self.b
        if not b.thread or b.routing or self.busy():
            return
        async with session(b.home) as hub:
            data = await hub.history(b.thread, limit=1)
            verify(data["thread"], b.machine)
        if not b.routing and not self.busy():
            await self.pending(data, refresh=False)

    async def click(self, query):
        check_access()
        msg, b = query.message, self.b
        if (not msg or not query.from_user or query.from_user.is_bot or query.from_user.id != b.owner
                or msg.chat.type != "private" or msg.chat.id != b.owner
                or not getattr(msg, "from_user", None) or msg.from_user.id != b.bot.id
                or not isinstance(query.data, str)):
            return
        button = self.buttons.get(query.data)
        if (not button or button.message != msg.message_id or time.monotonic() >= button.expires
                or (button.project, button.thread) != (b.project, b.thread)):
            event("callback.expired", thread=b.thread)
            return await query.answer("Expired. Open /start or /status.")
        for key, item in list(self.buttons.items()):
            if item.message == button.message:
                del self.buttons[key]
        event("callback.accepted", action=button.action[0], thread=b.thread)
        await query.answer()
        await self.run(*button.action, expires=button.expires)

    async def run(self, action, *args, expires=None):
        b = self.b
        if action not in DECISIONS:
            self.prompt = None
        event("menu.action", action=action, thread=b.thread)
        if action in ("start", "help"):
            try:
                async with asyncio.timeout(2), session(b.home) as hub:
                    self.names[""] = mascot_label(await hub.mascot_info(b.machine))
            except (HubError, TimeoutError):
                pass  # The menu should still work when the Hub is offline.
            heading = ("Backplane · Text and images\n/projects /project /mascot" if b.machine == HERE
                       else "Linked machine · Text only\n/machines /projects")
            return await self.show(heading + " /threads /new /settings\n"
                                   "/agent /model /effort /permissions\n/status /stop /queue /cancel /help",
                                   main_menu(self.names[""], b))
        if action in ("machines", "switch"):
            if not b.fleet:
                return await b.reply("Local mode. To allow all paired users access to linked machines, "
                                     "stop the bridge and run backplane-telegram machines enable locally.")
            async with session(b.home) as hub:
                if action == "switch":
                    return await b.fleet.switch(hub, args[0])
                items = []
                for name, away in (await directory(hub)).items():
                    title = "Local" if name == HERE else "Linked · " + name
                    other = b.fleet.items.get(name)
                    icon = "⚫" if away else "🟢"
                    if name == b.machine:
                        icon += " ✓"
                    if other and other.controls.busy():
                        icon += " ⏳"
                    items.append((f"{icon} {title}", "switch", name))
                return await self.show("Machines · select where to work\n"
                                       "Link trusted computers in Backplane → Settings → Machines.",
                                       page(items, args[0] if args else 0, ("machines",)) + [[("Home", "start")]])
        if b.machine != HERE and action in ("newproject", "makeproject"):
            return await b.reply("This action requires the local Hub. Switch with /machines.")
        changing = action in COMMANDS or action in ("pick", "confirm")
        locked = self.busy() or (changing and b.thread in b.inflight)
        if locked and action not in ("stop", "status", "settings", *DECISIONS):
            return await b.reply("Busy. Use /status or /stop before making changes.")
        if action == "newproject":
            return await self.project_menu(args[0] if args else None)
        async with session(b.home) as hub:
            await require_online(hub, b.machine)
            if action == "makeproject":
                path, context = args
                if destination(path.name) != path:
                    return await b.reply("Folder unavailable. Choose a new name with /project.")
                if expires is None or time.monotonic() >= expires:
                    return await b.reply("Confirmation expired. Use /project.")
                meta = await make_project(hub, context, path)
                self.names[meta["project"]] = path.name
                b.project, b.thread = meta["project"], meta["id"]
                self.buttons.clear()
                self.notified.clear()
                await b.reply("Project created · " + path.name + "\nSend your first task or choose /agent.")
                return await self.summary(meta)
            if action == "mascot":
                info = await hub.mascot_info(b.machine)
                if not info:
                    return await b.reply("No main mascot on this machine. Check Backplane or /machines.")
                thread = info["thread"]
                history = await hub.history(thread, limit=1)
                meta = history["thread"]
                verify(meta, b.machine)
                if meta.get("project") != "" or meta.get("archived"):
                    return await b.reply("Mascot chat unavailable. Check Backplane.")
                b.project, b.thread = "", thread
                self.buttons.clear()
                self.notified.clear()
                self.names[""] = mascot_label(info)
                hint = "Use /project for a new empty project. " if b.machine == HERE else ""
                await self.show(self.names[""] +
                                "\nYour next messages go to the shared mascot chat. "
                                + hint + "Switch back with /projects.", main_menu(self.names[""], b))
                return await self.pending(history)
            if action in ("projects", "threads", "new"):
                return await self.browse(hub, action, *args)
            if action == "project":
                return await self.browse(hub, "threads", args[0])
            if action == "select":
                project, thread = args
                history = await hub.history(thread, limit=1)
                meta = history["thread"]
                verify(meta, b.machine)
                if meta.get("project") != project or meta.get("archived"):
                    return await b.reply("Thread moved or archived. Refresh /projects.")
                b.project, b.thread = project, thread
                self.buttons.clear()
                self.notified.clear()
                await self.summary(meta)
                return await self.pending(history)
            if action == "draft":
                return await self.draft(hub, *args)
            if action == "create":
                return await self.create(hub, *args)
            if not b.thread:
                return await self.browse(hub, "projects")
            history = await hub.history(b.thread, limit=40 if action in ("answer", "status") else 1)
            meta = history["thread"]
            verify(meta, b.machine)
            if meta.get("project") != b.project:
                return await b.reply("Conversation changed. Refresh /projects.")
            state = meta.get("state")
            if action in DECISIONS:
                ask, option = args
                pending = [e.get("ask") for e in history["entries"] if e.get("kind") == "ask"]
                if (expires is None or time.monotonic() >= expires or ask not in pending
                        or ask["id"] in self.answered
                        or option not in [row[-1] for row in approval_options(ask)]):
                    event("ask.stale", ask=ask["id"], thread=b.thread)
                    return await b.reply("Approval expired or changed. Check /status.")
                if action == "reopen":
                    return await self.approval(ask)
                if action == "review":
                    title = next(choice_text(c) for c in ask["options"] if c["id"] == option)
                    return await self.show(f"Confirm your choice\n\n{ask['question']}\n\n→ {title}",
                                           [[("Confirm choice", "answer", ask, option)],
                                            [("Back to options", "reopen", ask, option)]],
                                           approval=True, expires=expires)
                if len(self.answered) >= 512:
                    return await b.reply("Decision history full. Continue in Backplane.")
                self.answered.add(ask["id"])
                await hub.call("ask.answer", ask=ask["id"], answer=option)
                event("ask.answered", ask=ask["id"], thread=b.thread)
                return await b.reply("Decision sent.")
            if action in ("status", "settings"):
                if b.project == "":
                    info = await hub.mascot_info(b.machine)
                    if not info or info["thread"] != b.thread:
                        return await b.reply("Mascot changed. Reopen /mascot.")
                    self.names[""] = mascot_label(info)
                await self.summary(meta)
                return await self.pending(history)
            if action == "stop":
                if state not in ("working", "asking"):
                    return await b.reply("No running task in this thread.")
                await hub.call("turn.interrupt", thread=b.thread)
                return await b.reply("Stop requested. Queued prompts will still run. Use /cancel to clear them."
                                     if b.queue else "Stop requested. Check /status.")
            if not ready(meta):
                await b.reply("Thread busy. Settings unchanged.")
                return await self.pending(history)
            if action in COMMANDS:
                return await self.picker(hub, meta, COMMANDS[action], *args)
            if action in ("pick", "confirm"):
                return await self.change(hub, meta, action, *args)
            await b.reply("Use /start.")

    def consume_prompt(self, message):
        prompt = self.prompt
        self.prompt = None
        return bool(prompt and prompt[:3] == (message, self.b.project, self.b.thread)
                    and time.monotonic() < prompt[3])

    async def project_menu(self, name):
        b = self.b
        if not name:
            check_access()
            sent = await b.bot.send_message(
                chat_id=b.owner, text=self.NAME_PROMPT + " (5 min).\n"
                "Example · Sensor Board\nOr send /project Sensor Board",
                reply_markup=ForceReply(input_field_placeholder="Sensor Board"))
            self.prompt = (sent.message_id, b.project, b.thread, time.monotonic() + 300)
            for key, old in list(self.buttons.items()):
                if old.action[0] not in DECISIONS:
                    del self.buttons[key]
            return
        path = destination(name)
        if path is None:
            return await b.reply("Use /project with a new folder name (1–64 characters). "
                                 "Use letters, numbers, spaces, dots, _ or -. No paths or existing folders.")
        context = b.thread
        extra = ""
        if not context:
            async with session(b.home) as hub:
                context = await hub.mascot() if "bots" in hub.features else None
            if not context:
                extra = "\nBackplane also needs an empty Quick Chat."
        folder = "~/Documents/GitHub" if path.parent.name == "GitHub" else "~/Backplane Projects"
        return await self.show(f"Create an empty local project?\n{folder}/{name}\n"
                               "First chat · approval required. No task will be sent." + extra,
                               [[("Create project", "makeproject", path, context), ("Cancel", "start")]])

    async def summary(self, meta):
        project = self.b.project
        if meta.get("provider") and meta.get("model") is not None:
            self.defaults = {k: meta[k] for k in FIELDS[:3] if isinstance(meta.get(k), str)
                             and (k != "effort" or meta[k])}
        await self.show(status(meta, self.names.get(project, project)) + f"\nQueued · {len(self.b.queue)}", SETTINGS)

    async def browse(self, hub, kind, project=None, number=0):
        project = project or self.b.project
        if kind in ("projects", "new") or not project:
            kind = "new" if kind == "new" else "projects"
            items = []
            if self.b.machine == HERE and "chats" in hub.features:
                items.append(("Quick chats", "chats"))
            async for p in hub.listing("projects", machine=self.b.machine):
                if visible(p, self.b.machine) and p["id"] != "chats":
                    items.append((label(p.get("title")), p["id"]))
            self.names = {"": self.names[""], **{value: name for name, value in items}}
            options = [(name, "draft", value, {}) if kind == "new" else (name, "project", value)
                       for name, value in items]
            return await self.show("New chat · Project" if kind == "new" else "Projects",
                                   page(options, number, (kind, None)) + [[("Home", "start")]])
        items = []
        async for t in hub.listing("threads", project=project, machine=self.b.machine):
            if belongs(t, self.b.machine) and t.get("project") == project:
                items.append((label(t.get("title")), "select", project, t["id"]))
        await self.show("Threads · " + self.names.get(project, project),
                        page(items, number, ("threads", project)) +
                        [[("New here", "draft", project, {}), ("Projects", "projects")]])

    async def picker(self, hub, meta, field, number=0):
        choices = await hub.choices(thread=self.b.thread)
        options = [(("✓ " if value == meta.get(field) else "") + label(value),
                    "pick", field, value, config(meta)) for value in choices.get(field, [])
                   if field != "runtime" or value == "approval-required"]
        command = next(k for k, v in COMMANDS.items() if v == field)
        text = f"{field.title()} · {label(meta.get(field))}"
        if field == "runtime":
            text += "\nOnly stricter approval settings are available remotely."
        if not options:
            text += "\nUnavailable for this thread."
        await self.show(text, page(options, number, (command,)) + [[("Settings", "settings")]])

    async def change(self, hub, meta, action, field, value, previous):
        b = self.b
        options = await hub.choices(thread=b.thread)
        if (previous != config(meta) or value not in options.get(field, [])
                or field not in FIELDS or (field == "runtime" and value != "approval-required")):
            return await b.reply("Settings changed or unavailable. Refresh /settings.")
        if meta.get(field) == value:
            return await self.summary(meta)
        if field == "provider" and action != "confirm":
            return await self.show(f"Hand this thread to {label(value)}? The Hub may reset model "
                                   "and reasoning. Use /new for a separate context.",
                                   [[("Switch agent", "confirm", field, value, previous)],
                                    [("Cancel", "settings")]])
        await hub.call("thread.pick", thread=b.thread, action=field, value=value)
        current = (await hub.history(b.thread, limit=1))["thread"]
        verify(current, b.machine)
        if current.get(field) != value:
            await b.reply("The Hub returned a different setting. Review before sending.")
        await self.summary(current)

    async def draft(self, hub, project, selected, number=0):
        target = await creation_target(hub, project, self.b.machine)
        route = {"on": target.split("~")[0]} if self.b.machine != HERE else {}
        choices = await hub.choices(**route, **selected)
        for field in ("provider", "model", "effort"):
            values = choices.get(field, [])
            if field in selected:
                if selected[field] not in values:
                    return await self.b.reply("Selection unavailable. Restart /new.")
                continue
            if field == "effort" and not values:
                break
            if not values:
                if route:
                    return await self.show(
                        f"New chat · {self.names.get(project, project)}\nNo available choices. "
                        "Create an empty chat with this machine's defaults and approvals required?",
                        [[("Use machine defaults", "create", project, {}), ("Cancel", "start")]])
                return await self.b.reply("No available choices. Check Backplane.")
            preferred = self.defaults.get(field) if all(self.defaults.get(k) == v for k, v in selected.items()) else None
            options = [(("★ " if value == preferred else "") + label(value),
                        "draft", project, {**selected, field: value}) for value in values]
            layout = page(options, number, ("draft", project, selected))
            if not selected and self.defaults and self.defaults["provider"] in values:
                layout.append([("Review previous settings", "draft", project, self.defaults)])
            return await self.show(f"New chat · {field}", layout + [[("Cancel", "start")]])
        summary = " · ".join(label(v) for v in selected.values())
        await self.show(f"New chat · {self.names.get(project, project)}\n{summary}\nApproval required",
                        [[("Create", "create", project, selected), ("Cancel", "start")]])

    async def create(self, hub, project, selected):
        use_defaults = self.b.machine != HERE and selected == {}
        if not project or (not use_defaults and (not selected.get("provider") or "model" not in selected)):
            raise HubError("Invalid selection.")
        target = await creation_target(hub, project, self.b.machine)
        route = {"on": target.split("~")[0]} if self.b.machine != HERE else {}
        # Validate each level against its parent. Picker can echo a stale supplied model.
        parent = {}
        for field, value in selected.items():
            if field not in FIELDS[:3] or value not in (await hub.choices(**route, **parent)).get(field, []):
                return await self.b.reply("Selection unavailable. Restart /new.")
            parent[field] = value
        result = await hub.call("thread.create", project=target, permission="ask", **selected)
        thread = result.get("thread")
        if not isinstance(thread, dict) or not thread.get("id"):
            raise HubError("Uncertain creation.")
        verify(thread, self.b.machine)
        if route and thread["id"].split("~")[0] != route["on"]:
            raise HubError("Unexpected linked thread.")
        for attempt in range(6):
            try:
                meta = (await hub.history(thread["id"], limit=1))["thread"]
                verify(meta, self.b.machine)
                if not route or meta.get("runtime") == "approval-required":
                    break
            except HubError:
                if not route or attempt == 5:
                    raise
            await asyncio.sleep(1)
        if (meta.get("project") != project or meta.get("runtime") != "approval-required"
                or any(v and meta.get(k) != v for k, v in selected.items())):
            return await self.b.reply("Chat created with unexpected settings. Previous selection "
                                      "retained. Inspect it in Backplane.")
        self.b.project, self.b.thread = project, thread["id"]
        self.defaults = selected.copy()
        self.buttons.clear()
        await self.summary(meta)
