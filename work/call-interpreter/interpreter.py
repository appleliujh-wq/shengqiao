import asyncio
import base64
from contextlib import AsyncExitStack, ExitStack
import json
import os
import queue
from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from urllib.parse import urlencode
from tkinter import filedialog, messagebox

import numpy as np
import sounddevice as sd
from websockets.asyncio.client import connect
from websockets.protocol import State

import volc_ast
import sip_phone
from banana_setup import BananaRouteConflict, configure_banana, MANUAL_STEPS
from call_channels import CallChannels
from connection_view import SettingsView
from key_vault import KeyVault
from languages import LANGUAGES
from probe_feedback import connection_failure
from route_probe import check_call_routes
from quota_monitor import BALANCE, QuotaMonitor
from speaker_gate import SpeakerGate, load_profile, make_profile, save_profile
from tutorial import FirstCallTutorial
from translation_keys import TranslationKeys
from voice_capture import final_packets, record_sample, upload_packet
from voice_encoder import SpeakerEncoder
from voice_file import load_voice_file
from call_audio_monitor import CallAudioMonitor
from workbench import Workbench

RATE = 24_000
URL = "wss://api.openai.com/v1/realtime/translations?model=gpt-realtime-translate"
VOLC = "火山引擎 · 豆包同声传译 2.0"
OPENAI = "OpenAI · Realtime Translate"


class Resampler:
    """Keep the sample clock continuous across audio packets."""

    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.consumed = 0
        self.produced = 0
        self.previous = np.empty(0, dtype=np.int16)

    def convert(self, samples):
        if self.source == self.target or not samples.size:
            return samples
        first = self.consumed - len(self.previous)
        self.consumed += len(samples)
        end = ((self.consumed - 1) * self.target) // self.source + 1
        positions = np.arange(self.produced, end) * self.source / self.target - first
        values = np.concatenate((self.previous, samples))
        self.previous = samples[-1:].copy()
        self.produced = end
        return np.rint(np.interp(positions, np.arange(len(values)), values)).astype("<i2")


def device_format(index, is_input):
    device = sd.query_devices(index)
    direction = "input" if is_input else "output"
    if not device[f"max_{direction}_channels"]:
        raise ValueError(f"设备不支持{direction}：{device['name']}")
    return int(device["default_samplerate"]), min(2, device[f"max_{direction}_channels"])


class AudioRoute:
    def __init__(self, source, destination, api_rate=RATE, packet_ms=200):
        self.source, self.destination = source, destination
        self.input_rate, self.input_channels = device_format(source, True)
        self.output_rate, self.output_channels = device_format(destination, False)
        self.blocksize = round(self.input_rate * packet_ms / 1000)
        self.api_rate = api_rate
        self.packet_frames = round(api_rate * packet_ms / 1000)
        self.speaker_gate = None
        self.to_api = Resampler(self.input_rate, api_rate)
        self.from_api = Resampler(api_rate, self.output_rate)
        self.capture = queue.Queue(maxsize=1600 // packet_ms)
        self.playback = bytearray()
        self.lock = threading.Lock()
        self.input_level = 0
        self.output_level = 0
        self.output_level_at = 0
        self.audio_error = ""

    def record(self, audio, frames, timing, status):
        try:
            self.capture.put_nowait(bytes(audio))
        except queue.Full:
            self.audio_error = "输入音频积压，请检查网络并重新开始。"

    def play(self, audio, frames, timing, status):
        with self.lock:
            count = min(len(audio), len(self.playback))
            chunk = self.playback[:count]
            del self.playback[:count]
        audio[:] = chunk + bytes(len(audio) - count)
        peak = level(chunk)
        if peak:
            self.output_level = peak
            self.output_level_at = time.monotonic()

    def start(self, stack):
        stack.enter_context(sd.RawOutputStream(
            device=self.destination, samplerate=self.output_rate, channels=self.output_channels,
            dtype="int16", callback=self.play,
        ))
        stack.enter_context(sd.RawInputStream(
            device=self.source, samplerate=self.input_rate, channels=self.input_channels,
            dtype="int16", blocksize=self.blocksize, callback=self.record,
        ))

    def next_audio(self, data):
        samples = np.frombuffer(data, dtype="<i2").reshape(-1, self.input_channels)
        self.input_level = level(data)
        mono = samples[:, 0] if self.input_channels == 1 else samples.mean(axis=1).astype("<i2")
        pcm = self.to_api.convert(mono)
        if self.speaker_gate is not None:
            pcm = self.speaker_gate.process(pcm)
            self.input_level = level(pcm.tobytes())
        return pcm.astype("<i2", copy=False).tobytes()

    def enqueue(self, data):
        samples = self.from_api.convert(np.frombuffer(data, dtype="<i2"))
        chunk = np.repeat(samples, self.output_channels).tobytes()
        with self.lock:
            if len(self.playback) + len(chunk) > self.output_rate * self.output_channels * 2 * 6:
                raise RuntimeError("译音播放积压，请检查音频设备。")
            self.playback.extend(chunk)

    def pending(self):
        with self.lock:
            return bool(self.playback)


def level(data):
    if not data:
        return 0
    peak = np.abs(np.frombuffer(data, dtype="<i2").astype(np.int32)).max()
    return min(100, int(peak * 100 / 12_000))


async def send(ws, event, **fields):
    await ws.send(json.dumps({"type": event, **fields}))


async def receive(ws):
    event = json.loads(await ws.recv())
    if event["type"] == "error":
        raise RuntimeError(event["error"].get("message", "实时翻译 API 返回错误"))
    return event


async def configure(ws, language):
    await send(ws, "session.update", session={"audio": {"output": {"language": language}}})
    async with asyncio.timeout(12):
        while True:
            event = await receive(ws)
            if event["type"] == "session.updated":
                if event["session"]["audio"]["output"]["language"] != language:
                    raise RuntimeError("API 返回的目标语言与设定不一致。")
                return
            if event["type"] == "session.closed":
                raise RuntimeError("API 会话在开始前已关闭。")


async def upload(ws, route, stop, closing):
    while not stop.is_set():
        if route.audio_error:
            raise RuntimeError(route.audio_error)
        try:
            chunk = route.capture.get_nowait()
        except queue.Empty:
            await asyncio.sleep(0.015)
            continue
        encoded = base64.b64encode(await upload_packet(route, chunk)).decode("ascii")
        await send(ws, "session.input_audio_buffer.append", audio=encoded)
    async for tail in final_packets(route):
        await send(ws, "session.input_audio_buffer.append", audio=base64.b64encode(tail).decode("ascii"))
    closing.set()
    await send(ws, "session.close")


async def direction(ws, route, stop, label, notify):
    closing = asyncio.Event()
    deadline = None
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(upload(ws, route, stop, closing))
        while True:
            if closing.is_set():
                if deadline is None:
                    deadline = time.monotonic() + 5
                if time.monotonic() >= deadline:
                    break
            try:
                event = await asyncio.wait_for(receive(ws), timeout=0.4)
            except TimeoutError:
                continue
            kind = event["type"]
            if kind == "session.output_audio.delta":
                route.enqueue(base64.b64decode(event["delta"]))
            elif kind == "session.output_transcript.delta":
                notify(("text", label, event["delta"]))
            elif kind == "session.closed":
                if not closing.is_set():
                    raise RuntimeError(f"{label}会话提前关闭。")
                break


async def configured_socket(stack, endpoint, key, target):
    ws = await stack.enter_async_context(connect(
        endpoint, additional_headers={"Authorization": f"Bearer {key}"},
        open_timeout=12, close_timeout=2,
    ))
    await configure(ws, target)
    return ws


async def close_openai_probe(ws):
    try:
        async with asyncio.timeout(2):
            await send(ws, "session.close")
    except Exception:
        pass  # The owning stack still closes this WebSocket.


async def probe_openai(key, language, endpoint=URL):
    """Require both configured directions to be open together. No audio is captured or sent."""
    if language not in LANGUAGES:
        raise ValueError("请选择支持的客户语言。")
    async with AsyncExitStack() as sockets:
        connections = []
        async with asyncio.timeout(24):
            for target in (language, "zh"):
                ws = await configured_socket(sockets, endpoint, key, target)
                sockets.push_async_callback(close_openai_probe, ws)
                connections.append(ws)
            if any(ws.state != State.OPEN for ws in connections):
                raise RuntimeError("实时翻译的一路会话在另一条线路确认前已断开。")


async def translate(key, routes, stop, notify, endpoint=URL, *, language="es"):
    if language not in LANGUAGES:
        raise ValueError("请选择支持的客户语言。")
    async with AsyncExitStack() as sockets:
        connections = []
        for target in (language, "zh"):
            if stop.is_set():
                return
            ws = await configured_socket(sockets, endpoint, key, target)
            connections.append(ws)
        if stop.is_set():
            return
        with ExitStack() as audio:
            for route in routes:
                route.start(audio)
            notify(("live", "双向翻译已接通"))
            async with asyncio.TaskGroup() as tasks:
                for ws, route, label in zip(connections, routes, ("发给客户", "播到耳机")):
                    tasks.create_task(direction(ws, route, stop, label, notify))
            end = time.monotonic() + 2
            while any(route.pending() for route in routes) and time.monotonic() < end:
                await asyncio.sleep(0.03)


def error_message(error):
    if isinstance(error, BaseExceptionGroup):
        return error_message(error.exceptions[0])
    if isinstance(error, TimeoutError):
        return "连接或配置超时，请检查当前网络能否访问所选语音服务。"
    if isinstance(error, sd.PortAudioError):
        return f"{error}。请检查设备是否可用。如果耳机被占用，可在 Banana 的 A1 改选同一耳机的 MME 版本。"
    response = getattr(error, "response", None)
    if response is not None:
        code = response.status_code
        hints = {401: "检查 API Key", 403: "检查项目权限和网络地区",
                 429: "检查 API 项目余额、配额和模型权限"}
        return f"API 连接失败（HTTP {code}）。{hints.get(code, '请检查网络和项目设置')}。"
    return str(error)


class App:
    def __init__(self, root, *, voice_path=None, tutorial_path=None, remember_channel=False, key_vault=None):
        self.root = root
        self.events = queue.Queue()
        self.call_monitor = CallAudioMonitor(self.events.put, remember_channel=remember_channel)
        self.route_status = {
            "whatsapp": tk.StringVar(root, value="正在检测这台电脑上的 WhatsApp…"),
            "alibaba": tk.StringVar(root, value="正在检测国际站工作台或聊天窗口…"),
        }
        self.quota = QuotaMonitor(root, self.events.put)
        self.routes = []
        self.worker = None
        self.stop = threading.Event()
        self.closing = False
        self.status = tk.StringVar(value="准备就绪")
        self.phone_status = tk.StringVar()
        self.probe_status = tk.StringVar()
        self.phone_busy = False
        self.auto_mix = tk.BooleanVar(value=True)
        self.translation_keys = TranslationKeys(root, key_vault, {
            VOLC: ("volc", "VOLC_SPEECH_API_KEY"), OPENAI: ("openai", "OPENAI_API_KEY"),
        })
        self.keys = self.translation_keys.keys
        self.remember_keys = self.translation_keys.remember
        self.key_notes = self.translation_keys.notes
        default = OPENAI if self.keys[OPENAI].get() and not self.keys[VOLC].get() else VOLC
        self.provider = tk.StringVar(value=default)
        self.language_code = "es"
        self.language_name = tk.StringVar(value=LANGUAGES[self.language_code])
        self.speaker_id = tk.StringVar()
        self.connection_status = tk.StringVar(root)
        self.connection_revision = 0
        local_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        self.voice_path = voice_path if voice_path is not None else local_dir / "Shengqiao" / "speaker.npz"
        self.voice_profile = None
        self.voice_problem = False
        self.voice_encoder = None
        self.voice_only = tk.BooleanVar(value=False)
        self.voice_status = tk.StringVar(value="尚未录入声音。")
        try:
            saved_voice = load_profile(self.voice_path)
            if saved_voice is not None:
                self.voice_profile, enabled = saved_voice
                self.voice_only.set(enabled)
                self.voice_status.set("已录入。" + ("只翻译我的声音已开启。" if enabled else "声纹筛选已关闭。"))
        except (ValueError, OSError):
            self.voice_problem = True
            self.voice_only.set(True)
            self.voice_status.set("已保存的声纹无法读取。请重新录入，或删除声纹后使用普通模式。")
        self.phase = "idle"
        self.live_since = None
        self.duration = 0
        self.last_view_state = None
        root.title("声桥 · 双向通话翻译")
        scale = root.winfo_fpixels("1i") / 96
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
        width = min(round(1060 * scale), screen_w - 24)
        height = min(round(710 * scale), screen_h - 80)
        root.minsize(min(round(800 * scale), width), min(round(580 * scale), height))
        root.geometry(f"{width}x{height}+{max(0,(screen_w-width)//2)}+{max(0,(screen_h-height-36)//2)}")
        icon = Path(__file__).with_name("CallInterpreter.ico")
        if icon.is_file():
            root.iconbitmap(default=str(icon))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.home = Workbench(root, self)
        self.settings = SettingsView(self.home.settings_host, self)
        self.quota.view = self.settings
        self.settings.pack(fill="both", expand=True)
        self.settings.update_voice_controls(False, self.voice_profile is not None or self.voice_problem)
        self.channels = CallChannels(self.home.channels_host, self)
        self.channels.pack(fill="both", expand=True)
        self.tutorial = FirstCallTutorial(self, tutorial_path)
        self.provider_box = self.settings.provider_box
        self.key_entry = self.settings.key_entry
        self.voice_entry = self.settings.voice_entry
        self.selectors = self.settings.selectors
        self.transcripts = self.home.transcripts
        self.meters = self.home.meters
        self.select_provider()
        self.show_home()
        self.devices = []
        self.refresh()
        for label, key in self.keys.items():
            key.trace_add("write", lambda *_, p=label: self.reset_connection_status(p))
        self.provider.trace_add("write", lambda *_: self.reset_connection_status())
        self.speaker_id.trace_add("write", lambda *_: self.reset_connection_status(VOLC))
        self.reset_connection_status()
        self.poll()

    def show_home(self):
        self.home.show_page("home")

    def open_tutorial(self):
        self.tutorial.open()

    def show_launch_page(self, args):
        if "--alibaba" in args:
            self.channels.select_tab("alibaba")
            self.show_channels()
        elif "--channels" in args:
            self.show_channels()
        elif "--quota-settings" in args:
            self.show_quota()
        elif "--voice-settings" in args:
            self.show_settings("speaker")
        elif "--settings" in args:
            self.show_settings("service")
        self.root.after_idle(self.tutorial.offer)

    def show_channels(self):
        self.home.show_page("channels")
        self.call_monitor.check()

    def show_quota(self):
        self.show_settings("quota")

    def open_quota_keys(self):
        self.open_external("https://console.volcengine.com/iam/keymanage/")

    def open_quota_console(self):
        if self.quota.mode.get() == BALANCE:
            self.open_external("https://console.volcengine.com/finance/account-overview")
        else:
            params = urlencode({"ResourceID": volc_ast.RESOURCE, "projectName": self.quota.project.get().strip() or "default"})
            self.open_external("https://console.volcengine.com/speech/new/setting/activate?" + params)

    def get_voice_encoder(self):
        # Called only by the active enrollment or translation worker.
        if self.voice_encoder is None:
            self.voice_encoder = SpeakerEncoder()
        return self.voice_encoder

    def record_voice(self):
        if self.worker is not None or self.phase != "idle":
            return
        try:
            mic = self.selected(0)
            rate, channels = device_format(mic, True)
        except (ValueError, sd.PortAudioError) as exc:
            self.status.set(f"请先在音频设备里选择我的麦克风。 {exc}")
            self.show_settings("audio")
            return
        self._enroll_voice("正在打开麦克风…",
                           lambda progress: record_sample(mic, rate, channels, self.stop, progress))

    def import_voice(self):
        if self.worker is not None or self.phase != "idle":
            return
        filename = filedialog.askopenfilename(
            parent=self.root, title="选择你自己的录音", filetypes=[
                ("录音文件", ("*.m4a", "*.wav", "*.mp3")), ("iPhone 录音", "*.m4a"),
                ("WAV 音频", "*.wav"), ("MP3 音频", "*.mp3")])
        if filename:
            self._enroll_voice("正在本机读取录音文件…", lambda _: load_voice_file(filename, self.stop))

    def _enroll_voice(self, status, read_sample):
        self.stop.clear()
        self.set_phase("enrolling")
        self.voice_status.set(status)

        def enroll():
            def progress(message):
                self.events.put(("voice_progress", message))
            try:
                sample = read_sample(progress)
                if sample is None or self.stop.is_set():
                    self.events.put(("voice_finished", "录入已取消。", None))
                    return
                progress("正在本机生成声纹…")
                profile = make_profile(self.get_voice_encoder(), sample)
                self.events.put(("voice_finished", "已录入，已开启「只翻译我的声音」。", profile))
            except Exception as exc:
                self.events.put(("voice_finished", "录入未完成。 " + error_message(exc), None))

        self.worker = threading.Thread(target=enroll, daemon=True)
        self.worker.start()

    def toggle_voice_only(self):
        if self.voice_profile is None:
            self.voice_only.set(self.voice_problem)
            return
        enabled = self.voice_only.get()
        try:
            save_profile(self.voice_path, self.voice_profile, enabled=enabled)
        except (ValueError, OSError) as exc:
            self.voice_only.set(not enabled)
            self.voice_status.set(f"无法保存筛选设置。 {exc}")
            return
        self.voice_status.set("只翻译我的声音已开启。" if enabled else "声纹已保留，筛选已关闭。")

    def remove_voice(self):
        if self.phase != "idle" or not messagebox.askyesno(
                "删除声纹", "删除这台电脑保存的声纹并关闭筛选？再次使用时需要重新录入。", parent=self.root):
            return
        try:
            self.voice_path.unlink(missing_ok=True)
        except OSError as exc:
            self.voice_status.set(f"无法删除声纹。 {exc}")
            return
        self.voice_profile = None
        self.voice_problem = False
        self.voice_only.set(False)
        self.voice_status.set("声纹已删除。")
        self.settings.update_voice_controls(False, False)

    def open_external(self, target):
        try:
            os.startfile(target)
        except OSError as exc:
            messagebox.showerror("无法打开", str(exc), parent=self.root)

    def open_audio_mixer(self):
        self.open_external("ms-settings:apps-volume")

    def open_phone_rates(self):
        self.open_external("https://www.localphone.com/call/peru")

    def set_phone_busy(self, busy):
        self.phone_busy = busy
        state = "disabled" if busy else "normal"
        self.channels.dial_button.configure(state=state)
        self.channels.sip_setup_button.configure(state=state)

    def run_phone_action(self, action, pending, completed):
        if self.phone_busy:
            return
        self.set_phone_busy(True)
        self.phone_status.set(pending)
        def run():
            try:
                action()
                result = completed
            except Exception as exc:
                result = str(exc) or "网络电话启动失败，请重试。"
            self.events.put(("phone_done", result))
        threading.Thread(target=run, daemon=True).start()

    def open_sip_phone(self):
        self.run_phone_action(sip_phone.open_sip_phone, "正在准备网络电话组件…",
                              "已打开 MicroSIP。首次使用请从菜单添加线路商提供的 SIP 账号。")

    def dial_sip_number(self, number):
        if self.phone_busy:
            return
        try:
            destination = sip_phone.normalize_outbound_number(number)
        except ValueError as exc:
            self.phone_status.set(str(exc))
            return
        state = "双向翻译已启动。" if self.phase == "live" else "双向翻译尚未接通。"
        if not messagebox.askyesno("拨打普通电话",
                f"通过你的网络电话账号拨打 {destination}？\n\n{state}线路商按该号码计费，翻译用量由语音服务商另计。",
                default="no", parent=self.root):
            return
        self.run_phone_action(lambda: sip_phone.dial_sip_number(destination),
                              "正在交给 MicroSIP 拨号…", "已提交拨号。请在 MicroSIP 查看接通状态和挂断电话。")

    def check_call_routes(self):
        if self.phase != "idle" or self.worker is not None:
            return
        try:
            headset = sd.query_devices(self.selected(3))["name"] if self.auto_mix.get() else None
        except (ValueError, sd.PortAudioError) as exc:
            self.probe_status.set("请在音频设备中选择已连接的耳机。 " + error_message(exc))
            return
        self.stop.clear()
        self.set_phase("checking")
        self.probe_status.set("正在两条虚拟线路中测试…")
        self.status.set(self.probe_status.get())
        def probe():
            try:
                if headset is not None:
                    self.configure_call_audio(headset)
                if self.stop.is_set():
                    raise ValueError("线路测试已停止。")
                result = check_call_routes()
            except Exception as exc:
                result = str(exc) or "音频线路自检失败，请核对声卡配置。"
            self.events.put(("probe_done", result))
        self.worker = threading.Thread(target=probe, daemon=True)
        self.worker.start()

    def show_settings(self, tab=None):
        self.home.show_page("settings")
        if tab:
            self.settings.select_tab(tab)

    def primary_action(self):
        if self.phase in ("connecting", "live"):
            self.request_stop()
        elif self.phase == "idle":
            if not self.keys[self.provider.get()].get().strip():
                self.show_settings("service")
                self.key_entry.focus_set()
            elif not all(selector.get() for selector in self.selectors):
                self.show_settings("audio")
                next(s for s in self.selectors if not s.get()).focus_set()
            else:
                self.start()

    def update_workbench(self):
        seconds = max(0, int(time.monotonic() - self.live_since)) if self.live_since is not None else self.duration
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        elapsed = f"{minutes:02}:{seconds:02}"
        if hours:
            elapsed = f"{hours}:{elapsed}"
        ready = bool(self.keys[self.provider.get()].get().strip()) and all(s.get() for s in self.selectors)
        state = (self.phase, ready, elapsed)
        if state != self.last_view_state:
            self.home.update_state(*state)
            self.last_view_state = state

    def open_help(self):
        folder = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        guide = folder / "使用说明.html"
        if guide.is_file():
            os.startfile(guide)
        else:
            messagebox.showinfo("声卡设置", MANUAL_STEPS)

    def configure_call_audio(self, headset):
        approved = ()
        while not self.stop.is_set():
            try:
                return configure_banana(headset, approved_routes=approved)
            except BananaRouteConflict as conflict:
                response = queue.Queue(maxsize=1)
                self.events.put(("confirm_audio", str(conflict), response))
                while not self.stop.is_set():
                    try:
                        accepted = response.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if not accepted:
                        raise ValueError("已取消声卡配置。")
                    approved = conflict.routes
                    break
        return "已停止声卡配置。"

    def prepare_audio(self):
        try:
            headset = sd.query_devices(self.selected(3))["name"]
        except Exception as exc:
            self.status.set(error_message(exc))
            return
        self.stop.clear()
        self.set_phase("configuring")
        self.status.set("正在启动 Voicemeeter Banana 并检查音频线路…")
        def configure():
            try:
                result = self.configure_call_audio(headset)
            except Exception as exc:
                result = "声卡配置未完成。 " + error_message(exc)
            self.events.put(("done", result))
        self.worker = threading.Thread(target=configure, daemon=True)
        self.worker.start()

    def select_provider(self, event=None):
        self.settings.provider_changed()

    def toggle_key_storage(self):
        self.translation_keys.toggle(self.provider.get())

    def save_api_key(self):
        self.translation_keys.save(self.provider.get())

    @property
    def connection_busy(self):
        return self.phase == "testing_api"

    def reset_connection_status(self, provider=None):
        current = self.provider.get()
        if provider is not None and provider != current:
            return
        self.connection_revision += 1
        text = "已读取 API Key，尚未测试连接。" if self.keys[current].get().strip() else "尚未填写翻译 API Key。"
        self.connection_status.set(text)
        self.settings.update_key_controls(self.phase != "idle")

    def test_api_connection(self):
        if self.phase != "idle" or self.worker is not None:
            return
        provider = self.provider.get()
        key = self.keys[provider].get().strip()
        if not key:
            self.connection_status.set("请先填写翻译 API Key。")
            return
        language = self.language_code
        speaker_id = self.speaker_id.get().strip()
        revision = self.connection_revision
        self.stop.clear()
        self.set_phase("testing_api")
        self.connection_status.set(f"正在验证普通话与{LANGUAGES[language]}的两路翻译连接…")

        async def verify():
            async with asyncio.timeout(30), asyncio.TaskGroup() as group:
                probe = (volc_ast.probe_connection(key, language, speaker_id)
                         if provider == VOLC else probe_openai(key, language))
                task = group.create_task(probe)
                while not task.done() and not self.stop.is_set():
                    await asyncio.wait((task,), timeout=0.15)
                if self.stop.is_set():
                    task.cancel()

        def run():
            try:
                asyncio.run(verify())
                stamp = time.strftime("%H:%M")
                result = (f"连接成功（{stamp}）· 普通话 ⇄ {LANGUAGES[language]}，两路均已验证。测试已结束。"
                          if not self.stop.is_set() else "连接测试已取消。")
            except Exception as error:
                result = connection_failure(error)
            self.events.put(("api_test_done", result, revision))

        self.worker = threading.Thread(target=run, daemon=True, name="Translation API check")
        self.worker.start()

    def select_language(self, event=None):
        name = self.language_name.get()
        if self.phase == "idle":
            for code, label in LANGUAGES.items():
                if name == label:
                    if self.language_code != code:
                        self.reset_connection_status()
                    self.language_code = code
                    self.home.set_language(code)
                    return
        self.language_name.set(LANGUAGES[self.language_code])

    def refresh(self):
        old = [selector.get() for selector in self.selectors]
        try:
            api = sd.query_hostapis()
            self.devices = [
                (index, device) for index, device in enumerate(sd.query_devices())
                if "WASAPI" in api[device["hostapi"]]["name"].upper()
            ]
            patterns = ("", "voicemeeter aux input", "voicemeeter out b1", "")
            wasapi = next((host for host in api if "WASAPI" in host["name"].upper()), {})
            for row, selector in enumerate(self.selectors):
                key = "max_input_channels" if row in (0, 2) else "max_output_channels"
                choices = [f"{index} | {dev['name']}" for index, dev in self.devices if dev[key]]
                selector["values"] = choices
                fallback = next((item for item in choices if patterns[row] and
                                 patterns[row] in item.lower()), "")
                if row == 2 and not fallback:
                    fallback = next((item for item in choices if "voicemeeter output" in item.lower()), "")
                if row in (0, 3):
                    default_index = wasapi.get("default_input_device" if row == 0 else "default_output_device")
                    physical = [item for item in choices if not any(name in item.casefold()
                                for name in ("voicemeeter", "vb-audio", "cable ", "virtual", "stereo mix", "立体声混音"))]
                    fallback = next((item for item in physical if item.startswith(f"{default_index} | ")),
                                    physical[0] if len(physical) == 1 else "")
                selector.set(old[row] if old[row] in choices else fallback)
            if not self.selectors[1].get() or not self.selectors[2].get():
                self.status.set("未检测到完整虚拟声卡。首次安装驱动后请重启 Windows；已安装时可查看使用说明。")
            else:
                self.status.set("")
        except Exception as exc:
            self.status.set(error_message(exc))

    def selected(self, row):
        value = self.selectors[row].get()
        if not value:
            raise ValueError(f"请选择第 {row + 1} 个音频设备。")
        return int(value.split(" | ", 1)[0])

    def tone(self, row):
        try:
            device = self.selected(row)
            rate, channels = device_format(device, False)
            t = np.arange(int(rate * 0.75)) / rate
            fade = np.clip(np.minimum(t, 0.75 - t) * 40, 0, 1)
            pcm = (np.sin(2 * np.pi * 630 * t) * fade * 4500).astype("<i2")
            sd.play(np.repeat(pcm[:, None], channels, axis=1), rate, device=device)
            self.status.set("测试音已发送。")
        except Exception as exc:
            self.status.set(error_message(exc))

    def start(self):
        if self.phase != "idle" or self.worker is not None:
            return
        self.call_monitor.check()
        if self.voice_only.get() and self.voice_profile is None:
            self.show_settings("speaker")
            return
        provider = self.provider.get()
        key = self.keys[provider].get().strip()
        if not key:
            messagebox.showinfo("需要 API Key", f"请输入「{provider}」的 API Key。")
            return
        try:
            mic, outgoing, incoming, headset = (self.selected(row) for row in range(4))
            if mic == incoming or outgoing == headset:
                raise ValueError("两路输入及两路输出都需要分别选用不同的设备。")
            rate, packet_ms = (16000, 80) if provider == VOLC else (RATE, 200)
            routes = [AudioRoute(mic, outgoing, rate, packet_ms),
                      AudioRoute(incoming, headset, rate, packet_ms)]
            banana = all("voicemeeter" in sd.query_devices(index)["name"].casefold()
                         for index in (outgoing, incoming))
            mix_headset = sd.query_devices(headset)["name"] if self.auto_mix.get() and banana else None
        except Exception as exc:
            self.status.set(error_message(exc))
            return
        sd.stop()
        for transcript in self.transcripts.values():
            transcript.configure(state="normal")
            transcript.delete("1.0", "end")
            transcript.configure(state="disabled")
        self.routes = routes
        self.stop.clear()
        self.duration = 0
        self.home.set_language(self.language_code)
        self.home.sync_empty()
        if provider == VOLC:
            self.quota.begin_call()
        self.set_phase("connecting")
        self.status.set("正在连接两路 API 会话…")
        self.worker = threading.Thread(target=self.run,
                                       args=(provider, key, self.speaker_id.get().strip(), routes, mix_headset,
                                             self.language_code, self.voice_profile if self.voice_only.get() else None),
                                       daemon=True)
        self.worker.start()

    def run(self, provider, key, speaker_id, routes, mix_headset, language, profile=None):
        try:
            if profile is not None:
                self.events.put(("status", "正在加载本机声纹筛选…"))
                routes[0].speaker_gate = SpeakerGate(self.get_voice_encoder(), profile, routes[0].api_rate)
            if mix_headset is not None:
                self.events.put(("status", "正在准备虚拟声卡…"))
                self.configure_call_audio(mix_headset)
                if self.stop.is_set():
                    self.events.put(("done", "翻译已停止"))
                    return
                self.events.put(("status", "正在连接两路翻译服务…"))
            if provider == VOLC:
                session = volc_ast.translate("", key, routes, self.stop, self.events.put,
                                             speaker_id=speaker_id, language=language)
            else:
                session = translate(key, routes, self.stop, self.events.put, language=language)
            asyncio.run(session)
            self.events.put(("done", "翻译已停止"))
        except Exception as exc:
            self.events.put(("done", "翻译已停止。 " + error_message(exc).replace(key, "••••")))

    def set_phase(self, phase):
        self.phase = phase
        running = phase != "idle"
        self.settings.update_key_controls(running)
        self.settings.update_voice_controls(running, self.voice_profile is not None or self.voice_problem)
        for button in self.settings.buttons:
            button.configure(state="disabled" if running else "normal")
        for selector in self.selectors:
            selector.configure(state="disabled" if running else "readonly")
        self.provider_box.configure(state="disabled" if running else "readonly")
        for entry in (self.key_entry, self.voice_entry):
            entry.configure(state="disabled" if running else "normal")
        self.settings.mix_check.configure(state="disabled" if running else "normal")
        for button in self.channels.probe_buttons:
            button.configure(state="disabled" if running else "normal")
        self.update_workbench()

    def request_stop(self):
        self.stop.set()
        self.set_phase("stopping")
        self.status.set("正在结束翻译并播放剩余译音…")

    def close(self):
        self.call_monitor.close()
        self.quota.close()
        if self.worker is not None:
            self.closing = True
            self.request_stop()
        else:
            self.root.destroy()

    def poll(self):
        while True:
            try:
                kind, value, *extra = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "channel_route":
                selection, state = extra
                if selection == self.call_monitor.selection:
                    channel = selection[0]
                    self.route_status[channel].set(value)
                    self.channels.show_route_action(channel, state)
                continue
            if kind == "quota_result":
                self.quota.complete(value, *extra)
                continue
            if kind == "usage":
                self.quota.receipt(value, extra[0])
                continue
            if kind == "api_test_done":
                if extra[0] == self.connection_revision:
                    self.connection_status.set(value)
                else:
                    value = "翻译设置已变化，请重新测试。"
                kind = "done"
            if kind == "voice_progress":
                self.voice_status.set(value)
                continue
            if kind == "voice_finished":
                profile = extra[0]
                if self.stop.is_set() or self.closing:
                    value = "录入已取消。"
                elif profile is not None:
                    try:
                        save_profile(self.voice_path, profile, enabled=True)
                    except (ValueError, OSError) as exc:
                        value = f"无法保存声纹。 {exc}"
                    else:
                        self.voice_profile = profile
                        self.voice_only.set(True)
                        self.voice_problem = False
                self.voice_status.set(value)
                kind = "done"
            if kind == "phone_done":
                self.phone_status.set(value)
                self.set_phone_busy(False)
                continue
            if kind == "probe_done":
                self.probe_status.set(value)
                kind = "done"
            if kind == "confirm_audio":
                accepted = not self.stop.is_set() and messagebox.askyesno(
                    "配置通话声卡", value + "\n\n允许关闭列出的线路并继续配置吗？这个设置在通话结束后也会保留。",
                    default="no", parent=self.root)
                extra[0].put_nowait(accepted)
            elif kind == "text":
                widget = self.transcripts[value]
                widget.configure(state="normal")
                widget.insert("end", extra[0])
                if widget.count("1.0", "end", "chars")[0] > 6000:
                    widget.delete("1.0", "1.0 + 3000 chars")
                widget.see("end")
                widget.configure(state="disabled")
                self.home.sync_empty()
            else:
                if kind == "live":
                    if self.stop.is_set():
                        continue
                    self.live_since = time.monotonic()
                    self.set_phase("live")
                    self.connection_status.set(f"最近连接成功（{time.strftime('%H:%M')}）· 普通话 ⇄ {LANGUAGES[self.language_code]}。")
                    if self.voice_only.get():
                        value += " · 只翻译我的声音已开启"
                elif kind == "status" and self.phase == "stopping":
                    continue
                if kind == "done":
                    self.worker = None
                    self.routes = []
                    if self.live_since is not None:
                        self.duration = max(0, int(time.monotonic() - self.live_since))
                    self.live_since = None
                    self.set_phase("idle")
                    if self.closing:
                        self.root.destroy()
                        return
                self.status.set(value)
        for index, (input_bar, output_bar) in enumerate(self.meters):
            route = self.routes[index] if self.routes else None
            input_bar["value"] = route.input_level if route else 0
            translated = route.output_level if route and time.monotonic() - route.output_level_at < 0.25 else 0
            output_bar["value"] = max(translated, output_bar["value"] * 0.65)
        self.update_workbench()
        self.root.after(100, self.poll)


if __name__ == "__main__":
    if "--check-voice-import" in sys.argv:
        try:
            path = sys.argv[sys.argv.index("--check-voice-import") + 1]
            pcm = load_voice_file(path, threading.Event())
            if not (pcm.ndim == 1 and pcm.dtype == np.float32 and len(pcm) >= 6 * 16000
                    and np.isfinite(pcm).all() and np.max(np.abs(pcm)) > 0.001):
                sys.exit(1)
        except Exception:
            sys.exit(1)
        sys.exit(0)
    if "--check-voice" in sys.argv:
        try:
            t = np.arange(32000, dtype=np.float32) / 16000
            vector = SpeakerEncoder().embed(0.08 * np.sin(2 * np.pi * (160 * t + 30 * t * t)))
            if not np.isclose(np.linalg.norm(vector), 1.0, atol=0.01):
                sys.exit(1)
        except Exception:
            sys.exit(1)
        sys.exit(0)
    if "--check-tls" in sys.argv:
        import ssl
        try:
            ssl.create_default_context()
        except OSError:
            sys.exit(1)
        sys.exit(0)
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    window = tk.Tk()
    app = App(window, remember_channel=True, key_vault=KeyVault())
    app.show_launch_page(sys.argv[1:])
    app.call_monitor.start()
    window.mainloop()
