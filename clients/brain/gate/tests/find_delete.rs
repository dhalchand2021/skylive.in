//! find -delete deletes files and trees but was not in the hard-deny list.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn find_delete_is_denied() {
    for t in [
        "find /tmp/ffproof5 -delete",
        "find . -name '*.tmp' -delete",
        "find / -delete",
        "find /tmp/x -depth -delete",
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn find_without_delete_is_allowed() {
    for t in [
        "find /tmp/ffproof5 -name '*.txt'",
        "find . -type f -print",
        "find . -name x -delete.txt",
        "git status",
    ] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}
