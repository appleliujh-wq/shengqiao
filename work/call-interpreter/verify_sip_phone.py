"""Offline checks for the metered calling integration. No processes or calls are launched."""

from contextlib import ExitStack
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import sip_phone as phone


class Numbers(unittest.TestCase):
    def test_international_formats(self):
        for value, expected in [
            ("+51 (987) 654-321", "+51987654321"),
            ("0051 1 234-5678", "+5112345678"),
            ("+1 202 555 0100", "+12025550100"),
        ]:
            self.assertEqual(phone.normalize_outbound_number(value), expected)

    def test_invalid_input_never_reaches_the_runtime(self):
        with patch.object(phone, "_directory", side_effect=AssertionError):
            for value in ["", "987654321", "+51 12345", "+5101234567", "/reset",
                          "+51987654321\n", "+51９８７６５４３２１", "+51987654321,123",
                          "sip:+51987654321@example.org", "+0123456789", "+" + "1" * 16]:
                with self.subTest(value=value), self.assertRaises(ValueError):
                    phone.dial_sip_number(value)


@unittest.skipUnless(os.name == "nt", "portable Windows client")
class PortableRuntime(unittest.TestCase):
    def setUp(self):
        self.mocks = ExitStack()
        self.addCleanup(self.mocks.close)
        parent = self.mocks.enter_context(tempfile.TemporaryDirectory())
        self.directory = Path(parent) / "CallInterpreter" / "MicroSIP"
        self.mocks.enter_context(patch.object(phone, "_directory", return_value=self.directory))
        self.launch = self.mocks.enter_context(patch.object(phone.subprocess, "Popen"))
        self.executable = self.directory / "MicroSIP.exe"
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for name in phone._FILES:
                archive.writestr(name, name.encode())
        self.download = self.mocks.enter_context(patch.object(phone, "_download", return_value=data.getvalue()))
        self.mocks.enter_context(patch.dict(phone._PROGRAM_HASHES, {
            name: hashlib.sha256(name.encode()).hexdigest() for name in phone._PROGRAM_HASHES
        }))
        self.mocks.enter_context(patch.object(phone, "_audio_names", return_value=("B2", "VAIO")))

    def test_provision_then_open_without_number(self):
        self.assertEqual(phone.ensure_sip_runtime(), self.executable)
        self.launch.assert_not_called()
        profile = self.directory / "MicroSIP.ini"
        self.assertEqual(phone._profile_value(profile, "Settings", "audioInputDevice"), "B2")
        self.assertEqual(phone._profile_value(profile, "Settings", "audioOutputDevice"), "VAIO")
        self.assertEqual(phone._profile_value(profile, "Settings", "audioRingDevice"), "VAIO")
        phone.open_sip_phone()
        self.download.assert_called_once()
        self.assertEqual(self.launch.call_args.args[0], [str(self.executable)])

    def test_dial_requires_installed_runtime_and_selected_account(self):
        with self.assertRaises(phone.SipPhoneError):
            phone.dial_sip_number("+51987654321")
        self.download.assert_not_called()
        self.launch.assert_not_called()
        phone.ensure_sip_runtime()
        with self.assertRaises(phone.SipPhoneError):
            phone.dial_sip_number("+51987654321")
        self.launch.assert_not_called()
        profile = self.directory / "MicroSIP.ini"
        for account in ["0", "2"]:
            profile.write_text(f"[Settings]\naccountId={account}\n[Account1]\ndomain=example.invalid\n", "utf-16")
            with self.assertRaises(phone.SipPhoneError):
                phone.dial_sip_number("+51987654321")
        profile.write_text("[Settings]\naccountId=1\n[Account1]\ndomain=example.invalid\n", "utf-16")
        phone.dial_sip_number("+51 987-654-321")
        self.assertEqual(self.launch.call_args.args[0], [str(self.executable), "+51987654321"])
        self.assertEqual(self.launch.call_args.kwargs["cwd"], self.directory)
        self.download.assert_called_once()

    def test_repair_preserves_profile_and_history(self):
        phone.ensure_sip_runtime()
        profile = self.directory / "MicroSIP.ini"
        profile.write_text("[Settings]\naccountId=2\n[Account2]\ndomain=example.invalid\n", "utf-16")
        saved_profile = profile.read_bytes()
        history = self.directory / "Calls.db"
        history.write_bytes(b"user data")
        self.executable.write_bytes(b"broken")
        with self.assertRaises(phone.SipPhoneError):
            phone.dial_sip_number("+51987654321")
        self.download.assert_called_once()
        self.launch.assert_not_called()
        phone.ensure_sip_runtime()
        self.assertEqual(profile.read_bytes(), saved_profile)
        self.assertEqual(history.read_bytes(), b"user data")
        self.assertTrue(phone._installed(self.directory))

    def test_invalid_archive_leaves_no_runnable_payload(self):
        self.download.return_value = b"bad zip"
        with self.assertRaises(phone.SipPhoneError):
            phone.ensure_sip_runtime()
        self.assertFalse(self.executable.exists())
        self.launch.assert_not_called()
        self.assertEqual(list(self.directory.parent.glob(".microsip-*")), [])


if __name__ == "__main__":
    unittest.main()
