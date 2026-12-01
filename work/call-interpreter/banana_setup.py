"""Configure the installed Banana mixer through VB-Audio's Voicemeeter Remote API."""

import ctypes as ct
import os
from pathlib import Path
import re
import threading
import time


MANUAL_STEPS = (
    "1. 从 Windows 开始菜单打开 Voicemeeter Banana。若尚未安装，请安装官网的 Banana 并重启电脑。\n"
    "2. 在 Banana 右上方点 A1，选 MME 下的实体耳机，以便翻译软件也能使用它。\n"
    "3. 在两个虚拟输入通道中，Voicemeeter VAIO 只点亮 B1，Voicemeeter AUX 只点亮 B2。"
    "关闭会向 B1、B2 混入其他音频的路由，确认这两路未静音且推子在 0 dB 附近。\n"
    "4. 在通话软件中，扬声器选 Voicemeeter Input，麦克风选 Voicemeeter Out B2"
    "（旧版名为 Voicemeeter Aux Output）。再回到翻译软件配置或测试。"
)


class BananaSetupError(RuntimeError):
    pass


_HARDWARE_ROUTES = {
    f"Strip[{index}].{bus}": f"硬件输入 {index + 1} → {bus}"
    for index in range(3) for bus in ("B1", "B2")
}


class BananaRouteConflict(BananaSetupError):
    def __init__(self, routes):
        self.routes = tuple(routes)
        labels = "\n".join(f"  • {_HARDWARE_ROUTES[key]}" for key in self.routes)
        super().__init__(
            f"Banana 中以下发送按钮已点亮：\n{labels}\n\n"
            "B1 用于接收客户原声，B2 用于发送给客户的译音。继续配置会关闭上面列出的按钮，"
            "这些硬件输入将停止向相应总线发送声音。"
        )


_SESSION = threading.Lock()
_A1_NAME = "Bus[0].Device.name"
_A1_RATE = "Bus[0].Device.sr"
_A1_MME = "Bus[0].Device.mme"
_INTERNAL_CLOCK_VERSION = 0x02010101  # Banana 2.1.1.1 introduced an internal clock.
_VIRTUAL_ROUTE = {
    f"Strip[{strip}].{bus}": int(bus == destination)
    for strip, destination in ((3, "B1"), (4, "B2"))
    for bus in ("A1", "A2", "A3", "B1", "B2")
}


def _dll_path():
    if os.name != "nt":
        raise BananaSetupError("Voicemeeter Banana 需要 Windows。")
    import winreg

    filename = "VoicemeeterRemote64.dll" if ct.sizeof(ct.c_void_p) == 8 else "VoicemeeterRemote.dll"
    key = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
           r"\VB:Voicemeeter {17359A74-1236-5467}")
    roots = []
    for registry_view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | registry_view) as k:
                command = winreg.QueryValueEx(k, "UninstallString")[0]
        except OSError:
            continue
        executable = re.match(r'^\s*"?(.+?\.exe)(?:"|\s|$)', command, re.I)
        if executable:
            roots.append(Path(os.path.expandvars(executable[1])).parent)
    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(var):
            roots.append(Path(os.environ[var]) / "VB" / "Voicemeeter")
    for root in roots:
        candidate = root / filename
        if root.is_absolute() and candidate.is_file():
            return candidate
    raise BananaSetupError("找不到 Voicemeeter Remote。请安装 Voicemeeter Banana，重启 Windows 后再配置。")


def _checked(code, operation):
    if code != 0:
        raise BananaSetupError(f"{operation}失败（Voicemeeter 返回 {code}）。")


class _Remote:
    """Only the named exports of the DLL in the machine's installation folder are used."""

    def __init__(self):
        dll_path = _dll_path()
        dll = ct.WinDLL(str(dll_path))
        long_out = ct.POINTER(ct.c_long)
        wide_out = ct.POINTER(ct.c_wchar)
        args = {
            "Login": (), "Logout": (), "RunVoicemeeter": (ct.c_long,),
            "GetVoicemeeterType": (long_out,), "GetVoicemeeterVersion": (long_out,),
            "IsParametersDirty": (),
            "GetParameterFloat": (ct.c_char_p, ct.POINTER(ct.c_float)),
            "GetParameterStringW": (ct.c_char_p, wide_out),
            "SetParameterStringW": (ct.c_char_p, ct.c_wchar_p),
            "SetParameters": (ct.c_char_p,),
            "Output_GetDeviceNumber": (),
            "Output_GetDeviceDescW": (ct.c_long, long_out, wide_out, wide_out),
        }
        for name, signature in args.items():
            func = getattr(dll, "VBVMR_" + name)
            func.argtypes = signature
            func.restype = ct.c_long
            setattr(self, name, func)

    def connect(self, launch):
        if launch:
            _checked(self.RunVoicemeeter(2), "启动 Voicemeeter Banana")
        end = time.monotonic() + 12
        kind = ct.c_long()
        while time.monotonic() < end:
            if self.IsParametersDirty() >= 0 and self.GetVoicemeeterType(ct.byref(kind)) == 0 and kind.value:
                if kind.value != 2:
                    raise BananaSetupError("当前运行的是其他版本的 Voicemeeter。请先退出它，再打开 Banana。")
                return
            time.sleep(0.1)
        raise BananaSetupError("Banana 未响应。请打开它并关闭启动弹窗，等主界面出现后重试。")

    def sync(self):
        if self.IsParametersDirty() < 0:
            raise BananaSetupError("与 Voicemeeter Banana 的连接中断。请打开 Banana 后重试。")

    def version(self):
        result = ct.c_long()
        _checked(self.GetVoicemeeterVersion(ct.byref(result)), "读取 Banana 版本")
        return result.value

    def number(self, name):
        value = ct.c_float()
        _checked(self.GetParameterFloat(name.encode("ascii"), ct.byref(value)), f"读取 {name}")
        return value.value

    def string(self, name):
        value = ct.create_unicode_buffer(512)
        _checked(self.GetParameterStringW(name.encode("ascii"), value), f"读取 {name}")
        return value.value.strip()

    def set_a1(self, name):
        _checked(self.SetParameterStringW(_A1_MME.encode("ascii"), name), "设置 A1 耳机")

    def set_routes(self, values):
        if values:
            script = "\n".join(f"{key}={value}" for key, value in values.items())
            _checked(self.SetParameters(script.encode("ascii")), "设置通道路由")

    def mme_outputs(self):
        count = self.Output_GetDeviceNumber()
        if count < 0:
            raise BananaSetupError("Banana 无法列出播放设备。请检查耳机连接后重试。")
        outputs = []
        for index in range(count):
            kind = ct.c_long()
            name = ct.create_unicode_buffer(256)
            _checked(self.Output_GetDeviceDescW(index, ct.byref(kind), name, None), "读取播放设备列表")
            if kind.value == 1:  # VBVMR_DEVTYPE_MME is shared with the app's WASAPI player.
                outputs.append(name.value)
        return outputs


def _device_name(text):
    return re.sub(r"^(?:mme|wdm|ks|asio)\s*:\s*", "", text.strip(), flags=re.I).casefold()


def _mixer_endpoint(name):
    return re.search(r"voicemeeter|vb-audio (?:virtual )?cable|\bcable(?:-[a-d])? input\b", name, re.I)


def _wait_for(remote, condition, seconds=3):
    end = time.monotonic() + seconds
    while True:
        remote.sync()
        if condition():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.08)


def _live_hardware_sends(remote):
    collisions = []
    for index in range(3):
        strip = f"Strip[{index}]"
        if remote.number(f"{strip}.Mute"):
            continue
        # A strip with no named hardware device can still receive ASIO, VAIO
        # extension or VBAN audio. Any live send to a call bus is a conflict.
        for bus in ("B1", "B2"):
            key = f"{strip}.{bus}"
            if remote.number(key):
                collisions.append(key)
    return tuple(collisions)


def _approved_sends(remote, approved_routes):
    live = _live_hardware_sends(remote)
    if any(key not in approved_routes for key in live):
        raise BananaRouteConflict(live)
    return {key: 0 for key in live}


def _check_other_audio(remote):
    solos = [bool(remote.number(f"Strip[{i}].Solo")) for i in range(5)]
    if any(solos) and not all(solos[3:]):
        raise BananaSetupError("有通道开启了 SOLO，可能屏蔽译音。请在 Banana 中关闭 SOLO 后重试。")
    for param, label in (("Strip[3]", "VAIO"), ("Strip[4]", "AUX"), ("Bus[3]", "B1"), ("Bus[4]", "B2")):
        if remote.number(param + ".Mute") or remote.number(param + ".Gain") <= -59:
            raise BananaSetupError(f"Banana 的 {label} 已静音或推子在最低位置。请取消静音并调高音量。")
    for bus, label in ((3, "B1"), (4, "B2")):
        if remote.number(f"Bus[{bus}].mode.Composite"):
            raise BananaSetupError(f"Banana 的 {label} 使用了 Composite 自定义映射。请把该总线切换为 Normal。")


def _configure(remote, headset_name, approved_routes=()):
    remote.sync()
    _check_other_audio(remote)
    _approved_sends(remote, approved_routes)
    previous_a1 = remote.string(_A1_NAME)
    selected = None
    if previous_a1:
        if _mixer_endpoint(previous_a1):
            raise BananaSetupError("Banana 的 A1 指向了虚拟声卡。请在 A1 选择 MME 实体耳机，再点配置。")
        if not _wait_for(remote, lambda: remote.number(_A1_RATE) > 0):
            raise BananaSetupError("Banana 的 A1 设备未就绪。请在 A1 重新选择已连接的 MME 实体耳机。")
    else:
        # WinMM names can be truncated. In that case a modern Banana can use its
        # internal clock; guessing a partial match could select another headset.
        target = _device_name(headset_name)
        matches = [name for name in remote.mme_outputs() if target and _device_name(name) == target
                   and not _mixer_endpoint(name)]
        if len(matches) == 1:
            selected = matches[0]
        elif remote.version() < _INTERNAL_CLOCK_VERSION:
            raise BananaSetupError("无法为 A1 匹配唯一的 MME 耳机。请在 Banana 右上角 A1 手动选择实体耳机。")

    tried_a1 = tried_routes = False
    try:
        if selected:
            tried_a1 = True
            remote.set_a1(selected)
            if not _wait_for(remote, lambda: _device_name(remote.string(_A1_NAME)) == _device_name(selected)
                             and remote.number(_A1_RATE) > 0, seconds=5):
                raise BananaSetupError("Banana 未能打开所选耳机。请在 A1 手动选择 MME 耳机。")
        # Opening A1 may take seconds. Recheck the live sends immediately before
        # the atomic batch, honoring only the specific keys the user approved.
        remote.sync()
        hardware = _approved_sends(remote, approved_routes)
        target = _VIRTUAL_ROUTE | hardware
        original = {key: int(remote.number(key)) for key in target}
        needed = {key: value for key, value in target.items() if original[key] != value}
        if needed:
            tried_routes = True
            remote.set_routes(needed)
        if not _wait_for(remote, lambda: all(remote.number(key) == value for key, value in target.items())):
            raise BananaSetupError("Banana 未确认两条通话路由。请按手动配置步骤检查 B1、B2。")
        live = _live_hardware_sends(remote)
        if live:
            # Rollback below will re-enable the sends that were just cleared.
            raise BananaRouteConflict(key for key in _HARDWARE_ROUTES if key in live or key in hardware)
    except (BananaSetupError, OSError) as error:
        try:
            if tried_routes:
                remote.set_routes({key: original[key] for key in needed})
            if tried_a1:
                remote.set_a1("")
            if not _wait_for(remote, lambda: (not tried_routes or all(remote.number(k) == original[k] for k in needed))
                             and (not tried_a1 or not remote.string(_A1_NAME))):
                raise BananaSetupError("恢复超时")
        except (BananaSetupError, OSError) as rollback_error:
            raise BananaSetupError(f"{error} 恢复原配置未获确认。请在 Banana 检查 A1 设备、两个虚拟通道及硬件输入的 B1、B2。") from rollback_error
        raise
    clock = f"A1 为 {previous_a1 or selected}" if previous_a1 or selected else "A1 留空，使用 Banana 内部时钟"
    return f"已核对通话路由：VAIO → B1，AUX → B2。{clock}。"


def configure_banana(headset_name: str = "", approved_routes=()) -> str:
    """Start Banana if necessary and verify its two virtual strips. Run off the UI thread."""
    with _SESSION:
        try:
            remote = _Remote()
            login = remote.Login()
            if login not in (0, 1):
                _checked(login, "连接 Voicemeeter")
            try:
                remote.connect(launch=login == 1)
                return _configure(remote, headset_name, tuple(approved_routes))
            finally:
                remote.Logout()
        except (OSError, AttributeError) as error:
            raise BananaSetupError(f"无法使用 Voicemeeter Remote。请检查 Banana 安装后重试。({error})") from error
