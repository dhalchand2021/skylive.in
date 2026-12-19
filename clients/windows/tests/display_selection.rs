//! These argument errors must be reported before a brain connection or a
//! real display query (#1308). Only the fake client is invoked.
use std::process::Command;

#[test]
fn invalid_display_choices_do_not_start_a_session() {
    for (args, reason) in [
        (&["--fake", "--list-displays"][..], "on its own"),
        (&["--fake", "--display", "2"], "only display 1"),
        (
            &["--fake", "--display", "1", "--private", "Editor"],
            "either --private or --display",
        ),
        (&["--text", "--fake", "--display", "1"], "--text needs a value"),
        (&["--text", "--capture", "gdi", "--fake"], "--text needs a value"),
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_freefall-windows"))
            .args(args)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
        assert!(String::from_utf8_lossy(&output.stderr).contains(reason));
    }
}
