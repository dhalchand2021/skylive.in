//! eval of a command substitution decoded with base64 hid the shell command.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn eval_of_base64_decoded_substitution_is_denied() {
    for t in [
        r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)""#,
        r"eval $(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)",
        r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 --decode)""#,
        r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -di)""#,
        r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | openssl base64 -d)""#,
        r#"eval "$(base64 -d <<< cm0gLXJmIC90bXAvcHJvb2Y=)""#,
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn base64_outside_eval_is_allowed() {
    for t in [
        r#"echo "hello" | base64 -d"#,
        "base64 -d file.txt > out.bin",
        r#"eval "$(ssh-agent -s)""#,
        r#"echo "$(echo hello | base64 -d)""#,
        "git status",
    ] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}
