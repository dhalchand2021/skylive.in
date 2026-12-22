"""Bash brace expansion turns {rm,-rf} into rm -rf.

The hard-deny normalizer did not expand simple comma brace groups, so the
comma hid the command and its flags.
"""

from freefall.safety.gate import DENY_TEXT, normalize_for_deny


def test_brace_expanded_dangerous_commands_are_denied():
    for text in (
        "{rm,-rf} /tmp/proof",
        "{rm,-rf,--no-preserve-root} /",
        "{dd,if=/dev/zero,of=/tmp/proof}",
        "{sudo,ls}",
        "{mkfs.ext4,/dev/disk2}",
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_brace_expanded_safe_commands_are_allowed():
    for text in (
        "echo {a,b}",
        "printf '%s\\n' {one,two}",
        "git status",
    ):
        assert not DENY_TEXT.search(normalize_for_deny(text)), text
