"""Decode real local media, then enroll and verify without a microphone or network."""

import hashlib
import tempfile
import threading
import unittest
import wave
from pathlib import Path

import numpy as np

from speaker_gate import make_profile
from voice_encoder import SpeakerEncoder
from voice_file import load_voice_file


FIXTURES = Path(__file__).resolve().parents[1] / 'voice-qa' / 'fixtures'
RATE = 16000


def make_wav(path, seconds, rate=44100):
    times = np.arange(round(seconds * rate)) / rate
    stereo = np.column_stack([np.sin(2 * np.pi * hz * times) for hz in (410, 870)])
    with wave.open(str(path), 'wb') as writer:
        writer.setparams((2, 2, rate, 0, 'NONE', 'not compressed'))
        writer.writeframes(np.round(3300 * stereo).astype('<i2').tobytes())


def read_public_voice(name):
    with wave.open(str(FIXTURES / name), 'rb') as stream:
        assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, RATE)
        return np.frombuffer(stream.readframes(stream.getnframes()), dtype='<i2').astype(np.float32) / 32768


class LocalImportTest(unittest.TestCase):
    def decode(self, path):
        return load_voice_file(path, threading.Event())

    def assert_stereo_decoded(self, path, duration=8):
        before = hashlib.sha256(path.read_bytes()).digest()
        audio = self.decode(path)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)
        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(audio.ndim, 1)
        self.assertLess(abs(len(audio) / RATE - duration), .12)
        self.assertTrue(np.isfinite(audio).all())
        self.assertLessEqual(float(np.max(np.abs(audio))), 1)
        spectrum = np.abs(np.fft.rfft(audio[RATE:RATE * 2]))
        # One tone exists exclusively on the left and the other on the right.
        for hz in (410, 870):
            self.assertGreater(spectrum[hz], .3 * spectrum.max())
        self.assertGreater(spectrum.max(), 25)

    def test_aac_mp3_and_pcm(self):
        for filename in ('import-check.m4a', 'import-lossless.m4a', 'import-stereo.mp3'):
            with self.subTest(filename=filename):
                self.assert_stereo_decoded(FIXTURES / filename)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '我在家录的 样本.WAV'
            make_wav(path, 8, 48000)
            self.assert_stereo_decoded(path)

    def test_duration_limits(self):
        for filename in ('import-60s.m4a', 'import-60s.mp3'):
            with self.subTest(filename=filename):
                # Both recordings are exactly one minute; codec frame padding is not speech.
                self.assertEqual(len(self.decode(FIXTURES / filename)), 60 * RATE)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'length.wav'
            for seconds in (6, 60):
                with self.subTest(seconds=seconds):
                    make_wav(path, seconds, RATE)
                    self.assertEqual(len(self.decode(path)), seconds * RATE)
            for seconds in (5.75, 60.75):
                with self.subTest(seconds=seconds):
                    make_wav(path, seconds, RATE)
                    with self.assertRaises(ValueError):
                        self.decode(path)

    def test_cancel_and_bad_media(self):
        stop = threading.Event()
        stop.set()
        self.assertIsNone(load_voice_file(FIXTURES / 'import-check.m4a', stop))
        class CancelWhileDecoding:
            def __init__(self):
                self.checks = 0

            def is_set(self):
                self.checks += 1
                return self.checks > 3

        self.assertIsNone(load_voice_file(FIXTURES / 'import-check.m4a', CancelWhileDecoding()))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'broken.m4a'
            path.write_bytes((FIXTURES / 'import-check.m4a').read_bytes()[:48])
            with self.assertRaises(ValueError):
                self.decode(path)

    @unittest.skipUnless(
        all((FIXTURES / name).is_file() for name in (
            'import-speaker-a.m4a', 'speaker1_b_cn_16k.wav', 'speaker2_a_cn_16k.wav',
        )), 'optional public speaker verification recordings unavailable',
    )
    def test_real_speaker_enrollment_from_aac(self):
        encoder = SpeakerEncoder()
        profile = make_profile(encoder, self.decode(FIXTURES / 'import-speaker-a.m4a'))
        # The owner reads a different sentence, and speaker 2 was never enrolled.
        owner = encoder.embed(read_public_voice('speaker1_b_cn_16k.wav'))
        other = encoder.embed(read_public_voice('speaker2_a_cn_16k.wav'))
        owner_score, other_score = float(owner @ profile), float(other @ profile)
        self.assertGreater(owner_score, .40)
        self.assertLess(other_score, .30)
        self.assertGreater(owner_score - other_score, .30)


if __name__ == '__main__':
    unittest.main()
