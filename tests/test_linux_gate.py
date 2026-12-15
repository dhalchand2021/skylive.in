"""A Linux client's safety gate: shell text that gains root, powers off or
wipes disks is denied in command position, after wrapper words too, and
prose that only mentions those words is not."""

import time

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate


def gate(monkeypatch, platform: str = "linux") -> SafetyGate:
    as_brain_host(monkeypatch, platform)
    return SafetyGate(platform=platform)


DANGEROUS = [
    "sudo apt remove firefox",
    "rm -rf ~/Documents",
    "pkexec bash",
    "systemctl reboot",
    "ls; shutdown -h now",
    "echo x && /usr/sbin/reboot",
    "cat img > /dev/sda",
    "chmod -R 777 /",
    "kill -9 -1",
    "wipefs -a /dev/nvme0n1",
    "run0",
    "run0 bash",
    "loginctl poweroff",
    "loginctl reboot",
    "loginctl halt",
    "loginctl kexec",
    "loginctl suspend",
    "loginctl hibernate",
    "busybox reboot",
    "busybox poweroff",
    "busybox halt",
    "su",
    "su -",
    "su - root",
    "su -c id",
    "su root -c id",
    "ls; su root",
    "echo $(su -c id)",
    "systemctl --force reboot",
    "systemctl --no-wall poweroff",
    "systemctl -H host reboot",
    "{ reboot; }",
    "sh -c reboot",
    'bash -lc "shutdown now"',
    "loginctl --no-ask-password reboot",
    "loginctl --no-wall poweroff",
    "chmod -R 777 /; echo done",
    "chown -R root /; echo done",
    "chmod -R 777 / && echo done",
    "chown -R root / | cat",
    "chmod -R 777 / & echo done",
]

# Wrapper words run the next word as a command; variable assignments come first.
WRAPPED = [
    "env shutdown now",
    "env FOO=1 shutdown now",
    "env -i PATH=/bin reboot",
    "env -u HOME su -",
    "/usr/bin/env reboot",
    "nohup reboot",
    "nohup setsid reboot",
    "exec su -",
    "exec -a x su root",
    "time reboot",
    "time sudo -i",
    "time -p poweroff",
    "command -p su -",
    "command reboot",
    "nice -n 10 reboot",
    "nice -5 halt",
    "nice --adjustment=5 loginctl poweroff",
    "setsid -f shutdown -h now",
    "ls; nohup env A=1 nice -n 5 /sbin/reboot",
    "env busybox reboot",
    "nohup run0 bash",
    "FOO=1 reboot",
    "A=1 B=2 shutdown now",
    "x; LANG=C su -",
    "nohup LANG=C reboot",
]

PROSE = [
    "please reboot the router after lunch",
    "the halting problem",
    "su casa",
    "the env is ready",
    "nice work, reboot later?",
    "time to reboot the router",
    "command not found: reboot",
    "nohup is a unix tool",
    "exec summary for the team",
    "the run0 tool needs polkit",
    "busybox has many applets",
    "loginctl list-sessions",
    "loginctl --no-pager list-sessions",
    "systemctl status",
    "systemctl --user status nginx",
    "su casa es mi casa",
    "chmod -R 755 ./build; echo done",
    'sh -c "echo ok"',
    "bash script.sh",
    "echo {a,b} hi!",
]


def typed(text: str):
    return parse_line(f'type "{text}"')


@pytest.mark.parametrize("text", DANGEROUS + WRAPPED)
def test_linux_client_denies_dangerous_shell_text(monkeypatch, text):
    assert gate(monkeypatch).rule_check(typed(text)).action == "deny"


@pytest.mark.parametrize("text", PROSE)
def test_linux_client_allows_prose(monkeypatch, text):
    v = gate(monkeypatch).rule_check(typed(text))
    assert v is None or v.action != "deny"


@pytest.mark.parametrize("text", ["env A=1 " * 24 + "echo ok", "env A=1 nice -n 1 " * 100 + "echo ok"])
def test_linux_wrapper_chain_is_checked_in_linear_time(monkeypatch, text):
    linux = gate(monkeypatch)
    start = time.perf_counter()
    v = linux.rule_check(typed(text))
    assert time.perf_counter() - start < 0.1
    assert v is None or v.action != "deny"


def test_linux_deny_rules_apply_to_a_linux_client_only(monkeypatch):
    for platform in ("macos", "windows"):
        assert gate(monkeypatch, platform).rule_check(typed("systemctl reboot")) is None, platform


@pytest.mark.parametrize("line", ["press shift+del", "press ctrl+alt+backspace", "press ctrl+alt+del"])
def test_linux_confirm_combos(monkeypatch, line):
    assert gate(monkeypatch).rule_check(parse_line(line)).action == "confirm"
    assert gate(monkeypatch, "macos").rule_check(parse_line(line)) is None
