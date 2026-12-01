"""Loopback two independent probe sessions. Never start devices or send audio."""

import asyncio
import json
import unittest
from unittest.mock import patch

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

import interpreter as app
import volc_ast as volc
from python_protogen.common.events_pb2 import Type
from python_protogen.products.understanding.ast.ast_service_pb2 import TranslateRequest, TranslateResponse


class ProbeWireTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, provider, scenario="success"):
        first_started = asyncio.Event()
        all_opened = set()
        ended = set()
        errors = []
        left = []

        async def handle(ws):
            raw = await ws.recv()
            if provider == "volc":
                self.assertEqual(ws.request.headers["X-Api-Key"], "demo-test-key")
                self.assertEqual(ws.request.headers["X-Api-Resource-Id"], volc.RESOURCE)
                req = TranslateRequest.FromString(raw)
                self.assertEqual(req.event, Type.StartSession)
                target = req.request.target_language
                self.assertEqual(req.request.source_language, "fr" if target == "zh" else "zh")
                self.assertEqual(req.request.speaker_id, volc.CHINESE_VOICE if target == "zh" else "demo-voice")
                self.assertFalse(req.source_audio.binary_data)
                reply = TranslateResponse(event=Type.SessionStarted)
                reply.response_meta.SessionID = req.request_meta.SessionID
                good = reply.SerializeToString()
                reply.event = Type.SessionFailed
                reply.response_meta.Message = "demo rejection"
                bad = reply.SerializeToString()
            else:
                self.assertEqual(ws.request.headers["Authorization"], "Bearer demo-test-key")
                req = json.loads(raw)
                self.assertEqual(req["type"], "session.update")
                target = req["session"]["audio"]["output"]["language"]
                good = json.dumps({"type": "session.updated", "session": req["session"]})
                bad = json.dumps({"type": "error", "error": {"message": "demo rejection"}})
            self.assertIn(target, ("fr", "zh"))
            all_opened.add(target)
            if target == "fr":
                await ws.send(good)
                first_started.set()
                if scenario == "dropped":
                    await ws.close()
                    return
            else:
                await first_started.wait()
                if scenario == "dropped":
                    await asyncio.sleep(0.1)
                if scenario == "partial":
                    await asyncio.sleep(0.05)
                    await ws.send(bad)
                    await ws.wait_closed()
                    return
                await ws.send(good)
            raw_close = await ws.recv()
            if provider == "volc":
                finish = TranslateRequest.FromString(raw_close)
                self.assertEqual(finish.event, Type.FinishSession)
                self.assertEqual(finish.request_meta.SessionID, req.request_meta.SessionID)
                self.assertFalse(finish.source_audio.binary_data)
            else:
                self.assertEqual(json.loads(raw_close), {"type": "session.close"})
            self.assertEqual(all_opened, {"fr", "zh"})
            ended.add(target)
            with self.assertRaises(ConnectionClosed):
                await ws.recv()

        async def observed(ws):
            try:
                await asyncio.wait_for(handle(ws), 3)
            except Exception as exc:
                errors.append(exc)
            finally:
                left.append(True)

        async with serve(observed, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            probe = (volc.probe_connection("demo-test-key", "fr", "demo-voice", endpoint=url)
                     if provider == "volc" else app.probe_openai("demo-test-key", "fr", endpoint=url))
            with patch.object(app.AudioRoute, "start", side_effect=AssertionError("probe opened a device")):
                if scenario == "success":
                    await asyncio.wait_for(probe, 3)
                else:
                    with self.assertRaises(Exception) as caught:
                        await asyncio.wait_for(probe, 3)
                    diagnostic = app.error_message(caught.exception)
                    self.assertIn("demo rejection" if scenario == "partial" else "断开", diagnostic)
        if errors:
            raise errors[0]
        self.assertEqual(ended, {"fr"} if scenario == "partial" else {"zh"} if scenario == "dropped" else {"fr", "zh"})
        self.assertEqual(len(left), 2)

    async def test_both_providers_require_both_acknowledgments(self):
        for provider in ("volc", "openai"):
            for scenario in ("success", "partial", "dropped"):
                with self.subTest(provider=provider, scenario=scenario):
                    await self.exercise(provider, scenario)

    async def test_cancel_during_handshake_closes_the_clients(self):
        for provider in ("volc", "openai"):
            accepted = asyncio.Event()
            exited = []

            async def stall(ws):
                await ws.recv()
                accepted.set()
                await ws.wait_closed()
                exited.append(True)

            async with serve(stall, "127.0.0.1", 0) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                coro = (volc.probe_connection("demo", "fr", endpoint=url)
                        if provider == "volc" else app.probe_openai("demo", "fr", endpoint=url))
                task = asyncio.create_task(coro)
                await asyncio.wait_for(accepted.wait(), 2)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 3)
            self.assertTrue(exited)


if __name__ == "__main__":
    unittest.main()
