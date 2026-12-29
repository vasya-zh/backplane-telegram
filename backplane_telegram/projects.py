"""Create an empty local project through the same composer command as Backplane."""

import os
import re
from pathlib import Path

from .hub import HubError


def project_root():
    home = Path.home()
    github = home / "Documents" / "GitHub"
    return github if github.is_dir() else home / "Backplane Projects"


def destination(name):
    if (not isinstance(name, str) or not re.fullmatch(r"[\w][\w .-]{0,63}", name)
            or name.endswith((".", " ")) or ".." in name
            or re.fullmatch(r"(?i:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])", name.split(".")[0].strip())):
        return None
    path = project_root() / name
    if (path.parent.resolve() != path.parent or not path.as_posix().isprintable()
            or '"' in path.as_posix() or os.path.lexists(path)):
        return None
    return path


async def make_project(hub, context, path):
    hub.require("commands")
    hub.require("picker")
    if not context:
        # composer.run requires a known thread even with no message to post.
        hub.require("chats")
        result = await hub.call("thread.create", project="chats", permission="ask")
        thread = result.get("thread")
        context = thread.get("id") if isinstance(thread, dict) else None
    if not isinstance(context, str) or not context or "~" in context:
        raise HubError("Invalid local context.")
    if destination(path.name) != path:
        raise HubError("Project destination changed.")
    result = await hub.call("composer.run", thread=context, text=f'/project "{path.as_posix()}"')
    thread = result.get("thread")
    if (result.get("kind") != "made" or result.get("note")
            or not isinstance(thread, str) or not thread or "~" in thread or thread == context):
        raise HubError("Uncertain project creation.")
    meta = (await hub.history(thread, limit=1))["thread"]
    project = meta.get("project")
    if (not isinstance(project, str) or not project or "~" in project or project == "chats"
            or meta.get("archived") or meta.get("state") != "idle" or meta.get("waiting")):
        raise HubError("Unexpected project thread.")
    async for item in hub.listing("projects", machine="@here"):
        if item["id"] == project:
            root = item.get("root")
            if (not item.get("gone") and isinstance(root, str) and Path(root) == path
                    and path.is_dir() and path.resolve() == path):
                break
            raise HubError("Unexpected project directory.")
    else:
        raise HubError("New project not listed.")
    if meta.get("runtime") != "approval-required":
        await hub.call("thread.pick", thread=thread, action="runtime", value="approval-required")
        meta = (await hub.history(thread, limit=1))["thread"]
        if meta.get("runtime") != "approval-required" or meta.get("project") != project:
            raise HubError("Check new project permissions.")
    return meta
