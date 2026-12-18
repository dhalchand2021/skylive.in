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

    def test_every_module_is_installed(self):
        """A module the installer does not know means an app that cannot start (nearly shipped with ff_llm.py)."""
        line = next(x for x in SCRIPT.read_text().splitlines() if x.startswith("for module in "))
        wanted = subprocess.run(
            ["bash", "-c", f'SRC="{SCRIPT.parent}"; {line} echo "${{module##*/}}"; done'],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        self.assertEqual(sorted(wanted), sorted(p.name for p in SCRIPT.parent.glob("ff_*.py")))

    def test_a_fresh_computer_gets_what_is_missing_and_nothing_else(self):
        """A fresh laptop had no paint app, no live picture plugin, no venv for the voice."""
        source = SCRIPT.read_text()
        body = source[source.index("need_packages() {") :]
        body = body[: body.index("\n}\n") + 3]
        probe = """
        gst-inspect-1.0() { false; }; drawing() { true; }; python3() { case "$*" in *ensurepip*) false;; *) true;; esac; }
        apt-get() { echo "apt-get $*"; }; fail() { echo "FAIL $*"; exit 1; }
        """
        out = subprocess.run(
            ["bash", "-c", probe + body + "need_packages"], capture_output=True, text=True, check=False
        ).stdout
        self.assertIn("gstreamer1.0-gtk4", out)
        self.assertIn("python3-venv", out)
        self.assertNotIn("drawing", out)
        self.assertNotIn("python3-pil", out)


if __name__ == "__main__":
    unittest.main()
