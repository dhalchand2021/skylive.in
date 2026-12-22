"""PowerShell .NET delete APIs bypass the Windows hard-deny list.

[System.IO.File]::Delete and [System.IO.Directory]::Delete are not in the
command list, so the gate allowed them.
"""

from freefall.safety.gate import WINDOWS_DENY_TEXT, windows_deny


def test_dotnet_delete_apis_are_denied():
    for text in (
        "[System.IO.File]::Delete('C:\\\\x\\\\a.txt')",
        "[System.IO.Directory]::Delete('C:\\\\x', $true)",
        "powershell [System.IO.File]::Delete('C:\\\\x\\\\a.txt')",
        "Get-ChildItem C:\\\\x; [System.IO.File]::Delete('C:\\\\x\\\\a.txt')",
        "[IO.File]::Delete('C:\\\\x\\\\a.txt')",
        "[System.IO.File]::Delete(\"C:\\\\x\\\\a.txt\")",
    ):
        assert windows_deny(text), text
        assert WINDOWS_DENY_TEXT.search(text), text


def test_dotnet_safe_code_is_allowed():
    for text in (
        "[System.IO.File]::ReadAllText('C:\\\\x\\\\a.txt')",
        "[System.IO.Directory]::CreateDirectory('C:\\\\x')",
        "Get-Content C:\\\\x\\\\a.txt",
        "git status",
    ):
        assert not windows_deny(text), text
