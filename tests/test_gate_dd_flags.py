"""dd accepts its flags in any order, and of= alone writes data too.

The hard-deny rule used to match only `dd` followed immediately by `if=`,
so `dd of=... if=...` and `dd bs=... if=...` were allowed.
"""

from freefall.safety.gate import DENY_TEXT, normalize_for_deny


def test_dd_flags_before_if_or_of_are_denied():
    for text in (
        "dd of=/tmp/proof.bin if=/tmp/src.bin",
        "dd bs=1 if=/tmp/src.bin of=/tmp/proof.bin",
        "dd if=/tmp/src.bin of=/tmp/proof.bin",
        "dd of=/dev/sda",
        "dd --iflag=fullblock if=/tmp/src.bin of=/tmp/proof.bin",
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_dd_without_if_or_of_is_allowed():
    for text in (
        "dd --version",
        "dd --help",
        "add if= value",
        "middle of= text",
    ):
        assert not DENY_TEXT.search(normalize_for_deny(text)), text
