"""Microphone and speaker choice. earbuds as default -> "no default audio source"."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[2] / "clients/linux-desk"


def script(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(APP / "bin" / name))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


hear, say = script("ffs-hear"), script("ffs-say")
BUDS = {"node.name": "bluez_input.AA", "media.class": "Audio/Source"}
JACK = {"node.name": "alsa_input.pci", "media.class": "Audio/Source"}
SPEAKER = {"node.name": "bluez_output.AA", "media.class": "Audio/Sink"}


def machine(nodes, source=None, sink=None):
    """Fake wpctl inspect + pw-dump."""

    def run(argv, **kw):
        if argv[0] == "pw-dump":
            return mock.Mock(
                returncode=0,
                stdout=json.dumps([{"id": i, "info": {"props": p}} for i, p in enumerate(nodes)]),
                stderr="",
            )
        node = source if "SOURCE" in argv[2] else sink
        text = "id 7, type PipeWire:Interface:Node\n" + "".join(f'  * {k} = "{v}"\n' for k, v in (node or {}).items())
        return mock.Mock(returncode=0 if node else 1, stdout=text if node else "", stderr="")

    return mock.patch("subprocess.run", run)


class DefaultDeviceTests(unittest.TestCase):
    def test_default_microphone_by_name(self):
        """pw-record --target takes a name or serial; the wpctl id we passed before is neither."""
        with machine([JACK, BUDS, SPEAKER], source=BUDS, sink=SPEAKER):
            self.assertEqual(hear.default_source(), "bluez_input.AA")
            self.assertEqual(say.default_sink(), "7")

    def test_speaker_output_is_never_the_microphone(self):
        """With no usable mic PipeWire offers the speaker as default source: "(upbeat music)" was sent as the user's request."""
        with machine([SPEAKER], source=SPEAKER, sink=SPEAKER):
            self.assertIsNone(hear.default_source())
        with machine([SPEAKER, BUDS], source=SPEAKER, sink=SPEAKER):
            self.assertEqual(hear.default_source(), "bluez_input.AA")

    def test_no_device_at_all(self):
        with machine([]):
            self.assertIsNone(hear.default_source())
            self.assertIsNone(say.default_sink())


class SpeechLevelTests(unittest.TestCase):
    """Earbud microphones are quiet: noise 0.002-0.005, and a click while the headset switches to its mic."""

    NOISE = [0.0167, 0.0, 0.0117] + [0.0035, 0.0022, 0.0044] * 5

    def test_quiet_room_is_not_speech(self):
        self.assertEqual(hear.speech_ms(self.NOISE), 0)

    def test_soft_speech_is_heard_and_its_end_noticed(self):
        talk = self.NOISE[:8] + [0.014, 0.02, 0.011, 0.018, 0.013, 0.012]
        self.assertGreaterEqual(hear.speech_ms(talk), 500)
        self.assertLess(hear.quiet_ms(talk), 100)
        self.assertEqual(hear.quiet_ms(talk + [0.003] * 7), 700)

    def test_a_noisy_room_does_not_count_as_speech_forever(self):
        self.assertEqual(hear.speech_ms([0.012, 0.011, 0.013] * 6), 0)

    def test_talking_from_the_first_moment(self):
        self.assertGreater(hear.speech_ms([0.08, 0.09, 0.07, 0.1] * 5), 1000)


if __name__ == "__main__":
    unittest.main()
