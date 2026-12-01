"""Exercise the service settings with independent, disposable Windows credentials."""

import os
import tempfile
import tkinter as tk
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from interpreter import App, OPENAI, VOLC
from key_vault import KeyVault


class KeyWindowTests(unittest.TestCase):
    def setUp(self):
        self.vault = KeyVault("Shengqiao/Test-" + uuid.uuid4().hex)
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, VOLC_SPEECH_API_KEY="", OPENAI_API_KEY=""))
        self.addCleanup(self.vault.delete, "volc")
        self.addCleanup(self.vault.delete, "openai")
        self.create_window()
        self.addCleanup(self.close_window)

    def create_window(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root, key_vault=self.vault, voice_path=Path(self.folder) / "empty.npz")
        self.view = self.app.settings
        self.app.show_settings("service")

    def close_window(self):
        for action in self.root.tk.call("after", "info"):
            self.root.after_cancel(action)
        self.app.close()

    def test_reopen_update_switch_and_forget(self):
        self.view.key_entry.insert(0, "demo-session")
        self.assertIsNone(self.vault.read("volc"))
        self.close_window()
        self.create_window()
        self.assertEqual(self.view.key_entry.get(), "")
        self.view.remember_key_check.invoke()
        self.assertIsNone(self.vault.read("volc"))
        self.view.key_entry.insert(0, "demo-volc")
        self.view.save_key_button.invoke()
        self.app.provider.set(OPENAI)
        self.app.select_provider()
        self.assertFalse(self.app.remember_keys[OPENAI].get())
        self.view.key_entry.insert(0, "demo-openai")
        self.view.remember_key_check.invoke()
        self.close_window()
        self.create_window()
        self.assertEqual(self.view.key_entry.get(), "demo-volc")
        self.assertTrue(self.app.remember_keys[VOLC].get())
        self.assertEqual(self.app.keys[OPENAI].get(), "demo-openai")
        self.assertTrue(self.view.key_entry.cget("show"))
        self.app.keys[VOLC].set("demo-replaced")
        self.assertEqual(self.vault.read("volc"), "demo-volc")
        self.view.save_key_button.invoke()
        self.assertEqual(self.vault.read("volc"), "demo-replaced")
        self.view.remember_key_check.invoke()
        self.assertEqual(self.view.key_entry.get(), "demo-replaced")
        self.assertIsNone(self.vault.read("volc"))
        self.assertEqual(self.vault.read("openai"), "demo-openai")
        self.close_window()
        self.create_window()
        self.assertEqual(self.app.keys[VOLC].get(), "")

    def test_failed_write_or_delete_and_busy_state(self):
        self.view.key_entry.insert(0, "demo-value")
        with patch.object(self.vault, "write", side_effect=OSError()):
            self.view.remember_key_check.invoke()
            self.assertIn("未能保存", self.app.key_notes[VOLC].get())
            self.assertNotIn("demo-value", self.app.key_notes[VOLC].get())
        self.view.save_key_button.invoke()
        with patch.object(self.vault, "delete", side_effect=OSError()):
            self.view.remember_key_check.invoke()
            self.assertTrue(self.app.remember_keys[VOLC].get())
            self.assertIn("未能删除", self.app.key_notes[VOLC].get())
        self.app.set_phase("live")
        self.assertTrue(self.view.remember_key_check.instate(["disabled"]))
        self.assertTrue(self.view.save_key_button.instate(["disabled"]))


if __name__ == "__main__":
    unittest.main()
