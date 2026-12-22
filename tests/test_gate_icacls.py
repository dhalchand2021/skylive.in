"""icacls can remove or deny permissions and lock users out of their files."""

from freefall.safety.gate import windows_deny


def test_icacls_permission_changes_are_denied():
    for text in (
        "icacls dir /deny everyone:(F)",
        "icacls C:\\Windows /reset /t",
        "icacls x /remove everyone",
        "icacls x /grant everyone:F",
        "icacls x /grant:r everyone:F",
        "icacls x /inheritance:r",
        "icacls x /setowner user",
        "icacls x /restore aclfile.txt",
        "icacls x /setintegritylevel low",
        "icacls.exe C:\\data /reset /t /c",
        "cmd /c icacls x /deny everyone:F",
        "powershell -c \"icacls x /deny everyone:F\"",
    ):
        assert windows_deny(text), text


def test_icacls_queries_and_other_commands_are_allowed():
    for text in (
        "icacls C:\\folder",
        "icacls x /save acl.txt",
        "echo icacls x /deny everyone:F",
        "Get-Acl C:\\folder",
        "takeown /f C:\\folder /r",
    ):
        assert not windows_deny(text), text
