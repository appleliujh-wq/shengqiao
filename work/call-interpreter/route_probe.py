"""User-initiated, local WASAPI test of Banana's two virtual call paths."""

from contextlib import ExitStack
from dataclasses import dataclass
import threading
import time

import numpy as np


_PORTS = (
    ("output", ("Voicemeeter Input",)),
    ("output", ("Voicemeeter AUX Input",)),
    ("input", ("Voicemeeter Out B1", "Voicemeeter Output")),
    ("input", ("Voicemeeter Out B2", "Voicemeeter AUX Output")),
)
_PEAK = 0.025  # -32 dBFS, with smooth attack and release.
_MAX_SECONDS = 4
_MIN_CORRELATION = 0.63  # One of three isolated sweeps alone scores at most 0.58.
_SWEEPS = (
    ((490, 1120), (1020, 570), (660, 1210)),
    ((2200, 1350), (1410, 2330), (2290, 1530)),
)


@dataclass(frozen=True)
class _Port:
    index: int
    rate: int
    channels: int


def _select_ports(devices, hosts):
    ports = []
    for direction, aliases in _PORTS:
        matches = []
        for index, device in enumerate(devices):
            if hosts[device["hostapi"]]["name"].casefold() != "windows wasapi":
                continue
            channels = device[f"max_{direction}_channels"]
            name, _, driver = device["name"].strip().casefold().partition(" (")
            if not channels or name not in (alias.casefold() for alias in aliases):
                continue
            if driver and "vb-audio" not in driver:
                continue
            rate = int(device["default_samplerate"])
            if not 8000 <= rate <= 384000:
                raise ValueError(f"{aliases[0]} 的设备采样率异常，请检查 Windows 声音设置。")
            matches.append(_Port(index, rate, min(2, channels)))
        if len(matches) != 1:
            reason = "找不到" if not matches else "发现多个同名端点，无法唯一确定"
            raise ValueError(f"{reason} WASAPI 设备 {aliases[0]}。请检查 Banana 是否已安装并启用，"
                             "首次安装后需重启 Windows。")
        ports.append(matches[0])
    return ports


def _signature(rate, route):
    t = np.arange(round(rate * 0.47)) / rate
    signal = np.zeros(len(t), dtype=np.float32)
    duration = 0.11
    for i, (start, end) in enumerate(_SWEEPS[route]):
        offset = t - i * 0.18
        mask = (offset >= 0) & (offset < duration)
        u = offset[mask]
        phase = 2 * np.pi * (start * u + (end - start) * u**2 / (2 * duration))
        signal[mask] = _PEAK * np.sin(np.pi * u / duration)**2 * np.sin(phase)
    return signal


class _Capture:
    def __init__(self, port, fire):
        self.fire = fire
        self.samples = np.empty((port.rate * _MAX_SECONDS, port.channels), dtype=np.float32)
        self.written = 0
        self.broken = False

    def record(self, data, frames, timing, status):
        end = self.written + frames
        if end > len(self.samples) or (self.fire.is_set() and status.input_overflow):
            self.broken = True
        if end <= len(self.samples):
            self.samples[self.written:end] = data
            self.written = end


def _record_route(sd, source, buses, route):
    probe = _signature(source.rate, route)
    fire = threading.Event()
    captures = [_Capture(bus, fire) for bus in buses]
    output_frames = position = 0
    underrun = False

    def play(data, frames, timing, status):
        nonlocal output_frames, position, underrun
        data.fill(0)
        if fire.is_set() and position < len(probe):
            underrun |= status.output_underflow
            count = min(frames, len(probe) - position)
            data[:count] = probe[position:position + count, None]
            position += count
        output_frames += frames

    def wait(until):
        while True:
            if underrun or any(capture.broken for capture in captures):
                raise RuntimeError("虚拟声卡的测试音流出现中断。请关闭占用设备的软件后重试。")
            if until():
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("等待虚拟声卡音频超时。请打开 Banana，确认音频引擎已启动后重试。")
            time.sleep(0.01)

    with ExitStack() as stack:
        streams = []
        settings = [(bus, sd.InputStream, capture.record) for bus, capture in zip(buses, captures)]
        settings.append((source, sd.OutputStream, play))
        for port, factory, callback in settings:
            stream = factory(device=port.index, channels=port.channels, samplerate=port.rate,
                             dtype="float32", callback=callback)
            stack.callback(stream.close)
            streams.append(stream)
        deadline = time.monotonic() + _MAX_SECONDS
        for stream in streams:
            stream.start()
            stack.callback(stream.abort)
        wait(lambda: output_frames >= source.rate * 0.15 and
             all(c.written >= b.rate * 0.15 for c, b in zip(captures, buses)))
        fire.set()
        wait(lambda: position == len(probe))
        # Count the tail separately on each bus. A stalled capture must never
        # be mistaken for a quiet, isolated bus.
        ends = [c.written + round(b.rate * 0.65) for c, b in zip(captures, buses)]
        wait(lambda: all(c.written >= end for c, end in zip(captures, ends)))
    return [c.samples[:end] for c, end in zip(captures, ends)]


def _match(samples, rate, route):
    """Find the maximum matched gain over both channels and all possible delays."""
    # Set a common analysis bandwidth and bound FFT size even for 192 kHz ports.
    stride = max(1, int(rate // 12000))
    size = len(samples) // stride * stride
    samples = samples[:size].reshape(-1, stride, samples.shape[1]).mean(axis=1)
    ref = _signature(rate / stride, route).astype(np.float64)
    if len(samples) < len(ref) or not np.isfinite(samples).all():
        raise RuntimeError("虚拟声卡返回的音频不完整，请检查 Banana 音频引擎后重试。")
    length = 1 << (len(samples) + len(ref) - 2).bit_length()
    kernel = np.fft.rfft(ref[::-1], length)
    ref_energy = np.dot(ref, ref)
    best_gain = coherence = 0.0
    for channel in samples.T:
        dots = np.fft.irfft(np.fft.rfft(channel, length) * kernel, length)[len(ref)-1:len(channel)]
        peak = np.argmax(np.abs(dots))
        gain = abs(dots[peak]) / ref_energy
        if gain > best_gain:
            best_gain = gain
            window = channel[peak:peak + len(ref)].astype(np.float64)
            coherence = abs(dots[peak]) / np.sqrt(np.dot(window, window) * ref_energy)
    return best_gain, coherence


def _check_recordings(recordings, buses, route):
    matches = [_match(samples, bus.rate, route) for samples, bus in zip(recordings, buses)]
    gain, correlation = matches[route]
    leak, other_correlation = matches[1 - route]
    strip = ("VAIO", "AUX")[route]
    target, other = ("B1", "B2") if route == 0 else ("B2", "B1")
    if gain < 0.01 or correlation < _MIN_CORRELATION:
        if leak >= 0.01 and other_correlation >= _MIN_CORRELATION:
            raise ValueError(f"{strip} 的测试音出现在 {other}，未能在 {target} 确认。"
                             f"请在 Banana 的 {strip} 通道只点亮 {target}。")
        raise ValueError(f"未能在 {target} 确认 {strip} 的测试音。请暂停其他声音，检查 {strip} → {target}、"
                         "通道与总线的静音按钮及音量推子，再重试。")
    # At least 30 dB of isolation, also relative to the generated tone so an
    # excessively amplified intended path cannot hide a full-volume wrong send.
    if leak > min(1.0, gain) * 10**(-30 / 20):
        if other_correlation >= 0.3:
            raise ValueError(f"{strip} 的测试音同时进入了 {target} 和 {other}。"
                             f"请关闭 {strip} 通道的 {other} 按钮，再重试。")
        raise ValueError(f"{other} 上有其他声音干扰，无法确认 {strip} 的线路隔离。"
                         "请暂停其他声音并检查 Banana 路由后重试。")


def check_call_routes():
    """Run only on an explicit pre-call test action, off the UI thread."""
    try:
        import sounddevice as sd
    except (ImportError, OSError) as error:
        raise RuntimeError("无法载入本机音频组件，请重新安装声桥后再测试。") from error

    try:
        vaio, aux, b1, b2 = _select_ports(sd.query_devices(), sd.query_hostapis())
        for route, source in enumerate((vaio, aux)):
            recordings = _record_route(sd, source, (b1, b2), route)
            _check_recordings(recordings, (b1, b2), route)
    except (sd.PortAudioError, OSError) as error:
        raise RuntimeError(f"无法使用 Banana 虚拟声卡。请确认设备已启用且未被独占后重试。({error})") from error
    return "本机测试通过。VAIO → B1、AUX → B2 均收到各自测试音，未检测到明显串音。"
