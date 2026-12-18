"""The installer explains itself without touching the system."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "clients/linux-desk" / "install-assistant.sh"


class HelpTests(unittest.TestCase):
    def test_help_prints_the_usage_and_does_not_wait_for_input(self):
        r, w = os.pipe()  # an open input nobody writes to, like a terminal
        self.addCleanup(os.close, w)
        self.addCleanup(os.close, r)
        done = subprocess.run(
            ["bash", str(SCRIPT), "--help"], stdin=r, capture_output=True, text=True, timeout=10, check=False
        )
        self.assertEqual(done.returncode, 0)
        self.assertIn("install-assistant.sh [--src DIR]", done.stdout)


if __name__ == "__main__":
    unittest.main()
