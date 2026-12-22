//! `open "name"` on Windows: a plain folder or an app, resolved purely (the
//! file system is injected, so tests need no real apps; the Win32 shell call
//! is `win::desktop`).
//!
//! * Folders: a well-known home folder ("downloads", "desktop", ...) or an
//!   existing plain folder path (a drive path, a UNC share or `~`), with the
//!   path standardized first. Never a file.
//! * Apps: an executable `<name>.exe` on PATH or in the Windows folder
//!   (case-insensitive, the Windows app names: `notepad`, `notepad.exe`).
//!
//! Names are never guessed: anything else is not found, and nothing here
//! launches anything.

use freefall_client_core::backend::OpenKind;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OpenTarget {
    Folder(String),
    App(String),
}

impl OpenTarget {
    pub fn kind(&self) -> OpenKind {
        match self {
            OpenTarget::Folder(_) => OpenKind::Folder,
            OpenTarget::App(_) => OpenKind::App,
        }
    }
    pub fn path(&self) -> &str {
        match self {
            OpenTarget::Folder(p) | OpenTarget::App(p) => p,
        }
    }
}

/// Spoken folder names under the user's profile ("" = the profile itself).
pub const FOLDERS: [(&str, &str); 9] = [
    ("home", ""),
    ("home folder", ""),
    ("desktop", "Desktop"),
    ("documents", "Documents"),
    ("downloads", "Downloads"),
    ("pictures", "Pictures"),
    ("music", "Music"),
    ("videos", "Videos"),
    ("public", "Public"),
];

/// True for an absolute Windows path: `C:\...` or `\\server\share...`
/// (forward slashes count too).
pub fn absolute(path: &str) -> bool {
    let p = path.trim();
    let b = p.as_bytes();
    if b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && matches!(b[2], b'\\' | b'/') {
        return true;
    }
    if let Some(unc) = p.strip_prefix("\\\\") {
        let mut parts = unc.splitn(3, '\\');
        let name = |p: Option<&str>| p.is_some_and(|p| !p.is_empty() && p != "." && p != "..");
        return name(parts.next()) && name(parts.next());
    }
    false
}

/// A path with its `.`/`..` resolved and backslashes: `C:\Users\me\..\me\x`
/// is `C:\Users\me\x`. None when `raw` is not an absolute path or `~`, or a
/// `..` climbs past the root.
fn standardize(raw: &str, home: &str) -> Option<String> {
    let s = raw.trim().replace('/', "\\");
    let (root, rest) = if s == "~" {
        (home.trim_end_matches('\\').to_string(), String::new())
    } else if let Some(rest) = s.strip_prefix("~\\") {
        (home.trim_end_matches('\\').to_string(), rest.to_string())
    } else if let Some(unc) = s.strip_prefix("\\\\") {
        let mut parts = unc.splitn(3, '\\');
        let server = parts.next().filter(|p| !p.is_empty() && *p != "." && *p != "..")?;
        let share = parts.next().filter(|p| !p.is_empty() && *p != "." && *p != "..")?;
        (format!("\\\\{server}\\{share}"), parts.next().unwrap_or("").to_string())
    } else if s.len() >= 3
        && s.as_bytes()[0].is_ascii_alphabetic()
        && s.as_bytes()[1] == b':'
        && s.as_bytes()[2] == b'\\'
    {
        // The drive root without a trailing separator: the parts join it.
        (format!("{}:", s[..1].to_ascii_uppercase()), s[3..].to_string())
    } else {
        return None;
    };
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop()?;
            }
            p => parts.push(p),
        }
    }
    let mut out = root;
    for p in parts {
        out.push('\\');
        out.push_str(p);
    }
    if out.ends_with(':') {
        out.push('\\'); // a drive's root keeps its backslash
    }
    Some(out)
}

/// The app or folder `name` means: a known home folder, an existing plain
/// folder path, or `<name>.exe` listed in one of `dirs`. `is_folder(path)`
/// and `list(dir)` stand in for the file system.
pub fn resolve(
    name: &str,
    home: &str,
    dirs: &[String],
    is_folder: &dyn Fn(&str) -> bool,
    list: &dyn Fn(&str) -> Vec<String>,
) -> Option<OpenTarget> {
    let n = name.trim();
    if n.is_empty() || n.contains('\0') {
        return None;
    }
    let low = n.to_ascii_lowercase();
    if let Some((_, sub)) = FOLDERS.iter().find(|(k, _)| *k == low) {
        let path = if sub.is_empty() {
            home.trim_end_matches('\\').to_string()
        } else {
            format!("{}\\{sub}", home.trim_end_matches('\\'))
        };
        if is_folder(&path) {
            return Some(OpenTarget::Folder(path));
        }
    }
    if absolute(n) || n == "~" || n.starts_with("~\\") || n.starts_with("~/") {
        let path = standardize(n, home)?;
        return is_folder(&path).then_some(OpenTarget::Folder(path));
    }
    // App names have no path separator: a file is opened by its path only.
    if n.contains('/') || n.contains('\\') {
        return None;
    }
    let want = if low.ends_with(".exe") {
        low
    } else {
        format!("{low}.exe")
    };
    for dir in dirs {
        let dir = dir.trim().trim_end_matches('\\');
        if dir.is_empty() || !absolute(dir) {
            continue;
        }
        if let Some(hit) = list(dir).into_iter().find(|f| f.to_ascii_lowercase() == want) {
            return Some(OpenTarget::App(format!("{dir}\\{hit}")));
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    const HOME: &str = r"C:\Users\me";
    const DIRS: [&str; 2] = [r"C:\Windows\System32", r"C:\Program Files\App"];

    fn folders() -> Vec<String> {
        vec![
            r"C:\Users\me".into(),
            r"C:\Users\me\Downloads".into(),
            r"C:\Users\me\Desktop".into(),
            r"C:\Users\me\Documents".into(),
            r"C:\Users\me\Pictures".into(),
            r"C:\Program Files".into(),
        ]
    }

    fn apps(dir: &str) -> Vec<String> {
        match dir {
            r"C:\Windows\System32" => vec!["notepad.exe".into(), "cmd.exe".into(), "NOTES.txt".into()],
            r"C:\Program Files\App" => vec!["Visual Studio Code.exe".into()],
            _ => vec![],
        }
    }

    fn resolve(name: &str) -> Option<OpenTarget> {
        let folders = folders();
        resolve_with(name, &folders)
    }

    fn resolve_with(name: &str, folders: &[String]) -> Option<OpenTarget> {
        let dirs: Vec<String> = DIRS.iter().map(|d| d.to_string()).collect();
        super::resolve(name, HOME, &dirs, &|p| folders.iter().any(|f| f == p), &apps)
    }

    #[test]
    fn resolves_folders_and_apps() {
        let f = |p: &str| Some(OpenTarget::Folder(p.into()));
        assert_eq!(resolve("downloads"), f(r"C:\Users\me\Downloads"));
        assert_eq!(resolve("Desktop"), f(r"C:\Users\me\Desktop"));
        assert_eq!(resolve("home"), f(r"C:\Users\me"));
        assert_eq!(resolve("home folder"), f(r"C:\Users\me"));
        assert_eq!(resolve(r"~\Documents"), f(r"C:\Users\me\Documents"));
        assert_eq!(resolve("~"), f(r"C:\Users\me"));
        assert_eq!(resolve(r"c:/Users/me/../me/Downloads"), f(r"C:\Users\me\Downloads"));
        assert_eq!(
            resolve("notepad"),
            Some(OpenTarget::App(r"C:\Windows\System32\notepad.exe".into()))
        );
        assert_eq!(
            resolve("NOTEPAD.EXE"),
            Some(OpenTarget::App(r"C:\Windows\System32\notepad.exe".into()))
        );
        assert_eq!(
            resolve("visual studio code"),
            Some(OpenTarget::App(r"C:\Program Files\App\Visual Studio Code.exe".into()))
        );
        // Never Notes.txt: only an executable named <name>.exe.
        assert_eq!(resolve("notes"), None);
    }

    #[test]
    fn refuses_files_missing_things_and_traversal() {
        assert_eq!(resolve("Nonexistent"), None);
        assert_eq!(resolve(""), None);
        assert_eq!(resolve(r"C:\Users\me\notes.txt"), None, "only plain folders");
        assert_eq!(resolve(r"C:\Users\me\..\..\..\etc"), None, "not a known folder");
        // Standardized first: a folder via .. still resolves; climbing above
        // home is refused.
        assert_eq!(
            resolve(r"~\Downloads\..\Desktop"),
            Some(OpenTarget::Folder(r"C:\Users\me\Desktop".into()))
        );
        assert_eq!(resolve(r"~\..\..\Users\me\Desktop"), None, "never climbs above home");
        assert_eq!(resolve(r"C:\"), None, "a drive root is not in the fixture");
        assert_eq!(resolve("~someone"), None);
        assert_eq!(
            resolve(r"Windows\System32\notepad"),
            None,
            "app names have no separator"
        );
        assert_eq!(resolve(r"\\server\share\folder"), None, "not in the fixture");
        assert_eq!(resolve(r"C:\Users\me\Downloads\..\..\.."), None, "past the root");
    }

    #[test]
    fn standardizes_windows_and_unc_paths() {
        assert_eq!(standardize(r"c:\a\b\..\c\.", HOME), Some(r"C:\a\c".into()));
        assert_eq!(standardize(r"\\srv\share\a\..\b", HOME), Some(r"\\srv\share\b".into()));
        assert_eq!(standardize(r"~\Desktop", HOME), Some(r"C:\Users\me\Desktop".into()));
        assert_eq!(standardize("relative\\path", HOME), None);
        assert_eq!(standardize(r"C:relative", HOME), None);
        assert_eq!(standardize(r"\\srv\share\..", HOME), None);
        assert_eq!(standardize(r"\\srv\..\b", HOME), None);
        assert!(absolute(r"c:\x") && absolute(r"\\srv\share") && absolute("D:/x"));
        assert!(!absolute("notepad") && !absolute(r"\rooted") && !absolute(r"\\srv"));
    }
}
