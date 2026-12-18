"""Quoted Windows executable paths with spaces bypass the hard-deny list.

The Windows pattern allowed an unquoted path before the command, so a quoted
path such as "C:\\Program Files\\PowerShell\\7\\pwsh.exe" was missed.
"""

from freefall.safety.gate import WINDOWS_DENY_TEXT, windows_deny


def test_quoted_executable_paths_are_denied():
    for text in (
        '& "C:\\\\Program Files\\\\PowerShell\\\\7\\\\pwsh.exe" -enc SQBFAFgA',
        '& "C:\\\\Program Files\\\\PowerShell\\\\7\\\\pwsh.exe" -NoProfile -EncodedCommand SQBFAFgA',
        '"C:\\\\Program Files\\\\PowerShell\\\\7\\\\pwsh.exe" -enc SQBFAFgA',
        'cmd /c "C:\\\\Program Files\\\\Git\\\\usr\\\\bin\\\\rm.exe" -rf C:\\\\x',
        'cmd /c "C:\\\\Program Files\\\\Git\\\\usr\\\\bin\\\\del.exe" C:\\\\x',
        r'& "C:\Program Files\System32\reg.exe" delete HKLM\Software\Test',
        r'& "C:\Program Files\System32\sc.exe" delete MyService',
        r'& "C:\Program Files\System32\net.exe" stop WinDefend',
        r'& "C:\Program Files\System32\vssadmin.exe" delete shadows',
        r'& "C:\Program Files\System32\icacls.exe" C:\x /grant Everyone:F',
        r'& "C:\Program Files\System32\format.com" C:',
        r'& "C:\Program Files\System32\robocopy.exe" a b /mir',
        r'& "C:\Program Files\System32\wmic.exe" shadowcopy delete',
    ):
        assert windows_deny(text), text
        assert WINDOWS_DENY_TEXT.search(text), text


def test_ps_concat_with_arguments_is_denied():
    for text in (
        r"& ('re'+'g') delete HKLM\Software\Test",
        r"& ('s'+'c') delete MyService",
        r"& ('ne'+'t') stop WinDefend",
        r"& ('vss'+'admin') delete shadows",
        r"& ('ica'+'cls') C:\x /grant Everyone:F",
        r"& ('pow'+'ershell') -enc SQBFAFgA",
        r"& ('Set-'+'MpPreference') -DisableRealtimeMonitoring $true",
        r"& ('C:\Program Files\System32\'+'reg.exe') delete HKLM\x",
        r"""& ('r'+'e'+'g') "delete" HKLM\x""",
        r"& ('d^'+'el') C:\x",
        r"& ^('d'+'el' ^) C:\x",
        r"& ('reg') delete HKLM\Software\Test",
        r"""& ("C:\Program Files\System32\reg.exe") delete HKLM\Software\Test""",
        r"& ('pwsh') -enc SQBFAFgA",
        r". ('Remove'+'-Item') C:\x",
        r". ('re'+'g') delete HKLM\Software\Test",
        r""". "C:\Program Files\System32\reg.exe" delete HKLM\Software\Test""",
        r"""& ^('r'+'e'+'g' ^) "delete" HKLM\x""",
        r"& ^('r'+'e'+'g' ^) d`elete HKLM\x",
        "& ('re'`\n+'g') delete HKLM\\x",
        "& ('re'^\n+'g') delete HKLM\\x",
        r"& (('re'+'g')) delete HKLM\x",
        r"(& ('Remove'+'-Item'))",
    ):
        assert windows_deny(text), text


def test_quoted_safe_executable_paths_are_allowed():
    for text in (
        '& "C:\\\\Program Files\\\\PowerShell\\\\7\\\\pwsh.exe" -File build.ps1',
        'cmd /c "C:\\\\Program Files\\\\Git\\\\usr\\\\bin\\\\git.exe" status',
        'Get-Content "C:\\\\Program Files\\\\app\\\\readme.txt"',
        'Start-Process "C:\\\\Program Files\\\\app\\\\app.exe"',
        '& (\'Get-\'+\'Content\') "C:\\Program Files\\app\\readme.txt"',
        r"& ('C:\Program Files\PowerShell\7\'+'pwsh.exe') -File build.ps1",
        r"& ('echo''x'+'') hello",
        r"& ('notepad') file.txt",
        r"""& ("C:\Program Files\App\app.exe") --help""",
        r". ('Get-'+'Content') readme.txt",
        r""". "C:\Program Files\App\app.exe" --help""",
        r"echo . ('a'+'b')",
        r"(& ('Get-'+'ChildItem'))",
    ):
        assert not windows_deny(text), text
