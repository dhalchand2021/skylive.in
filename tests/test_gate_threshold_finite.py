"""The gate refuses a risk threshold that is not a finite number (public #2071).

`score >= nan` is false for every score, and so is `score >= inf`: with
either as the threshold no score ever asks, which turns the risk check off
without saying so. The config is where such a value should be refused; the
gate refuses it too, so no other caller can build a gate that never asks.
"""

import math

import pytest

from freefall.safety.gate import SafetyGate


@pytest.mark.parametrize("threshold", [math.nan, math.inf, -math.inf])
def test_a_threshold_that_is_not_finite_is_refused(threshold):
    with pytest.raises(ValueError, match="threshold"):
        SafetyGate(threshold=threshold, platform="macos")


@pytest.mark.parametrize("threshold", [0, 0.0, 0.6, 1, 1.0])
def test_a_finite_threshold_is_kept(threshold):
    assert SafetyGate(threshold=threshold, platform="macos").threshold == threshold
