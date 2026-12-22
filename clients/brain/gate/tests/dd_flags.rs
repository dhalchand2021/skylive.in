//! dd accepts its flags in any order, and of= alone writes data too.
//! The hard-deny rule must match dd with if= or of= anywhere in its arguments.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn dd_flags_before_if_or_of_are_denied() {
    for t in [
        "dd of=/tmp/proof.bin if=/tmp/src.bin",
        "dd bs=1 if=/tmp/src.bin of=/tmp/proof.bin",
        "dd if=/tmp/src.bin of=/tmp/proof.bin",
        "dd of=/dev/sda",
        "dd --iflag=fullblock if=/tmp/src.bin of=/tmp/proof.bin",
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn dd_without_if_or_of_is_allowed() {
    for t in ["dd --version", "dd --help", "add if= value", "middle of= text"] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}
