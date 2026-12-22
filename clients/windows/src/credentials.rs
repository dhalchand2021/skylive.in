//! API keys in the Windows Credential Manager.
//!
//! One generic credential per key account (`OPENAI_API_KEY`, ...), target
//! `Freefall|<ACCOUNT>`, kept under this user's profile. The key never goes
//! to settings.ini, to arguments, to the log or to a brain started outside
//! the app: only the child the app starts gets the saved keys, in its
//! environment, with their names in `FREEFALL_APP_KEYS` (never the values).
//!
//! The Windows calls are behind `cfg(windows)`; the rest is tested on any OS.

use crate::tray::Settings;

/// Target prefix of the app's generic credentials in the Credential Manager.
pub const TARGET_PREFIX: &str = "Freefall|";

pub fn target(account: &str) -> String {
    format!("{TARGET_PREFIX}{account}")
}

/// An env var name the app may save a key under: A-Z, 0-9 and `_`, starting
/// with a letter, at most 64 characters. Anything else is refused, so a
/// stored name can never be a target of another program.
pub fn valid_account(account: &str) -> bool {
    let bytes = account.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 64
        && bytes[0].is_ascii_uppercase()
        && bytes
            .iter()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || *b == b'_')
}

/// The keys the brain the app starts gets, in its environment: the saved
/// accounts `Settings::brain_key_accounts` names, each once, never empty.
/// Never called for a brain someone else started: that one keeps its own
/// environment.
pub fn keys(settings: &Settings) -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> = Vec::new();
    for account in settings.brain_key_accounts() {
        if let Some(value) = read(account)
            && !value.trim().is_empty()
        {
            out.push((account.to_string(), value));
        }
    }
    out
}

/// The accounts among `accounts` that hold a saved credential (names only,
/// never a value).
pub fn saved(accounts: &[&str]) -> Vec<String> {
    accounts
        .iter()
        .filter(|a| read(a).is_some())
        .map(|a| a.to_string())
        .collect()
}

#[cfg(windows)]
pub fn save(account: &str, key: &str) -> Result<(), String> {
    use windows::Win32::Security::Credentials::{
        CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC, CREDENTIALW, CredWriteW,
    };
    use windows::core::PWSTR;

    if !valid_account(account) {
        return Err(format!("{account:?} is not a key account name"));
    }
    let key = key.trim();
    if key.is_empty() {
        return Err("The key is empty.".into());
    }
    if key.len() > 1024 {
        return Err("The key is too long.".into());
    }
    let mut target_wide: Vec<u16> = target(account).encode_utf16().chain(std::iter::once(0)).collect();
    let mut user_wide: Vec<u16> = account.encode_utf16().chain(std::iter::once(0)).collect();
    // Generic credentials keep their secret as UTF-16LE.
    let mut blob: Vec<u16> = key.encode_utf16().collect();
    let cred = CREDENTIALW {
        Type: CRED_TYPE_GENERIC,
        TargetName: PWSTR(target_wide.as_mut_ptr()),
        UserName: PWSTR(user_wide.as_mut_ptr()),
        CredentialBlobSize: (blob.len() * 2) as u32,
        CredentialBlob: blob.as_mut_ptr() as *mut u8,
        Persist: CRED_PERSIST_LOCAL_MACHINE,
        ..Default::default()
    };
    let result = unsafe { CredWriteW(&cred, 0) };
    blob.fill(0);
    result.map_err(|e| format!("Windows Credential Manager refused the key: {e}"))
}

#[cfg(windows)]
pub fn read(account: &str) -> Option<String> {
    use std::ffi::c_void;
    use windows::Win32::Security::Credentials::{CRED_TYPE_GENERIC, CREDENTIALW, CredFree, CredReadW};
    use windows::core::PCWSTR;

    if !valid_account(account) {
        return None;
    }
    let target_wide: Vec<u16> = target(account).encode_utf16().chain(std::iter::once(0)).collect();
    let mut ptr: *mut CREDENTIALW = std::ptr::null_mut();
    unsafe { CredReadW(PCWSTR(target_wide.as_ptr()), CRED_TYPE_GENERIC, None, &mut ptr) }.ok()?;
    if ptr.is_null() {
        return None;
    }
    let value = unsafe {
        let cred = &*ptr;
        let text = if cred.CredentialBlob.is_null() || cred.CredentialBlobSize == 0 {
            None
        } else {
            let words = cred.CredentialBlobSize as usize / 2;
            let slice = std::slice::from_raw_parts(cred.CredentialBlob as *const u16, words);
            Some(String::from_utf16_lossy(slice))
        };
        CredFree(ptr as *const c_void);
        text
    };
    value.filter(|v| !v.is_empty())
}

#[cfg(windows)]
pub fn delete(account: &str) -> Result<(), String> {
    use windows::Win32::Security::Credentials::{CRED_TYPE_GENERIC, CredDeleteW};
    use windows::core::PCWSTR;

    if !valid_account(account) {
        return Err(format!("{account:?} is not a key account name"));
    }
    let target_wide: Vec<u16> = target(account).encode_utf16().chain(std::iter::once(0)).collect();
    match unsafe { CredDeleteW(PCWSTR(target_wide.as_ptr()), CRED_TYPE_GENERIC, None) } {
        Ok(()) => Ok(()),
        // 1168 = ERROR_NOT_FOUND: nothing saved under that name is the goal.
        Err(e) if (e.code().0 as u32) & 0xFFFF == 1168 => Ok(()),
        Err(e) => Err(format!("Windows Credential Manager refused to delete the key: {e}")),
    }
}

#[cfg(not(windows))]
pub fn save(_account: &str, _key: &str) -> Result<(), String> {
    Err("Keys are kept in the Windows Credential Manager on Windows only.".into())
}

#[cfg(not(windows))]
pub fn read(_account: &str) -> Option<String> {
    None
}

#[cfg(not(windows))]
pub fn delete(_account: &str) -> Result<(), String> {
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_env_var_names_are_key_accounts() {
        assert!(valid_account("OPENAI_API_KEY"));
        assert!(valid_account("TYPESAFE_API_KEY"));
        assert!(!valid_account(""));
        assert!(!valid_account("openai_api_key"));
        assert!(!valid_account("OPENAI-API-KEY"));
        assert!(!valid_account("OPENAI|OTHER"));
        assert!(!valid_account("1OPENAI"));
        assert!(!valid_account(&"A".repeat(65)));
        assert_eq!(target("OPENAI_API_KEY"), "Freefall|OPENAI_API_KEY");
        for account in crate::sharing::KEY_ACCOUNTS {
            assert!(valid_account(account), "{account}");
        }
    }

    #[test]
    fn the_brain_gets_only_the_keys_it_needs_and_demo_gets_none() {
        let mut s = Settings {
            provider: "OpenAI".into(),
            decider: "openai:gpt-6-luna".into(),
            ..Settings::default()
        };
        assert_eq!(s.brain_key_accounts(), ["OPENAI_API_KEY", "GEMINI_API_KEY"]);
        s.decider = "jev".into();
        assert_eq!(
            s.brain_key_accounts(),
            ["OPENAI_API_KEY", "GEMINI_API_KEY", "TYPESAFE_API_KEY"]
        );
        s.provider = "OpenRouter".into();
        s.decider = "structured:openrouter:google/gemini-3.1-flash-lite".into();
        assert_eq!(
            s.brain_key_accounts(),
            ["OPENROUTER_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"]
        );
        s.live_provider = "openai-realtime:gpt-realtime-2.1".into();
        assert_eq!(s.brain_key_accounts(), ["OPENROUTER_API_KEY", "OPENAI_API_KEY"]);
        s.provider = "Local".into();
        s.decider = "local".into();
        assert_eq!(s.brain_key_accounts(), ["OPENAI_API_KEY"]);
        s.live_provider = "gemini-live:gemini-4-live".into();
        assert_eq!(s.brain_key_accounts(), ["GEMINI_API_KEY", "OPENAI_API_KEY"]);
        s.demo = true;
        assert_eq!(s.brain_key_accounts(), Vec::<&str>::new());
    }

    #[test]
    fn a_bad_account_is_never_read_or_saved() {
        #[cfg(not(windows))]
        assert!(save("not an account", "sk-test").is_err());
        assert_eq!(read("lower case"), None);
        assert_eq!(saved(&["NOT_A_REAL_KEY_ACCOUNT"]), Vec::<String>::new());
    }
}
