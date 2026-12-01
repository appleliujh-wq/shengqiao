"""Check buffering, fail-closed behavior and profile handling without using a mic."""

from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from speaker_gate import MODEL_ID, RATE, WINDOW_MS, SpeakerGate, load_profile, make_profile, save_profile


def speech(frequency, seconds, rate=RATE):
    times = np.arange(round(seconds * rate)) / rate
    envelope = 0.04 + 0.14 * np.sin(2 * np.pi * 1.45 * times) ** 2
    return (envelope * np.sin(2 * np.pi * frequency * times)).astype(np.float32)


class ToneEncoder:
    """Predictable two-dimensional voice contrast for sample-by-sample assertions."""

    def embed(self, samples):
        assert samples.dtype == np.float32 and len(samples) >= RATE
        spectrum = np.abs(np.fft.rfft(samples))
        frequencies = np.fft.rfftfreq(len(samples), 1 / RATE)
        vector = np.zeros(192, dtype=np.float32)
        for i, frequency in enumerate((340, 810)):
            vector[i] = np.max(spectrum[np.abs(frequencies - frequency) < 20])
        return vector / np.linalg.norm(vector)


class GateTest(unittest.TestCase):
    def setUp(self):
        self.encoder = ToneEncoder()
        self.profile = make_profile(self.encoder, speech(340, 10))

    def test_profile_and_atomic_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'not-yet-created' / 'profile.npz'
            self.assertIsNone(load_profile(path))
            save_profile(path, self.profile)
            save_profile(path, self.profile, enabled=False)
            stored, enabled = load_profile(path)
            np.testing.assert_allclose(stored, self.profile)
            self.assertFalse(enabled)
            with np.load(path, allow_pickle=False) as data:
                self.assertEqual(set(data.files), {'vector', 'enabled', 'model_id'})
            content = path.read_bytes()
            path.write_bytes(content[:len(content) // 2])
            with self.assertRaises(ValueError):
                load_profile(path)
            np.savez(path, vector=self.profile, enabled=True, model_id=MODEL_ID + 'old')
            with self.assertRaises(ValueError):
                load_profile(path)

    def test_enrollment_quality(self):
        for samples in (np.zeros(RATE * 10), np.ones(RATE * 10), np.full(RATE * 10, np.nan),
                        np.concatenate((speech(340, 6), speech(810, 4)))):
            with self.assertRaises(ValueError):
                make_profile(self.encoder, samples)

    def test_unverified_chunks_never_inherit_previous_match(self):
        for rate, packet_ms in ((16000, 80), (24000, 200)):
            gate = SpeakerGate(self.encoder, self.profile, rate)
            size = rate * WINDOW_MS // 1000
            duration = WINDOW_MS / 1000
            data = np.concatenate((speech(340, duration, rate), speech(810, duration, rate),
                                   speech(340, duration, rate), speech(810, 0.26, rate)))
            data = (data * 32767).astype(np.int16)
            slices = []
            packet = rate * packet_ms // 1000
            for i in range(0, len(data), packet):
                source = data[i:i + packet]
                out = gate.process(source)
                self.assertEqual(out.dtype, np.int16)
                self.assertEqual(len(out), len(source))
                slices.append(out)
            slices.append(gate.flush())
            self.assertEqual(len(gate.flush()), 0)
            result = np.concatenate(slices)
            self.assertFalse(np.any(result[:size]))
            np.testing.assert_array_equal(result[size:2 * size], data[:size])
            self.assertFalse(np.any(result[2 * size:3 * size]))
            np.testing.assert_array_equal(result[3 * size:4 * size], data[2 * size:3 * size])
            self.assertFalse(np.any(result[4 * size:]))

    def test_mid_window_change_and_rejection(self):
        gate = SpeakerGate(self.encoder, self.profile, RATE)
        half = RATE * WINDOW_MS // 2000
        source = (32767 * np.concatenate((speech(340, .9), speech(810, .9) * .32))).astype(np.int16)
        gate.process(source)
        tail = gate.flush()
        self.assertTrue(np.any(tail[:half]))
        self.assertFalse(np.any(tail[half:]))
        class Unrecognizable:
            def embed(self, samples):
                raise ValueError('unusable')
        gate = SpeakerGate(Unrecognizable(), self.profile, RATE)
        self.assertFalse(np.any(gate.process(source)))
        self.assertFalse(np.any(gate.flush()))

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / 'voice-qa' / 'fixtures' /
                          'speaker1_a_cn_16k.wav').is_file(), 'public model validation samples unavailable')
    def test_real_held_out_speech(self):
        from voice_encoder import SpeakerEncoder

        folder = Path(__file__).resolve().parents[1] / 'voice-qa' / 'fixtures'
        def load(name):
            with wave.open(str(folder / name)) as audio:
                self.assertEqual((audio.getframerate(), audio.getnchannels()), (RATE, 1))
                return np.frombuffer(audio.readframes(audio.getnframes()), '<i2').copy()

        # Same speaker, distinct utterances; speaker 2 is never used at enrollment.
        enroll = load('speaker1_a_cn_16k.wav')
        owner = load('speaker1_b_cn_16k.wav')
        other = load('speaker2_a_cn_16k.wav')
        encoder = SpeakerEncoder()
        profile = make_profile(encoder, np.tile(enroll, 3)[:10 * RATE].astype(np.float32) / 32768)
        for rate in (16000, 24000):
            data = np.concatenate((owner, other, owner))
            if rate != RATE:
                data = np.interp(np.arange(0, len(data), RATE / rate), np.arange(len(data)), data).astype(np.int16)
            gate = SpeakerGate(encoder, profile, rate)
            packet = rate * 80 // 1000
            packets = [gate.process(data[i:i + packet]) for i in range(0, len(data), packet)]
            packets.append(gate.flush())
            out = np.concatenate(packets)[rate * WINDOW_MS // 1000:]
            out = np.pad(out, (0, len(data) - len(out))).astype(np.float64)
            first = round(len(owner) * rate / RATE)
            second = round((len(owner) + len(other)) * rate / RATE)
            retained = [np.linalg.norm(out[a:b]) ** 2 / np.linalg.norm(data[a:b].astype(np.float64)) ** 2
                        for a, b in ((0, first), (first, second), (second, len(data)))]
            self.assertGreater(retained[0], 0.65, retained)
            self.assertLess(retained[1], 0.01, retained)
            self.assertGreater(retained[2], 0.60, retained)


if __name__ == '__main__':
    unittest.main()
