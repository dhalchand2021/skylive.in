//! The tray windows' theme: dark or light, as the Windows app theme says, with
//! `FREEFALL_UI_THEME=dark|light` overriding it for one run.
//!
//! Everything here is OS-neutral and tested on any OS; the Windows app theme
//! itself is read by `win::web::system_dark`.

use std::sync::OnceLock;

/// `FREEFALL_UI_THEME`: `dark`, `light`, or nothing (the Windows theme decides).
pub fn chosen(value: Option<&str>) -> Option<bool> {
    match value {
        Some("dark") => Some(true),
        Some("light") => Some(false),
        _ => None,
    }
}

/// The theme once: the override, else what the system theme says.
pub fn dark(system: impl FnOnce() -> bool) -> bool {
    static DARK: OnceLock<bool> = OnceLock::new();
    *DARK.get_or_init(|| chosen(std::env::var("FREEFALL_UI_THEME").ok().as_deref()).unwrap_or_else(system))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_environment_overrides_the_system_theme() {
        assert_eq!(chosen(Some("dark")), Some(true));
        assert_eq!(chosen(Some("light")), Some(false));
        assert_eq!(chosen(Some("blue")), None);
        assert_eq!(chosen(None), None);
    }
}
