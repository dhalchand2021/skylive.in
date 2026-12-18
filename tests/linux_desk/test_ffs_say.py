"""The spoken voice: Kokoro (a natural British woman by default), eSpeak only when Kokoro is not installed."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[2] / "clients/linux-desk"
loader = importlib.machinery.SourceFileLoader("ffs_say", str(APP / "bin/ffs-say"))
spec = importlib.util.spec_from_loader("ffs_say", loader)
say = importlib.util.module_from_spec(spec)
loader.exec_module(say)


class VoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def install(self):
        (self.home / "venv/bin").mkdir(parents=True)
        for f in ("venv/bin/python", "kokoro-v1.0.onnx", "voices-v1.0.bin"):
            (self.home / f).write_text("")

    def test_natural_voice_when_installed(self):
        self.install()
        argv = say.synth_command("bf_emma", 170, "hi", "/tmp/o.wav", self.home)
        self.assertEqual(argv[0], str(self.home / "venv/bin/python"))
        self.assertIn("bf_emma", argv)
        self.assertEqual(argv[argv.index("--speed") + 1], "1.00")

    def test_falls_back_to_a_british_espeak_voice(self):
        argv = say.synth_command("bf_emma", 170, "hi", "/tmp/o.wav", self.home)
        self.assertEqual(argv[:3], ["espeak-ng", "-v", "en-gb"])

    def test_espeak_voices_still_work(self):
        self.install()
        self.assertEqual(
            say.synth_command("en-us", 200, "hi", "/o", self.home)[:5], ["espeak-ng", "-v", "en-us", "-s", "200"]
        )

    def test_text_is_never_an_option(self):
        self.install()
        argv = say.synth_command("bf_emma", 170, "--voice x", "/o", self.home)
        self.assertEqual(argv[-2:], ["--", "--voice x"])

    def test_played_files_do_not_pile_up(self):
        made = []

        def run(argv, **kw):
            out = argv[argv.index("-w") + 1] if "-w" in argv else argv[-1]
            import wave

            with wave.open(out, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(b"\1\0" * 1600)
            made.append(out)
            return mock.Mock(returncode=0, stdout="")

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(say.subprocess, "run", run),
            mock.patch.object(say, "play"),
            mock.patch.object(say, "default_sink", lambda: "1"),
            mock.patch.object(say.shutil, "which", lambda x: x),
            mock.patch.object(say.tempfile, "gettempdir", lambda: tmp),
            mock.patch.object(say.sys, "argv", ["ffs-say", "--voice", "en-us", "hi"]),
            mock.patch("builtins.print"),
        ):
            say.main()
            self.assertTrue(made)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
