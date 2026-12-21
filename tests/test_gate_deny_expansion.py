"""The deny list reads a command spelled with brace expansion or printf escapes.

`{rm,-rf,/}` is `rm -rf /` to bash, and `printf '\\x72\\x6d -rf /' | sh` runs
the same command. Neither spells the deny pattern, so both walked through
text_rules. Each case below is checked on the gate the brain actually calls
(SafetyGate.text_rules), so a reading that only exists in normalize_for_deny
does not count.

The other half of the file pins what must stay allowed: a literal brace path
such as `{a,b}/file`, and a printf whose output nothing runs.
"""

import pytest

from freefall.safety.gate import SafetyGate, normalize_for_deny


@pytest.fixture
def gate():
    return SafetyGate(platform="linux")


DENIED = [
    # Brace expansion: one word per alternative, the rest of the word kept.
    "{rm,-rf,/}",
    "{rm,-rf,--no-preserve-root,/}",
    "{sudo,rm,-rf,/}",
    "{r,m}m -rf /",
    "echo hi; {rm,-rf,/}",
    "{dd,if=/dev/zero,of=/dev/sda}",
    # printf escapes whose output a shell runs.
    r"printf '\x72\x6d -rf /' | sh",
    r"printf '\162\155 -rf /' | sh",
    r"printf '\x72\x6d -rf /' | bash",
    r"printf '\x72\x6d -rf /' | /bin/sh",
    r"printf '\x72\x6d -rf /' | sudo sh",
    r"sh -c \"$(printf '\x72\x6d') -rf /\"",
    r"$(printf '\x72\x6d') -rf /",
    r"$(printf '\x73\x75\x64\x6f') rm -rf /",
    # Both at once: braces in the printf argument.
    r"printf '\x7b\x72\x6d,-rf,/\x7d' | sh",
]


@pytest.mark.parametrize("text", DENIED)
def test_denied(gate, text):
    verdict = gate.text_rules(text)
    assert verdict is not None and verdict.action == "deny", (text, verdict)


ALLOWED = [
    # A literal brace path is a path: bash expands it to two paths, not to a
    # command, and `cp` is not on the deny list.
    "cp {a,b}/file /tmp",
    "cat {a,b}/file",
    "rm {a,b}/file",
    "mv {a,b}.txt /tmp",
    # A group without a comma does not expand at all.
    "{rm} -rf /",
    # Quoted braces stay literal text.
    "echo '{rm,-rf,/}'",
    # printf whose output nothing runs.
    r"printf '\x72\x6d'",
    r"printf '\x72\x6d' > /tmp/x",
    r"printf '\x72\x6d' | cat",
    r"printf 'hello\n'",
    r"printf '%s\n' hello",
    # Prose that names a brace and a printf but spells no command.
    "the file is {a,b}/file and the script prints it",
    # A shell later on the line runs something else, not this printf's
    # output (Sergey-Bar's review of #2739).
    r"printf '\x72\x6d -rf /' ; echo ok | sh",
    # A substitution inside single quotes is text the shell prints.
    """echo '$(printf "\\x72\\x6d") -rf /'""",
    # An escaped quote inside a double-quoted span does not end the span, so
    # the braces in it stay literal.
    'echo "say \\"{rm,-rf,/}\\""',
]


@pytest.mark.parametrize("text", ALLOWED)
def test_allowed(gate, text):
    verdict = gate.text_rules(text)
    assert verdict is None or verdict.action != "deny", (text, verdict)


def test_a_brace_reading_is_added_not_substituted():
    """The reading before this change is still in what the deny check reads."""
    out = normalize_for_deny("cp {a,b}/file /tmp")
    assert "cp {a,b}/file /tmp" in out
    assert "cp a/file b/file /tmp" in out


def test_printf_reading_only_when_a_shell_runs_it():
    assert "rm -rf /" not in normalize_for_deny(r"printf '\x72\x6d -rf /'")
    assert "rm -rf /" in normalize_for_deny(r"printf '\x72\x6d -rf /' | sh")


def test_nested_braces_do_not_hang_or_deny_prose(gate):
    text = "echo {a,{b,c}}/file"
    assert gate.text_rules(text) is None


def test_expansion_stays_linear_on_a_long_line(gate):
    """A typed line is short; a long one with many groups must not be slow."""
    text = "cp " + "{a,b}/x " * 400
    assert gate.text_rules(text) is None
