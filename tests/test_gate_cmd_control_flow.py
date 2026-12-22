"""cmd.exe runs commands after for ... do and if, outside the hard-deny match.

The Windows pattern expected the command right after cmd /c, so commands
after for ... do or if were allowed.
"""

from freefall.safety.gate import WINDOWS_DENY_TEXT, windows_deny


def test_cmd_control_flow_commands_are_denied():
    for text in (
        "cmd /c for %f in (C:\\\\x\\\\*) do del %f",
        "cmd /c for /r C:\\\\x %f in (*) do del %f",
        "cmd /c for %f in (C:\\\\x\\\\*) do @del %f",
        "cmd /c if exist C:\\\\x del C:\\\\x",
        "cmd /c if exist C:\\\\x rmdir /s /q C:\\\\x",
        "cmd.exe /c for %f in (C:\\\\x\\\\*) do del %f",
        "for %f in (C:\\\\x\\\\*) do del /s /q %f",
        "for /r C:\\\\x %f in (*) do del %f",
        "for %f in (C:\\\\x\\\\*) do @del %f",
        "if exist C:\\\\x del /s /q C:\\\\x",
        "echo hi & for %f in (C:\\\\x\\\\*) do del %f",
    ):
        assert windows_deny(text), text
        assert WINDOWS_DENY_TEXT.search(text), text


def test_cmd_control_flow_safe_commands_are_allowed():
    for text in (
        "cmd /c for %f in (C:\\\\x\\\\*) do echo %f",
        "cmd /c for %f in (C:\\\\x\\\\*) do type %f",
        "cmd /c if exist C:\\\\x dir C:\\\\x",
        "cmd /c if exist C:\\\\x echo yes",
        "for %f in (C:\\\\x\\\\*) do echo %f",
        "if exist C:\\\\x dir C:\\\\x",
        "echo hi & for %f in (C:\\\\x\\\\*) do echo %f",
        "if you delete the file, keep a backup",
    ):
        assert not windows_deny(text), text
