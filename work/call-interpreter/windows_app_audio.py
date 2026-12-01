"""Configure and verify Windows per-application communications devices."""

import ctypes as ct
import threading
import winreg
from contextlib import contextmanager

from voice_file import _com_pointer, _function, _guid, _GUID_REF, _method, _OUT, _PTR, _UINT


_FACTORIES = (
    _guid("ab3d4648-e242-459f-b02f-541c70306324"),
    _guid("2a59116d-6c4f-45e0-a74f-707e3fef9258"),
)
_ENUMERATOR = _guid("bcde0395-e52f-467c-8e3d-c4579291692e")
_ENUMERATOR_IID = _guid("a95664d2-9614-4f35-a746-de8db63617e6")
_SESSION_MANAGER = _guid("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f")
_SESSION_CONTROL = _guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")
_ENDPOINT_BASE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio"
_PORTS = (("Render", ("Voicemeeter Input",)),
          ("Capture", ("Voicemeeter Out B2", "Voicemeeter AUX Output")))
_ROLES = (0, 1, 2)  # eConsole, eMultimedia, eCommunications
_LOCK = threading.Lock()


class AudioIdentityPending(RuntimeError):
    """Windows has not registered this process as an audio application yet."""


def _check(hr, action):
    if hr < 0:
        raise RuntimeError(f"{action}失败（Windows 0x{hr & 0xffffffff:08X}）。")


def _check_preference(hr, action):
    if hr & 0xffffffff in (0x80070057, 0x80070490):
        raise AudioIdentityPending("Windows 正在等待通话应用发声。请在通话应用中播放一条语音或带声音的视频。")
    _check(hr, action)


def _reg_string(key, name):
    try:
        value = winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return ""
    return value if isinstance(value, str) else ""


def _port_ids():
    """Read active MMDevice endpoint identities. Device preferences are written only via WinRT."""
    result = {}
    for flow, (direction, names) in enumerate(_PORTS):
        matches = []
        names_lower = {name.casefold() for name in names}
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ENDPOINT_BASE + "\\" + direction) as parent:
            for index in range(winreg.QueryInfoKey(parent)[0]):
                try:
                    with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as device:
                        if winreg.QueryValueEx(device, "DeviceState")[0] & 0xf != 1:
                            continue
                        with winreg.OpenKey(device, "Properties") as props:
                            desc = _reg_string(props, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")
                            vendor = _reg_string(props, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6")
                            interface = _reg_string(props, "{9c119480-ddc2-4954-a150-5bd240d454ad},1")
                            if desc.casefold() in names_lower and "vb-audio" in vendor.casefold() and interface:
                                matches.append(interface)
                except FileNotFoundError:
                    continue  # A removable endpoint disappeared during enumeration.
        if len(matches) != 1:
            reason = "找不到" if not matches else "发现多个"
            raise RuntimeError(f"{reason}已启用的 {names[0]}。请检查虚拟声卡安装状态，首次安装后请重启 Windows。")
        result[flow] = matches[0]
    return result


@contextmanager
def _apartment():
    base = ct.WinDLL("combase.dll", winmode=0x800)
    hr = _function(base, "RoInitialize", (ct.c_int,))(1)
    owned = hr & 0xffffffff != 0x80010106  # RPC_E_CHANGED_MODE: the UI already has an STA.
    if owned:
        _check(hr, "初始化 Windows 音频接口")
    try:
        yield base
    finally:
        if owned:
            _function(base, "RoUninitialize", (), None)()


class _Policy:
    # ABI of the two Windows.Media.Internal.AudioPolicyConfig factory versions used by
    # EarTrumpet (Interop/MMDeviceAPI/IAudioPolicyConfigFactoryVariantFor*.cs).
    def __init__(self, base, ptr):
        self.ptr = ptr
        self.create_string = _function(base, "WindowsCreateString", (ct.c_wchar_p, _UINT, _OUT))
        self.delete_string = _function(base, "WindowsDeleteString", (_PTR,))
        self.buffer = _function(base, "WindowsGetStringRawBuffer", (_PTR, ct.POINTER(_UINT)), _PTR)
        factory = _function(base, "RoGetActivationFactory", (_PTR, _GUID_REF, _OUT))
        with self.string("Windows.Media.Internal.AudioPolicyConfig") as name:
            for iid in _FACTORIES:
                hr = factory(name, ct.byref(iid), ct.byref(ptr))
                if hr & 0xffffffff != 0x80004002:  # E_NOINTERFACE
                    break
            _check(hr, "打开当前 Windows 版本的应用音频设置")

    @contextmanager
    def string(self, value):
        handle = _PTR()
        if value:
            _check(self.create_string(value, len(value), ct.byref(handle)), "准备 Windows 音频设备名称")
        try:
            yield handle
        finally:
            if handle:
                self.delete_string(handle)

    def get(self, pid, flow, role):
        handle = _PTR()
        try:
            hr = _method(self.ptr, 26, (_UINT, ct.c_int, ct.c_int, _OUT), pid, flow, role, ct.byref(handle))
            _check_preference(hr, "读取应用的音频设备")
            if handle:
                length = _UINT()
                chars = self.buffer(handle, ct.byref(length))
                return ct.wstring_at(chars, length.value) or None
            return None
        finally:
            if handle:
                self.delete_string(handle)

    def set(self, pid, flow, role, device):
        with self.string(device) as handle:
            hr = _method(self.ptr, 25, (_UINT, ct.c_int, ct.c_int, _PTR), pid, flow, role, handle)
            _check_preference(hr, "设置应用的音频设备")


def _equal(first, second):
    return (first or "").casefold() == (second or "").casefold()


def _snapshot(policy, pid):
    return {(flow, role): policy.get(pid, flow, role) for flow in (0, 1) for role in _ROLES}


def _apply(policy, pid, requested):
    previous = _snapshot(policy, pid)
    if all(_equal(previous[key], value) for key, value in requested.items()):
        return False
    try:
        for key, value in requested.items():
            if not _equal(policy.get(pid, *key), value):
                policy.set(pid, *key, value)
        if any(not _equal(policy.get(pid, *key), value) for key, value in requested.items()):
            raise RuntimeError("Windows 未保存应用的麦克风或扬声器设置。")
    except Exception as error:
        # Some Windows builds couple device roles. Restore all six original values.
        for key, value in previous.items():
            try:
                if not _equal(policy.get(pid, *key), value):
                    policy.set(pid, *key, value)
            except Exception:
                pass  # Continue restoring independent endpoints, then verify all of them.
        try:
            restored = all(_equal(policy.get(pid, *key), value) for key, value in previous.items())
        except Exception:
            restored = False
        if not restored:
            raise RuntimeError(f"{error} Windows 未能确认恢复该应用原来的音频设置。") from error
        raise
    return True


@contextmanager
def _live_process(pid):
    if not isinstance(pid, int) or not 0 < pid < 2**32:
        raise RuntimeError("没有找到有效的通话应用进程。")
    kernel = ct.WinDLL("kernel32.dll", winmode=0x800)
    handle = _function(kernel, "OpenProcess", (_UINT, ct.c_int, _UINT), _PTR)(0x101000, 0, pid)
    if not handle:
        raise RuntimeError("无法访问通话应用。请使用当前 Windows 账户重新打开它。")
    try:
        wait = _function(kernel, "WaitForSingleObject", (_PTR, _UINT), _UINT)
        if wait(handle, 0) != 258:
            raise RuntimeError("通话应用已经关闭，请重新打开。")
        yield
    finally:
        _function(kernel, "CloseHandle", (_PTR,), ct.c_int)(handle)


def route_app(pid):
    """Set and verify both routes for a caller-selected app. Return whether settings changed."""
    try:
        with _LOCK, _live_process(pid), _apartment() as base, _com_pointer() as ptr:
            policy = _Policy(base, ptr)
            ports = _port_ids()
            return _apply(policy, pid, {(flow, role): port for flow, port in ports.items() for role in _ROLES})
    except OSError as error:
        raise RuntimeError(f"无法读取 Windows 音频设备（{error}）。") from error


def _device_session_pids(device):
    result = set()
    with _com_pointer() as manager, _com_pointer() as sessions:
        if _method(device, 3, (_GUID_REF, _UINT, _PTR, _OUT), ct.byref(_SESSION_MANAGER), 23,
                   None, ct.byref(manager)) < 0:
            return result
        if _method(manager, 5, (_OUT,), ct.byref(sessions)) < 0:
            return result
        count = ct.c_int()
        _check(_method(sessions, 3, (ct.POINTER(ct.c_int),), ct.byref(count)), "获取应用音频会话数")
        for index in range(count.value):
            with _com_pointer() as session, _com_pointer() as control:
                if _method(sessions, 4, (ct.c_int, _OUT), index, ct.byref(session)) < 0:
                    continue
                state = ct.c_int()
                if _method(session, 3, (ct.POINTER(ct.c_int),), ct.byref(state)) < 0 or state.value == 2:
                    continue
                if _method(session, 0, (_GUID_REF, _OUT), ct.byref(_SESSION_CONTROL), ct.byref(control)) < 0:
                    continue
                pid = _UINT()
                if _method(control, 14, (ct.POINTER(_UINT),), ct.byref(pid)) == 0 and pid.value:
                    result.add(pid.value)
    return result


def audio_session_pids():
    """Read nonexpired, single-process render and capture sessions on active endpoints."""
    with _apartment(), _com_pointer() as enumerator, _com_pointer() as devices:
        ole = ct.WinDLL("ole32.dll", winmode=0x800)
        create = _function(ole, "CoCreateInstance", (_GUID_REF, _PTR, _UINT, _GUID_REF, _OUT))
        _check(create(ct.byref(_ENUMERATOR), None, 23, ct.byref(_ENUMERATOR_IID), ct.byref(enumerator)),
               "打开音频设备列表")
        _check(_method(enumerator, 3, (ct.c_int, _UINT, _OUT), 2, 1, ct.byref(devices)), "列出活动音频设备")
        count = _UINT()
        _check(_method(devices, 3, (ct.POINTER(_UINT),), ct.byref(count)), "读取音频设备数")
        result = set()
        for index in range(count.value):
            with _com_pointer() as device:
                if _method(devices, 4, (_UINT, _OUT), index, ct.byref(device)) >= 0:
                    result.update(_device_session_pids(device))
        return result
