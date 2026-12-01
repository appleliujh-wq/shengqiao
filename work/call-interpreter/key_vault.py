"""Store opt-in translation keys in the current user's Windows Credential Manager."""

import ctypes
from ctypes import wintypes
from functools import lru_cache


_GENERIC = 1
_PERSIST_LOCAL_MACHINE = 2
_NOT_FOUND = 1168
_MAX_BLOB_BYTES = 5 * 512
_BYTE = ctypes.c_ubyte


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(_BYTE)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


_CredentialPtr = ctypes.POINTER(_Credential)


@lru_cache(maxsize=1)
def _api():
    dll = ctypes.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
    dll.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_CredentialPtr)]
    dll.CredWriteW.argtypes = [_CredentialPtr, wintypes.DWORD]
    dll.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    for method in (dll.CredReadW, dll.CredWriteW, dll.CredDeleteW):
        method.restype = wintypes.BOOL
    dll.CredFree.argtypes = [ctypes.c_void_p]
    dll.CredFree.restype = None
    return dll


class KeyVault:
    def __init__(self, namespace="Shengqiao/Translation"):
        self.namespace = namespace

    def _target(self, provider_id):
        if provider_id not in ("volc", "openai"):
            raise ValueError("未知的翻译服务。")
        return f"{self.namespace}/{provider_id}"

    def read(self, provider_id):
        target = self._target(provider_id)
        dll = _api()
        result = _CredentialPtr()
        if not dll.CredReadW(target, _GENERIC, 0, ctypes.byref(result)):
            code = ctypes.get_last_error()
            if code == _NOT_FOUND:
                return None
            raise ctypes.WinError(code, "无法读取此电脑保存的翻译 API Key。")
        try:
            record = result.contents
            size = record.CredentialBlobSize
            if not record.CredentialBlob or not 0 < size <= _MAX_BLOB_BYTES or size % 2:
                raise OSError("已保存的翻译 API Key 无法读取。")
            try:
                return ctypes.string_at(record.CredentialBlob, size).decode("utf-16-le")
            except UnicodeDecodeError:
                raise OSError("已保存的翻译 API Key 无法读取。") from None
            finally:
                ctypes.memset(record.CredentialBlob, 0, size)
        finally:
            dll.CredFree(result)

    def write(self, provider_id, key):
        target = self._target(provider_id)
        if not isinstance(key, str) or not key.strip() or "\0" in key:
            raise ValueError("请输入有效的翻译 API Key。")
        if len(key) > _MAX_BLOB_BYTES // 2:
            raise ValueError("翻译 API Key 超过 Windows 凭据管理器的长度限制。")
        try:
            raw = bytearray(key, "utf-16-le")
        except UnicodeEncodeError:
            raise ValueError("翻译 API Key 含有无效字符。") from None
        buf = (_BYTE * len(raw)).from_buffer(raw)
        try:
            if len(raw) > _MAX_BLOB_BYTES:
                raise ValueError("翻译 API Key 超过 Windows 凭据管理器的长度限制。")
            record = _Credential(Type=_GENERIC, TargetName=target, UserName=provider_id,
                                 CredentialBlobSize=len(raw), CredentialBlob=buf, Persist=_PERSIST_LOCAL_MACHINE)
            if not _api().CredWriteW(ctypes.byref(record), 0):
                raise ctypes.WinError(ctypes.get_last_error(), "无法在此电脑保存翻译 API Key。")
        finally:
            ctypes.memset(buf, 0, len(raw))

    def delete(self, provider_id):
        target = self._target(provider_id)
        if not _api().CredDeleteW(target, _GENERIC, 0):
            code = ctypes.get_last_error()
            if code != _NOT_FOUND:
                raise ctypes.WinError(code, "无法删除此电脑保存的翻译 API Key。")
