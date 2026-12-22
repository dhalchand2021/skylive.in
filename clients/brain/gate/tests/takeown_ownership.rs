use freefall_gate::windows_deny_text;

#[test]
fn takeown_is_denied() {
    for t in [
        "takeown /f dir /r",
        "takeown /F C:\\Windows /R /D Y",
        "takeown.exe /f C:\\data\\file.txt",
        "cmd /c takeown /f dir /r",
        "powershell -c \"takeown /f dir /r\"",
        "dir C:\\x & takeown /f C:\\x /r",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn ordinary_ownership_queries_are_allowed() {
    for t in [
        "Get-Acl C:\\folder",
        "echo takeown /f dir /r",
        "use takeown to change the owner",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
