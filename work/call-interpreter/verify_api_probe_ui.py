"""Verify service feedback and cancellation using simulated credentials only."""

import asyncio
import os
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

import interpreter as desktop


class ApiProbeWindowTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, VOLC_SPEECH_API_KEY="", OPENAI_API_KEY=""))
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = desktop.App(self.root, voice_path=folder / "speaker.npz", tutorial_path=folder / "tutorial.txt")
        self.addCleanup(self.finish)
        self.view = self.app.settings
        self.app.show_settings("service")

    def finish(self):
        for timer in self.root.tk.call("after", "info"):
            self.root.after_cancel(timer)
        self.app.close()

    def settle(self):
        self.app.worker.join(3)
        self.assertFalse(self.app.worker.is_alive())
        self.app.poll()

    def test_settings_report_handshake_and_invalidate_when_target_changes(self):
        self.assertTrue(self.view.key_test_button.instate(["disabled"]))
        self.app.keys[desktop.VOLC].set("demo-translation")
        self.assertIn("尚未测试", self.app.connection_status.get())
        self.assertFalse(self.view.key_test_button.instate(["disabled"]))
        with patch.object(desktop.volc_ast, "probe_connection") as probe, patch.object(desktop.sd, "InputStream") as mic:
            self.view.key_test_button.invoke()
            self.assertTrue(self.view.key_test_button.instate(["disabled"]))
            self.settle()
            probe.assert_awaited_once_with("demo-translation", "es", "")
            mic.assert_not_called()
        self.assertIn("连接成功", self.app.connection_status.get())
        self.assertIn("西班牙语", self.app.connection_status.get())
        self.app.language_name.set("法语")
        self.app.select_language()
        self.assertIn("尚未测试", self.app.connection_status.get())
        self.app.provider.set(desktop.OPENAI)
        self.app.select_provider()
        self.assertIn("尚未填写", self.app.connection_status.get())

    def test_malformed_key_rejection_stays_in_settings_without_disclosing_it(self):
        self.app.provider.set(desktop.OPENAI)
        self.app.select_provider()
        self.app.keys[desktop.OPENAI].set("demo-private")
        with patch.object(desktop, "probe_openai", side_effect=RuntimeError("HTTP 401 key demo-private")):
            self.view.key_test_button.invoke()
            self.settle()
        self.assertEqual(self.app.home.page, "settings")
        for visible in (self.app.connection_status.get(), self.app.status.get()):
            self.assertIn("未接受", visible)
            self.assertNotIn("demo-private", visible)

    def test_late_result_does_not_verify_new_input_and_stop_releases_test(self):
        started = threading.Event()
        async def pending(*args):
            started.set()
            await asyncio.sleep(10)

        self.app.keys[desktop.VOLC].set("demo-old")
        with patch.object(desktop.volc_ast, "probe_connection", new=pending):
            self.view.key_test_button.invoke()
            self.assertTrue(started.wait(2))
            self.app.keys[desktop.VOLC].set("demo-new")
            self.app.request_stop()
            self.settle()
        self.assertEqual(self.app.phase, "idle")
        self.assertIn("尚未测试", self.app.connection_status.get())


if __name__ == "__main__":
    unittest.main()
