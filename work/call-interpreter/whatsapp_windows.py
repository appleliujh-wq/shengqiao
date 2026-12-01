"""Read ordinary desktop window and process metadata for call application routing."""

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from functools import lru_cache
import ntpath
import os
import re
import subprocess


URL = "https://web.whatsapp.com/"
BROWSERS = {
    "ego.exe": ("ego (lite)", ("ego (lite)", "ego lite")),
    "chrome.exe": ("Google Chrome", ("google chrome", "chromium")),
    "msedge.exe": ("Microsoft Edge", ("microsoft edge",)),
    "firefox.exe": ("Firefox", ("firefox",)),
    "brave.exe": ("Brave", ("brave", "brave browser")),
    "opera.exe": ("Opera", ("opera", "opera internet browser")),
    "vivaldi.exe": ("Vivaldi", ("vivaldi",)),
}
_FAMILIES = {"5319275a.whatsappdesktop_cv1g1gvanyjgm", "5319275a.whatsappbeta_cv1g1gvanyjgm"}
_TITLE = re.compile(r"^(?:\(\d+\+?\)\s*)?WhatsApp(?:\s+Web|\s*网页版)?(?:$|\s+[|–—-]\s+)", re.I)


def same_image(a, b):
    return bool(a and b and ntpath.normcase(ntpath.normpath(a)) == ntpath.normcase(ntpath.normpath(b)))


def whatsapp_title(title):
    return bool(_TITLE.match(title.translate(dict.fromkeys(map(ord, "\u200b\u200e\u200f\u202a\u202c\u2066\u2069"))).strip()))


@dataclass(frozen=True)
class Window:
    pid: int
    hwnd: int
    path: str
    label: str
    whatsapp: bool = False
    foreground: bool = False
    desktop: bool = False
    alibaba: bool = False
    call_window: bool = False


def _func(dll, name, ret, *args):
    f = getattr(dll, name)
    f.restype = ret
    f.argtypes = args
    return f


@lru_cache(maxsize=64)
def _product(path):
    version = C.WinDLL("version", use_last_error=True)
    size = _func(version, "GetFileVersionInfoSizeW", W.DWORD, W.LPCWSTR, C.POINTER(W.DWORD))(path, None)
    if not size:
        return ""
    data = C.create_string_buffer(size)
    read = _func(version, "GetFileVersionInfoW", W.BOOL, W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p)
    query = _func(version, "VerQueryValueW", W.BOOL, C.c_void_p, W.LPCWSTR, C.POINTER(C.c_void_p), C.POINTER(W.UINT))
    addr, length = C.c_void_p(), W.UINT()
    if not read(path, 0, size, data) or not query(data, r"\VarFileInfo\Translation", C.byref(addr), C.byref(length)):
        return ""
    words = C.cast(addr, C.POINTER(W.WORD))
    translations = [(words[i], words[i + 1]) for i in range(0, (length.value // 4) * 2, 2)]
    for lang, codepage in translations:
        key = rf"\StringFileInfo\{lang:04x}{codepage:04x}\ProductName"
        if query(data, key, C.byref(addr), C.byref(length)) and length.value:
            return C.wstring_at(addr, length.value).rstrip("\0").casefold()
    return ""


def browser_label(path, cls, product):
    name = ntpath.basename(path).lower()
    item = BROWSERS.get(name)
    if not item or product.casefold() not in item[1]:
        return None
    if name == "firefox.exe":
        return item[0] if cls == "MozillaWindowClass" else None
    return item[0] if cls.startswith("Chrome_WidgetWin_") else None


def profile_args(path, argv):
    """Forward only known profile selectors into a new tab of an existing browser."""
    firefox = ntpath.basename(path).casefold() == "firefox.exe"
    allowed = {"-profile", "--profile", "-p"} if firefox else {"--user-data-dir", "--profile-directory"}
    isolated = {"-no-remote", "--no-remote", "-new-instance", "--new-instance", "-private",
                "--private", "--incognito", "--inprivate", "--guest", "--headless"}
    result = []
    i = 1
    while i < len(argv):
        arg = argv[i]
        name, eq, value = arg.partition("=")
        name = name.casefold()
        if name in isolated:
            raise RuntimeError("当前是独立浏览器会话。请在通话应用播放一条语音。")
        if name in allowed:
            if not eq:
                i += 1
                value = argv[i] if i < len(argv) else ""
            if not value or value.startswith("-"):
                raise RuntimeError("无法确认浏览器的配置目录。请在通话应用播放一条语音。")
            if name in {"--user-data-dir", "-profile", "--profile"} and not ntpath.isabs(value):
                raise RuntimeError("浏览器使用相对配置目录。请在通话应用播放一条语音。")
            if firefox:
                result.extend(["-P" if name == "-p" else "-profile", value])
            else:
                result.append(f"{name}={value}")
        i += 1
    return result


class Desktop:
    channel = "whatsapp"
    browser_title = staticmethod(whatsapp_title)

    def __init__(self):
        self.k = C.WinDLL("kernel32", use_last_error=True)
        self.u = C.WinDLL("user32", use_last_error=True)
        self.close = _func(self.k, "CloseHandle", W.BOOL, W.HANDLE)
        self.process = _func(self.k, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        self.path_query = _func(self.k, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
        self.family_query = _func(self.k, "GetPackageFamilyName", W.LONG, W.HANDLE, C.POINTER(W.UINT), W.LPWSTR)
        self.app_query = _func(self.k, "GetApplicationUserModelId", W.LONG, W.HANDLE, C.POINTER(W.UINT), W.LPWSTR)
        self.owner = _func(self.u, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
        self.class_name = _func(self.u, "GetClassNameW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
        self.title = _func(self.u, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
        self.is_visible = _func(self.u, "IsWindowVisible", W.BOOL, W.HWND)
        self.foreground = _func(self.u, "GetForegroundWindow", W.HWND)
        self.cb_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        self.enum = _func(self.u, "EnumWindows", W.BOOL, self.cb_type, W.LPARAM)

    def _path(self, handle):
        buf, size = C.create_unicode_buffer(32768), W.DWORD(32768)
        return buf.value if self.path_query(handle, 0, buf, C.byref(size)) else ""

    def process_path(self, pid):
        handle = self.process(0x1000, False, pid)
        if not handle:
            return ""
        try:
            return self._path(handle)
        finally:
            self.close(handle)

    def lifetime(self, pid):
        handle = self.process(0x1000, False, pid)
        if not handle:
            return None
        try:
            times = [W.FILETIME() for _ in range(4)]
            get = _func(self.k, "GetProcessTimes", W.BOOL, W.HANDLE, *([C.POINTER(W.FILETIME)] * 4))
            if get(handle, *(C.byref(t) for t in times)):
                return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
            return None
        finally:
            self.close(handle)

    def _whatsapp_app_id(self, pid):
        handle = self.process(0x1000, False, pid)
        if not handle:
            return ""
        try:
            buf, size = C.create_unicode_buffer(256), W.UINT(256)
            if self.app_query(handle, C.byref(size), buf):
                return ""
            app_id = buf.value.casefold()
            family, sep, app = app_id.partition("!")
            return app_id if sep and app and family in _FAMILIES else ""
        finally:
            self.close(handle)

    def same_audio_app(self, target, pid):
        if same_image(self.process_path(pid), target.path):
            return True
        if target.desktop:
            app = self._whatsapp_app_id(target.pid)
            return bool(app and app == self._whatsapp_app_id(pid))
        return False

    def _native_identity(self, path, handle, hwnd):
        if "whatsapp" in ntpath.basename(path).casefold():
            buf, size = C.create_unicode_buffer(256), W.UINT(256)
            if self.family_query(handle, C.byref(size), buf) == 0 and buf.value.casefold() in _FAMILIES:
                return "WhatsApp 桌面版", False
        return None

    def windows(self):
        found = []
        foreground = self.foreground()

        def collect(hwnd, _):
            if not self.is_visible(hwnd):
                return True
            pid = W.DWORD()
            self.owner(hwnd, C.byref(pid))
            handle = self.process(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                path = self._path(handle)
                name = ntpath.basename(path).casefold()
                desktop = name not in BROWSERS
                call_window = False
                if name in BROWSERS:
                    cls = C.create_unicode_buffer(256)
                    self.class_name(hwnd, cls, len(cls))
                    label = browser_label(path, cls.value, _product(path))
                else:
                    identity = self._native_identity(path, handle, hwnd)
                    if not identity:
                        return True
                    label, call_window = identity
                if label:
                    title = C.create_unicode_buffer(1024)
                    if (desktop and self.channel == "alibaba") or self.title(hwnd, title, len(title)):
                        matched = desktop or self.browser_title(title.value)
                        found.append(Window(pid.value, hwnd, path, label, foreground=hwnd == foreground,
                                            desktop=desktop, call_window=call_window, **{self.channel: matched}))
            finally:
                self.close(handle)
            return True

        if not self.enum(self.cb_type(collect), 0):
            raise C.WinError(C.get_last_error())
        return found

    def parents(self):
        class Entry(C.Structure):
            _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
                        ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
                        ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
                        ("exe", W.WCHAR * 260)]

        snapshot = _func(self.k, "CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)(2, 0)
        if snapshot == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())
        try:
            first = _func(self.k, "Process32FirstW", W.BOOL, W.HANDLE, C.POINTER(Entry))
            next_entry = _func(self.k, "Process32NextW", W.BOOL, W.HANDLE, C.POINTER(Entry))
            entry = Entry(size=C.sizeof(Entry))
            parents, names = {}, {}
            ok = first(snapshot, C.byref(entry))
            while ok:
                parents[entry.pid] = entry.parent
                if self.channel == "alibaba" and entry.exe.casefold() in ("aliworkbench.exe", "alivideochat.exe"):
                    names[entry.pid] = entry.exe.casefold()
                ok = next_entry(snapshot, C.byref(entry))
            if C.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise C.WinError(C.get_last_error())
            self.process_names = names
            return parents
        finally:
            self.close(snapshot)

    @staticmethod
    def default_browser():
        import winreg
        try:
            key = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as choice:
                prog = winreg.QueryValueEx(choice, "ProgId")[0]
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog + r"\shell\open\command") as command:
                value = os.path.expandvars(winreg.QueryValue(command, None)).strip()
            match = re.match(r'^"([^"]+\.exe)"(?:\s|$)|^([^"\s]+\.exe)(?:\s|$)', value, re.I)
            return (match.group(1) or match.group(2)) if match else ""
        except OSError:
            return ""

    @staticmethod
    def launch():
        os.startfile(URL)

    def focus(self, win):
        pid = W.DWORD()
        self.owner(win.hwnd, C.byref(pid))
        if pid.value != win.pid or not same_image(self.process_path(win.pid), win.path):
            return False
        if _func(self.u, "IsIconic", W.BOOL, W.HWND)(win.hwnd):
            _func(self.u, "ShowWindowAsync", W.BOOL, W.HWND, C.c_int)(win.hwnd, 9)
        return bool(_func(self.u, "SetForegroundWindow", W.BOOL, W.HWND)(win.hwnd))

    def _profile_args(self, win):
        # Read only the selected browser's command line to preserve its profile/process
        # when an installation uses a custom user-data directory. Never log the arguments.
        class UnicodeString(C.Structure):
            _fields_ = [("length", W.USHORT), ("maximum", W.USHORT), ("buffer", C.c_void_p)]

        handle = self.process(0x1000, False, win.pid)
        if not handle:
            raise RuntimeError("浏览器已经关闭，请重新打开通话页面。")
        try:
            if not same_image(self._path(handle), win.path):
                raise RuntimeError("浏览器窗口已更换，请切回通话页面。")
            query = _func(C.WinDLL("ntdll"), "NtQueryInformationProcess", W.LONG, W.HANDLE, W.ULONG,
                          C.c_void_p, W.ULONG, C.POINTER(W.ULONG))
            size = W.ULONG()
            query(handle, 60, None, 0, C.byref(size))
            if not C.sizeof(UnicodeString) <= size.value <= 131072:
                raise RuntimeError("无法确认浏览器的配置目录，请在通话应用播放一条语音。")
            data = C.create_string_buffer(size.value)
            if query(handle, 60, data, len(data), C.byref(size)) != 0:
                raise RuntimeError("无法读取浏览器的配置目录，请在通话应用播放一条语音。")
            value = UnicodeString.from_buffer(data)
            start, end = C.addressof(data), C.addressof(data) + len(data)
            if not value.buffer or value.length % 2 or not start <= value.buffer < end or value.buffer + value.length > end:
                raise RuntimeError("浏览器的配置信息无法识别，请在通话应用播放一条语音。")
            command = C.wstring_at(value.buffer, value.length // 2)
            count = C.c_int()
            parse = _func(C.WinDLL("shell32"), "CommandLineToArgvW", C.POINTER(W.LPWSTR), W.LPCWSTR, C.POINTER(C.c_int))
            args = parse(command, C.byref(count))
            if not args:
                raise RuntimeError("无法确认浏览器的启动方式，请在通话应用播放一条语音。")
            try:
                return profile_args(win.path, args[:count.value])
            finally:
                _func(self.k, "LocalFree", C.c_void_p, C.c_void_p)(C.cast(args, C.c_void_p))
        finally:
            self.close(handle)

    def launch_audio_page(self, win, windows, file):
        if win.desktop or ntpath.basename(win.path).casefold() not in BROWSERS:
            raise RuntimeError("请在通话应用播放一条语音，让 Windows 识别通话设备。")
        if len({w.pid for w in windows if same_image(w.path, win.path)}) != 1:
            raise RuntimeError("同一浏览器开了多个独立进程，请在通话用的窗口播放一条语音。")
        args = self._profile_args(win)
        if ntpath.basename(win.path).casefold() == "firefox.exe":
            args.append("-new-tab")
        subprocess.Popen([win.path, *args, file.resolve().as_uri()], shell=False)
