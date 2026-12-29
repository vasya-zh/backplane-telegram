"""Run explicitly against a local Hub binary. No existing Hub, bot or agent credentials needed."""

import asyncio
import json
import os
import socket
import subprocess
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backplane_telegram.bridge import Bridge
from backplane_telegram.hub import HubError, session
from test_controls import callback


@asynccontextmanager
async def isolated_hub(root, home):
    executable = Path(os.environ["BRIDGE_TEST_HUB"]).resolve(strict=True)
    env = {key: os.environ[key] for key in ("SystemRoot",) if key in os.environ}
    env.update({key: str(root) for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                                          "TEMP", "TMP", "XDG_DATA_HOME", "XDG_CONFIG_HOME")})
    env["PATH"] = str(Path(env["SystemRoot"]) / "System32") if os.name == "nt" else "/usr/bin:/bin"
    env.update(BACKPLANE_HOME=str(home), BACKPLANE_AGENTS=str(root / "agents"), BACKPLANE_NO_UPDATE="1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [executable, "--home", home, "--host", "127.0.0.1", "--port", str(port),
         "--no-tailscale", "--headless", "--no-tray", "--foreground"],
        env=env, cwd=root, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Test Hub exited during startup")
            try:
                async with session(home) as hub:
                    print("Disposable Hub", hub.version)
                break
            except HubError:
                await asyncio.sleep(.15)
        else:
            raise TimeoutError("Test Hub failed to start")
        yield
    finally:
        if process.poll() is None:
            process.terminate()
        await asyncio.to_thread(process.wait, 10)


@unittest.skipUnless(os.getenv("BRIDGE_TEST_HUB"), "Requires an explicit disposable Hub binary")
class DisposableHub(unittest.IsolatedAsyncioTestCase):
    async def test_closed_snapshot_and_restart(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, project = root / "hub", root / "board"
        for folder in (home, project, root / "agents"):
            folder.mkdir()
        keep = "Keep this turn's changes"
        events = [
            {"$": "ProjectCreated", "id": "p", "root": str(project), "title": "Board", "at": 1},
            {"$": "ThreadCreated", "id": "t", "project": "p", "title": "Guard", "at": 2},
            {"$": "AskOpened", "thread": "t", "id": "q1", "kind": "input",
             "tool": "snapshot_restore", "detail": "This turn removed a large part of the design. " * 18,
             "options": "Restore to before this turn\n" + keep, "at": 3},
        ]
        (home / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        bot = AsyncMock()
        bot.token, bot.id = "test-token", 88
        bot.send_message.return_value.message_id = 5
        bridge = Bridge(bot, 42, home, "t", "p")
        controls = bridge.controls

        # On startup the Hub closes abandoned asks. Never offer stale restore actions.
        async with isolated_hub(root, home):
            await controls.check_pending()
            bot.send_message.assert_not_called()
            self.assertFalse(controls.buttons)
            async with session(home) as hub:
                history = await hub.history("t")
                self.assertFalse(any(e.get("ask", {}).get("state") == "open" for e in history["entries"]))
        with self.assertRaises(HubError):
            await controls.check_pending()
        async with isolated_hub(root, home):
            with patch("backplane_telegram.projects.project_root", return_value=root):
                await controls.run("newproject", "QA Board")
                create = next(k for k, item in controls.buttons.items() if item.action[0] == "makeproject")
                await controls.click(callback(create))
            self.assertTrue((root / "QA Board").is_dir())
            self.assertNotEqual(bridge.thread, "t")
            async with session(home) as hub:
                meta = (await hub.history(bridge.thread))["thread"]
                self.assertEqual(meta["runtime"], "approval-required")
                self.assertEqual(meta["project"], bridge.project)
