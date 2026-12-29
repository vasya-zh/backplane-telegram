"""Pick a machine by its Hub key, never by list position or display label."""

from .hub import HubError, rows

HERE = "@here"


class Unavailable(HubError):
    pass


def remote_id(value):
    return isinstance(value, str) and value.count("~") == 1 and all(value.split("~"))


def belongs(meta, machine):
    mark = meta.get("mark")
    if machine == HERE:
        return not mark and isinstance(meta.get("id"), str) and "~" not in meta["id"]
    return (remote_id(meta.get("id")) and isinstance(mark, dict)
            and mark.get("name") == machine and mark.get("away") is False)


def verify(meta, machine):
    if not belongs(meta, machine):
        raise Unavailable("Check the selected machine.")


async def directory(hub):
    result = {HERE: False}
    if "machines" in hub.features:
        data = await hub.call("projects.list", limit=1)
        for chip in rows(data.get("machines", [])):
            name = chip.get("value")
            if not isinstance(name, str) or not name or name == HERE:
                continue
            if (not name.isprintable() or " ".join(name.split()) != name or len(name) > 48 or name in result
                    or name.startswith("@")):
                raise Unavailable("Invalid machine directory.")
            result[name] = chip.get("away") is not False
    return result


async def require_online(hub, machine):
    if machine != HERE and (await directory(hub)).get(machine, True):
        raise Unavailable("Machine offline or unlinked.")


def target(row, machine):
    """Return a creation target only when the link is unambiguous in this merged project."""
    if machine == HERE:
        return row["id"] if "~" not in row["id"] else None
    if belongs(row, machine):
        return row["id"]
    marks = rows(row.get("marks", []))
    if len(marks) == 1 and marks[0].get("name") == machine and marks[0].get("away") is False:
        ids = [opt["value"] for opt in rows(row.get("newOn", []))
               if remote_id(opt.get("value")) and opt.get("away") is False and opt["value"] != row["id"]]
        if len(ids) == 1:
            return ids[0]
    return None


def visible(row, machine):
    if row.get("gone") or row.get("off") or row["id"].startswith("@off:"):
        return False
    if target(row, machine):
        return True
    return machine != HERE and any(mark.get("name") == machine and mark.get("away") is False
                                   for mark in rows(row.get("marks", [])))


async def creation_target(hub, project, machine):
    if machine == HERE:
        if "~" in project:
            raise Unavailable("Invalid project.")
        return project
    await require_online(hub, machine)
    async for row in hub.listing("projects", machine=machine):
        if row["id"] == project and visible(row, machine):
            value = target(row, machine)
            if value:
                return value
            break
    raise Unavailable("No unambiguous destination.")
