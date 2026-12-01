"""Exercise Credential Manager with disposable, per-test synthetic credentials."""

import subprocess
import sys
import unittest
from pathlib import Path
from uuid import uuid4

from key_vault import KeyVault


@unittest.skipUnless(sys.platform == "win32", "Windows Credential Manager")
class KeyVaultTests(unittest.TestCase):
    def setUp(self):
        self.namespace = f"Shengqiao-Test/{uuid4()}"
        self.vault = KeyVault(self.namespace)
        for provider in ("volc", "openai"):
            self.addCleanup(self.vault.delete, provider)

    def test_round_trip_between_processes_and_independent_providers(self):
        self.assertIsNone(self.vault.read("volc"))
        self.vault.write("volc", "demo-豆包-🔑")
        self.vault.write("openai", "demo-second")
        reader = (
            "import sys; from key_vault import KeyVault; v=KeyVault(sys.argv[1]); "
            "assert v.read('volc') == 'demo-豆包-🔑' and v.read('openai') == 'demo-second'"
        )
        subprocess.run([sys.executable, "-c", reader, self.namespace], check=True,
                       cwd=Path(__file__).parent, timeout=10)
        self.vault.write("volc", "new-value")
        self.assertEqual(self.vault.read("volc"), "new-value")
        self.vault.delete("volc")
        self.vault.delete("volc")
        self.assertIsNone(self.vault.read("volc"))
        self.assertEqual(self.vault.read("openai"), "demo-second")

    def test_invalid_values_leave_previous_key_intact(self):
        self.vault.write("volc", "keep")
        for invalid in ("", "  ", "demo\0key", "s" * 1281, "🔑" * 641, "\ud800"):
            with self.assertRaises(ValueError):
                self.vault.write("volc", invalid)
        self.assertEqual(self.vault.read("volc"), "keep")
        with self.assertRaises(ValueError):
            self.vault.delete("unrelated")


if __name__ == "__main__":
    unittest.main()
