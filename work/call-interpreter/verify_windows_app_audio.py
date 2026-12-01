"""Per-application routing regressions; --live also exercises a disposable sound client."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import wave

import windows_app_audio as audio


class FakePolicy:
    def __init__(self):
        self.values = {(f, r): (f"old-{r}" if r == 0 else None) for f in (0, 1) for r in audio._ROLES}
        self.writes = []
        self.fail_after = None
        self.ignore = None

    def get(self, pid, flow, role):
        return self.values[flow, role]

    def set(self, pid, flow, role, device):
        self.writes.append((flow, role, device))
        if self.fail_after == len(self.writes):
            raise RuntimeError("device removed")
        if self.ignore != (flow, role):
            self.values[flow, role] = device


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.policy = FakePolicy()
        self.original = self.policy.values.copy()
        self.target = {key: ("VAIO" if key[0] == 0 else "B2") for key in self.original}

    def test_all_roles_verified_then_idempotent(self):
        self.assertTrue(audio._apply(self.policy, 42, self.target))
        self.assertEqual(self.policy.values, self.target)
        self.policy.writes.clear()
        self.assertFalse(audio._apply(self.policy, 42, self.target))
        self.assertEqual(self.policy.writes, [])

    def test_partial_error_restores_explicit_and_default(self):
        self.policy.fail_after = 5
        with self.assertRaisesRegex(RuntimeError, "device removed"):
            audio._apply(self.policy, 42, self.target)
        self.assertEqual(self.policy.values, self.original)

    def test_readback_detects_ignored_capture_and_restores(self):
        self.policy.ignore = (1, 2)
        with self.assertRaisesRegex(RuntimeError, "未保存"):
            audio._apply(self.policy, 42, self.target)
        self.assertEqual(self.policy.values, self.original)


_CLIENT = """
using System;
using System.Media;
class RouteProbe {
    static void Main(string[] args) {
        Console.WriteLine("COLD");
        Console.ReadLine();
        using (var player = new SoundPlayer(args[0])) {
            player.Load();
            player.PlayLooping();
            Console.WriteLine("OPEN");
            Console.ReadLine();
        }
    }
}
"""


def live_test():
    with tempfile.TemporaryDirectory(prefix="CallBridgeRoute-") as folder:
        temp = Path(folder)
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        source, exe, silence = temp / "Probe.cs", temp / "CallBridgeRouteProbe.exe", temp / "silence.wav"
        source.write_text(_CLIENT, encoding="utf-8")
        subprocess.run([str(compiler), "/nologo", "/out:" + str(exe), str(source)],
                       check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        with wave.open(str(silence), "wb") as silent:
            silent.setparams((1, 2, 16000, 0, "NONE", ""))
            silent.writeframes(bytes(32000))
        with subprocess.Popen([str(exe), str(silence)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                assert proc.stdout.readline().strip() == b"COLD"
                proc.stdin.write(b"\n")
                proc.stdin.flush()
                assert proc.stdout.readline().strip() == b"OPEN"
                deadline = time.monotonic() + 5
                while proc.pid not in audio.audio_session_pids():
                    if time.monotonic() >= deadline:
                        raise AssertionError("Disposable sound client's session was not registered.")
                    time.sleep(.1)
                with audio._apartment() as base, audio._com_pointer() as ptr:
                    policy = audio._Policy(base, ptr)
                    before = audio._snapshot(policy, proc.pid)
                    try:
                        ports = audio._port_ids()
                        assert audio.route_app(proc.pid)
                        assert all(audio._equal(policy.get(proc.pid, f, r), ports[f]) for f, r in before)
                        assert not audio.route_app(proc.pid)
                    finally:
                        audio._apply(policy, proc.pid, before)
                        assert audio._snapshot(policy, proc.pid) == before
            finally:
                proc.terminate()
                proc.wait(timeout=5)
    print("Verified live audio session, both endpoints for three roles, idempotence, and restoration.")


if __name__ == "__main__":
    if "--live" in sys.argv:
        sys.argv.remove("--live")
        live_test()
    unittest.main()
