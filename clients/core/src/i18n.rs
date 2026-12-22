//! User-facing text for the Windows and Linux clients.
//!
//! Every line the clients print lives in `locales/<code>.json` (key = text
//! id, value = text with `{name}` placeholders) and is embedded at compile
//! time, so the binaries stay single files. `en` is the source and the
//! fallback for any key a translation lacks.
//!
//! The language comes from `FREEFALL_LANG` when set (a code such as
//! `zh-Hans`), else the OS locale: `LC_ALL`, `LC_MESSAGES`, `LANG` on Unix,
//! and the tag the Windows binary passes from `GetUserDefaultLocaleName` with
//! [`set_language`]. Unit tests read English unless `FREEFALL_LANG` is set,
//! so they do not depend on the language of the machine that runs them.

use std::sync::{OnceLock, RwLock};

use serde_json::{Map, Value};

/// Shipped languages as (code, English name). `en` is the source language.
pub const LANGUAGES: [(&str, &str); 13] = [
    ("en", "English"),
    ("zh-Hans", "Simplified Chinese"),
    ("zh-Hant", "Traditional Chinese"),
    ("ja", "Japanese"),
    ("ko", "Korean"),
    ("es", "Spanish"),
    ("fr", "French"),
    ("de", "German"),
    ("pt", "Portuguese"),
    ("it", "Italian"),
    ("ru", "Russian"),
    ("ar", "Arabic"),
    ("hi", "Hindi"),
];

const CATALOGS: [(&str, &str); 13] = [
    ("en", include_str!("../locales/en.json")),
    ("zh-Hans", include_str!("../locales/zh-Hans.json")),
    ("zh-Hant", include_str!("../locales/zh-Hant.json")),
    ("ja", include_str!("../locales/ja.json")),
    ("ko", include_str!("../locales/ko.json")),
    ("es", include_str!("../locales/es.json")),
    ("fr", include_str!("../locales/fr.json")),
    ("de", include_str!("../locales/de.json")),
    ("pt", include_str!("../locales/pt.json")),
    ("it", include_str!("../locales/it.json")),
    ("ru", include_str!("../locales/ru.json")),
    ("ar", include_str!("../locales/ar.json")),
    ("hi", include_str!("../locales/hi.json")),
];

/// The code picked with [`set_language`] (the Windows binary passes the OS
/// locale). None: [`detect`] decides.
static SELECTED: RwLock<Option<&'static str>> = RwLock::new(None);

fn tables() -> &'static [(&'static str, Map<String, Value>)] {
    static TABLES: OnceLock<Vec<(&'static str, Map<String, Value>)>> = OnceLock::new();
    TABLES.get_or_init(|| {
        CATALOGS
            .iter()
            .map(|(code, raw)| -> (&'static str, Map<String, Value>) {
                (*code, serde_json::from_str(raw).unwrap_or_default())
            })
            .collect()
    })
}

/// Maps a locale tag (`zh_CN.UTF-8`, `zh-Hant-TW`, `pt-BR`, `fr_FR@euro`) to
/// a shipped code; None for a language Freefall does not ship.
pub fn normalize(tag: &str) -> Option<&'static str> {
    let lower = tag.trim().to_ascii_lowercase();
    let bare = lower.split(['.', '@']).next().unwrap_or("");
    let t = bare.replace('_', "-");
    if t.is_empty() || t == "c" || t == "posix" {
        return None;
    }
    if t.starts_with("zh") {
        if t.contains("hant") || t.starts_with("zh-tw") || t.starts_with("zh-hk") || t.starts_with("zh-mo") {
            return Some("zh-Hant");
        }
        return Some("zh-Hans");
    }
    let base = t.split('-').next().unwrap_or("");
    Some(match base {
        "en" => "en",
        "ja" => "ja",
        "ko" => "ko",
        "es" => "es",
        "fr" => "fr",
        "de" => "de",
        "pt" => "pt",
        "it" => "it",
        "ru" => "ru",
        "ar" => "ar",
        "hi" => "hi",
        _ => return None,
    })
}

fn detect() -> &'static str {
    if let Ok(v) = std::env::var("FREEFALL_LANG") {
        if let Some(code) = normalize(&v) {
            return code;
        }
    }
    if cfg!(test) {
        return "en";
    }
    for name in ["LC_ALL", "LC_MESSAGES", "LANG"] {
        if let Ok(v) = std::env::var(name) {
            if let Some(code) = normalize(&v) {
                return code;
            }
        }
    }
    "en"
}

/// The language in use: the one set with [`set_language`] (or `FREEFALL_LANG`),
/// else the OS locale, else English.
pub fn current() -> &'static str {
    if let Ok(guard) = SELECTED.read() {
        if let Some(code) = *guard {
            return code;
        }
    }
    detect()
}

/// Picks the language for this run. `tag` is the OS locale (Windows passes
/// `GetUserDefaultLocaleName`); `FREEFALL_LANG` still wins when set.
pub fn set_language(tag: &str) {
    let code = std::env::var("FREEFALL_LANG")
        .ok()
        .and_then(|v| normalize(&v))
        .or_else(|| normalize(tag));
    if let Some(code) = code {
        if let Ok(mut guard) = SELECTED.write() {
            *guard = Some(code);
        }
    }
}

/// The text for `key` in the current language, else English, else `key`.
pub fn t(key: &str) -> String {
    let tables = tables();
    let lang = current();
    let lookup = |code: &str| -> Option<String> {
        tables
            .iter()
            .find(|(c, _)| *c == code)
            .and_then(|(_, m)| m.get(key))
            .and_then(|v| v.as_str())
            .map(str::to_string)
    };
    lookup(lang).or_else(|| lookup("en")).unwrap_or_else(|| key.to_string())
}

/// [`t`] with `{name}` placeholders filled from `args`.
pub fn tf(key: &str, args: &[(&str, &str)]) -> String {
    let mut text = t(key);
    for (name, value) in args {
        text = text.replace(&format!("{{{name}}}"), value);
    }
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn locale_tags_map_to_shipped_codes() {
        assert_eq!(normalize("zh_Hans_CN.UTF-8"), Some("zh-Hans"));
        assert_eq!(normalize("zh-Hans-CN"), Some("zh-Hans"));
        assert_eq!(normalize("zh_CN.UTF-8"), Some("zh-Hans"));
        assert_eq!(normalize("zh_TW"), Some("zh-Hant"));
        assert_eq!(normalize("zh-Hant-HK"), Some("zh-Hant"));
        assert_eq!(normalize("ja_JP.UTF-8"), Some("ja"));
        assert_eq!(normalize("pt_BR"), Some("pt"));
        assert_eq!(normalize("fr_FR@euro"), Some("fr"));
        assert_eq!(normalize("C"), None);
        assert_eq!(normalize("POSIX"), None);
        assert_eq!(normalize("th_TH.UTF-8"), None);
    }

    #[test]
    fn every_language_has_the_same_keys_as_english() {
        let tables = tables();
        let en = &tables.iter().find(|(code, _)| *code == "en").map(|(_, m)| m).unwrap();
        assert!(!en.is_empty());
        for (code, map) in tables {
            let mut missing: Vec<&String> = en.keys().filter(|k| !map.contains_key(*k)).collect();
            missing.sort();
            assert!(missing.is_empty(), "{code} is missing keys: {missing:?}");
        }
        assert_eq!(tables.len(), LANGUAGES.len());
    }

    #[test]
    fn every_language_translates_the_linux_max_width_usage_line() {
        let tables = tables();
        let en = tables
            .iter()
            .find(|(code, _)| *code == "en")
            .and_then(|(_, m)| m.get("linux.max_width_usage"))
            .and_then(Value::as_str)
            .unwrap();
        assert!(en.contains("--max-width"));
        for (code, map) in tables {
            let line = map
                .get("linux.max_width_usage")
                .and_then(Value::as_str)
                .unwrap_or_else(|| panic!("{code} has no linux.max_width_usage"));
            assert!(line.contains("--max-width"), "{code}: {line}");
            if *code != "en" {
                assert_ne!(line, en, "{code} left the line in English");
            }
        }
    }

    #[test]
    fn text_falls_back_to_english_and_fills_placeholders() {
        // Tests read English, except what FREEFALL_LANG says.
        if std::env::var("FREEFALL_LANG").is_err() {
            assert_eq!(current(), "en");
            assert_eq!(t("runner.session"), "session {session} with {brain}");
            assert_eq!(
                tf("runner.session", &[("session", "s1"), ("brain", "freefall/0.3")]),
                "session s1 with freefall/0.3"
            );
            assert_eq!(t("no.such.key"), "no.such.key");
        }
    }
}
