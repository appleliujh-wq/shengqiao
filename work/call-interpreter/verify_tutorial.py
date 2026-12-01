"""Exercise the walkthrough through the actual desktop buttons and launch routes."""

from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from interpreter import App, VOLC
from tutorial import STEPS


class TutorialWindowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "tour.txt"
        self.create_window()
        self.addCleanup(self.close_window)

    def create_window(self):
        self.root = tk.Tk()
        self.app = App(self.root, voice_path=self.directory / "speaker.npz", tutorial_path=self.path)
        self.root.geometry("800x580")
        self.tour = self.app.tutorial
        self.view = self.tour.view

    def close_window(self):
        for timer in self.root.tk.call("after", "info"):
            self.root.after_cancel(timer)
        self.root.destroy()

    def launch(self, *args):
        self.app.show_launch_page(args)
        self.root.update()

    def test_skip_on_installer_launch_then_reopen_from_sidebar(self):
        self.launch("--channels")
        self.assertEqual(self.app.home.page, "channels")
        self.assertTrue(self.view.primary_button.winfo_ismapped())
        self.view.skip_button.invoke()
        self.assertFalse(self.view.primary_button.winfo_ismapped())
        self.assertEqual(self.path.read_text().strip(), "skipped")
        self.close_window()
        self.create_window()
        self.launch()
        self.assertFalse(self.view.primary_button.winfo_ismapped())
        self.app.home.tutorial_button.invoke()
        self.root.update_idletasks()
        self.assertTrue(self.view.primary_button.winfo_ismapped())
        self.view.primary_button.invoke()
        self.assertEqual(self.tour.step, 0)
        self.view.back_button.invoke()
        self.assertIsNone(self.tour.step)

    def test_walk_actual_pages_and_complete_without_making_a_call(self):
        self.launch()
        self.app.keys[VOLC].set("test-session-key")
        self.root.geometry("800x580")
        with patch.object(self.app, "start") as start, patch.object(self.app.call_monitor, "start") as browser, \
                patch.object(self.app, "dial_sip_number") as dial, patch.object(self.app, "check_call_routes") as probe:
            self.view.primary_button.invoke()
            for index, (page, _, _) in enumerate(STEPS):
                if index != 0:
                    self.view.primary_button.invoke()
                self.root.update_idletasks()
                self.assertEqual(self.tour.step, index)
                if page in ("service", "audio"):
                    self.assertEqual(self.app.home.page, "settings")
                    self.assertTrue(self.app.settings.pages[page].winfo_ismapped())
                else:
                    self.assertEqual(self.app.home.page, page)
                for button in (self.view.skip_button, self.view.back_button, self.view.primary_button):
                    self.assertTrue(button.winfo_ismapped())
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                         self.root.winfo_rooty() + self.root.winfo_height())
                if index == 2:
                    self.app.channels.select_tab("phone")
                if index == 3:
                    self.assertEqual(self.app.channels.active_tab, "phone")
                    self.view.back_button.invoke()
                    self.assertEqual(self.tour.step, 2)
                    self.view.primary_button.invoke()
            self.view.primary_button.invoke()
            self.assertEqual(self.path.read_text().strip(), "completed")
            self.assertFalse(self.view.primary_button.winfo_ismapped())
            self.assertEqual(self.app.keys[VOLC].get(), "test-session-key")
            self.assertEqual(self.app.phase, "idle")
            for action in (start, browser, dial, probe):
                action.assert_not_called()

    def test_interrupted_tutorial_is_offered_again(self):
        self.launch("--settings")
        self.view.primary_button.invoke()
        self.view.primary_button.invoke()
        self.assertFalse(self.path.exists())
        self.assertTrue(self.tour.state.should_offer())
        self.close_window()
        self.create_window()
        self.launch()
        self.assertTrue(self.view.primary_button.winfo_ismapped())
        self.assertEqual(self.view.primary_button.cget("text"), "跟着教程")
        self.view.skip_button.invoke()
        self.assertEqual(self.path.read_text().strip(), "skipped")


if __name__ == "__main__":
    unittest.main()
