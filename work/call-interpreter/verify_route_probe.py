"""Offline checks for the local call-route probe. No sound devices are opened."""

import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import route_probe as probe


def _capture(route, rate, gain=1, delay=0.237):
    # Play at 48 kHz and model WASAPI conversion to each receiver's native rate.
    signal = probe._signature(48000, route)
    times = np.arange(round(1.35 * rate)) / rate - delay
    channel = gain * np.interp(times, np.arange(len(signal)) / 48000, signal, left=0, right=0)
    return np.column_stack((np.zeros(len(times)), channel)).astype(np.float32)


class RouteProbeTests(unittest.TestCase):
    def setUp(self):
        self.buses = (probe._Port(2, 44100, 2), probe._Port(3, 96000, 2))

    def check(self, samples, route):
        probe._check_recordings(samples, self.buses, route)

    def test_native_rates_delay_stereo_and_independent_routes(self):
        for route in (0, 1):
            with self.subTest(route=route):
                samples = [_capture(route, b.rate, 0.18 if i == route else 0.001)
                           for i, b in enumerate(self.buses)]
                self.check(samples, route)

    def test_mute_swap_and_leak(self):
        for gains, message in [((0, 0), "未能在 B1 确认"), ((0, 1), "出现在 B2"),
                               ((0.8, 0.06), "同时进入"), ((5, 0.1), "同时进入")]:
            with self.subTest(gains=gains), self.assertRaisesRegex(ValueError, message):
                self.check([_capture(0, b.rate, gain) for b, gain in zip(self.buses, gains)], 0)

    def test_independent_sound_cannot_impersonate_destination(self):
        rng = np.random.default_rng(2411)
        for sound in ("other route", "one sweep", "steady tone", "noise impulse"):
            first = _capture(1, 44100, gain=2)
            if sound == "one sweep":
                first = _capture(0, 44100, gain=3)
                first[round(0.38 * 44100):] = 0
            elif sound == "steady tone":
                first[:, 1] = 0.08 * np.sin(2 * np.pi * 710 * np.arange(len(first)) / 44100)
            elif sound == "noise impulse":
                first[:, 1] = 0
                first[8500:10500, 1] = rng.normal(0, 0.2, 2000)
            with self.subTest(sound=sound), self.assertRaisesRegex(ValueError, "未能在 B1 确认"):
                self.check((first, _capture(0, 96000, 0)), 0)

    def test_stalled_virtual_device_times_out_and_closes(self):
        fake_sd = MagicMock()
        streams = [MagicMock() for _ in range(3)]
        fake_sd.InputStream.side_effect = streams[:2]
        fake_sd.OutputStream.return_value = streams[2]
        with patch.object(probe.time, "monotonic", side_effect=[0, 10]):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                probe._record_route(fake_sd, probe._Port(0, 48000, 2), self.buses, 0)
        for stream in streams:
            stream.abort.assert_called_once()
            stream.close.assert_called_once()

    def test_wasapi_direction_friendly_name_and_driver(self):
        def device(name, direction, host=1):
            return {"hostapi": host, "name": name, "default_samplerate": 48000,
                    "max_input_channels": 2 if direction == "input" else 0,
                    "max_output_channels": 8 if direction == "output" else 0}

        hosts = [{"name": "MME"}, {"name": "Windows WASAPI"}]
        devices = [device("Voicemeeter Input", "input"), device("Voicemeeter Input", "output", 0),
                   device("Voicemeeter Input 2", "output"), device("Voicemeeter Input (USB)", "output"),
                   device("Voicemeeter Input (VB-Audio Voicemeeter VAIO)", "output"),
                   device("VoiceMeeter Aux Input", "output")]
        for names in [("Voicemeeter Out B1", "Voicemeeter Out B2"),
                      ("Voicemeeter Output", "Voicemeeter Aux Output")]:
            with self.subTest(names=names):
                available = devices + [device(n, "input") for n in names]
                selected = probe._select_ports(available, hosts)
                self.assertEqual([port.index for port in selected], [4, 5, 6, 7])
                with self.assertRaisesRegex(ValueError, "找不到"):
                    probe._select_ports(available[:4] + available[5:], hosts)
                with self.assertRaisesRegex(ValueError, "同名"):
                    probe._select_ports(available + available[4:5], hosts)


if __name__ == "__main__":
    unittest.main()
