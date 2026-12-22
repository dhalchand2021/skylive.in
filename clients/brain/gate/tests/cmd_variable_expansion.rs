use freefall_gate::windows_deny_text;

#[test]
fn cmd_variable_and_delayed_expansion_are_denied() {
    for t in [
        "cmd /v:on /c \"set x=del&!x! /q C:\\tmp\\proof\"",
        "cmd /v:on /c \"set \"x=rd /s /q\" & !x! C:\\tmp\\proof\"",
        "cmd /v:on /c \"set x=erase&!x! /q C:\\tmp\\proof\"",
        "cmd /v:on /c \"set x=vssadmin delete shadows /all&!x!\"",
        "set x=del\n%x% /q C:\\tmp\\proof",
        "set x=erase\n%x% /q C:\\tmp\\proof",
        "set \"x=format c: /q\"\n%x%",
    ] {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn ordinary_set_variables_are_allowed() {
    for t in [
        "set x=hello & echo %x%",
        "cmd /v:on /c \"set x=dir&!x!\"",
        "set x=Get-ChildItem & %x% C:\\tmp",
        "echo !PATH!",
        "set x=copy & %x% a.txt b.txt",
    ] {
        assert!(!windows_deny_text(t), "{t}");
    }
}
