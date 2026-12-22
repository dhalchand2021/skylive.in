"""PowerShell aliases for Stop-Process bypass the Windows hard-deny rule.

Microsoft's Stop-Process documentation lists spps (all platforms) and kill
(Windows) as aliases. The gate denied Stop-Process but allowed both aliases.
"""

from freefall.safety.gate import windows_deny


def test_stop_process_aliases_are_denied():
    for text in (
        'pwsh -Command "spps -Id 1"',
        'pwsh -Command "kill -Id 1"',
        'powershell -Command "kill 1"',
        'pwsh -Command "kill -Name notepad"',
        "spps -Id 1",
        "kill -Id 1",
    ):
        assert windows_deny(text), text


def test_stop_process_alias_words_in_ordinary_text_stay_allowed():
    for text in (
        "kill the process",
        'pwsh -Command "Write-Output kill"',
        'pwsh -Command "Get-Process notepad"',
        'pwsh -Command "Stop-Process -Id 1"',
    ):
        if "Stop-Process" in text:
            assert windows_deny(text), text
        else:
            assert not windows_deny(text), text
