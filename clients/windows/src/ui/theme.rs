//! Freefall design tokens, the same values as the macOS app's `Theme.swift`:
//! every colour, font size, radius and timing the Windows app draws with.
//! Sizes are device-independent pixels (a macOS point is one DIP).

use serde::{Deserialize, Deserializer, Serialize};

/// Straight (not premultiplied) sRGB colour, each channel 0..=1.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rgba {
    pub r: f32,
    pub g: f32,
    pub b: f32,
    pub a: f32,
}

impl Rgba {
    pub const WHITE: Rgba = hex(0xFFFFFF, 1.0);
    pub const BLACK: Rgba = hex(0x000000, 1.0);
    pub const CLEAR: Rgba = hex(0x000000, 0.0);

    pub const fn opacity(self, a: f32) -> Rgba {
        Rgba { a: self.a * a, ..self }
    }

    /// `0x00BBGGRR`, for GDI (the ask field's text and background).
    pub fn colorref(self) -> u32 {
        let c = |v: f32| (v.clamp(0.0, 1.0) * 255.0).round() as u32;
        c(self.r) | (c(self.g) << 8) | (c(self.b) << 16)
    }

    /// This colour painted over `under` (opaque result), for GDI, which
    /// has no alpha.
    pub fn over(self, under: Rgba) -> Rgba {
        let mix = |a: f32, b: f32| a * self.a + b * (1.0 - self.a);
        Rgba {
            r: mix(self.r, under.r),
            g: mix(self.g, under.g),
            b: mix(self.b, under.b),
            a: 1.0,
        }
    }
}

pub const fn hex(h: u32, a: f32) -> Rgba {
    Rgba {
        r: ((h >> 16) & 0xFF) as f32 / 255.0,
        g: ((h >> 8) & 0xFF) as f32 / 255.0,
        b: (h & 0xFF) as f32 / 255.0,
        a,
    }
}

/// Light or dark, as Windows reports it (Settings > Personalization > Colors).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Appearance {
    #[default]
    Light,
    Dark,
}

/// User-selected theme preference in Settings > General.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ThemeMode {
    /// Match Windows Settings > Personalization > Colors.
    #[default]
    System,
    /// Pure white light theme with dark text.
    Light,
    /// Dark theme with light text.
    Dark,
}

impl<'de> Deserialize<'de> for ThemeMode {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let raw = Option::<String>::deserialize(deserializer)?;
        Ok(match raw.as_deref().map(str::trim) {
            Some(s) if s.eq_ignore_ascii_case("light") => ThemeMode::Light,
            Some(s) if s.eq_ignore_ascii_case("dark") => ThemeMode::Dark,
            _ => ThemeMode::System,
        })
    }
}

impl ThemeMode {
    /// Display order in Settings > General: Light, Dark, Follow system.
    pub const ALL: [ThemeMode; 3] = [ThemeMode::Light, ThemeMode::Dark, ThemeMode::System];

    /// Resolve the concrete light/dark appearance given the OS setting.
    pub const fn resolve(self, system: Appearance) -> Appearance {
        match self {
            ThemeMode::System => system,
            ThemeMode::Light => Appearance::Light,
            ThemeMode::Dark => Appearance::Dark,
        }
    }

    /// English UI label (translated via `i18n::tr`).
    pub const fn title(self) -> &'static str {
        match self {
            ThemeMode::Light => "Light",
            ThemeMode::Dark => "Dark",
            ThemeMode::System => "Follow system",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Palette {
    pub canopy: Rgba,
    pub canopy_hi: Rgba,
    pub canopy_deep: Rgba,
    pub canopy_soft: Rgba,
    pub sky: Rgba,
    pub hold: Rgba,
    pub hold_deep: Rgba,
    pub cutaway: Rgba,
    pub landed: Rgba,
    pub ink: Rgba,
    pub ink2: Rgba,
    pub ink3: Rgba,
    pub hairline: Rgba,
    pub hairline_strong: Rgba,
    pub surface: Rgba,
    pub surface_sunken: Rgba,
    pub appearance: Appearance,
}

impl Palette {
    pub const fn light() -> Palette {
        Palette {
            canopy: hex(0xFF6233, 1.0),
            canopy_hi: hex(0xFF8F61, 1.0),
            canopy_deep: hex(0xE34A1C, 1.0),
            canopy_soft: hex(0xFF6233, 0.12),
            sky: hex(0x5E9BFF, 1.0),
            hold: hex(0xF2A600, 1.0),
            hold_deep: hex(0xD48A00, 1.0),
            cutaway: hex(0xE3365A, 1.0),
            landed: hex(0x1FA971, 1.0),
            ink: hex(0x15171C, 1.0),
            ink2: hex(0x5A606C, 1.0),
            ink3: hex(0x8C919C, 1.0),
            hairline: hex(0x15171C, 0.10),
            hairline_strong: hex(0x15171C, 0.16),
            surface: hex(0xFFFFFF, 1.0),
            surface_sunken: hex(0xF2F3F5, 1.0),
            appearance: Appearance::Light,
        }
    }

    pub const fn dark() -> Palette {
        Palette {
            canopy: hex(0xFF7246, 1.0),
            canopy_hi: hex(0xFF9C73, 1.0),
            canopy_deep: hex(0xF0582B, 1.0),
            canopy_soft: hex(0xFF7246, 0.16),
            sky: hex(0x7EAFFF, 1.0),
            hold: hex(0xFFBB2E, 1.0),
            hold_deep: hex(0xE8A010, 1.0),
            cutaway: hex(0xFF5577, 1.0),
            landed: hex(0x38C98B, 1.0),
            ink: hex(0xF3F4F7, 1.0),
            ink2: hex(0xA4A9B5, 1.0),
            ink3: hex(0x6D7380, 1.0),
            hairline: hex(0xFFFFFF, 0.09),
            hairline_strong: hex(0xFFFFFF, 0.16),
            surface: hex(0x1D1F26, 1.0),
            surface_sunken: hex(0x15171C, 1.0),
            appearance: Appearance::Dark,
        }
    }

    pub const fn for_appearance(a: Appearance) -> Palette {
        match a {
            Appearance::Light => Palette::light(),
            Appearance::Dark => Palette::dark(),
        }
    }

    pub const fn for_theme(mode: ThemeMode, system: Appearance) -> Palette {
        Palette::for_appearance(mode.resolve(system))
    }

    /// The Drop's body gradient (top-left to bottom-right) for a state.
    pub fn body(&self, s: BuddyState) -> [Rgba; 3] {
        match s {
            BuddyState::Waiting | BuddyState::Paused => [self.hold.opacity(0.85), self.hold, self.hold_deep],
            BuddyState::Error => [self.cutaway.opacity(0.85), self.cutaway, self.cutaway],
            _ => [self.canopy_hi, self.canopy, self.canopy_deep],
        }
    }

    /// The dot beside a state's word.
    pub fn dot(&self, s: BuddyState) -> Rgba {
        match s {
            BuddyState::Waiting | BuddyState::Paused => self.hold,
            BuddyState::Error => self.cutaway,
            BuddyState::Done => self.landed,
            _ => self.canopy,
        }
    }
}

/// A font: size in DIPs, weight (400 regular, 500 medium, 600 semibold,
/// 700 bold, 800 heavy), monospaced or not. The UI face is Segoe UI
/// Variable where Windows has it (Segoe UI otherwise), the counterpart of
/// SF Pro; mono is Cascadia Mono, else Consolas.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Font {
    pub size: f32,
    pub weight: u16,
    pub mono: bool,
}

impl Font {
    pub const fn ui(size: f32, weight: u16) -> Font {
        Font {
            size,
            weight,
            mono: false,
        }
    }
    pub const DISPLAY: Font = Font::ui(26.0, 600);
    pub const TITLE: Font = Font::ui(15.0, 600);
    pub const HEADLINE: Font = Font::ui(13.0, 600);
    pub const BODY: Font = Font::ui(13.0, 400);
    pub const BUBBLE: Font = Font::ui(13.5, 500);
    pub const LABEL: Font = Font::ui(12.0, 600);
    pub const CALLOUT: Font = Font::ui(12.0, 400);
    pub const CAPTION: Font = Font::ui(11.0, 500);
    pub const MONO: Font = Font {
        size: 11.0,
        weight: 400,
        mono: true,
    };
    pub const MONO_STRONG: Font = Font {
        size: 11.0,
        weight: 600,
        mono: true,
    };
}

pub mod radius {
    pub const BUBBLE: f32 = 14.0;
    pub const POPOVER: f32 = 14.0;
    pub const WINDOW: f32 = 12.0;
    pub const CARD: f32 = 10.0;
    pub const FIELD: f32 = 8.0;
    pub const BUTTON: f32 = 7.0;
    pub const SEGMENT: f32 = 7.0;
    pub const KEYCAP: f32 = 5.0;
}

/// The companion: 28 DIPs, tip at (3, 3), resting 24 right and 20 below
/// the pointer.
pub mod buddy {
    pub const SIZE: f32 = 28.0;
    pub const TIP: (f32, f32) = (3.0, 3.0);
    pub const REST_OFFSET: (f32, f32) = (24.0, 20.0);
    pub const BREATH_PERIOD: f64 = 3.6;
    pub const PILL_GAP: f32 = 22.0;
}

/// What the Drop shows. One mapping from protocol labels, as on macOS.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum BuddyState {
    #[default]
    Idle,
    Listening,
    Thinking,
    Working,
    Waiting,
    Paused,
    Error,
    Done,
}

impl BuddyState {
    pub fn from_label(label: &str) -> BuddyState {
        match label {
            "Listening" => BuddyState::Listening,
            "Thinking" => BuddyState::Thinking,
            "Working" => BuddyState::Working,
            "Paused" => BuddyState::Paused,
            "Waiting for you" => BuddyState::Waiting,
            _ => BuddyState::Idle,
        }
    }

    pub fn word(self) -> &'static str {
        match self {
            BuddyState::Idle => "",
            BuddyState::Listening => "Listening",
            BuddyState::Thinking => "Thinking",
            BuddyState::Working => "Working",
            BuddyState::Waiting => "Waiting for you",
            BuddyState::Paused => "Paused",
            BuddyState::Error => "Error",
            BuddyState::Done => "Done",
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn colours_match_the_mac_tokens() {
        let p = Palette::light();
        assert_eq!(p.canopy, hex(0xFF6233, 1.0));
        assert_eq!(p.canopy.colorref(), 0x3362FF);
        assert_eq!(Palette::dark().ink, hex(0xF3F4F7, 1.0));
        let grey = Palette::light().hairline.over(Rgba::WHITE);
        assert!(grey.r < 1.0 && grey.a == 1.0);
    }

    #[test]
    fn labels_map_like_the_mac_app() {
        assert_eq!(BuddyState::from_label("Waiting for you"), BuddyState::Waiting);
        assert_eq!(BuddyState::from_label("something else"), BuddyState::Idle);
        assert_eq!(BuddyState::Working.word(), "Working");
    }

    #[test]
    fn theme_mode_resolves_appearance_and_contrasting_ink() {
        assert_eq!(ThemeMode::default(), ThemeMode::System);
        assert_eq!(ThemeMode::System.resolve(Appearance::Light), Appearance::Light);
        assert_eq!(ThemeMode::System.resolve(Appearance::Dark), Appearance::Dark);
        assert_eq!(ThemeMode::Light.resolve(Appearance::Dark), Appearance::Light);
        assert_eq!(ThemeMode::Dark.resolve(Appearance::Light), Appearance::Dark);

        let light = Palette::for_theme(ThemeMode::Light, Appearance::Dark);
        assert_eq!(light.appearance, Appearance::Light);
        assert_eq!(light.surface, Rgba::WHITE);
        assert!(light.ink.r < 0.2 && light.ink.g < 0.2 && light.ink.b < 0.2);

        let dark = Palette::for_theme(ThemeMode::Dark, Appearance::Light);
        assert_eq!(dark.appearance, Appearance::Dark);
        assert!(dark.surface.r < 0.2 && dark.surface.g < 0.2 && dark.surface.b < 0.2);
        assert!(dark.ink.r > 0.9 && dark.ink.g > 0.9 && dark.ink.b > 0.9);
    }
}
