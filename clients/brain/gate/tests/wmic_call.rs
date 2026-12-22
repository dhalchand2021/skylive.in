use freefall_gate::windows_deny_text;

#[test]
fn wmic_destructive_call_is_denied() {
    for t in [
        "wmic service where name=\"spooler\" call stopservice",
        "wmic service where name='spooler' call StopService",
        "wmic process where \"name='x.exe'\" call terminate",
        "wmic process call terminate",
        "wmic product where \"name like 'x'\" call uninstall",
        "wmic.exe service call stopservice",
        "cmd /c wmic service where name=\"spooler\" call stopservice",
        "powershell -c \"wmic process call terminate\"",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn wmic_queries_are_allowed() {
    for t in [
        "wmic logicaldisk get name",
        "wmic service where name=\"spooler\" get state",
        "wmic process list brief",
        "wmic os get caption",
        "echo wmic service call stopservice",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
