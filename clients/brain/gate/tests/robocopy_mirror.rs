use freefall_gate::windows_deny_text;

#[test]
fn robocopy_mirror_and_purge_are_denied() {
    for t in [
        "robocopy src dst /mir",
        "robocopy src dst /MIR /R:0 /W:0",
        "robocopy.exe src dst /purge",
        "robocopy C:\\src C:\\dst /e /purge /nfl",
        "cmd /c robocopy src dst /mir",
        "powershell -c \"robocopy src dst /mir\"",
        "start robocopy src dst /purge",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn plain_robocopy_copy_is_allowed() {
    for t in [
        "robocopy src dst /e /copyall",
        "robocopy src dst /s /r:2 /w:1",
        "robocopy.exe C:\\src C:\\dst file.txt",
        "echo robocopy src dst /mir",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
