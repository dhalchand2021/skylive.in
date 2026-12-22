import pytest

from freefall.audio.sources import read_wav, write_wav


@pytest.mark.parametrize(("pcm", "rate"), [(b"\x00", 16000), (b"\x00\x00", 0), (bytes(2), 2**31)])
def test_invalid_pcm_does_not_replace_an_existing_wav(tmp_path, pcm, rate):
    path = tmp_path / "recording.wav"
    write_wav(path, b"\x00\x00" * 10, 16000)
    original = path.read_bytes()
    with pytest.raises(ValueError):
        write_wav(path, pcm, rate)
    assert path.read_bytes() == original


def test_largest_pcm16_byte_rate_that_fits_the_wav_header(tmp_path):
    path = tmp_path / "limit.wav"
    rate = 2**31 - 1
    write_wav(path, bytes(2), rate)
    assert read_wav(path) == (bytes(2), rate)
