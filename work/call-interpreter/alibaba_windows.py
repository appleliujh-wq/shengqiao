"""Discover Alibaba.com's registered seller workbench, call helper and message center."""

import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
import ntpath
import os
import re
import subprocess
import winreg

from whatsapp_windows import Desktop, _func, same_image


MESSAGE_CENTER = "https://message.alibaba.com/message/default.htm"
_VERSION = r"[0-9]+(?:\.[0-9]+){1,4}[a-z]?"
_RENDERER = re.compile(_VERSION + r"\\alirender\.exe")
_CALL = re.compile(_VERSION + r"\\alimeeting[0-9]+(?:\.[0-9]+)*\\alivideochat\.exe")
_EXECUTABLES = {"aliworkbench.exe", "alirender.exe", "alivideochat.exe"}
_BRAND = r"(?:alibaba\.com|阿里巴巴国际站|阿里卖家)"
_MESSAGES = r"(?:messages?|messages? cent(?:er|re)|messenger|trade messenger|消息中心|消息|聊天)"
_SEP = r"\s*[-–—·|｜:：]\s*"
_PAGE = re.compile(rf"^(?:{_BRAND}(?:{_SEP}|\s*){_MESSAGES}|{_MESSAGES}(?:{_SEP}|\s+){_BRAND}|message\.alibaba\.com)(?:$|{_SEP}(?:microsoft edge|google chrome|chromium|firefox|brave|ego(?: \(lite\))?|opera|vivaldi)$)", re.I)


def alibaba_title(title):
    title = re.sub(r"^\s*\(\d+\+?\)\s*", "", title.strip())
    return bool(_PAGE.fullmatch(title))


def native_role(path, root):
    """Only the workbench, top-level renderer and meeting helper, never bundled OBS."""
    if ntpath.basename(path).casefold() not in _EXECUTABLES:
        return None
    try:
        relative = ntpath.normcase(ntpath.relpath(path, root))
    except ValueError:  # different volumes
        return None
    if relative == "aliworkbench.exe":
        return "workbench"
    if _RENDERER.fullmatch(relative):
        return "renderer"
    if _CALL.fullmatch(relative):
        return "call"
    return None


def registered_roots():
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\阿里卖家"
    found = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, access=winreg.KEY_READ | view) as vendor:
                    name = winreg.QueryValueEx(vendor, "DisplayName")[0]
                    root = winreg.QueryValueEx(vendor, "InstallLocation")[0]
            except OSError:
                continue
            if name == "阿里卖家" and isinstance(root, str) and ntpath.isabs(root):
                root = ntpath.normpath(root)
                if not any(same_image(root, item) for item in found):
                    found.append(root)
    return tuple(found)


@lru_cache(maxsize=32)
def _verified_signature(path, mtime, size):
    # The workbench and renderer carry no version resource. Use their actual Windows signer.
    shell = ntpath.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    script = (
        "$s=Get-AuthenticodeSignature -LiteralPath $env:SHENGQIAO_ALI_BINARY; "
        "if($s.Status -eq 'Valid' -and $s.SignerCertificate.GetNameInfo('SimpleName',$false) "
        "-eq 'ALIBABA (CHINA) NETWORK TECHNOLOGY CO.,LTD.'){exit 0}; exit 1"
    )
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "PSModulePath": ntpath.join(ntpath.dirname(shell), "Modules"),
             "SHENGQIAO_ALI_BINARY": path}, creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
    )
    return result.returncode == 0


def signed_by_alibaba(path):
    try:
        info = os.stat(path)
        return _verified_signature(path, info.st_mtime_ns, info.st_size)
    except (OSError, subprocess.TimeoutExpired):
        return False


class AlibabaDesktop(Desktop):
    channel = "alibaba"
    browser_title = staticmethod(alibaba_title)

    def __init__(self):
        super().__init__()
        self.roots = registered_roots()
        self.process_names = {}

    def windows(self):
        self.roots = registered_roots()
        return super().windows()

    def _identity(self, path):
        for root in self.roots:
            role = native_role(path, root)
            if role and signed_by_alibaba(path):
                return root, role
        return None, None

    def _native_identity(self, path, handle, hwnd):
        _, role = self._identity(path)
        if role == "call":
            return "国际站通话窗口", True
        if role == "workbench":
            # Ignore tray tool windows, including the small always-on-top quick launcher.
            cls = C.create_unicode_buffer(256)
            self.class_name(hwnd, cls, len(cls))
            if "tool" in cls.value.casefold() or "tooltip" in cls.value.casefold():
                return None
            bounds = W.RECT()
            rect = _func(self.u, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
            minimized = _func(self.u, "IsIconic", W.BOOL, W.HWND)(hwnd)
            if minimized or (rect(hwnd, C.byref(bounds)) and bounds.right - bounds.left >= 240
                             and bounds.bottom - bounds.top >= 140):
                return "阿里卖家工作台", False
        return None

    def same_audio_app(self, target, pid):
        path = self.process_path(pid)
        if not target.desktop:
            return same_image(target.path, path)
        root, target_role = self._identity(target.path)
        candidate_root, role = self._identity(path)
        return target_role in ("workbench", "call") and role in ("workbench", "renderer", "call") and same_image(root, candidate_root)

    def dedicated_call_audio(self, target, pid, parents, windows):
        if not target.desktop:
            return False
        root, target_role = self._identity(target.path)
        session_root, session_role = self._identity(self.process_path(pid))
        if target_role not in ("workbench", "call") or not same_image(root, session_root) or session_role not in ("call", "renderer"):
            return False
        # Locate the signed meeting process that owns this audio session.
        owner = None
        current = pid
        chain = set()
        while current and current not in chain:
            chain.add(current)
            if owner is None and self.process_names.get(current) == "alivideochat.exe":
                path = self.process_path(current)
                if self._identity(path) == (root, "call"):
                    owner = current
            current = parents.get(current)
        if owner is None:
            return False
        if target_role == "call":
            return owner == target.pid
        if target.pid in chain:
            return True
        # Detached calls are attributable only when this installation has one workbench
        # and one identifiable meeting process in the process snapshot.
        workbenches, calls = set(), set()
        for other, name in self.process_names.items():
            if name not in ("aliworkbench.exe", "alivideochat.exe"):
                continue
            other_root, role = self._identity(self.process_path(other))
            if same_image(root, other_root):
                (workbenches if role == "workbench" else calls).add(other)
        return workbenches == {target.pid} and calls == {owner}

    def launch(self):
        for root in registered_roots():
            exe = ntpath.join(root, "AliWorkbench.exe")
            if signed_by_alibaba(exe):
                subprocess.Popen([exe], cwd=root, shell=False)
                return "desktop", exe
        browser = self.default_browser()
        os.startfile(MESSAGE_CENTER)
        return "browser", browser
