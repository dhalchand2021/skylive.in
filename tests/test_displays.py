def test_display_at_honors_an_explicitly_empty_snapshot():
    # An empty list is a real "no displays" snapshot: re-enumerating mid-hotplug
    # can answer from a different moment than the caller captured.
    from unittest.mock import patch
    from freefall.capture.displays import DisplayGeometry, display_at

    with patch("freefall.capture.displays.list_displays", return_value=[DisplayGeometry(1, 0, 0, 100, 100)]) as enum:
        assert display_at(1, 1, []) is None
        assert enum.call_count == 0


def test_display_at_with_no_argument_enumerates():
    from unittest.mock import patch
    from freefall.capture.displays import DisplayGeometry, display_at

    with patch("freefall.capture.displays.list_displays", return_value=[DisplayGeometry(1, 0, 0, 100, 100)]) as enum:
        assert display_at(1, 1) is not None
        assert enum.call_count == 1


def test_display_at_with_a_nonempty_list_skips_enumeration():
    from unittest.mock import patch
    from freefall.capture.displays import DisplayGeometry, display_at

    snapshot = [DisplayGeometry(0, 0, 0, 50, 50)]
    with patch("freefall.capture.displays.list_displays", return_value=[DisplayGeometry(1, 0, 0, 100, 100)]) as enum:
        assert display_at(10, 10, snapshot) == snapshot[0]
        assert enum.call_count == 0
