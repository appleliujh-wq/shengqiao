import asyncio
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
from unittest.mock import patch
import tkinter as tk

import numpy as np
from websockets.asyncio.server import serve

import interpreter as app


def sample(number, frames):
    return np.full(frames, number, dtype="<i2").tobytes()


async def verify_routing(fail=False, language="es"):
    stopped = Event()
    notes = []
    results = {}
    pending = set()

    async def server(ws):
        first = json.loads(await ws.recv())
        assert first["type"] == "session.update"
        lang = first["session"]["audio"]["output"]["language"]
        assert lang in (language, "zh")
        await app.send(ws, "session.updated", session=first["session"])
        if fail and lang == "zh":
            await app.send(ws, "error", error={"message": "test failure"})
            return
        if fail:
            await ws.wait_closed()
            return
        data = json.loads(await ws.recv())
        assert data["type"] == "session.input_audio_buffer.append"
        signal = base64.b64decode(data["audio"])
        assert signal == sample(101 if lang == language else 202, 4800)
        await app.send(ws, "session.output_transcript.delta", delta=lang)
        await app.send(ws, "session.output_audio.delta", delta=base64.b64encode(
            sample(303 if lang == language else 404, 4800)).decode())
        closing = json.loads(await ws.recv())
        assert closing["type"] == "session.close"
        pending.add(lang)
        await app.send(ws, "session.closed")

    with patch.object(app, "device_format", return_value=(48000, 2)):
        routes = [app.AudioRoute(1, 2), app.AudioRoute(3, 4)]

    def start(route, stack):
        route.record(sample(101 if route.source == 1 else 202, 19200),
                     9600, None, None)

    def notify(note):
        notes.append(note)
        if len([item for item in notes if item[0] == "text"]) == 2:
            stopped.set()

    def play(route):
        target = bytearray(38400)
        route.play(target, 9600, None, None)
        results[route.destination] = target
        return False

    async with serve(server, "127.0.0.1", 0) as local:
        endpoint = f"ws://127.0.0.1:{local.sockets[0].getsockname()[1]}"
        with patch.object(app.AudioRoute, "start", start), patch.object(app.AudioRoute, "pending", play):
            task = app.translate("test-only", routes, stopped, notify, endpoint, language=language)
            if fail:
                try:
                    await asyncio.wait_for(task, 4)
                except Exception as error:
                    assert app.error_message(error) == "test failure", str(error)
                    return
                raise AssertionError("Server error was swallowed")
            await asyncio.wait_for(task, 4)
    assert pending == {"zh", language}
    assert ("text", "发给客户", language) in notes and ("text", "播到耳机", "zh") in notes
    assert results[2][:-4] == sample(303, 19198)
    assert results[4][:-4] == sample(404, 19198)


def verify_audio():
    host = next(api for api in app.sd.query_hostapis() if api["name"] == "Windows WASAPI")
    mic, speaker = host["default_input_device"], host["default_output_device"]
    with app.ExitStack() as stack:
        route = app.AudioRoute(mic, speaker)
        route.start(stack)
        samples = route.next_audio(route.capture.get(timeout=4))
        assert len(samples) == 9600
        route.enqueue(bytes(9600))


def verify_app():
    with TemporaryDirectory() as folder:
        _verify_app(Path(folder) / "speaker.npz")


def _verify_app(voice_path):
    root = tk.Tk()
    root.withdraw()
    window = app.App(root, voice_path=voice_path)
    verify_channels(window)
    window.keys[app.VOLC].set("")
    window.provider.set(app.VOLC)
    window.select_provider()
    with patch.object(window, "show_settings", wraps=window.show_settings) as navigate:
        window.primary_action()
        navigate.assert_called_once_with("service")
    for provider, secret in ((app.VOLC, "demo-volc"), (app.OPENAI, "demo-openai")):
        window.provider.set(provider)
        window.select_provider()
        window.keys[provider].set(secret)
        assert window.key_entry.get() == secret
        assert bool(window.voice_entry.grid_info()) == (provider == app.VOLC)
        assert bool(window.settings.key_link.grid_info()) == (provider == app.VOLC)
    window.provider.set(app.VOLC)
    window.select_provider()
    assert window.key_entry.get() == "demo-volc"
    assert window.settings.key_link.grid_info()
    with patch.object(window, "open_external") as open_url:
        window.settings.key_link.invoke()
        open_url.assert_called_once_with(
            "https://console.volcengine.com/speech/new/setting/apikeys?projectName=default")
    window.selectors[2].set("")
    with patch.object(window, "show_settings", wraps=window.show_settings) as navigate:
        window.primary_action()
        navigate.assert_called_once_with("audio")
    for index, selector in enumerate(window.selectors):
        selector.set(f"{index} | test")
    assert window.home.language_box.get() == "西班牙语"
    assert tuple(window.home.language_box["values"]) == tuple(app.LANGUAGES.values())
    for provider, backend in ((app.VOLC, app.volc_ast), (app.OPENAI, app)):
        window.provider.set(provider)
        window.select_provider()
        for code, name in app.LANGUAGES.items():
            window.home.language_box.set(name)
            window.home.language_box.event_generate("<<ComboboxSelected>>")
            assert window.language_code == code
            with patch.object(app, "device_format", return_value=(48000, 2)), \
                    patch.object(app.sd, "query_devices", return_value={"name": "test"}), \
                    patch.object(app.sd, "stop"), patch.object(backend, "translate") as service:
                window.primary_action()
                window.worker.join(2)
                assert service.await_args.kwargs["language"] == code
                assert window.home.language_box.instate(["disabled"])
                window.poll()
                assert window.phase == "idle" and window.home.language_box.instate(["readonly", "!disabled"])
    window.home.language_box.set("西班牙语")
    window.select_language()
    with patch.object(window, "start") as start:
        window.primary_action()
        start.assert_called_once()
    window.show_home()
    window.set_phase("connecting")
    window.events.put(("live", "测试连接已建立"))
    window.poll()
    assert window.phase == "live" and window.last_view_state == ("live", True, "00:00")
    assert str(window.key_entry["state"]) == "disabled"
    with patch.object(app.time, "monotonic", return_value=window.live_since + 65):
        window.update_workbench()
        assert window.last_view_state == ("live", True, "01:05")
    window.primary_action()
    assert window.stop.is_set() and window.phase == "stopping"
    window.events.put(("done", "翻译已停止"))
    window.poll()
    assert window.phase == "idle" and str(window.key_entry["state"]) == "normal"
    window.stop.clear()
    window.events.put(("text", "发给客户", "Hola"))
    window.events.put(("text", "播到耳机", "你好"))
    window.poll()
    assert window.transcripts["播到耳机"].get("1.0", "end-1c") == "你好"
    window.show_settings("service")
    window.show_home()
    assert window.transcripts["发给客户"].get("1.0", "end-1c") == "Hola"
    conflict = app.BananaRouteConflict(("Strip[0].B1",))
    for allow in (True, False):
        with patch.object(app, "configure_banana", side_effect=[conflict, "ready"]) as configure, \
                patch.object(app.messagebox, "askyesno", return_value=allow) as confirm, \
                ThreadPoolExecutor(1) as worker:
            ready = worker.submit(window.configure_call_audio, "Headset")
            deadline = time.monotonic() + 3
            while not ready.done() and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            if not ready.done():
                window.stop.set()
                raise AssertionError("Route confirmation timed out")
            confirm.assert_called_once()
            if allow:
                assert ready.result() == "ready"
                configure.assert_called_with("Headset", approved_routes=conflict.routes)
            else:
                assert "取消" in str(ready.exception())
                configure.assert_called_once_with("Headset", approved_routes=())
    root.destroy()


def verify_channels(window):
    window.show_channels()
    assert window.home.page == "channels"
    window.channels.select_tab("phone")
    assert window.channels.active_tab == "phone"
    with patch.object(app.sip_phone, "dial_sip_number") as dial:
        window.dial_sip_number("+51 ")
        dial.assert_not_called()
        with patch.object(app.messagebox, "askyesno", return_value=False) as confirm:
            window.dial_sip_number("+51 999 123 456")
            confirm.assert_called_once()
            dial.assert_not_called()
        with patch.object(app.messagebox, "askyesno", return_value=True):
            window.dial_sip_number("+51 999 123 456")
            limit = time.monotonic() + 3
            while window.phone_busy and time.monotonic() < limit:
                window.poll()
                time.sleep(.01)
            assert not window.phone_busy
            dial.assert_called_once_with("+51999123456")
    with patch.object(app, "check_call_routes", return_value="测试成功") as probe, \
            patch.object(window, "selected", return_value=1), \
            patch.object(app.sd, "query_devices", return_value={"name": "USB headset"}), \
            patch.object(window, "configure_call_audio") as configure:
        window.check_call_routes()
        assert window.phase == "checking"
        assert all(str(button["state"]) == "disabled" for button in window.channels.probe_buttons)
        window.worker.join(2)
        window.poll()
        assert window.phase == "idle" and window.probe_status.get() == "测试成功"
        configure.assert_called_once_with("USB headset")
        probe.assert_called_once_with()
    monitor = window.call_monitor
    for channel in ("whatsapp", "alibaba"):
        window.channels.select_tab(channel)
        with patch.object(monitor, "start"):
            window.channels.open_buttons[channel].invoke()
            assert monitor.commands.get_nowait() == ("open", monitor.selection)
        window.events.put(("channel_route", "启用浏览器声音", monitor.selection, "needs_audio"))
        window.poll()
        assert window.channels.route_buttons[channel].winfo_manager() == "pack"
        if channel == "alibaba":
            window.events.put(("channel_route", "请确认消息中心窗口", monitor.selection, "needs_confirmation"))
            window.poll()
            button = window.channels.route_buttons[channel]
            assert button.cget("text") == "确认此浏览器"
            with patch.object(monitor, "start"):
                button.invoke()
                assert monitor.commands.get_nowait() == ("confirm", monitor.selection)
        window.events.put(("channel_route", "通话设备已确认", monitor.selection, "ready"))
        window.poll()
        assert window.route_status[channel].get() == "通话设备已确认" and window.phase == "idle"
        assert not window.channels.route_buttons[channel].winfo_manager()
    previous = monitor.selection
    window.channels.select_tab("whatsapp")
    window.events.put(("channel_route", "过时的状态", previous, "needs_audio"))
    window.poll()
    assert window.route_status["alibaba"].get() == "通话设备已确认"
    window.show_home()


if __name__ == "__main__":
    for code in app.LANGUAGES:
        asyncio.run(verify_routing(language=code))
    asyncio.run(verify_routing(fail=True))
    verify_audio()
    verify_app()
    print("Two-way WebSocket routing, failure handling, WASAPI input/output and GUI passed.")
