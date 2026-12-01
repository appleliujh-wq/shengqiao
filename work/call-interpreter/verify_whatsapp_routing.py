"""Offline target-selection and retry tests. No browser, device or real call is touched."""

from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from whatsapp_routing import AlibabaRouter, WhatsAppRouter
from whatsapp_windows import Desktop as NativeDesktop
from whatsapp_windows import Window, browser_label, profile_args, same_image, whatsapp_title


EGO = Window(10, 100, r"C:\Citro Labs\ego.exe", "ego (lite)", True, False)
EDGE = Window(20, 200, r"C:\Edge\msedge.exe", "Microsoft Edge", True, False)


class Policy:
    class AudioIdentityPending(RuntimeError):
        pass

    def __init__(self):
        self.routed = []
        self.sessions = set()
        self.pending = set()

    def audio_session_pids(self):
        return self.sessions.copy()

    def route_app(self, pid):
        self.routed.append(pid)
        if pid in self.pending:
            raise self.AudioIdentityPending("not available")


class Desktop:
    def __init__(self):
        self.visible = []
        self.images = {10: EGO.path, 20: EDGE.path}
        self.tree = {}
        self.generations = {}
        self.launched = 0
        self.launch_result = ("browser", EDGE.path)
        self.focused = []
        self.warmed = []

    def windows(self):
        return self.visible

    def process_path(self, pid):
        return self.images.get(pid, "")

    def lifetime(self, pid):
        return self.generations.get(pid, 1) if pid in self.images else None

    def same_audio_app(self, win, pid):
        return same_image(self.process_path(pid), win.path)

    def parents(self):
        return self.tree

    def default_browser(self):
        return EDGE.path

    def launch(self):
        self.launched += 1
        return self.launch_result

    def focus(self, win):
        self.focused.append(win.pid)
        return True

    def launch_audio_page(self, win, windows, file):
        self.warmed.append((win.pid, file.name))


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.d = Desktop()
        self.p = Policy()
        self.now = 100
        self.r = WhatsAppRouter(self.d, self.p, lambda: self.now)

    def test_browser_validation_and_window_titles(self):
        self.assertEqual(browser_label(EGO.path, "Chrome_WidgetWin_1", "ego (lite)"), EGO.label)
        self.assertEqual(browser_label(EDGE.path, "Chrome_WidgetWin_1", "Microsoft Edge"), EDGE.label)
        self.assertIsNone(browser_label(EGO.path, "Chrome_WidgetWin_1", "unrelated"))
        self.assertIsNone(browser_label(EGO.path, "SomeOtherWindow", "ego (lite)"))
        for title in ("WhatsApp", "(42) WhatsApp - ego (lite)", "WhatsApp Web — Mozilla Firefox",
                      "(99+) WhatsApp 网页版 - Microsoft Edge"):
            self.assertTrue(whatsapp_title(title))
        for title in ("Marketing WhatsApp", "WhatsApp 商家API指南", "WhatsApp.com help",
                      "How to use WhatsApp - Microsoft Edge", "(1) Inbox - Microsoft Edge"):
            self.assertFalse(whatsapp_title(title))

    def test_regular_browser_or_installer_never_launches_or_routes_without_target(self):
        self.d.visible = [replace(EDGE, whatsapp=False, foreground=True), replace(EGO, whatsapp=False)]
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.assertEqual(self.p.routed, [])
        self.assertEqual(self.d.launched, 0)

    def test_nondefault_login_preferred_and_open_can_focus_it(self):
        self.d.visible = [replace(EDGE, whatsapp=False, foreground=True), EGO]
        self.r.open()
        self.assertEqual(self.d.focused, [10])
        self.assertEqual(self.d.launched, 0)
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [10])

    def test_two_possible_browsers_require_selection(self):
        self.d.visible = [EDGE, EGO]
        self.assertEqual(self.r.open().state, "ambiguous")
        self.assertEqual(self.r.reconcile().state, "ambiguous")
        self.assertEqual(self.p.routed, [])
        self.assertEqual(self.d.launched, 0)
        self.d.visible = [EDGE, replace(EGO, foreground=True)]
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [10])

    def test_cold_launch_uses_only_the_requested_url_handler_and_expires(self):
        self.r.open()
        self.assertEqual(self.d.launched, 1)
        self.d.visible = [replace(EGO, whatsapp=False)]
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.d.visible += [replace(EDGE, whatsapp=False)]
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [20])
        self.d.visible = []
        self.r.open()
        self.now += 61
        self.d.visible = [replace(EDGE, whatsapp=False)]
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.assertEqual(self.p.routed, [20])

    def test_unknown_new_process_and_background_tab(self):
        self.d.visible = [EGO]
        self.r.reconcile()
        self.d.visible = [replace(EGO, whatsapp=False), replace(EDGE, foreground=True, whatsapp=False)]
        self.r.reconcile()
        self.d.images[33] = EGO.path
        self.d.visible = [replace(EGO, pid=33, whatsapp=False)]
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.d.visible = [replace(EGO, pid=33)]
        self.r.reconcile()
        self.assertEqual(self.p.routed, [10, 10, 33])

    def test_only_matching_session_descendants_and_new_audio_processes(self):
        self.d.visible = [EGO]
        self.p.pending = {10}
        self.assertEqual(self.r.reconcile().state, "needs_audio")
        self.d.visible = [replace(EGO, whatsapp=False)]
        self.p.sessions = {11, 12, 20, 40}
        self.d.images.update({11: EGO.path, 12: EDGE.path, 40: EGO.path})
        self.d.tree = {11: 13, 13: 10, 12: 10, 20: 8, 40: 41, 41: 40}
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [10, 10, 11])
        self.p.sessions.add(14)
        self.d.images[14] = EGO.path
        self.d.tree[14] = 10
        self.p.pending = {14}
        self.assertEqual(self.r.reconcile().state, "needs_audio")
        self.assertEqual(self.p.routed[-3:], [10, 11, 14])

    def test_changed_image_is_not_routed(self):
        self.d.visible = [EGO]
        self.d.images[10] = EDGE.path
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.assertEqual(self.p.routed, [])

    def test_idle_record_expires_on_pid_reuse_and_does_not_mask_device_error(self):
        self.d.visible = [EGO]
        self.assertEqual(self.r.reconcile().state, "ready")
        self.p.pending = {10}
        self.assertIn("音频空闲", self.r.reconcile().text)
        with patch.object(self.p, "route_app", side_effect=RuntimeError("未安装虚拟声卡")):
            self.assertEqual(self.r.reconcile().state, "error")
        self.d.generations[10] = 2
        self.d.visible = [replace(EGO, whatsapp=False)]
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.d.visible = [EGO]
        self.assertEqual(self.r.reconcile().state, "needs_audio")

    def test_local_audio_page_requires_a_selected_browser_and_explicit_action(self):
        self.d.visible = [replace(EGO, whatsapp=False)]
        self.r.warm_browser()
        self.assertFalse(self.d.warmed)
        self.d.visible = [EGO]
        self.p.pending = {10}
        self.r.reconcile()
        self.assertFalse(self.d.warmed)
        self.assertEqual(self.r.warm_browser().state, "waiting")
        self.assertEqual(self.d.warmed, [(10, "whatsapp-audio.html")])
        # During the local audio tab, continue following the confirmed process.
        self.d.visible = [replace(EGO, whatsapp=False, foreground=True), EDGE]
        self.p.pending.clear()
        self.r.reconcile()
        self.assertEqual(self.p.routed, [10, 10])
        self.d.visible = [replace(EDGE, desktop=True)]
        self.r.warm_browser()
        self.assertEqual(len(self.d.warmed), 1)

    def test_launch_keeps_executable_and_profile_and_refuses_ambiguous_instances(self):
        args = [EGO.path, "--user-data-dir", r"D:\test space", "--profile-directory=Profile 2",
                "--some-unrelated-argument", "https://example.com"]
        selected = profile_args(EGO.path, args)
        self.assertEqual(selected, [r"--user-data-dir=D:\test space", "--profile-directory=Profile 2"])
        with self.assertRaises(RuntimeError):
            profile_args(EGO.path, [EGO.path, "--user-data-dir=..\\profile"])
        with self.assertRaises(RuntimeError):
            profile_args(EGO.path, [EGO.path, "--incognito"])
        firefox = r"C:\firefox.exe"
        self.assertEqual(profile_args(firefox, [firefox, "-P", "work"]), ["-P", "work"])
        fake = Mock()
        fake._profile_args.return_value = selected
        file = Path(__file__).with_name("whatsapp-audio.html")
        with patch("whatsapp_windows.subprocess.Popen") as popen:
            NativeDesktop.launch_audio_page(fake, EGO, [EGO, EDGE], file)
            popen.assert_called_once_with([EGO.path, *selected, file.resolve().as_uri()], shell=False)
            with self.assertRaises(RuntimeError):
                NativeDesktop.launch_audio_page(fake, EGO, [EGO, replace(EGO, pid=200)], file)
            self.assertEqual(popen.call_count, 1)


WORKBENCH = Window(30, 300, r"C:\AliWorkbench\AliWorkbench.exe", "国际站工作台", desktop=True, alibaba=True)
CALL = Window(50, 500, r"C:\AliWorkbench\alimeeting3.0\AliVideoChat.exe",
              "国际站通话窗口", desktop=True, alibaba=True, call_window=True)


class AlibabaRoutingTests(unittest.TestCase):
    def setUp(self):
        self.d = Desktop()
        self.d.images.update({WORKBENCH.pid: WORKBENCH.path, CALL.pid: CALL.path})
        self.d.dedicated_call_audio = Mock(return_value=False)
        self.p = Policy()
        self.now = 100
        self.r = AlibabaRouter(self.d, self.p, lambda: self.now)

    def test_cold_browser_launch_requires_positive_alibaba_window(self):
        other = replace(EDGE, foreground=True)
        self.d.visible = [other]
        self.r.open()
        self.assertEqual(self.d.launched, 1)
        self.assertEqual(self.r.reconcile().state, "needs_confirmation")
        self.assertEqual(self.p.routed, [])
        self.r.warm_browser()
        self.assertFalse(self.d.warmed)
        self.d.visible = [replace(EGO, whatsapp=False, alibaba=True), other]
        self.p.pending.add(EGO.pid)
        self.assertEqual(self.r.reconcile().state, "needs_audio")
        self.assertNotIn("WhatsApp", self.r.warm_browser().text)
        self.assertEqual(self.d.warmed, [(EGO.pid, "whatsapp-audio.html")])
        self.p.pending.clear()
        self.d.visible = [replace(EGO, whatsapp=False), other]
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertNotIn(EDGE.pid, self.p.routed)

    def test_confirm_only_binds_exact_requested_browser_after_user_choice(self):
        self.d.visible = [replace(EGO, whatsapp=False), replace(EDGE, whatsapp=False)]
        self.r.confirm_browser()
        self.assertFalse(self.p.routed)
        self.r.open()
        self.assertEqual(self.r.reconcile().state, "needs_confirmation")
        self.assertFalse(self.p.routed)
        self.assertEqual(self.r.confirm_browser().state, "waiting")
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [EDGE.pid])

    def test_desktop_launch_never_authorizes_a_browser(self):
        self.d.launch_result = ("desktop", WORKBENCH.path)
        self.d.visible = [EDGE, EGO]
        self.r.open()
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.r.confirm_browser()
        self.assertFalse(self.p.routed)

    def test_launch_confirmation_expires_on_timeout_or_process_reuse(self):
        self.d.visible = [EDGE]
        self.r.open()
        self.assertEqual(self.r.reconcile().state, "needs_confirmation")
        self.now += 61
        self.assertEqual(self.r.confirm_browser().state, "waiting")
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.r.open()
        self.assertEqual(self.r.reconcile().state, "needs_confirmation")
        self.d.generations[EDGE.pid] = 2
        self.r.confirm_browser()
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.assertFalse(self.p.routed)

    def test_multiple_independent_browsers_cannot_be_confirmed_together(self):
        self.d.visible = [EDGE]
        self.r.open()
        self.assertEqual(self.r.reconcile().state, "needs_confirmation")
        self.d.visible.append(replace(EDGE, pid=60))
        self.d.images[60] = EDGE.path
        self.assertEqual(self.r.confirm_browser().state, "ambiguous")
        self.assertEqual(self.r.reconcile().state, "ambiguous")
        self.assertFalse(self.p.routed)

    def test_inbox_routes_do_not_report_the_native_call_ready(self):
        self.d.visible = [WORKBENCH]
        self.assertIn("单独检查", self.r.reconcile().text)
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.r.warm_browser()
        self.assertFalse(self.d.warmed)
        self.p.pending.add(WORKBENCH.pid)
        self.assertIn("音频空闲", self.r.reconcile().text)
        self.d.visible.clear()
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.d.visible = [WORKBENCH]
        self.assertNotIn("音频空闲", self.r.reconcile().text)

    def test_call_window_wins_over_focused_inbox_then_reverts_when_closed(self):
        self.d.visible = [replace(WORKBENCH, foreground=True), CALL]
        self.p.pending.add(CALL.pid)
        self.assertIn("等待 Windows", self.r.reconcile().text)
        self.p.pending.clear()
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [CALL.pid, CALL.pid])
        self.d.visible = [WORKBENCH]
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.assertEqual(self.p.routed[-1], WORKBENCH.pid)

    def test_two_call_processes_require_the_focused_call(self):
        self.d.visible = [replace(WORKBENCH, foreground=True), CALL, replace(CALL, pid=60, hwnd=600)]
        self.d.images[60] = CALL.path
        self.assertEqual(self.r.reconcile().state, "ambiguous")
        self.assertFalse(self.p.routed)
        self.d.visible[-1] = replace(self.d.visible[-1], foreground=True)
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [60])

    def test_only_certified_detached_call_gets_routed(self):
        self.d.visible = [WORKBENCH]
        self.d.images[70] = r"C:\Other\AliVideoChat.exe"
        self.p.pending = {WORKBENCH.pid}
        self.p.sessions = {CALL.pid, 70, EDGE.pid}
        self.d.tree = {CALL.pid: 111, 70: 222}
        self.d.dedicated_call_audio.side_effect = lambda w, pid, p, ws: pid == CALL.pid
        self.assertEqual(self.r.reconcile().state, "ready")
        self.assertEqual(self.p.routed, [WORKBENCH.pid, CALL.pid])
        self.p.pending = {CALL.pid}
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.p.sessions = {70}
        self.p.pending.clear()
        self.assertEqual(self.r.reconcile().state, "waiting")
        self.assertNotIn(70, self.p.routed)

    def test_unknown_active_audio_child_is_not_treated_as_verified(self):
        self.d.visible = [CALL]
        self.p.sessions.add(90)
        self.d.images[90] = r"C:\Other\unknown.exe"
        self.d.tree[90] = CALL.pid
        result = self.r.reconcile()
        self.assertEqual(result.state, "waiting")
        self.assertIn("音量混合器", result.text)
        self.assertEqual(self.p.routed, [CALL.pid])

    def test_whatsapp_router_ignores_the_international_workbench(self):
        self.d.visible = [WORKBENCH, CALL]
        self.assertEqual(WhatsAppRouter(self.d, self.p).reconcile().state, "waiting")
        self.assertFalse(self.p.routed)


if __name__ == "__main__":
    unittest.main()
