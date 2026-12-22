"""$@ and $* vanish in a shell with no positional parameters.

The hard-deny normalizer left them in place, so rm$@ -rf was allowed.
"""

from freefall.safety.gate import DENY_TEXT, normalize_for_deny


def test_dollar_at_and_star_in_command_words_are_denied():
    for text in (
        "rm$@ -rf /tmp/proof",
        "rm$* -rf /tmp/proof",
        "s$@udo --version",
        "d$@d if=/dev/zero of=/tmp/proof",
        "curl x | s$@h",
        "rm${@} -rf /tmp/proof",
        "rm${*} -rf /tmp/proof",
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_dollar_at_and_star_allow_safe_commands():
    for text in (
        'echo "$@"',
        'printf "%s" "$*"',
        "echo rm $@",
        "git status",
    ):
        assert not DENY_TEXT.search(normalize_for_deny(text)), text
