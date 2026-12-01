"""Local protocol-level tests. All audio is synthetic and both sockets use loopback."""
import asyncio
from queue import Queue
from threading import Event
from unittest.mock import patch
from uuid import UUID

import numpy as np
from websockets.asyncio.server import serve

import volc_ast
import interpreter as app
from python_protogen.products.understanding.ast.ast_service_pb2 import (
    TranslateRequest,
    TranslateResponse,
)

GREETINGS = {
    "es": "Buenos días.",
    "en": "Good morning.",
    "vi": "Chào buổi sáng.",
    "ru": "Доброе утро.",
    "fr": "Bonjour.",
}


def pcm(value):
    return np.full(1280, value, dtype="<i2").tobytes()


def verify_device_rates():
    with patch.object(app, "device_format", return_value=(48000, 2)):
        route = app.AudioRoute(1, 2, api_rate=16000, packet_ms=80)
    stereo = np.tile(np.array([101, 203], dtype="<i2"), 3840).tobytes()
    assert route.next_audio(stereo) == pcm(152)
    route.enqueue(pcm(310))
    route.enqueue(pcm(310))
    buffer = bytearray(3840 * 2 * 2)
    route.play(buffer, 3840, None, None)
    assert np.all(np.frombuffer(buffer, dtype="<i2") == 310)


class MemoryRoute:
    def __init__(self, value):
        self.value = value
        self.capture = Queue()
        self.audio_error = ""
        self.output = []
        self.closed = False
        self.started = False

    def start(self, stack):
        self.started = True
        stack.callback(setattr, self, "closed", True)
        self.capture.put(pcm(self.value))

    def next_audio(self, data):
        return data

    def enqueue(self, data):
        self.output.append(bytes(data))

    def pending(self):
        return False


async def run_case(speaker="", legacy=False, fail=False, language=None):
    expected_language = "es" if language is None else language
    routes = [MemoryRoute(91), MemoryRoute(172)]
    stopped = Event()
    events = []
    failed_assertions = []
    session_ids = {}
    finished = set()
    sockets_closed = set()

    async def request(ws):
        data = await ws.recv()
        assert isinstance(data, bytes)
        return TranslateRequest.FromString(data)

    async def exercise(ws):
        headers = ws.request.headers
        assert headers["X-Api-Resource-Id"] == "volc.service_type.10053"
        if legacy:
            assert headers["X-Api-App-Id"] == "test-app"
            assert headers["X-Api-Access-Key"] == "test-key"
            UUID(headers["X-Api-Request-Id"])
        else:
            assert headers["X-Api-Key"] == "test-key"
            assert "X-Api-Access-Key" not in headers

        hello = await request(ws)
        assert hello.event == 100
        sid = hello.request_meta.SessionID
        UUID(sid)
        params = hello.request
        target = params.target_language
        outgoing = target == expected_language
        session_ids[target] = sid
        assert params.mode == "s2s"
        assert (params.source_language, target) in {("zh", expected_language), (expected_language, "zh")}
        assert (hello.source_audio.format, hello.source_audio.codec) == ("wav", "raw")
        assert (hello.source_audio.rate, hello.source_audio.bits, hello.source_audio.channel) == (16000, 16, 1)
        assert (hello.target_audio.format, hello.target_audio.rate) == ("pcm", 16000)
        if outgoing:
            assert params.speaker_id == speaker
            assert params.is_custom_speaker == bool(speaker)
            assert params.tts_resource_id == ("seed-icl-2.0" if speaker else "")
        else:
            assert params.speaker_id == "zh_female_vv_uranus_bigtts"
            assert not params.is_custom_speaker
            assert params.tts_resource_id == "seed-tts-2.0"

        async def reply(event, code=0, error="", billing=(), **fields):
            message = TranslateResponse(event=event, **fields)
            message.response_meta.SessionID = sid
            message.response_meta.StatusCode = code
            message.response_meta.Message = error
            for unit, quantity in billing:
                message.response_meta.Billing.Items.add(Unit=unit, Quantity=quantity)
            await ws.send(message.SerializeToString())

        try:
            await reply(150)
            packet = await request(ws)
            assert packet.event == 200
            assert packet.source_audio.binary_data == pcm(91 if outgoing else 172)
            if fail:
                if not outgoing:
                    await reply(153, code=11200, error="SYNTHETIC_DENIAL")
                await ws.wait_closed()
                return
            await reply(655, text=GREETINGS[target] if outgoing else "早上好。")
            marker = 310 if outgoing else 411
            await reply(154, billing=[("input_audio_tokens", 2), ("output_audio_tokens", 1)])
            await reply(154, billing=[("output_text_tokens", 1), ("input_audio_tokens", float("nan"))])
            await reply(352, data=pcm(marker))
            end = await request(ws)
            assert end.event == 102
            await reply(352, data=pcm(marker + 1))
            await reply(154)
            await reply(154, billing=[("input_audio_tokens", 0 if outgoing else 7.5),
                                      ("output_text_tokens", 3), ("unrelated_unit", 5)])
            await reply(152)
            finished.add(target)
        finally:
            sockets_closed.add(target)

    async def server(ws):
        try:
            await exercise(ws)
        except Exception as exc:
            failed_assertions.append(exc)
            await ws.close()

    async def stop_after_audio():
        while not all(route.output for route in routes):
            await asyncio.sleep(0.01)
        stopped.set()

    async with serve(server, "127.0.0.1", 0) as local:
        port = local.sockets[0].getsockname()[1]
        endpoint = f"ws://127.0.0.1:{port}"
        stopper = None if fail else asyncio.create_task(stop_after_audio())
        observed = None
        language_option = {} if language is None else {"language": language}
        try:
            await asyncio.wait_for(volc_ast.translate(
                "test-app" if legacy else "", "test-key", routes, stopped, events.append,
                speaker_id=speaker, endpoint=endpoint, **language_option,
            ), timeout=6)
        except Exception as exc:
            observed = exc
        finally:
            if stopper:
                stopper.cancel()
                await asyncio.gather(stopper, return_exceptions=True)

    if failed_assertions:
        raise failed_assertions[0]
    pair = {"zh", expected_language}
    assert set(session_ids) == pair and len(set(session_ids.values())) == 2
    assert sockets_closed == pair and all(route.closed for route in routes)
    if fail:
        assert observed is not None and "SYNTHETIC_DENIAL" in repr(observed), observed
        return
    if observed:
        raise observed
    assert finished == pair
    assert routes[0].output == [pcm(310), pcm(311)]
    assert routes[1].output == [pcm(411), pcm(412)]
    subtitles = [(event[1], event[2].strip()) for event in events if event[0] == "text"]
    assert ("发给客户", GREETINGS[expected_language]) in subtitles
    assert ("播到耳机", "早上好。") in subtitles
    for label, last_input in (("发给客户", 0), ("播到耳机", 7.5)):
        receipts = [entry[2] for entry in events if entry[:2] == ("usage", label)]
        assert receipts == [{"input_audio_tokens": 2, "output_audio_tokens": 1},
                            {"input_audio_tokens": last_input, "output_text_tokens": 3}]


async def verify_languages():
    await run_case()  # Existing callers omit the language and receive Spanish.
    for language in GREETINGS:
        await run_case(language=language)
    await run_case(language="vi", speaker="S_test_user_only", legacy=True)
    await run_case(language="fr", fail=True)
    with patch.object(volc_ast, "start_session") as start:
        try:
            await volc_ast.translate("", "test-key", [], Event(), lambda event: None, language="xx")
        except ValueError:
            pass
        else:
            raise AssertionError("Unsupported language accepted")
        start.assert_not_called()


if __name__ == "__main__":
    verify_device_rates()
    asyncio.run(verify_languages())
    print("Volcengine WS simulation passed: five language pairs, independent audio and captions, "
          "live/enrolled outgoing voice, current/legacy auth, final audio and failure cleanup.")
