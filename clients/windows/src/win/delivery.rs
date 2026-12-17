//! Did the input actually arrive?
//!
//! Background mode posts window messages, and Windows reports a successful
//! post whether or not the target control does anything with it. Modern
//! controls (Notepad's edit area, Chromium's text fields) ignore posted
//! `WM_CHAR`, so a batch can be "delivered" and change nothing. The client
//! must not report success it has not seen: this module decides, from what
//! the target's focused control read before and after the post, whether the
//! input landed, and what to do next.
//!
//! The decision is pure so it can be tested without a desktop; the caller
//! supplies the two readings and whether the target is in the foreground.

/// What the caller should do with the result of a post.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    /// The control changed, or nothing needed changing.
    Delivered,
    /// Nothing changed while the target was already in front: the control
    /// ignored posted messages, so retry with real input (`SendInput`). No
    /// focus is stolen, because the target is already the foreground window.
    RetryWithRealInput,
    /// Nothing changed and retrying cannot help. The reason names what to fix.
    Failed(&'static str),
}

/// `before`/`after` are the focused control's text on either side of the
/// post; `None` means the control exposes no readable text.
pub fn verdict(
    typed: bool,
    target_is_foreground: bool,
    before: Option<&str>,
    after: Option<&str>,
) -> Verdict {
    if !typed {
        // Clicks, scrolls and plain keys change nothing readable; a post that
        // Windows accepted is all that can be checked.
        return Verdict::Delivered;
    }
    match (before, after) {
        (Some(before), Some(after)) => {
            if before != after {
                Verdict::Delivered
            } else if target_is_foreground {
                Verdict::RetryWithRealInput
            } else {
                Verdict::Failed(
                    "text not delivered: the target window is not in the foreground, \
                     so it ignored the posted characters. Bring it to the front and run \
                     again, or use drive mode.",
                )
            }
        }
        // A password field, a canvas, or a control with no value pattern:
        // nothing to compare against, so success cannot be claimed.
        _ => {
            if target_is_foreground {
                Verdict::RetryWithRealInput
            } else {
                Verdict::Failed(
                    "text not confirmed: the focused control exposes no readable text, \
                     and the target window is not in the foreground. Bring it to the \
                     front and run again.",
                )
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_typed_is_delivered() {
        assert_eq!(verdict(false, false, None, None), Verdict::Delivered);
        assert_eq!(verdict(false, true, Some("a"), Some("a")), Verdict::Delivered);
    }

    #[test]
    fn changed_text_is_delivered() {
        assert_eq!(
            verdict(true, false, Some(""), Some("hello")),
            Verdict::Delivered
        );
    }

    #[test]
    fn unchanged_in_the_foreground_retries_with_real_input() {
        assert_eq!(
            verdict(true, true, Some(""), Some("")),
            Verdict::RetryWithRealInput
        );
        assert_eq!(
            verdict(true, true, None, None),
            Verdict::RetryWithRealInput
        );
    }

    #[test]
    fn unchanged_behind_another_window_fails_with_a_reason() {
        match verdict(true, false, Some(""), Some("")) {
            Verdict::Failed(reason) => assert!(reason.contains("not in the foreground")),
            other => panic!("expected a failure, got {other:?}"),
        }
    }

    #[test]
    fn unreadable_control_behind_another_window_fails() {
        match verdict(true, false, None, None) {
            Verdict::Failed(reason) => assert!(reason.contains("not confirmed")),
            other => panic!("expected a failure, got {other:?}"),
        }
    }

    #[test]
    fn identical_readings_are_not_delivered() {
        // Empty before and after is "nothing changed", not "nothing to do".
        assert_ne!(
            verdict(true, false, Some(""), Some("")),
            Verdict::Delivered
        );
        assert_eq!(
            verdict(true, false, Some("hello"), Some("hello world")),
            Verdict::Delivered
        );
    }
}
