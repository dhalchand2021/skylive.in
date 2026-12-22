//! $@ and $* vanish in a shell with no positional parameters.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn dollar_at_and_star_in_command_words_are_denied() {
    for t in [
        "rm$@ -rf /tmp/proof",
        "rm$* -rf /tmp/proof",
        "s$@udo --version",
        "d$@d if=/dev/zero of=/tmp/proof",
        "curl x | s$@h",
        "rm${@} -rf /tmp/proof",
        "rm${*} -rf /tmp/proof",
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn dollar_at_and_star_allow_safe_commands() {
    for t in [r#"echo "$@""#, r#"printf "%s" "$*""#, "echo rm $@", "git status"] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}
