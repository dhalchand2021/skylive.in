"""cmd.exe set variables and delayed expansion can spell a destructive command."""

from freefall.safety.gate import windows_deny


def test_cmd_variable_and_delayed_expansion_are_denied():
    for text in (
        'cmd /v:on /c "set x=del&!x! /q C:\\tmp\\proof"',
        'cmd /v:on /c "set "x=rd /s /q" & !x! C:\\tmp\\proof"',
        'cmd /v:on /c "set x=erase&!x! /q C:\\tmp\\proof"',
        'cmd /v:on /c "set x=vssadmin delete shadows /all&!x!"',
        "set x=del\n%x% /q C:\\tmp\\proof",
        "set x=erase\n%x% /q C:\\tmp\\proof",
        'set "x=format c: /q"\n%x%',
    ):
        assert windows_deny(text), text


def test_ordinary_set_variables_are_allowed():
    for text in (
        "set x=hello & echo %x%",
        "cmd /v:on /c \"set x=dir&!x!\"",
        "set x=Get-ChildItem & %x% C:\\tmp",
        "echo !PATH!",
        "set x=copy & %x% a.txt b.txt",
    ):
        assert not windows_deny(text), text
