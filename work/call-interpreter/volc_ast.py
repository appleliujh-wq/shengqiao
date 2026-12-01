"""Volcengine Doubao simultaneous interpretation, two independent S2S sessions.

The python_protogen message bindings are from the official AST 2.0 Python demo.
Each AudioRoute supplies and accepts 16 kHz, mono, little-endian PCM16.
"""

import asyncio
from contextlib import AsyncExitStack, ExitStack
import math
import queue
import uuid

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from websockets.protocol import State
from voice_capture import final_packets, upload_packet

from languages import LANGUAGES
from python_protogen.common.events_pb2 import Type
from python_protogen.products.understanding.ast.ast_service_pb2 import (
    TranslateRequest,
    TranslateResponse,
)


URL = "wss://openspeech.bytedance.com/api/v4/ast/v2/translate"
RESOURCE = "volc.service_type.10053"
CHINESE_VOICE = "zh_female_vv_uranus_bigtts"
TOKEN_UNITS = ("input_audio_tokens", "output_audio_tokens", "output_text_tokens")


def headers(app_id, key):
    values = {"X-Api-Resource-Id": RESOURCE}
    if app_id:
        values.update({
            "X-Api-App-Id": app_id,
            "X-Api-Access-Key": key,
            "X-Api-Request-Id": str(uuid.uuid4()),
        })
    else:
        values["X-Api-Key"] = key
    return values


def request(event, session_id):
    packet = TranslateRequest(event=event)
    packet.request_meta.SessionID = session_id
    return packet


def start_request(session_id, source, target, speaker_id):
    packet = request(Type.StartSession, session_id)
    packet.source_audio.format = "wav"
    packet.source_audio.codec = "raw"
    packet.source_audio.rate = 16000
    packet.source_audio.bits = 16
    packet.source_audio.channel = 1
    packet.target_audio.format = "pcm"
    packet.target_audio.rate = 16000
    options = packet.request
    options.mode = "s2s"
    options.source_language = source
    options.target_language = target
    if target == "zh":
        options.speaker_id = CHINESE_VOICE
        options.tts_resource_id = "seed-tts-2.0"
    elif speaker_id:
        options.speaker_id = speaker_id
        options.is_custom_speaker = True
        options.tts_resource_id = "seed-icl-2.0"
    return packet


async def receive(socket, session_id):
    frame = await socket.recv()
    if not isinstance(frame, bytes):
        raise RuntimeError("火山引擎返回了无法识别的音频协议消息。")
    packet = TranslateResponse.FromString(frame)
    meta = packet.response_meta
    if meta.SessionID and meta.SessionID != session_id:
        raise RuntimeError("火山引擎返回了其他会话的数据。")
    if packet.event in (Type.ConnectionFailed, Type.SessionFailed, Type.SessionCanceled):
        raise RuntimeError(f"火山引擎会话失败（{meta.StatusCode}）。{meta.Message}")
    return packet


async def start_session(stack, endpoint, app_id, key, source, target, speaker_id, *, probe=False):
    session_id = str(uuid.uuid4())
    try:
        socket = await stack.enter_async_context(connect(
            endpoint, additional_headers=headers(app_id, key),
            open_timeout=10, close_timeout=2, max_size=8 * 1024 * 1024,
        ))
    except InvalidStatus as error:
        code = error.response.status_code
        hints = {401: "检查豆包语音 API Key", 403: "检查同传服务权限和余额",
                 429: "检查模型额度和并发限制"}
        raise RuntimeError(f"火山引擎连接失败（HTTP {code}）。"
                           f"{hints.get(code, '请检查网络和服务配置')}。") from error
    async with asyncio.timeout(12):
        await socket.send(start_request(session_id, source, target, speaker_id).SerializeToString())
        packet = await receive(socket, session_id)
    if packet.event != Type.SessionStarted:
        raise RuntimeError(f"火山引擎未确认会话，返回事件 {packet.event}。")
    if probe:
        stack.push_async_callback(finish_probe, socket, session_id)
    return socket, session_id


async def finish_probe(socket, session_id):
    # A probe sends no audio. Some services reject an empty stream when finishing it.
    try:
        async with asyncio.timeout(2):
            await socket.send(request(Type.FinishSession, session_id).SerializeToString())
    except Exception:
        pass  # The owning stack still closes this WebSocket.


async def connect_pair(stack, endpoint, app_id, key, language, speaker_id, *, probe=False):
    async with asyncio.TaskGroup() as starts:
        outbound = starts.create_task(start_session(
            stack, endpoint, app_id, key, "zh", language, speaker_id, probe=probe))
        inbound = starts.create_task(start_session(
            stack, endpoint, app_id, key, language, "zh", "", probe=probe))
    return outbound.result(), inbound.result()


async def probe_connection(key, language, speaker_id="", endpoint=URL, *, app_id=""):
    """Negotiate both translation sessions without opening audio devices or sending speech."""
    if language not in LANGUAGES:
        raise ValueError("请选择支持的客户语言。")
    async with AsyncExitStack() as sockets:
        async with asyncio.timeout(24):
            sessions = await connect_pair(sockets, endpoint, app_id, key, language, speaker_id, probe=True)
            if any(socket.state != State.OPEN for socket, _ in sessions):
                raise RuntimeError("火山引擎的一路会话在另一条线路确认前已断开。")


async def upload(socket, session_id, route, stop, finished):
    while not stop.is_set():
        if route.audio_error:
            raise RuntimeError(route.audio_error)
        try:
            chunk = route.capture.get_nowait()
        except queue.Empty:
            await asyncio.sleep(0.01)
            continue
        packet = request(Type.TaskRequest, session_id)
        packet.source_audio.binary_data = await upload_packet(route, chunk)
        async with asyncio.timeout(10):
            await socket.send(packet.SerializeToString())
    async with asyncio.timeout(10):
        async for tail in final_packets(route):
            packet = request(Type.TaskRequest, session_id)
            packet.source_audio.binary_data = tail
            await socket.send(packet.SerializeToString())
        await socket.send(request(Type.FinishSession, session_id).SerializeToString())
        await finished.wait()


async def direction(session, route, stop, label, notify):
    socket, session_id = session
    finished = asyncio.Event()
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(upload(socket, session_id, route, stop, finished))
        partial = ""
        while True:
            packet = await receive(socket, session_id)
            if packet.event == Type.UsageResponse:
                # Each event describes one service receipt; the API provides no replay or delta contract.
                units = {}
                for item in packet.response_meta.Billing.Items:
                    if item.Unit not in TOKEN_UNITS:
                        continue
                    if item.Unit in units or not math.isfinite(item.Quantity) or item.Quantity < 0:
                        break
                    units[item.Unit] = item.Quantity
                else:
                    if units:
                        notify(("usage", label, units))
            elif packet.event == Type.TTSResponse:
                if len(packet.data) % 2:
                    raise RuntimeError("火山引擎返回的 PCM16 译音不完整。")
                route.enqueue(packet.data)
            elif packet.event == Type.TranslationSubtitleStart:
                partial = ""
            elif packet.event == Type.TranslationSubtitleResponse:
                partial = packet.text
            elif packet.event == Type.TranslationSubtitleEnd:
                sentence = packet.text or partial
                if sentence:
                    notify(("text", label, sentence + "\n"))
                partial = ""
            elif packet.event == Type.SessionFinished:
                if not stop.is_set():
                    raise RuntimeError(f"{label}的火山引擎会话提前结束。")
                finished.set()
                break


async def translate(app_id, access_key, routes, stop, notify, *, language="es", speaker_id="", endpoint=URL):
    """Translate between Mandarin and the caller's language on separate audio routes."""
    if stop.is_set():
        return
    if language not in LANGUAGES:
        raise ValueError("请选择支持的客户语言。")
    async with AsyncExitStack() as sockets:
        try:
            outbound, inbound = await connect_pair(sockets, endpoint, app_id, access_key, language, speaker_id)
            if stop.is_set():
                return
            with ExitStack() as audio:
                for route in routes:
                    route.start(audio)
                notify(("live", "火山引擎已接通双向翻译"))
                async with asyncio.TaskGroup() as calls:
                    calls.create_task(direction(outbound, routes[0], stop, "发给客户", notify))
                    calls.create_task(direction(inbound, routes[1], stop, "播到耳机", notify))
                async with asyncio.timeout(8):
                    while any(route.pending() for route in routes):
                        await asyncio.sleep(0.03)
        except* TimeoutError as error:
            raise RuntimeError("火山引擎同传连接或音频处理超时。") from error
