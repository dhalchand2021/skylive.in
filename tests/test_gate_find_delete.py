"""find -delete deletes files and trees but was not in the hard-deny list."""

from freefall.safety.gate import DENY_TEXT, normalize_for_deny


def test_find_delete_is_denied():
    for text in (
        "find /tmp/ffproof5 -delete",
        "find . -name '*.tmp' -delete",
        "find / -delete",
        "find /tmp/x -depth -delete",
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_find_without_delete_is_allowed():
    for text in (
        "find /tmp/ffproof5 -name '*.txt'",
        "find . -type f -print",
        "find . -name x -delete.txt",
        "git status",
    ):
        assert not DENY_TEXT.search(normalize_for_deny(text)), text
