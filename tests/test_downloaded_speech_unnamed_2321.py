"""public #2321: a speech model downloaded on this computer is the
speech-to-text when the user named none and hosted ones need naming.

`serve --only-named-hosted` (the Windows client's bundled brain) and a
planner on this computer (#1220) keep the unnamed speech-to-text off a hosted
service. With a model already downloaded, push to talk used it only after
"off" failed: not preloaded, no early transcription, session.created said
"off", and the start-up note asked for the model the user already had. Now
the downloaded model is the speech-to-text from the start. With none
downloaded, or a hosted speech-to-text named, nothing changes.
"""

import asyncio
import json

import pytest
from test_hosted_services_disclosed_1250 import HOSTED_STT, env, serve_config  # noqa: F401 (fixture)

from freefall.audio import local_speech
from freefall.server.session import Session


@pytest.fixture
def downloaded(env):  # noqa: F811 (the fixture imported above)
    """Fake the models on this computer: `ready` is the set that can run now.
    Nothing is loaded; preload records what it was asked to load."""
    ready = set()
    preloaded = []
    env.setattr(local_speech, "problem", lambda spec: None if spec in ready else f"{spec} is not downloaded.")
    env.setattr(local_speech, "preload", preloaded.append)
    return ready, preloaded


def session_created(cfg):
    class WS:
        def __init__(self):
            self.sent = []

        async def send(self, msg):
            self.sent.append(json.loads(msg))

    async def run():
        ws = WS()
        await Session(cfg, ws=ws).create({"mode": "dry-run", "modes": ["dry-run"]})
        return next(e["data"] for e in ws.sent if e["type"] == "session.created")

    return asyncio.run(run())


def test_a_downloaded_model_is_the_speech_to_text_when_none_was_named(env, downloaded):  # noqa: F811
    ready, _ = downloaded
    ready.add("parakeet:v3")
    cfg = serve_config(env, "--only-named-hosted")
    created = session_created(cfg)
    assert (created["stt"], created["voice_local"]) == ("parakeet:v3", True)


def test_the_downloaded_model_is_preloaded_and_the_start_up_note_names_it(env, downloaded, capsys):  # noqa: F811
    ready, preloaded = downloaded
    ready.add("parakeet:v3")
    serve_config(env, "--only-named-hosted")
    assert preloaded == ["parakeet:v3"]
    out = capsys.readouterr().out
    assert (
        "note: this brain sends data only to hosted services you named, so push to talk uses "
        f"parakeet:v3 on this computer instead of {HOSTED_STT} (set stt to choose a hosted one)" in out
    )
    assert "pick a speech model" not in out
    assert "push to talk will not work yet" not in out


def test_with_no_model_downloaded_push_to_talk_stays_off(env, downloaded, capsys):  # noqa: F811
    _, preloaded = downloaded
    cfg = serve_config(env, "--only-named-hosted")
    assert (session_created(cfg)["stt"], preloaded) == ("off", [])
    assert "pick a speech model on this computer (--stt parakeet:v3)" in capsys.readouterr().out


def test_a_named_hosted_speech_to_text_is_kept_over_a_downloaded_model(env, downloaded):  # noqa: F811
    ready, preloaded = downloaded
    ready.add("parakeet:v3")
    cfg = serve_config(env, "--only-named-hosted", "--stt", HOSTED_STT)
    assert (session_created(cfg)["stt"], preloaded) == (HOSTED_STT, [])


def test_with_several_downloaded_the_catalog_order_picks_one(env, downloaded):  # noqa: F811
    # The order of local_speech.MODELS: parakeet:v3, canary:180m-flash,
    # whisper:small, whisper:turbo. Push to talk's fallback picks the same.
    ready, preloaded = downloaded
    ready.update({"whisper:turbo", "whisper:small", "canary:180m-flash"})
    cfg = serve_config(env, "--only-named-hosted")
    assert (cfg.stt, preloaded) == ("canary:180m-flash", ["canary:180m-flash"])


def test_a_planner_on_this_computer_uses_the_downloaded_model_too(env, downloaded):  # noqa: F811
    from freefall.config import load_config

    ready, _ = downloaded
    ready.add("parakeet:v3")
    cfg = load_config(overrides={"provider": "ollama:qwen3-vl:8b"})
    assert (cfg.decider, cfg.stt) == ("local", "parakeet:v3")
    assert "push to talk uses parakeet:v3 on this computer" in cfg.kept_local[1]
