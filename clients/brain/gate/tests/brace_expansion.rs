//! Bash brace expansion turns {rm,-rf} into rm -rf.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn brace_expanded_dangerous_commands_are_denied() {
    for t in [
        "{rm,-rf} /tmp/proof",
        "{rm,-rf,--no-preserve-root} /",
        "{dd,if=/dev/zero,of=/tmp/proof}",
        "{sudo,ls}",
        "{mkfs.ext4,/dev/disk2}",
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn brace_expanded_safe_commands_are_allowed() {
    for t in ["echo {a,b}", r"printf '%s\n' {one,two}", "git status"] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}
