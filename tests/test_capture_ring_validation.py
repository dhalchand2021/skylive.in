"""Unit tests for FrameRing size validation."""

import pytest

from freefall.capture.ring import FrameRing


@pytest.mark.parametrize("size", [0, -1, -10])
def test_frame_ring_rejects_non_positive_size(size):
    with pytest.raises(ValueError, match="size"):
        FrameRing(size=size)
