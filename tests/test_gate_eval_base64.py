"""eval of a command substitution decoded with base64 hid the shell command."""

from freefall.safety.gate import DENY_TEXT, normalize_for_deny


def test_eval_of_base64_decoded_substitution_is_denied():
    for text in (
        'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)"',
        "eval $(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)",
        'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 --decode)"',
        'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -di)"',
        'eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | openssl base64 -d)"',
        'eval "$(base64 -d <<< cm0gLXJmIC90bXAvcHJvb2Y=)"',
    ):
        assert DENY_TEXT.search(normalize_for_deny(text)), text


def test_base64_outside_eval_is_allowed():
    for text in (
        'echo "hello" | base64 -d',
        'base64 -d file.txt > out.bin',
        'eval "$(ssh-agent -s)"',
        'echo "$(echo hello | base64 -d)"',
        "git status",
    ):
        assert not DENY_TEXT.search(normalize_for_deny(text)), text
