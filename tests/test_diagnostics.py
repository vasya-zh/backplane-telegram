import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backplane_telegram import autostart, diagnostics as log
from backplane_telegram.bridge import Bridge
from test_bridge import incoming, conversation, event, turn


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "logs"
        self.enterContext(patch.object(log, "data_dir", return_value=self.root))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.clock = self.enterContext(patch.object(log, "now"))
        self.clock.return_value = datetime(2026, 12, 27, 23, 59, tzinfo=timezone.utc)

    def read(self):
        lines = (self.folder / "bridge-2026-12-27.jsonl").read_text().splitlines()
        return [json.loads(line) for line in lines]

    def test_default_no_folder(self):
        with log.recording(False), log.trace():
            log.event("test")
        self.assertFalse(self.folder.exists())

    def test_rotation_retention_append(self):
        with log.recording(True):
            log.event("first")
        expired = self.folder / "bridge-2026-12-13.jsonl"
        other = self.folder / "other.jsonl"
        keep = self.folder / "bridge-2026-12-14.jsonl"
        for path in (expired, other, keep):
            path.touch()
        with log.recording(True):
            self.assertFalse(expired.exists())
            self.assertTrue(keep.exists())
            self.assertTrue(other.exists())
            log.event("second")
            self.clock.return_value = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
            log.event("new_day")
        self.assertFalse(keep.exists())
        self.assertTrue(other.exists())
        self.assertEqual([r["event"] for r in self.read()],
                         ["bridge.start", "first", "bridge.stop", "bridge.start", "second"])
        self.assertIn("new_day", (self.folder / "bridge-2026-12-28.jsonl").read_text())

    def test_no_raw_data_or_exception_messages(self):
        secret = "sensitive-private-value"
        with log.recording(True), log.trace():
            log.event("test", error=RuntimeError(secret), token=secret, raw=secret, thread=secret,
                      action=secret, actor=123456789012, state=secret, method=secret, ask=secret)
            log.event("again", thread=secret)
        rows = self.read()
        self.assertNotIn(secret, str(rows))
        self.assertNotIn("123456789012", str(rows))
        self.assertEqual(rows[1]["error"], "RuntimeError")
        self.assertEqual(rows[1]["thread"], rows[2]["thread"])
        self.assertEqual(rows[1]["trace"], rows[2]["trace"])

    def test_limits(self):
        with log.recording(True):
            for _ in range(10):
                log.event("heartbeat", interval=60)
            with patch.object(log, "MAX_BYTES", 1):
                log.event("overflow")
        self.assertEqual([r["event"] for r in self.read()], ["bridge.start", "heartbeat", "bridge.stop"])

    def test_job_flag_not_sticky(self):
        with patch.object(autostart.sys, "platform", "win32"), patch.object(
                autostart, "windows", return_value="") as windows, patch.object(autostart, "execute"):
            autostart.manage("enable", debug=True)
            self.assertIn("--debug-log", windows.call_args.args[1])
            autostart.manage("enable")
            self.assertNotIn("--debug-log", windows.call_args.args[1])
        self.assertFalse(self.folder.exists())

    async def test_real_flow_has_one_trace(self):
        bot = AsyncMock()
        bot.token = "private-token"
        bridge = Bridge(bot, 42, None, "a", "project-name")
        bridge.started -= 3
        hub = conversation(event("user", id="prompt"), turn("working"),
                           event("assistant", id="msg", text="private-reply"), turn("idle"))
        with log.recording(True), patch("backplane_telegram.bridge.session") as session:
            session.return_value.__aenter__.return_value = hub
            with log.trace():
                await bridge.accept(incoming(text="private-prompt"))
            await bridge.active
        rows = self.read()
        for value in ("private-prompt", "private-reply", "private-token", "project-name"):
            self.assertNotIn(value, str(rows))
        flow = [r for r in rows if r["event"] not in ("bridge.start", "bridge.stop")]
        self.assertEqual(len({r["trace"] for r in flow}), 1)
        self.assertIn("hub.assistant", [r["event"] for r in flow])
        self.assertIn("telegram.sent", [r["event"] for r in flow])
        self.assertIn("message.send", [r.get("method") for r in flow])

    async def test_pending_question_no_content(self):
        bridge = Bridge(AsyncMock(), 42, None, "a", "p")
        ask = dict(id="secret-id", kind="input", state="open", question="private-path",
                   options=[dict(id="private-option", label="private-label")])
        with log.recording(True):
            await bridge.controls.approval(ask)
        rows = self.read()
        self.assertTrue(rows[1]["supported"])
        self.assertNotIn("private-", str(rows))
        self.assertNotIn("secret-id", str(rows))
