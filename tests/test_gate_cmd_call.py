"""cmd.exe's call built-in runs the command after it."""

from freefall.safety.gate import windows_deny


def test_cmd_call_of_destructive_command_is_denied():
    for text in (
        "call del /s /q C:\\tmp\\proof",
        "call rd /s /q C:\\tmp\\proof",
        "call erase C:\\tmp\\proof",
        "call format c: /q",
        "call reg delete HKCU\\Software\\X /f",
        "call vssadmin delete shadows /all /quiet",
        "cmd /c call del C:\\tmp\\proof",
        "cmd /K call rd /s /q C:\\tmp\\proof",
        "C:\\Windows\\System32\\cmd.exe /c call del C:\\tmp\\proof",
    ):
        assert windows_deny(text), text


def test_ordinary_cmd_call_is_allowed():
    for text in (
        "call build.bat",
        "call :subroutine",
        "call echo hello",
        "call notepad C:\\tmp\\notes.txt",
        "call delete_me.bat",
    ):
        assert not windows_deny(text), text
