"""Read a local enrollment recording with the Windows Media Foundation audio decoder."""

import ctypes as ct
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import UUID

import numpy as np


_PTR = ct.c_void_p
_OUT = ct.POINTER(_PTR)
_UINT = ct.c_uint32
_GUID = ct.c_ubyte * 16
_GUID_REF = ct.POINTER(_GUID)
_RATE = 16000
_MAX_FILE = 64 * 1024 * 1024
_DURATION_ERROR = "请选择 6 至 60 秒的个人录音，推荐连续朗读 10 至 20 秒。"


def _guid(value):
    return _GUID.from_buffer_copy(UUID(value).bytes_le)


_MAJOR = _guid('48eba18e-f8c9-4687-bf11-0a74c9f96a8f')
_AUDIO = _guid('73647561-0000-0010-8000-00aa00389b71')
_SUBTYPE = _guid('f7e34c9a-42e8-4714-b74b-cb29d72c35e5')
_PCM = _guid('00000001-0000-0010-8000-00aa00389b71')
_CHANNELS = _guid('37e48bf5-645e-4c5b-89de-ada9e29b696a')
_SAMPLE_RATE = _guid('5faeeae7-0290-4c31-9e8a-c534f68d9dba')
_BITS = _guid('f2deb57f-40fa-4764-aa33-ed4f2d1ff669')
_FIRST_AUDIO = 0xfffffffd


def _check(code):
    if code < 0:
        raise ValueError(f"Windows 无法解码这段录音（0x{code & 0xffffffff:08X}）。请导出为普通 M4A、MP3 或 WAV 后重试。")


def _method(obj, slot, types, *args):
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_PTR))).contents
    function = ct.WINFUNCTYPE(ct.c_long, _PTR, *types)(table[slot])
    return function(obj, *args)


@contextmanager
def _com_pointer():
    ptr = _PTR()
    try:
        yield ptr
    finally:
        if ptr:
            _method(ptr, 2, ())  # IUnknown::Release


def _function(library, name, args, result=ct.c_long):
    fn = getattr(library, name)
    fn.argtypes, fn.restype = args, result
    return fn


def _boxes(data, start, end):
    """Walk an ISO media container without copying its payload or entering media data."""
    while start < end:
        size = int.from_bytes(data[start:start + 4], 'big')
        kind = data[start + 4:start + 8]
        header = 8
        if size == 1:
            header = 16
            size = int.from_bytes(data[start + 8:start + 16], 'big')
        elif size == 0:
            size = end - start
        if size < header or start + size > end:
            raise ValueError("M4A 录音不完整，请从录音应用重新导出。")
        yield kind, start + header, start + size
        start += size


def _require_self_contained_m4a(data):
    # Reject QuickTime reference movies and non-local track data before invoking the decoder.
    child = {b'file': b'moov', b'moov': b'trak', b'trak': b'mdia', b'mdia': b'minf',
             b'minf': b'dinf'}
    def visit(parent, start, end):
        for kind, left, right in _boxes(data, start, end):
            if kind == b'rmra' and parent == b'moov':
                raise ValueError("这个 M4A 引用了外部媒体。请导出包含录音内容的普通音频文件。")
            if kind == b'dref' and parent == b'dinf':
                # A dref FullBox contains version/flags, entry count, then data entries.
                for _, entry, limit in _boxes(data, left + 8, right):
                    if limit - entry < 4 or not data[entry + 3] & 1:
                        raise ValueError("这个 M4A 引用了外部媒体。请导出包含录音内容的普通音频文件。")
            elif child.get(parent) == kind:
                visit(kind, left, right)
    visit(b'file', 0, len(data))


def _read_samples(reader, stop, padding_frames):
    pcm = bytearray()
    empty = 0
    while not stop.is_set():
        with ExitStack() as stack:
            sample = stack.enter_context(_com_pointer())
            flags = _UINT()
            _check(_method(reader, 9, (_UINT, _UINT, _PTR, ct.POINTER(_UINT), _PTR, _OUT),
                           _FIRST_AUDIO, 0, None, ct.byref(flags), None, ct.byref(sample)))  # ReadSample
            if flags.value & 0x21:  # ERROR or CURRENTMEDIATYPECHANGED
                raise ValueError("录音中途出现错误或音频格式变化，请重新导出录音文件。")
            if sample:
                buffer = stack.enter_context(_com_pointer())
                _check(_method(sample, 41, (_OUT,), ct.byref(buffer)))  # ConvertToContiguousBuffer
                address, length = _PTR(), _UINT()
                _check(_method(buffer, 3, (_OUT, _PTR, ct.POINTER(_UINT)), ct.byref(address), None,
                               ct.byref(length)))  # IMFMediaBuffer::Lock
                try:
                    if length.value % 2:
                        raise ValueError("录音的音频数据不完整。")
                    if len(pcm) + length.value > (60 * _RATE + padding_frames) * 2:
                        raise ValueError(_DURATION_ERROR)
                    pcm.extend(ct.string_at(address, length.value))
                finally:
                    _check(_method(buffer, 4, ()))  # Unlock
                empty = 0 if length.value else empty + 1
            else:
                empty += 1
            if flags.value & 2:  # ENDOFSTREAM can accompany the final sample
                if len(pcm) < 6 * _RATE * 2:
                    raise ValueError(_DURATION_ERROR)
                frames = np.frombuffer(pcm, dtype='<i2')[:60 * _RATE]
                return frames.astype(np.float32) / np.float32(32768)
            if empty > 512:
                raise ValueError("没有读到连续的音频，请重新导出录音文件。")
    return None


def _decode(data, stop, padding_frames):
    with ExitStack() as stack:
        # Explicit system32 loading keeps codecs/runtime a Windows dependency only.
        ole, mf, rw, shell = (ct.WinDLL(name, winmode=0x800) for name in (
            'ole32.dll', 'mfplat.dll', 'mfreadwrite.dll', 'shlwapi.dll'))
        hr = _function(ole, 'CoInitializeEx', (_PTR, _UINT))(None, 0)
        if hr & 0xffffffff != 0x80010106:  # A caller already using STA may keep using it.
            _check(hr)
            stack.callback(_function(ole, 'CoUninitialize', (), None))
        _check(_function(mf, 'MFStartup', (_UINT, _UINT))(0x00020070, 1))  # MFSTARTUP_NOSOCKET
        stack.callback(_function(mf, 'MFShutdown', ()))

        # The source has no URL or base path. The decoder only receives our bounded local bytes.
        memory = stack.enter_context(_com_pointer())
        memory.value = _function(shell, 'SHCreateMemStream', (ct.c_char_p, _UINT), _PTR)(data, len(data))
        if not memory:
            raise MemoryError("没有足够内存打开录音。")
        stream = stack.enter_context(_com_pointer())
        _check(_function(mf, 'MFCreateMFByteStreamOnStream', (_PTR, _OUT))(memory, ct.byref(stream)))
        reader = stack.enter_context(_com_pointer())
        _check(_function(rw, 'MFCreateSourceReaderFromByteStream', (_PTR, _PTR, _OUT))(
            stream, None, ct.byref(reader)))
        _check(_method(reader, 4, (_UINT, ct.c_int), 0xfffffffe, 0))  # Deselect all streams.
        _check(_method(reader, 4, (_UINT, ct.c_int), _FIRST_AUDIO, 1))

        media_type = stack.enter_context(_com_pointer())
        _check(_function(mf, 'MFCreateMediaType', (_OUT,))(ct.byref(media_type)))
        for key, value in ((_MAJOR, _AUDIO), (_SUBTYPE, _PCM)):
            _check(_method(media_type, 24, (_GUID_REF, _GUID_REF), ct.byref(key), ct.byref(value)))
        for key, value in ((_CHANNELS, 1), (_SAMPLE_RATE, _RATE), (_BITS, 16)):
            _check(_method(media_type, 21, (_GUID_REF, _UINT), ct.byref(key), value))
        _check(_method(reader, 7, (_UINT, _PTR, _PTR), _FIRST_AUDIO, None, media_type))  # SetCurrentMediaType
        return _read_samples(reader, stop, padding_frames)


def load_voice_file(path, stop):
    """Return mono 16 kHz float32 audio, or None if the enrollment was cancelled."""
    if stop.is_set():
        return None
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in ('.m4a', '.wav', '.mp3') or not path.is_file():
        raise ValueError("请选择电脑上的 M4A、WAV 或 MP3 录音文件。")
    with path.open('rb') as stream:
        if path.stat().st_size > _MAX_FILE:
            raise ValueError("录音文件过大。请截取 10 至 20 秒、大小不超过 64 MB 的片段。")
        data = stream.read(_MAX_FILE + 1)
    if len(data) > _MAX_FILE:
        raise ValueError("录音文件超过 64 MB，请截取一段后重试。")
    header = data[:12]
    valid = {'.wav': header[:4] in (b'RIFF', b'RF64') and header[8:12] == b'WAVE',
             '.m4a': header[4:8] == b'ftyp',
             '.mp3': header.startswith(b'ID3') or len(header) >= 2 and header[0] == 255 and header[1] & 224 == 224}
    if not valid[ext]:
        raise ValueError("录音内容与扩展名不符或文件已损坏，请从录音应用重新导出。")
    if ext == '.m4a':
        _require_self_contained_m4a(data)
    if stop.is_set():
        return None
    try:
        # Source Reader may expose trailing codec frames on a nominal 60-second recording.
        padding_frames = 0 if ext == '.wav' else round(0.12 * _RATE)
        return _decode(data, stop, padding_frames)
    except (OSError, AttributeError) as exc:
        raise ValueError("无法使用 Windows 媒体组件解码录音。请检查系统的媒体功能包。") from exc
