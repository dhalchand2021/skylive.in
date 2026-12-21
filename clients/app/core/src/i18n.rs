//! Dutch and English strings. The same JSON files feed the UI (Vite imports
//! them) and the tray menu (compiled in here), so a key exists in both
//! languages or the test fails.

use std::collections::BTreeMap;

pub const EN: &str = include_str!("../../locales/en.json");
pub const NL: &str = include_str!("../../locales/nl.json");

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Lang {
    En,
    Nl,
}

impl Lang {
    /// From an OS locale such as `nl_NL.UTF-8`, `nl-NL` or `en-US`.
    /// Dutch only for `nl`; everything else is English.
    pub fn from_locale(locale: &str) -> Lang {
        let primary = locale.split(['_', '-', '.', '@']).next().unwrap_or("");
        if primary.eq_ignore_ascii_case("nl") {
            Lang::Nl
        } else {
            Lang::En
        }
    }

    /// The OS language from the usual environment variables (Windows sets
    /// none of them; the shell passes the webview's `navigator.language`).
    pub fn from_env(get: &dyn Fn(&str) -> Option<String>) -> Lang {
        for key in ["LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"] {
            if let Some(v) = get(key).filter(|v| !v.is_empty() && v != "C" && v != "POSIX") {
                // LANGUAGE is a colon-separated preference list.
                return Lang::from_locale(v.split(':').next().unwrap_or(""));
            }
        }
        Lang::En
    }

    pub fn code(self) -> &'static str {
        match self {
            Lang::En => "en",
            Lang::Nl => "nl",
        }
    }

    pub fn table(self) -> BTreeMap<String, String> {
        let raw = match self {
            Lang::En => EN,
            Lang::Nl => NL,
        };
        serde_json::from_str(raw).expect("locale file is valid JSON")
    }
}

/// `key` in `lang`; the English text, then the key itself, when missing.
pub fn t(lang: Lang, key: &str) -> String {
    lang.table()
        .remove(key)
        .or_else(|| Lang::En.table().remove(key))
        .unwrap_or_else(|| key.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn both_languages_have_the_same_keys() {
        let en: Vec<_> = Lang::En.table().into_keys().collect();
        let nl: Vec<_> = Lang::Nl.table().into_keys().collect();
        assert_eq!(en, nl);
        for (k, v) in Lang::Nl.table() {
            assert!(!v.trim().is_empty(), "empty Dutch text for {k}");
        }
    }

    #[test]
    fn no_em_dashes_or_emoji_in_strings() {
        for table in [Lang::En.table(), Lang::Nl.table()] {
            for (k, v) in table {
                assert!(!v.contains('\u{2014}'), "em dash in {k}");
                assert!(v.chars().all(|c| (c as u32) < 0x2190), "symbol or emoji in {k}");
            }
        }
    }

    #[test]
    fn language_follows_the_os() {
        assert_eq!(Lang::from_locale("nl_NL.UTF-8"), Lang::Nl);
        assert_eq!(Lang::from_locale("nl-BE"), Lang::Nl);
        assert_eq!(Lang::from_locale("en_US.UTF-8"), Lang::En);
        assert_eq!(Lang::from_locale("de_DE"), Lang::En);
        let env = |k: &str| (k == "LANG").then(|| "nl_NL.UTF-8".to_string());
        assert_eq!(Lang::from_env(&env), Lang::Nl);
        let list = |k: &str| (k == "LANGUAGE").then(|| "nl:en".to_string());
        assert_eq!(Lang::from_env(&list), Lang::Nl);
        let c = |k: &str| (k == "LANG").then(|| "C".to_string());
        assert_eq!(Lang::from_env(&c), Lang::En);
        assert_eq!(Lang::from_env(&|_| None), Lang::En);
    }

    #[test]
    fn lookup_falls_back_to_the_key() {
        assert_eq!(t(Lang::Nl, "tasks.stop"), "Stop");
        assert_eq!(t(Lang::Nl, "tray.quit"), "Freefall afsluiten");
        assert_eq!(t(Lang::En, "no.such.key"), "no.such.key");
    }
}
