"""Local, network-free tests of Alibaba.com process and browser ownership."""

from pathlib import PureWindowsPath
import unittest
from unittest.mock import patch

from alibaba_windows import AlibabaDesktop, MESSAGE_CENTER, alibaba_title, native_role
from whatsapp_windows import Window


ROOT = PureWindowsPath(r"C:\Program Files (x86)\AlibabaSupplier")
VERSION = ROOT / "11.55.90E"
WORKBENCH = str(ROOT / "AliWorkbench.exe")
CALL = str(VERSION / "alimeeting3.0" / "AliVideoChat.exe")
RENDER = str(VERSION / "AliRender.exe")
OBS = str(VERSION / "obs" / "bin" / "64bit" / "AliRender.exe")


class AlibabaIdentityTests(unittest.TestCase):
    def setUp(self):
        self.desktop = AlibabaDesktop.__new__(AlibabaDesktop)
        self.desktop.roots = (str(ROOT),)
        self.files = {10: WORKBENCH, 20: CALL, 30: RENDER, 99: OBS}
        self.desktop.process_path = lambda pid: self.files.get(pid, "")
        self.desktop.process_names = {pid: PureWindowsPath(p).name.casefold() for pid, p in self.files.items()}
        self.win = Window(10, 110, WORKBENCH, "阿里卖家工作台", desktop=True, alibaba=True)
        self.call_win = Window(20, 120, CALL, "国际站通话窗口", desktop=True, alibaba=True, call_window=True)
        self.signature = patch("alibaba_windows.signed_by_alibaba", return_value=True).start()
        self.addCleanup(patch.stopall)

    def test_web_titles_require_both_platform_and_messaging_context(self):
        for title in ("Message Center - Alibaba.com - Google Chrome", "Alibaba.com Messenger",
                      "阿里巴巴国际站 · 消息中心", "消息中心 - 阿里卖家", "message.alibaba.com"):
            self.assertTrue(alibaba_title(title), title)
        for title in ("Messages - Google Chrome", "Listing - Alibaba.com", "Alibaba.com",
                      "Article about Alibaba.com Messenger", "message.alibaba.com.invalid",
                      "Alibaba.com Messenger - a different platform", "钉钉", "阿里旺旺"):
            self.assertFalse(alibaba_title(title), title)

    def test_only_known_relative_binaries_qualify(self):
        for path, expected in ((WORKBENCH,"workbench"), (RENDER,"renderer"), (CALL,"call")):
            self.assertEqual(native_role(path, str(ROOT)), expected)
        for path in (OBS, str(ROOT.parent / "Other" / "AliWorkbench.exe"),
                     str(VERSION / "AliVideoChat.exe"), str(VERSION / "helper.exe"),
                     str(VERSION / ".." / ".." / "AliWorkbench.exe")):
            self.assertIsNone(native_role(path, str(ROOT)), path)
        self.assertFalse(self.desktop.same_audio_app(self.win, 99))
        self.signature.return_value = False
        self.assertFalse(self.desktop.same_audio_app(self.win, 20))

    def test_renderer_only_counts_as_call_audio_under_the_verified_meeting_helper(self):
        self.assertFalse(self.desktop.dedicated_call_audio(self.win, 30, {30:10}, []))
        self.assertTrue(self.desktop.dedicated_call_audio(self.win, 30, {30:20,20:10}, []))
        self.assertTrue(self.desktop.dedicated_call_audio(self.call_win, 30, {30:20,20:10}, []))
        self.assertFalse(self.desktop.dedicated_call_audio(self.call_win, 30, {30:10}, []))
        self.assertFalse(self.desktop.dedicated_call_audio(self.call_win, 99, {99:20}, []))

    def test_detached_meeting_requires_unambiguous_workbench_and_call(self):
        self.assertTrue(self.desktop.dedicated_call_audio(self.win, 20, {20:100}, []))
        self.files[32] = WORKBENCH
        self.desktop.process_names[32] = "aliworkbench.exe"
        self.assertFalse(self.desktop.dedicated_call_audio(self.win, 20, {20:100}, []))
        self.assertTrue(self.desktop.dedicated_call_audio(self.win, 20, {20:10}, []))
        del self.files[32], self.desktop.process_names[32]
        self.files[42] = CALL
        self.desktop.process_names[42] = "alivideochat.exe"
        self.assertFalse(self.desktop.dedicated_call_audio(self.win, 20, {20:100,42:101}, []))
        self.assertTrue(self.desktop.dedicated_call_audio(self.call_win, 20, {20:100}, []))

    def test_launch_prefers_installed_workbench_else_official_message_center(self):
        with patch("alibaba_windows.registered_roots", return_value=(str(ROOT),)), \
                patch("alibaba_windows.subprocess.Popen") as launch, \
                patch("alibaba_windows.os.startfile") as web, \
                patch.object(self.desktop, "default_browser", return_value=r"C:\Edge\msedge.exe"):
            self.assertEqual(self.desktop.launch(), ("desktop", WORKBENCH))
            launch.assert_called_once_with([WORKBENCH], cwd=str(ROOT), shell=False)
            web.assert_not_called()
            self.signature.return_value = False
            self.assertEqual(self.desktop.launch(), ("browser", r"C:\Edge\msedge.exe"))
            web.assert_called_once_with(MESSAGE_CENTER)


if __name__ == "__main__":
    unittest.main()
