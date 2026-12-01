"""Exercise real UI transitions and both cloud upload paths without recording or networking."""

import asyncio
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np

import interpreter as app
import volc_ast
from speaker_gate import load_profile


def profile_vector():
    vector = np.zeros(192, dtype=np.float32)
    vector[0] = 1.0
    return vector


class VoiceWindowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'speaker.npz'
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        for factory in ('RawInputStream', 'RawOutputStream'):
            blocker = patch.object(app.sd, factory, side_effect=AssertionError('unexpected device open'))
            blocker.start()
            self.addCleanup(blocker.stop)
        with patch.dict(os.environ, {'OPENAI_API_KEY': '', 'VOLC_SPEECH_API_KEY': ''}), \
                patch.object(app.App, 'refresh'):
            self.window = app.App(self.root, voice_path=self.path)
        for i, selector in enumerate(self.window.selectors):
            selector.set(f'{i} | test')
        self.window.auto_mix.set(False)
        self.window.voice_encoder = object()

    def finish_worker(self):
        worker = self.window.worker
        self.assertIsNotNone(worker)
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.window.poll()
        self.assertEqual(self.window.phase, 'idle')

    def test_enroll_toggle_cancel_and_delete(self):
        window = self.window
        self.assertFalse(window.voice_only.get())
        self.assertTrue(window.settings.speaker_check.instate(['disabled']))
        clip = np.full(160000, 0.04, dtype=np.float32)
        with patch.object(app, 'device_format', return_value=(16000, 1)), \
                patch.object(app, 'record_sample', return_value=clip), \
                patch.object(app, 'make_profile', return_value=profile_vector()) as make:
            window.settings.speaker_record.invoke()
            self.assertEqual(window.phase, 'enrolling')
            self.assertTrue(window.settings.speaker_record.instate(['disabled']))
            self.finish_worker()
            make.assert_called_once_with(window.voice_encoder, clip)
        vector, enabled = load_profile(self.path)
        np.testing.assert_array_equal(vector, profile_vector())
        self.assertTrue(enabled and window.voice_only.get())
        window.settings.speaker_check.invoke()
        self.assertFalse(load_profile(self.path)[1] or window.voice_only.get())
        original = self.path.read_bytes()
        entered, release = threading.Event(), threading.Event()

        def computing(*args):
            entered.set()
            if not release.wait(2):
                raise TimeoutError('test did not release enrollment worker')
            return np.roll(profile_vector(), 1)

        with patch.object(app, 'device_format', return_value=(16000, 1)), \
                patch.object(app, 'record_sample', return_value=clip), \
                patch.object(app, 'make_profile', side_effect=computing):
            window.record_voice()
            self.assertTrue(entered.wait(2))
            window.request_stop()
            release.set()
            self.finish_worker()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(window.voice_only.get())
        with patch.object(app.messagebox, 'askyesno', return_value=False):
            window.settings.speaker_remove.invoke()
        self.assertTrue(self.path.exists())
        with patch.object(app.messagebox, 'askyesno', return_value=True):
            window.settings.speaker_remove.invoke()
        self.assertFalse(self.path.exists())
        self.assertIsNone(window.voice_profile)
        self.assertFalse(window.voice_only.get())
        self.assertTrue(window.settings.speaker_check.instate(['disabled']))

    def test_import_without_devices_and_keep_profile_on_failure_or_cancel(self):
        window = self.window
        for selector in window.selectors:
            selector.set('')
        sample = np.full(15 * 16000, 0.04, dtype=np.float32)
        with patch.object(app.filedialog, 'askopenfilename', return_value='我的录音.m4a'), \
                patch.object(app, 'load_voice_file', return_value=sample) as decode, \
                patch.object(app, 'make_profile', return_value=profile_vector()) as make:
            window.settings.speaker_import.invoke()
            self.assertTrue(window.settings.speaker_import.instate(['disabled']))
            self.finish_worker()
            decode.assert_called_once_with('我的录音.m4a', window.stop)
            make.assert_called_once_with(window.voice_encoder, sample)
        self.assertTrue(load_profile(self.path)[1] and window.voice_only.get())
        window.settings.speaker_check.invoke()
        original = self.path.read_bytes()
        with patch.object(app.filedialog, 'askopenfilename', return_value='损坏.m4a'), \
                patch.object(app, 'load_voice_file', side_effect=ValueError('音频文件损坏')):
            window.settings.speaker_import.invoke()
            self.finish_worker()
            self.assertIn('音频文件损坏', window.voice_status.get())
        with patch.object(app.filedialog, 'askopenfilename', return_value=''), patch.object(app, 'load_voice_file') as read:
            window.settings.speaker_import.invoke()
            read.assert_not_called()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(window.voice_only.get())
        self.assertEqual(window.phase, 'idle')

    def test_start_gates_only_my_microphone_for_each_provider(self):
        window = self.window
        window.voice_profile = profile_vector()
        for provider, backend, rate, route_index in (
                (app.VOLC, volc_ast, 16000, 2), (app.OPENAI, app, 24000, 1)):
            window.provider.set(provider)
            window.select_provider()
            window.keys[provider].set('test-only')
            for enabled in (True, False):
                with self.subTest(provider=provider, enabled=enabled), \
                        patch.object(app, 'device_format', return_value=(rate, 1)), \
                        patch.object(app.sd, 'query_devices', return_value={'name': 'unconnected test device'}), \
                        patch.object(app.sd, 'stop'), patch.object(app, 'SpeakerGate') as create_gate, \
                        patch.object(backend, 'translate') as translate:
                    window.voice_only.set(enabled)
                    create_gate.return_value.process.side_effect = np.zeros_like
                    window.primary_action()
                    self.finish_worker()
                    translate.assert_awaited_once()
                    outgoing, incoming = translate.await_args.args[route_index]
                    self.assertIsNone(incoming.speaker_gate)
                    pcm = np.full(320, 727, dtype='<i2').tobytes()
                    self.assertEqual(incoming.next_audio(pcm), pcm)
                    if enabled:
                        create_gate.assert_called_once_with(window.voice_encoder, window.voice_profile, rate)
                        self.assertEqual(outgoing.next_audio(pcm), bytes(len(pcm)))
                    else:
                        create_gate.assert_not_called()
                        self.assertEqual(outgoing.next_audio(pcm), pcm)
            with self.subTest(provider=provider, failure='startup'), \
                    patch.object(app, 'device_format', return_value=(rate, 1)), \
                    patch.object(app.sd, 'query_devices', return_value={'name': 'test'}), \
                    patch.object(app.sd, 'stop'), patch.object(app, 'SpeakerGate', side_effect=ValueError('gate failed')), \
                    patch.object(backend, 'translate') as translate:
                window.voice_only.set(True)
                window.primary_action()
                self.finish_worker()
                translate.assert_not_called()
                self.assertIn('gate failed', window.status.get())

    def test_enabled_but_unreadable_profile_never_starts_translation(self):
        self.path.write_bytes(b'broken profile for this test')
        other = tk.Toplevel(self.root)
        other.withdraw()
        with patch.dict(os.environ, {'OPENAI_API_KEY': '', 'VOLC_SPEECH_API_KEY': ''}), \
                patch.object(app.App, 'refresh'):
            reopened = app.App(other, voice_path=self.path)
        self.assertTrue(reopened.voice_problem and reopened.voice_only.get())
        self.assertIsNone(reopened.voice_profile)
        with patch.object(reopened, 'show_settings') as settings, patch.object(app, 'AudioRoute') as route:
            reopened.start()
            settings.assert_called_once_with('speaker')
            route.assert_not_called()


class VoiceUploadTests(unittest.IsolatedAsyncioTestCase):
    async def test_filtered_packets_tail_order_and_no_raw_fallback(self):
        for provider, rate, packet_ms in ((app.VOLC, 16000, 80), (app.OPENAI, 24000, 200)):
            for fail in (False, True):
                with self.subTest(provider=provider, fail=fail), \
                        patch.object(app, 'device_format', return_value=(rate, 1)):
                    route = app.AudioRoute(0, 1, rate, packet_ms)
                    raw = np.full(route.packet_frames, 727, dtype='<i2').tobytes()
                    stop = threading.Event()
                    handshake = asyncio.Event()
                    events = []
                    route.capture.put_nowait(raw)
                    tail = np.arange(route.packet_frames + 19, dtype='<i2')

                    class Gate:
                        def process(self, samples):
                            if fail:
                                raise ValueError('inference failed')
                            return np.zeros_like(samples)

                        def flush(self):
                            return tail

                    class Socket:
                        async def send(self, data):
                            if provider == app.VOLC:
                                request = volc_ast.TranslateRequest.FromString(data)
                                if request.event == volc_ast.Type.TaskRequest:
                                    packet = request.source_audio.binary_data
                                else:
                                    assert request.event == volc_ast.Type.FinishSession
                                    packet = 'close'
                            else:
                                request = json.loads(data)
                                if request['type'] == 'session.input_audio_buffer.append':
                                    packet = base64.b64decode(request['audio'])
                                else:
                                    assert request['type'] == 'session.close'
                                    packet = 'close'
                            events.append(packet)
                            stop.set()
                            if packet == 'close':
                                handshake.set()

                    route.speaker_gate = Gate()
                    upload = (volc_ast.upload(Socket(), 'local-session', route, stop, handshake)
                              if provider == app.VOLC else app.upload(Socket(), route, stop, handshake))
                    if fail:
                        with self.assertRaisesRegex(ValueError, 'inference failed'):
                            await asyncio.wait_for(upload, 2)
                        self.assertEqual(events, [])
                    else:
                        await asyncio.wait_for(upload, 2)
                        self.assertEqual(events, [bytes(len(raw)), tail[:route.packet_frames].tobytes(),
                                                  tail[route.packet_frames:].tobytes(), 'close'])


if __name__ == '__main__':
    unittest.main()
