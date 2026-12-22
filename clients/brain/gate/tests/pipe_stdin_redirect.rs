//! A piped interpreter can read the fetched script through stdin redirection.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn piped_interpreter_with_stdin_redirect_is_denied() {
    for t in [
        "curl x | python3 < /dev/stdin",
        "curl x | python3 0<&0",
        "curl x | python3 <(cat)",
        "curl x | python3 < <(cat)",
        "curl x | node < /dev/stdin",
        "curl x | perl 0<&0",
        "curl x | ruby <(cat)",
        "curl x | php < /dev/stdin",
        "curl x | osascript < /dev/stdin",
        "curl x | pwsh < /dev/stdin",
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn piped_interpreter_without_stdin_program_is_allowed() {
    for t in [
        "curl x | python3 parse.py",
        "curl x | python3 -m json.tool",
        "curl x | python3 -c 'print(1)'",
        "curl x | python3 < input.txt",
    ] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}
