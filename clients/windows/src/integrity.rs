//! UIPI integrity levels: Windows blocks input, posted messages and UI
//! Automation from a lower-integrity process to a higher-integrity window.
//! A protected (or unverifiable) target is refused before anything is sent,
//! never escalated around and never switched to another mode.
//!
//! Pure: the Win32 token read is in `win::probe` (`integrity(pid)`).

/// The RID of the mandatory label's SID, as Windows reports it.
pub const LOW: u32 = 0x1000;
pub const MEDIUM: u32 = 0x2000;
pub const HIGH: u32 = 0x3000;
pub const SYSTEM: u32 = 0x4000;

/// True when Windows would block our input to a target at `target` while we
/// run at `ours`: a strictly higher integrity level.
pub fn protected(target: u32, ours: u32) -> bool {
    target > ours
}

/// The `protected_target` refusal: input would be dropped by UIPI part way
/// (or not reach the target at all). Never escalate (UIAccess/runas) or fall
/// back to another mode.
pub const PROTECTED: &str =
    "protected_target: the target runs elevated (higher integrity), so Windows would block this input";
/// The target's level could not be read: refuse instead of guessing.
pub const UNVERIFIED: &str =
    "protected_target: the target's integrity level could not be verified, so nothing was sent";

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_higher_integrity_target_is_protected() {
        assert!(protected(HIGH, MEDIUM));
        assert!(protected(SYSTEM, MEDIUM));
        assert!(protected(SYSTEM, HIGH));
        assert!(!protected(MEDIUM, MEDIUM));
        assert!(!protected(MEDIUM, HIGH), "lower is not blocked");
        assert!(!protected(LOW, MEDIUM));
        assert!(PROTECTED.starts_with("protected_target:"));
        assert!(UNVERIFIED.starts_with("protected_target:"));
    }
}
