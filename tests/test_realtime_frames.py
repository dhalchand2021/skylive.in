"""The OpenAI Realtime socket carries whatever the endpoint sends. A frame that
is not a JSON object, or an audio delta that is not base64, used to raise a
JSONDecodeError, an AttributeError or a TypeError out of `events()`, so the Live
pump died with a Python exception instead of the readable error and closed pair
the Gemini Live backend yields."""

import asyncio

from freefall.live.openai import OpenAIRealtimeBackend, event, pcm


class FakeWS:
    """A socket that hands out the frames it was given, in order."""

    def __init__(self, frames):
        self.frames = list(frames)

    async def recv(self):
        return self.frames.pop(0)


def _backend(frames):
    backend = OpenAIRealtimeBackend(api_key="k")
    backend._ws = FakeWS(frames)
    return backend


def _all(frames):
    async def go():
        return [ev async for ev in _backend(frames).events()]

    return asyncio.run(go())


def _first(frames):
    async def go():
        async for ev in _backend(frames).events():
            return ev
        return None

    return asyncio.run(go())


def test_a_json_array_is_a_named_error_not_an_attribute_error():
    out = _all(["[1, 2]"])
    assert [e.kind for e in out] == ["error", "closed"]
    assert "list" in out[0].text


def test_a_frame_that_is_not_json_is_a_named_error():
    out = _all(["not json"])
    assert [e.kind for e in out] == ["error", "closed"]
    assert "not JSON" in out[0].text


def test_an_audio_delta_that_is_null_is_skipped():
    out = _first(
        [
            '{"type": "response.output_audio.delta", "delta": null}',
            '{"type": "response.output_text.delta", "delta": "hi"}',
        ]
    )
    assert (out.kind, out.text) == ("transcript_out", "hi")


def test_a_good_audio_delta_is_still_decoded():
    out = _first(['{"type": "response.output_audio.delta", "delta": "AAEC"}'])
    assert (out.kind, out.audio) == ("audio_out", b"\x00\x01\x02")


def test_a_good_text_delta_still_arrives():
    out = _first(['{"type": "response.output_text.delta", "delta": "hi"}'])
    assert (out.kind, out.text) == ("transcript_out", "hi")


def test_event_keeps_an_object_as_it_is():
    assert event('{"type": "x"}') == {"type": "x"}
    assert event(b'{"type": "x"}') == {"type": "x"}


def test_pcm_of_something_that_is_not_base64_is_no_audio():
    assert pcm(None) == b""
    assert pcm(7) == b""
    assert pcm("AAEC") == b"\x00\x01\x02"


def test_a_malformed_audio_delta_is_skipped_and_the_session_goes_on():
    out = _first(
        [
            '{"type": "response.output_audio.delta", "delta": "!!! not base64 !!!"}',
            '{"type": "response.output_text.delta", "delta": "hi"}',
        ]
    )
    assert (out.kind, out.text) == ("transcript_out", "hi")


def test_pcm_accepts_only_padded_standard_base64():
    """The encoding the API sends: RFC 4648 section 4 with padding. The other
    spellings decode to nothing rather than being repaired into audio the
    server never sent."""
    assert pcm("AAEC") == b"\x00\x01\x02"  # standard, padded
    assert pcm("AAE") == b""  # unpadded
    assert pcm("-_EC") == b""  # URL-safe alphabet


def test_punctuation_inside_a_delta_is_not_dropped_by_a_lenient_decode():
    """The default decoder ignores characters outside the alphabet, so "A!AE="
    would play the bytes "AAE=" stands for. A delta is played as sent or not at
    all: the decode is strict, and this one is no audio."""
    assert pcm("A!AE=") == b""
    assert pcm("AAE=") == b"\x00\x01"
