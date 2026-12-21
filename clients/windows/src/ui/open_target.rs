//! Safe target validation for `open "..."` on Windows, mirror of
//! `app/Sources/FreefallCore/OpenTarget.swift`.
//!
//! Refuses dangerous URI schemes (`file:`, `javascript:`, `cmd:`, `ms-msdt:`,
//! etc.), allows only validated `http:`, `https:`, `mailto:`, existing plain
//! folders, and safe app names (mapped to installed `.lnk` / `.exe`).

use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OpenTarget {
    Link(String),
    Folder(PathBuf),
    App(String),
}

/// Validate a URL if `name` starts with a scheme (`scheme:...`).
/// Returns `Ok(None)` if it is not a URI, `Ok(Some(url))` for safe http/https/mailto,
/// or `Err("open_scheme_refused" | "open_invalid_url")`.
pub fn validate_link(name: &str) -> Result<Option<String>, &'static str> {
    let text = name.trim();
    // Do not mistake a Windows drive letter (`C:\...` or `C:/...`) for a URI scheme.
    if text.len() >= 2
        && text.as_bytes()[0].is_ascii_alphabetic()
        && text.as_bytes()[1] == b':'
        && (text.len() == 2 || matches!(text.as_bytes()[2], b'\\' | b'/'))
    {
        return Ok(None);
    }
    let Some((scheme_raw, rest)) = text.split_once(':') else {
        return Ok(None);
    };
    if scheme_raw.is_empty()
        || !scheme_raw.as_bytes()[0].is_ascii_alphabetic()
        || !scheme_raw
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'+' | b'.' | b'-'))
    {
        return Ok(None);
    }
    let scheme = scheme_raw.to_ascii_lowercase();
    if !matches!(scheme.as_str(), "http" | "https" | "mailto") {
        return Err("open_scheme_refused");
    }
    if text.len() > 200 || text.contains('\\') || text.chars().any(char::is_control) || text.contains(' ') {
        return Err("open_invalid_url");
    }
    if scheme == "mailto" {
        let addr = rest.split('?').next().unwrap_or("");
        if addr.contains('#') || !addr.contains('@') || addr.starts_with('@') || addr.ends_with('@') {
            return Err("open_invalid_url");
        }
        return Ok(Some(text.to_string()));
    }
    let Some(after) = rest.strip_prefix("//") else {
        return Err("open_invalid_url");
    };
    let authority = after.split(['/', '?', '#']).next().unwrap_or("");
    if authority.is_empty() || authority.contains('@') || authority.contains('%') {
        return Err("open_invalid_url");
    }
    Ok(Some(text.to_string()))
}

/// Start menu shortcuts that remove or repair an app ("Uninstall Zoom",
/// "Zoom 卸载"), never what `open "Zoom"` means. Only an `open` that names
/// one of these words itself may reach such a shortcut.
const UNINSTALL_WORDS: [&str; 9] = [
    "uninstall",
    "uninstaller",
    "deinstall",
    "désinstaller",
    "desinstalar",
    "disinstalla",
    "卸载",
    "解除安裝",
    "アンインストール",
];

/// May `open "{needle}"` launch the Start menu shortcut named `stem`?
/// (Both compared in lower case.) An uninstaller only when asked for by name.
pub fn shortcut_allowed(stem: &str, needle: &str) -> bool {
    let (stem, needle) = (stem.to_lowercase(), needle.to_lowercase());
    !UNINSTALL_WORDS.iter().any(|w| stem.contains(w) && !needle.contains(w))
}

/// Spoken Windows folder names under `%USERPROFILE%`.
pub fn known_folder(name: &str, home: &Path) -> Option<PathBuf> {
    let sub = match name.trim().to_ascii_lowercase().as_str() {
        "home" | "home folder" => "",
        "desktop" => "Desktop",
        "documents" => "Documents",
        "downloads" => "Downloads",
        "pictures" | "photos" => "Pictures",
        "music" => "Music",
        "videos" | "movies" => "Videos",
        _ => return None,
    };
    Some(if sub.is_empty() {
        home.to_path_buf()
    } else {
        home.join(sub)
    })
}

/// Well-known built-in Windows apps (name -> safe executable).
pub fn builtin_windows_app(name: &str) -> Option<&'static str> {
    let clean = name.trim().to_ascii_lowercase();
    let base = clean.strip_suffix(".exe").unwrap_or(&clean);
    Some(match base {
        "notepad" | "记事本" => "notepad.exe",
        "calculator" | "calc" | "计算器" => "calc.exe",
        "paint" | "mspaint" | "画图" => "mspaint.exe",
        "explorer" | "file explorer" | "files" | "文件资源管理器" => "explorer.exe",
        "terminal" | "windows terminal" | "wt" => "wt.exe",
        "settings" | "system settings" | "设置" => "ms-settings:",
        "edge" | "microsoft edge" | "msedge" | "微软浏览器" | "edge浏览器" => "msedge.exe",
        "chrome" | "google chrome" | "谷歌浏览器" => "chrome.exe",
        "firefox" | "mozilla firefox" | "火狐浏览器" => "firefox.exe",
        "brave" | "brave browser" => "brave.exe",
        "word" | "microsoft word" | "winword" => "winword.exe",
        "excel" | "microsoft excel" => "excel.exe",
        "powerpoint" | "microsoft powerpoint" | "powerpnt" => "powerpnt.exe",
        "outlook" | "microsoft outlook" => "outlook.exe",
        "code" | "vscode" | "visual studio code" => "code.cmd",
        _ => return None,
    })
}

/// Running executable names corresponding to a well-known Windows app display name,
/// so `open "Microsoft Edge"` / `open "Google Chrome"` focuses an existing window
/// (`msedge.exe` / `chrome.exe`) instead of spawning a duplicate browser window.
pub fn running_process_names(name: &str) -> &'static [&'static str] {
    let clean = name.trim().to_ascii_lowercase();
    let base = clean.strip_suffix(".exe").unwrap_or(&clean);
    match base {
        "notepad" | "记事本" => &["notepad.exe"],
        "calculator" | "calc" | "计算器" => &["CalculatorApp.exe", "calc.exe"],
        "paint" | "mspaint" | "画图" => &["mspaint.exe"],
        "explorer" | "file explorer" | "files" | "文件资源管理器" => &["explorer.exe"],
        "terminal" | "windows terminal" | "wt" => &["WindowsTerminal.exe", "wt.exe"],
        "settings" | "system settings" | "设置" => &["SystemSettings.exe"],
        "edge" | "microsoft edge" | "msedge" | "微软浏览器" | "edge浏览器" => &["msedge.exe"],
        "chrome" | "google chrome" | "谷歌浏览器" => &["chrome.exe"],
        "firefox" | "mozilla firefox" | "火狐浏览器" => &["firefox.exe"],
        "brave" | "brave browser" => &["brave.exe"],
        "opera" => &["opera.exe"],
        "vivaldi" => &["vivaldi.exe"],
        "arc" => &["arc.exe"],
        "word" | "microsoft word" | "winword" => &["winword.exe"],
        "excel" | "microsoft excel" => &["excel.exe"],
        "powerpoint" | "microsoft powerpoint" | "powerpnt" => &["powerpnt.exe"],
        "outlook" | "microsoft outlook" => &["olk.exe", "outlook.exe"],
        "code" | "vscode" | "visual studio code" => &["Code.exe"],
        _ => &[],
    }
}

/// Candidate executable names to match against already-running windows for
/// `open "<app>"`, combining the requested name, known Windows app aliases, and
/// an optional resolved Start Menu shortcut target path.
pub fn running_exe_candidates(app: &str, shortcut_target: Option<&str>) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut push_unique = |cand: &str| {
        let trimmed = cand.trim();
        if trimmed.is_empty() || trimmed.ends_with(':') {
            return;
        }
        let stem = trimmed.rsplit(['\\', '/']).next().unwrap_or(trimmed).trim();
        if stem.is_empty() {
            return;
        }
        if !out.iter().any(|existing| existing.eq_ignore_ascii_case(stem)) {
            out.push(stem.to_string());
        }
    };
    push_unique(app);
    for &exe in running_process_names(app) {
        push_unique(exe);
    }
    if let Some(target) = shortcut_target {
        let file = target.rsplit(['\\', '/']).next().unwrap_or(target).trim();
        // Skip script/proxy launchers that don't own the GUI window (e.g. cmd.exe,
        // wscript.exe, update.exe for Squirrel apps like Discord/Slack/VS Code).
        let low = file.to_ascii_lowercase();
        if low.ends_with(".exe")
            && !matches!(
                low.as_str(),
                "cmd.exe"
                    | "powershell.exe"
                    | "pwsh.exe"
                    | "wscript.exe"
                    | "cscript.exe"
                    | "rundll32.exe"
                    | "update.exe"
                    | "msiexec.exe"
            )
        {
            push_unique(file);
        }
    }
    out
}

/// Extract the target path from a Windows Shell Link (`.lnk`, MS-SHLLINK) file
/// without COM or Win32 dependencies: reads `LinkInfo` (`LocalBasePathUnicode`
/// with `CommonPathSuffixUnicode`, or ANSI `LocalBasePath` with
/// `CommonPathSuffix`), falls back to `EnvironmentVariableDataBlock`
/// (`0xA0000001`, common for `%ProgramFiles%\...\app.exe` shortcuts) and
/// `StringData.RELATIVE_PATH`.
pub fn parse_lnk_target(bytes: &[u8]) -> Option<String> {
    const HEADER_SIZE: usize = 0x4C;
    const HAS_LINK_TARGET_ID_LIST: u32 = 1 << 0;
    const HAS_LINK_INFO: u32 = 1 << 1;
    const HAS_NAME: u32 = 1 << 2;
    const HAS_RELATIVE_PATH: u32 = 1 << 3;
    const HAS_WORKING_DIR: u32 = 1 << 4;
    const HAS_ARGUMENTS: u32 = 1 << 5;
    const HAS_ICON_LOCATION: u32 = 1 << 6;
    const IS_UNICODE: u32 = 1 << 7;
    const VOLUME_ID_AND_LOCAL_BASE_PATH: u32 = 1 << 0;
    const ENV_VAR_BLOCK_SIG: u32 = 0xA000_0001;

    let read_u16 = |off: usize| -> Option<u16> {
        let b: [u8; 2] = bytes.get(off..off + 2)?.try_into().ok()?;
        Some(u16::from_le_bytes(b))
    };
    let read_u32 = |off: usize| -> Option<u32> {
        let b: [u8; 4] = bytes.get(off..off + 4)?.try_into().ok()?;
        Some(u32::from_le_bytes(b))
    };
    let read_cstr = |slice: &[u8]| -> Option<String> {
        let end = slice.iter().position(|&b| b == 0).unwrap_or(slice.len());
        let s = String::from_utf8_lossy(&slice[..end]).trim().to_string();
        (!s.is_empty()).then_some(s)
    };
    let read_utf16_cstr = |slice: &[u8]| -> Option<String> {
        let mut units = Vec::new();
        for pair in slice.chunks_exact(2) {
            let u = u16::from_le_bytes([pair[0], pair[1]]);
            if u == 0 {
                break;
            }
            units.push(u);
        }
        let s = String::from_utf16_lossy(&units).trim().to_string();
        (!s.is_empty()).then_some(s)
    };
    let join_local_and_suffix = |base: String, suffix: Option<String>| -> String {
        match suffix {
            Some(suf) if !suf.is_empty() => {
                if base.ends_with(['\\', '/']) || suf.starts_with(['\\', '/']) {
                    format!("{base}{suf}")
                } else {
                    format!("{base}\\{suf}")
                }
            }
            _ => base,
        }
    };

    if bytes.len() < HEADER_SIZE || read_u32(0)? != HEADER_SIZE as u32 {
        return None;
    }
    let flags = read_u32(0x14)?;
    let mut pos = HEADER_SIZE;

    if flags & HAS_LINK_TARGET_ID_LIST != 0 {
        let id_list_len = read_u16(pos)? as usize;
        pos = pos.checked_add(2)?.checked_add(id_list_len)?;
        if pos > bytes.len() {
            return None;
        }
    }

    if flags & HAS_LINK_INFO != 0 {
        let info_size = read_u32(pos)? as usize;
        if info_size < 4 {
            return None;
        }
        let info = bytes.get(pos..pos.checked_add(info_size)?)?;
        if info.len() >= 28 {
            let hdr_size = u32::from_le_bytes(info[4..8].try_into().ok()?) as usize;
            let info_flags = u32::from_le_bytes(info[8..12].try_into().ok()?);
            if info_flags & VOLUME_ID_AND_LOCAL_BASE_PATH != 0 {
                if hdr_size >= 0x24
                    && let Some(off_bytes) = info.get(28..32)
                {
                    let off = u32::from_le_bytes(off_bytes.try_into().ok()?) as usize;
                    if off >= hdr_size
                        && let Some(slice) = info.get(off..)
                        && let Some(base) = read_utf16_cstr(slice)
                    {
                        let suffix = info
                            .get(32..36)
                            .and_then(|b| b.try_into().ok())
                            .map(|b| u32::from_le_bytes(b) as usize)
                            .filter(|&o| o >= hdr_size)
                            .and_then(|o| info.get(o..))
                            .and_then(read_utf16_cstr);
                        return Some(join_local_and_suffix(base, suffix));
                    }
                }
                let off = u32::from_le_bytes(info[16..20].try_into().ok()?) as usize;
                if off >= hdr_size
                    && let Some(slice) = info.get(off..)
                    && let Some(base) = read_cstr(slice)
                {
                    let suffix_off = u32::from_le_bytes(info[24..28].try_into().ok()?) as usize;
                    let suffix = (suffix_off >= hdr_size)
                        .then(|| info.get(suffix_off..).and_then(read_cstr))
                        .flatten();
                    return Some(join_local_and_suffix(base, suffix));
                }
            }
        }
        pos = pos.checked_add(info_size)?;
    }

    // Read StringData sections (each is u16 char count + chars); retain
    // RELATIVE_PATH as a fallback if ExtraData has no EnvironmentVariableDataBlock.
    let unicode = flags & IS_UNICODE != 0;
    let mut relative_path: Option<String> = None;
    for flag in [
        HAS_NAME,
        HAS_RELATIVE_PATH,
        HAS_WORKING_DIR,
        HAS_ARGUMENTS,
        HAS_ICON_LOCATION,
    ] {
        if flags & flag != 0 {
            let count = read_u16(pos)? as usize;
            let byte_len = count.checked_mul(if unicode { 2 } else { 1 })?;
            let data_start = pos.checked_add(2)?;
            let data_end = data_start.checked_add(byte_len)?;
            if data_end > bytes.len() {
                return None;
            }
            if flag == HAS_RELATIVE_PATH {
                let raw = &bytes[data_start..data_end];
                let s = if unicode {
                    let units: Vec<u16> = raw.chunks_exact(2).map(|p| u16::from_le_bytes([p[0], p[1]])).collect();
                    String::from_utf16_lossy(&units).trim().to_string()
                } else {
                    String::from_utf8_lossy(raw).trim().to_string()
                };
                if !s.is_empty() {
                    relative_path = Some(s);
                }
            }
            pos = data_end;
        }
    }

    // Scan ExtraData blocks for EnvironmentVariableDataBlock (788 bytes: 8 header + 260 ANSI + 520 UTF-16).
    while pos + 4 <= bytes.len() {
        let Some(block_size) = read_u32(pos).map(|v| v as usize) else {
            break;
        };
        if block_size < 4 {
            break;
        }
        let Some(end) = pos.checked_add(block_size) else {
            break;
        };
        let Some(block) = bytes.get(pos..end) else {
            break;
        };
        if block.len() >= 8 {
            let sig = u32::from_le_bytes(block[4..8].try_into().ok()?);
            if sig == ENV_VAR_BLOCK_SIG && block.len() >= 8 + 260 {
                if block.len() >= 8 + 260 + 2
                    && let Some(s) = read_utf16_cstr(&block[8 + 260..])
                {
                    return Some(s);
                }
                if let Some(s) = read_cstr(&block[8..8 + 260]) {
                    return Some(s);
                }
            }
        }
        pos = end;
    }
    relative_path
}

/// Resolve `name` into a safe `OpenTarget` using an injected `is_dir` check.
pub fn resolve(name: &str, home: &Path, is_dir: &dyn Fn(&Path) -> bool) -> Result<OpenTarget, String> {
    let trimmed = name.trim();
    if trimmed.is_empty() || trimmed.contains('\0') || trimmed.chars().any(char::is_control) {
        return Err("bad_command: invalid open target".into());
    }
    if let Some(url) = validate_link(trimmed).map_err(str::to_string)? {
        return Ok(OpenTarget::Link(url));
    }
    if let Some(dir) = known_folder(trimmed, home)
        && is_dir(&dir)
    {
        return Ok(OpenTarget::Folder(dir));
    }
    let as_path = if let Some(rest) = trimmed.strip_prefix("~/").or_else(|| trimmed.strip_prefix("~\\")) {
        let rel = Path::new(rest);
        if rel
            .components()
            .any(|c| matches!(c, std::path::Component::ParentDir | std::path::Component::RootDir))
        {
            return Err("bad_command: invalid folder path".into());
        }
        home.join(rel)
    } else if trimmed == "~" {
        home.to_path_buf()
    } else {
        PathBuf::from(trimmed)
    };
    if (as_path.is_absolute() || trimmed.starts_with('~')) && is_dir(&as_path) {
        return Ok(OpenTarget::Folder(as_path));
    }
    if trimmed.contains(['/', '\\', ':', ';', '&', '|', '`', '$', '%', '^', '>', '<', '"', '\''])
        || trimmed.contains("..")
    {
        return Err("bad_command: open target is not an existing folder or app name".into());
    }
    Ok(OpenTarget::App(trimmed.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_urls_and_refuses_bad_schemes() {
        assert_eq!(
            validate_link("https://example.com/docs").unwrap(),
            Some("https://example.com/docs".into())
        );
        assert_eq!(
            validate_link("mailto:jev@example.com?subject=Hi").unwrap(),
            Some("mailto:jev@example.com?subject=Hi".into())
        );
        assert_eq!(validate_link("file:///C:/Windows/win.ini"), Err("open_scheme_refused"));
        assert_eq!(validate_link("javascript:alert(1)"), Err("open_scheme_refused"));
        assert_eq!(validate_link("ms-msdt:/id"), Err("open_scheme_refused"));
        assert_eq!(validate_link("https://user:pass@example.com"), Err("open_invalid_url"));
        assert_eq!(validate_link(r"C:\ProgramData\Freefall\Documents").unwrap(), None);
    }

    #[test]
    fn resolves_folders_and_app_names() {
        let home = Path::new("/tmp/home");
        assert_eq!(
            resolve("Downloads", home, &|p| p == Path::new("/tmp/home/Downloads")).unwrap(),
            OpenTarget::Folder(PathBuf::from("/tmp/home/Downloads"))
        );
        assert_eq!(
            resolve("Notepad", home, &|_| false).unwrap(),
            OpenTarget::App("Notepad".into())
        );
        assert!(resolve("cmd.exe /c dir & calc", home, &|_| false).is_err());
        assert!(resolve("~/../Windows", home, &|_| true).is_err());
        assert!(resolve("%COMSPEC%", home, &|_| false).is_err());
        assert!(resolve("foo^bar", home, &|_| false).is_err());
    }

    #[test]
    fn open_never_runs_an_uninstaller_it_was_not_asked_for() {
        assert!(shortcut_allowed("Zoom", "zoom"));
        assert!(shortcut_allowed("Zoom Workplace", "zoom"));
        assert!(!shortcut_allowed("Uninstall Zoom", "zoom"));
        assert!(!shortcut_allowed("Zoom Uninstaller", "zoom"));
        assert!(!shortcut_allowed("卸载 微信", "微信"));
        // Asked for by name: allowed.
        assert!(shortcut_allowed("Uninstall Zoom", "uninstall zoom"));
    }

    #[test]
    fn running_exe_candidates_maps_browsers_aliases_and_shortcuts() {
        let edge = running_exe_candidates("Microsoft Edge", None);
        assert!(edge.iter().any(|c| c.eq_ignore_ascii_case("msedge.exe")), "{edge:?}");

        let chrome = running_exe_candidates(
            "Google Chrome",
            Some(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        );
        assert!(
            chrome.iter().any(|c| c.eq_ignore_ascii_case("chrome.exe")),
            "{chrome:?}"
        );
        // Deduplicated when alias and shortcut target name the same exe.
        assert_eq!(
            chrome.iter().filter(|c| c.eq_ignore_ascii_case("chrome.exe")).count(),
            1
        );

        // Third-party Chinese shortcut resolves its real GUI executable.
        let qq = running_exe_candidates("QQ浏览器", Some(r"C:\Program Files\Tencent\QQBrowser\QQBrowser.exe"));
        assert!(qq.iter().any(|c| c.eq_ignore_ascii_case("QQBrowser.exe")), "{qq:?}");

        // Squirrel / shell proxy launchers are never added as window candidates.
        let discord = running_exe_candidates("Discord", Some(r"C:\Apps\Discord\Update.exe"));
        assert!(
            !discord.iter().any(|c| c.eq_ignore_ascii_case("Update.exe")),
            "{discord:?}"
        );

        let vscode = running_exe_candidates("Visual Studio Code", None);
        assert!(vscode.iter().any(|c| c.eq_ignore_ascii_case("Code.exe")), "{vscode:?}");
    }

    #[test]
    fn parse_lnk_target_extracts_local_base_path_and_env_block() {
        // Minimal ShellLink with LinkInfo containing LocalBasePath.
        let path = b"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe\0";
        let mut lnk = vec![0u8; 0x4C];
        lnk[0..4].copy_from_slice(&0x4Cu32.to_le_bytes());
        lnk[0x14..0x18].copy_from_slice(&(1u32 << 1).to_le_bytes()); // HasLinkInfo
        let info_hdr = 0x1Cu32;
        let info_size = info_hdr + path.len() as u32;
        lnk.extend_from_slice(&info_size.to_le_bytes());
        lnk.extend_from_slice(&info_hdr.to_le_bytes());
        lnk.extend_from_slice(&1u32.to_le_bytes()); // VolumeIDAndLocalBasePath
        lnk.extend_from_slice(&0u32.to_le_bytes()); // VolumeIDOffset
        lnk.extend_from_slice(&info_hdr.to_le_bytes()); // LocalBasePathOffset
        lnk.extend_from_slice(&0u32.to_le_bytes()); // CommonNetworkRelativeLinkOffset
        lnk.extend_from_slice(&0u32.to_le_bytes()); // CommonPathSuffixOffset
        lnk.extend_from_slice(path);
        assert_eq!(
            parse_lnk_target(&lnk).as_deref(),
            Some(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        );

        // Minimal ShellLink with EnvironmentVariableDataBlock (UTF-16 target).
        let mut env_lnk = vec![0u8; 0x4C];
        env_lnk[0..4].copy_from_slice(&0x4Cu32.to_le_bytes());
        let mut block = vec![0u8; 788];
        block[0..4].copy_from_slice(&788u32.to_le_bytes());
        block[4..8].copy_from_slice(&0xA000_0001u32.to_le_bytes());
        let wide: Vec<u16> = r"%ProgramFiles%\Tencent\QQBrowser\QQBrowser.exe"
            .encode_utf16()
            .chain(std::iter::once(0))
            .collect();
        for (i, u) in wide.iter().enumerate() {
            block[8 + 260 + i * 2..8 + 260 + i * 2 + 2].copy_from_slice(&u.to_le_bytes());
        }
        env_lnk.extend_from_slice(&block);
        env_lnk.extend_from_slice(&0u32.to_le_bytes()); // TerminalBlock
        assert_eq!(
            parse_lnk_target(&env_lnk).as_deref(),
            Some(r"%ProgramFiles%\Tencent\QQBrowser\QQBrowser.exe")
        );

        // Truncated or non-lnk bytes safely return None.
        assert_eq!(parse_lnk_target(b"not a shortcut"), None);

        // LinkInfo with LocalBasePath + CommonPathSuffix concatenated cleanly.
        let base = b"C:\\Program Files\\MyApp\0";
        let suffix = b"bin\\myapp.exe\0";
        let mut split_lnk = vec![0u8; 0x4C];
        split_lnk[0..4].copy_from_slice(&0x4Cu32.to_le_bytes());
        split_lnk[0x14..0x18].copy_from_slice(&(1u32 << 1).to_le_bytes());
        let info_hdr = 0x1Cu32;
        let info_size = info_hdr + base.len() as u32 + suffix.len() as u32;
        split_lnk.extend_from_slice(&info_size.to_le_bytes());
        split_lnk.extend_from_slice(&info_hdr.to_le_bytes());
        split_lnk.extend_from_slice(&1u32.to_le_bytes());
        split_lnk.extend_from_slice(&0u32.to_le_bytes());
        split_lnk.extend_from_slice(&info_hdr.to_le_bytes());
        split_lnk.extend_from_slice(&0u32.to_le_bytes());
        split_lnk.extend_from_slice(&(info_hdr + base.len() as u32).to_le_bytes());
        split_lnk.extend_from_slice(base);
        split_lnk.extend_from_slice(suffix);
        assert_eq!(
            parse_lnk_target(&split_lnk).as_deref(),
            Some(r"C:\Program Files\MyApp\bin\myapp.exe")
        );

        // StringData RelativePath fallback (UTF-16) when LinkInfo and ExtraData are absent,
        // including when a corrupt/truncated trailing ExtraData block follows.
        let mut rel_lnk = vec![0u8; 0x4C];
        rel_lnk[0..4].copy_from_slice(&0x4Cu32.to_le_bytes());
        // HAS_RELATIVE_PATH (1<<3) | IS_UNICODE (1<<7)
        rel_lnk[0x14..0x18].copy_from_slice(&((1u32 << 3) | (1u32 << 7)).to_le_bytes());
        let rel_wide: Vec<u16> = r"..\..\Apps\WeChat\WeChat.exe".encode_utf16().collect();
        rel_lnk.extend_from_slice(&(rel_wide.len() as u16).to_le_bytes());
        for u in rel_wide {
            rel_lnk.extend_from_slice(&u.to_le_bytes());
        }
        // Append a truncated trailing ExtraData block header claiming 9999 bytes.
        rel_lnk.extend_from_slice(&9999u32.to_le_bytes());
        assert_eq!(
            parse_lnk_target(&rel_lnk).as_deref(),
            Some(r"..\..\Apps\WeChat\WeChat.exe")
        );

        // Malformed LinkInfoSize < 4 fails cleanly instead of misaligning StringData.
        let mut bad_info = vec![0u8; 0x4C];
        bad_info[0..4].copy_from_slice(&0x4Cu32.to_le_bytes());
        bad_info[0x14..0x18].copy_from_slice(&(1u32 << 1).to_le_bytes());
        bad_info.extend_from_slice(&2u32.to_le_bytes());
        assert_eq!(parse_lnk_target(&bad_info), None);

        // Chinese browser aliases resolve to the right executable candidates.
        assert_eq!(builtin_windows_app("微软浏览器"), Some("msedge.exe"));
        assert_eq!(builtin_windows_app("谷歌浏览器"), Some("chrome.exe"));
        assert_eq!(builtin_windows_app("火狐浏览器"), Some("firefox.exe"));
        assert!(
            running_exe_candidates("谷歌浏览器", None)
                .iter()
                .any(|c| c.eq_ignore_ascii_case("chrome.exe"))
        );
    }
}
