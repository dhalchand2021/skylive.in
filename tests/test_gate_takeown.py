"""takeown changes file and directory ownership on Windows."""

from freefall.safety.gate import windows_deny


def test_takeown_is_denied():
    for text in (
        "takeown /f dir /r",
        "takeown /F C:\\Windows /R /D Y",
        "takeown.exe /f C:\\data\\file.txt",
        "cmd /c takeown /f dir /r",
        "powershell -c \"takeown /f dir /r\"",
        "dir C:\\x & takeown /f C:\\x /r",
    ):
        assert windows_deny(text), text


def test_ordinary_ownership_queries_are_allowed():
    for text in (
        "Get-Acl C:\\folder",
        "echo takeown /f dir /r",
        "use takeown to change the owner",
    ):
        assert not windows_deny(text), text
