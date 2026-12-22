"""robocopy /MIR and /PURGE delete extra files in the destination."""

from freefall.safety.gate import windows_deny


def test_robocopy_mirror_and_purge_are_denied():
    for text in (
        "robocopy src dst /mir",
        "robocopy src dst /MIR /R:0 /W:0",
        "robocopy.exe src dst /purge",
        "robocopy C:\\src C:\\dst /e /purge /nfl",
        "cmd /c robocopy src dst /mir",
        "powershell -c \"robocopy src dst /mir\"",
        "start robocopy src dst /purge",
    ):
        assert windows_deny(text), text


def test_plain_robocopy_copy_is_allowed():
    for text in (
        "robocopy src dst /e /copyall",
        "robocopy src dst /s /r:2 /w:1",
        "robocopy.exe C:\\src C:\\dst file.txt",
        "echo robocopy src dst /mir",
    ):
        assert not windows_deny(text), text
