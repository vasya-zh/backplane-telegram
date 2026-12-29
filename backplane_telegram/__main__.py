import argparse
import asyncio
import sys
from importlib.metadata import PackageNotFoundError, version

from .access import AccessError
from .diagnostics import recording
from .hub import HubError, session


def display(value):
    return ascii(value) if not isinstance(value, str) else value.encode(
        "unicode_escape").decode("ascii")


async def doctor(hub):
    print("Connected | data/1 | Hub", display(hub.version))
    catalog = await hub.models()
    choices = await hub.choices()
    for provider in choices.get("provider", []):
        print("Provider", display(provider))
        options = await hub.choices(provider=provider)
        print("  Catalog rows", len(catalog.get(provider, [])))
        for action in ("model", "effort"):
            print(" ", action, display(options.get(action, [])))
    async for project in hub.listing("projects"):
        print("Project", display(project.get("title")))
        async for thread in hub.listing("threads", project=project["id"]):
            print("  Thread", *(display(thread.get(key)) for key in
                                ("title", "state", "provider", "model", "effort")))


async def smoke(hub, provider, model):
    hub.require("chats")
    if provider and provider not in (await hub.choices()).get("provider", []):
        raise HubError("Provider unavailable.")
    if model and (not provider or model not in (await hub.choices(provider=provider)).get("model", [])):
        raise HubError("Select an enabled model and its provider.")
    result = await hub.call("thread.create", project="chats", permission="ask", provider=provider,
                            model=model, title="Backplane Telegram smoke test")
    meta = result.get("thread")
    if not isinstance(meta, dict) or not isinstance(meta.get("id"), str) or not meta["id"]:
        raise HubError("Cannot identify new chat.")
    thread = meta["id"]
    saved = (await hub.history(thread, limit=1))["thread"]
    if saved.get("project") != "chats" or saved.get("runtime") != "approval-required":
        raise HubError("Could not verify Quick Chat permissions.")
    if provider and saved.get("provider") != provider:
        raise HubError("Provider mismatch.")
    if model and saved.get("model") != model:
        raise HubError("Model mismatch.")
    print("Quick Chat created with approvals |", display(saved.get("provider")))
    sub = (await hub.call("subscribe", topic="thread", thread=thread)).get("sub")
    if type(sub) is not int:
        raise HubError("Invalid subscription.")
    await hub.send(thread, "Do not use tools or access files. Reply only with BRIDGE_OK.")
    matched = False
    async with asyncio.timeout(120):
        async for kind, value in hub.events(thread, sub):
            if kind == "assistant":
                matched |= value["text"].strip() == "BRIDGE_OK"
            elif kind == "ask":
                raise HubError("Approval requested. Review in Backplane.")
            elif kind == "turn":
                print("Turn", display(value))
                if value == "failed":
                    raise HubError("Agent failed. Inspect the Quick Chat.")
                if value == "idle":
                    if not matched:
                        raise HubError("Unexpected reply. Inspect the Quick Chat.")
                    print("Assistant replied BRIDGE_OK")
                    return


async def run(args):
    if args.command != "smoke":
        from .setup import command
        return await command(args, doctor)
    async with session(args.home) as hub:
        await smoke(hub, args.provider, args.model)


def main():
    parser = argparse.ArgumentParser(description="Personal Telegram bridge for Backplane")
    try:
        build = version("backplane-telegram")
    except PackageNotFoundError:
        build = "source checkout"
    parser.add_argument("--version", action="version", version=f"backplane-telegram {build}")
    parser.add_argument("--home", help="Trusted local Backplane home")
    debug_help = "Write daily redacted JSONL diagnostics locally"
    parser.add_argument("--debug-log", action="store_true", help=debug_help)
    commands = parser.add_subparsers(dest="command")
    setup = commands.add_parser("setup", help="Configure a personal bot and confirm the owner locally")
    profile = setup.add_mutually_exclusive_group()
    profile.add_argument("--profile", action="store_true", help="Fill empty bot profile fields without pairing")
    profile.add_argument("--restore-avatar", action="store_true", help="Replace the bot photo with the Backplane icon")
    commands.add_parser("pair", help="Add an authorized user in a local pairing session")
    commands.add_parser("users", help="List authorized numeric Telegram IDs")
    remove = commands.add_parser("revoke", help="Revoke an authorized Telegram ID immediately")
    remove.add_argument("user_id", type=int)
    start = commands.add_parser("start", help="Configure on first launch, then run in this terminal")
    start.add_argument("--debug-log", action="store_true", default=argparse.SUPPRESS, help=debug_help)
    start.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    commands.add_parser("stop", help="Stop the local bridge without interrupting agents")
    commands.add_parser("status", help="Check the local process and pending deliveries")
    machines = commands.add_parser("machines", help="Allow paired users to access linked Backplane machines")
    machines.add_argument("action", choices=("enable", "disable", "status"), nargs="?", default="status")
    commands.add_parser("reset", help="Clear local bridge configuration after confirmation")
    job = commands.add_parser("autostart", help="Manage the per-user login job")
    job.add_argument("--debug-log", action="store_true", default=argparse.SUPPRESS,
                     help="Add diagnostic logging to the login job")
    job.add_argument("action", choices=("enable", "disable", "status"), nargs="?", default="status")
    commands.add_parser("doctor", help="Read Hub catalog, projects and thread metadata")
    test = commands.add_parser("smoke", help="Create one Quick Chat and send one test prompt (may incur costs)")
    test.add_argument("--provider", default="", help="Enabled provider ID from doctor")
    test.add_argument("--model", default="", help="Explicit model ID for this provider")
    try:
        args = parser.parse_args()
        args.command = args.command or "start"
        if args.debug_log and not (args.command == "start" or
                                   (args.command == "autostart" and args.action == "enable")):
            parser.error("--debug-log applies to start or autostart enable")
        with recording(args.debug_log and args.command == "start"):
            asyncio.run(run(args))
    except (HubError, AccessError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
