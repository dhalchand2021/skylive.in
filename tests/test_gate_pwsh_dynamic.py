"""PowerShell dynamic invocation bypasses the Windows hard-deny rule.

The call operator with a parenthesized expression or a variable runs a
command whose name the gate cannot see, such as Remove-Item.
"""

from freefall.safety.gate import windows_deny


def test_dynamic_powershell_invocation_is_denied():
    for text in (
        r'pwsh -Command "& (Get-Command Remove-Item) C:\x"',
        r'pwsh -Command "& (gcm Remove-Item) C:\x"',
        r'pwsh -Command "& (Get-Command -Name Remove-Item) C:\x"',
        r'''pwsh -Command "& ('Remove-'+'Item') C:\x"''',
        r'''pwsh -Command "$c = 'Remove-' + 'Item'; & $c C:\x"''',
        r"&(Get-Command Remove-Item) C:\x",
        r'pwsh -Command "& $env:ComSpec /c del C:\x"',
    ):
        assert windows_deny(text), text


def test_static_powershell_commands_stay_allowed():
    for text in (
        r'pwsh -Command "Get-Command Remove-Item"',
        r'pwsh -Command "Write-Output hello"',
        r'pwsh -Command "& { Write-Output hello }"',
        "echo A & B",
    ):
        assert not windows_deny(text), text
    assert windows_deny(r'''pwsh -Command "& 'Remove-Item' C:\x"''')
