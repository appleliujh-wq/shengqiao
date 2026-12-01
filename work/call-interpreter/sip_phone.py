"""Launch a dedicated portable MicroSIP profile for metered telephone calls."""

from contextlib import contextmanager
import ctypes
import errno
import hashlib
import http.client
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zipfile


VERSION = "3.23.6"
DOWNLOAD_URL = f"https://www.microsip.org/download/MicroSIP-Lite-{VERSION}.zip"
_ARCHIVE_BYTES = 5_189_176
_ARCHIVE_SHA = "7e80bd14d22fb52355fea9d36370874fd64637774d349e47039ca812d7942a89"
_PROGRAM_HASHES = {
    "MicroSIP.exe": "aadf3a92fa4c18a4f334dc4a292470a5bf65b1d319953c8c294ede944e5a11a2",
    "lame_enc.dll": "3f3f5de3086492cb4dcdb69b318e99a2ba67b6cfa294ab58dd5a5e21c50e25a4",
}
_FILES = (*_PROGRAM_HASHES, "License.txt", "MicroSIP.url", "hangup.wav",
          "msgin.wav", "msgout.wav", "ringing.wav", "ringing2.wav", "ringtone.wav")


class SipPhoneError(RuntimeError):
    pass


def normalize_outbound_number(number: str) -> str:
    """Accept a complete international number; never infer a country or area code."""
    if not isinstance(number, str) or len(number) > 80:
        raise ValueError("请输入含国家代码的国际电话号码。")
    compact = re.sub(r"[ ()-]", "", number.strip(" "))
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", compact):
        raise ValueError("请输入 +国家代码 和完整号码，例如秘鲁号码以 +51 开头。")
    if compact.startswith("+51") and not re.fullmatch(r"\+51(?:[1-8][0-9]{7}|9[0-9]{8})", compact):
        raise ValueError("秘鲁手机请填 +51 和以 9 开头的 9 位号码；座机请填 +51 和含区号的 8 位号码。")
    return compact


def _directory() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local or not Path(local).is_absolute():
        raise SipPhoneError("网络电话需要 Windows 和当前用户的本地应用目录。")
    return Path(local) / "CallInterpreter" / "MicroSIP"


def _installed(directory: Path) -> bool:
    if not all((directory / name).is_file() for name in _FILES):
        return False
    for name, expected in _PROGRAM_HASHES.items():
        with (directory / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                return False
    return True


@contextmanager
def _runtime_lock(directory: Path):
    """A process crash releases this Windows byte-range lock automatically."""
    import msvcrt

    with (directory.parent / ".microsip.lock").open("a+b") as file:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise SipPhoneError("另一项网络电话操作正在进行，请稍后再试。") from exc
            raise
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def _download() -> bytes:
    request = urllib.request.Request(DOWNLOAD_URL, headers={"User-Agent": "CallInterpreter"})
    deadline = time.monotonic() + 45
    data = bytearray()
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            while len(data) <= _ARCHIVE_BYTES:
                if time.monotonic() >= deadline:
                    raise TimeoutError()
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                data.extend(chunk)
    except (OSError, http.client.HTTPException) as exc:
        raise SipPhoneError("无法从 MicroSIP 官网下载软电话，请检查网络后重试。") from exc
    if len(data) != _ARCHIVE_BYTES or hashlib.sha256(data).hexdigest() != _ARCHIVE_SHA:
        raise SipPhoneError("官网下载包的 SHA-256 校验失败，请重试或更新声桥。")
    return bytes(data)


def _unpack(data: bytes, stage: Path):
    # Extract only the vendor payload. Updates never replace the profile or call history.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sorted(archive.namelist()) != sorted(_FILES):
            raise SipPhoneError("MicroSIP 下载包内容与预期不符。")
        for name in _FILES:
            with archive.open(name) as source, (stage / name).open("xb") as target:
                shutil.copyfileobj(source, target)
    if not _installed(stage):
        raise SipPhoneError("MicroSIP 程序文件校验失败。")


def _audio_names() -> tuple[str, str]:
    import sounddevice as sd

    # This MicroSIP build uses WinMM device names (up to 31 characters).
    mic = "Voicemeeter Out B2 (VB-Audio Vo"
    speaker = "Voicemeeter Input (VB-Audio Voi"
    try:
        hosts = sd.query_hostapis()
        devices = sd.query_devices()
    except (OSError, sd.PortAudioError):
        return mic, speaker
    for device in devices:
        if hosts[device["hostapi"]]["name"] != "MME":
            continue
        name = device["name"]
        if any(c in name for c in '\r\n"'):
            continue
        folded = name.casefold()
        if device["max_input_channels"] and folded.startswith(("voicemeeter out b2 (", "voicemeeter aux output (")):
            mic = name
        if device["max_output_channels"] and folded.startswith("voicemeeter input ("):
            speaker = name
    return mic, speaker


def _seed_profile(directory: Path, stage: Path):
    profile = directory / "MicroSIP.ini"
    if profile.exists():
        return
    mic, speaker = _audio_names()
    contents = (
        "[Settings]\r\naccountId=0\r\nenableLocalAccount=0\r\nenableLog=0\r\n"
        f'audioInputDevice="{mic}"\r\naudioOutputDevice="{speaker}"\r\naudioRingDevice="{speaker}"\r\n'
    )
    candidate = stage / "initial-profile.tmp"
    candidate.write_bytes(b"\xff\xfe" + contents.encode("utf-16-le"))
    try:
        candidate.rename(profile)  # Windows fails if a profile appeared during setup.
    except FileExistsError:
        pass


def ensure_sip_runtime() -> Path:
    """Prepare the verified portable program and its profile without launching anything."""
    directory = _directory()
    try:
        directory.parent.mkdir(parents=True, exist_ok=True)
        with _runtime_lock(directory):
            ready = _installed(directory)
            if not ready or not (directory / "MicroSIP.ini").is_file():
                with tempfile.TemporaryDirectory(dir=directory.parent, prefix=".microsip-") as temp:
                    stage = Path(temp)
                    payload = stage / "payload"
                    if not ready:
                        payload.mkdir()
                        _unpack(_download(), payload)
                    if not directory.exists():
                        _seed_profile(payload, stage)
                        payload.rename(directory)
                    else:
                        _seed_profile(directory, stage)
                        if not ready:
                            for name in _FILES:
                                (payload / name).replace(directory / name)
    except (OSError, zipfile.BadZipFile) as exc:
        raise SipPhoneError("无法准备网络电话。请从托盘退出专用 MicroSIP，检查目录写入权限后重试。") from exc
    return directory / "MicroSIP.exe"


def _profile_value(profile: Path, section: str, key: str) -> str:
    # Read only the two keys needed for account selection. Do not load SIP passwords.
    get_value = ctypes.windll.kernel32.GetPrivateProfileStringW
    get_value.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                          ctypes.POINTER(ctypes.c_wchar), ctypes.c_uint32, ctypes.c_wchar_p]
    get_value.restype = ctypes.c_uint32
    buffer = ctypes.create_unicode_buffer(1042)
    get_value(section, key, "", buffer, len(buffer), str(profile))
    return buffer.value


def _has_account(directory: Path) -> bool:
    profile = directory / "MicroSIP.ini"
    account_id = _profile_value(profile, "Settings", "accountId")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", account_id):
        return False
    return bool(_profile_value(profile, f"Account{account_id}", "domain").strip())


def _launch(executable: Path, *arguments: str):
    try:
        # The portable build compares full executable paths before forwarding a command.
        subprocess.Popen([str(executable), *arguments], cwd=executable.parent,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise SipPhoneError("无法启动专用 MicroSIP，请再次点击“打开 MicroSIP”。") from exc


def open_sip_phone() -> None:
    """Open or focus the dedicated softphone UI without passing a telephone number."""
    _launch(ensure_sip_runtime())


def dial_sip_number(number: str) -> None:
    """Submit one number after an explicit, confirmed dial action. Never download here."""
    number = normalize_outbound_number(number)
    directory = _directory()
    if not directory.is_dir():
        raise SipPhoneError("请先点击“打开 MicroSIP”，在菜单中添加并启用运营商的 SIP 账户。")
    try:
        with _runtime_lock(directory):
            if not _installed(directory):
                raise SipPhoneError("请先点击“打开 MicroSIP”准备软电话，然后重新拨号。")
            if not _has_account(directory):
                raise SipPhoneError("尚未选中运营商账户。请点击“打开 MicroSIP”，在菜单中添加并启用 SIP 账户。")
            _launch(directory / "MicroSIP.exe", number)
    except OSError as exc:
        raise SipPhoneError("无法读取网络电话配置。请点击“打开 MicroSIP”检查账户后重试。") from exc
