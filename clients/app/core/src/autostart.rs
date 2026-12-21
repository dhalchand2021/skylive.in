//! Launch at login: an XDG autostart entry on Linux, the per-user Run key on
//! Windows. Only the app's own path is written, quoted; nothing is run here.

use std::path::{Path, PathBuf};

pub trait Autostart: Send + Sync {
    fn enable(&self, exe: &Path) -> Result<(), String>;
    fn disable(&self) -> Result<(), String>;
    fn is_enabled(&self) -> bool;
}

/// The Desktop Entry text for `exe`. The Exec value is quoted per the spec
/// (`"`, `` ` ``, `$` and `\` escaped), and a path with a line break is refused.
pub fn desktop_entry(exe: &Path) -> Result<String, String> {
    let p = exe.to_str().ok_or("the app path is not text")?;
    if p.chars().any(|c| c.is_control()) {
        return Err("the app path has control characters".into());
    }
    let mut q = String::from("\"");
    for c in p.chars() {
        if matches!(c, '"' | '`' | '$' | '\\') {
            q.push('\\');
        }
        if c == '%' {
            q.push('%'); // a literal percent is written %%
        }
        q.push(c);
    }
    q.push('"');
    Ok(format!(
        "[Desktop Entry]\nType=Application\nName=Freefall\nComment=Freefall tray app\nExec={q}\nTerminal=false\nX-GNOME-Autostart-enabled=true\n"
    ))
}

/// A `.desktop` file in a folder (the XDG autostart folder on Linux).
pub struct FileAutostart {
    path: PathBuf,
}

impl FileAutostart {
    pub fn new(dir: &Path) -> Self {
        FileAutostart {
            path: dir.join("freefall.desktop"),
        }
    }

    /// `$XDG_CONFIG_HOME/autostart` or `~/.config/autostart`.
    pub fn xdg(get: &dyn Fn(&str) -> Option<String>) -> Option<Self> {
        let base = get("XDG_CONFIG_HOME")
            .filter(|p| p.starts_with('/'))
            .map(PathBuf::from)
            .or_else(|| {
                get("HOME")
                    .filter(|h| h.starts_with('/'))
                    .map(|h| PathBuf::from(h).join(".config"))
            })?;
        Some(Self::new(&base.join("autostart")))
    }
}

impl Autostart for FileAutostart {
    fn enable(&self, exe: &Path) -> Result<(), String> {
        let text = desktop_entry(exe)?;
        crate::settings::write_private(&self.path, text.as_bytes())
    }
    fn disable(&self) -> Result<(), String> {
        match std::fs::remove_file(&self.path) {
            Ok(()) => Ok(()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
            Err(e) => Err(format!("cannot remove the autostart entry: {e}")),
        }
    }
    fn is_enabled(&self) -> bool {
        self.path.is_file()
    }
}

/// Windows: `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, through `reg.exe`.
/// Unverified: never run on Windows.
pub struct RegAutostart;

const RUN_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";

/// The arguments of `reg add` for `exe`: the path in quotes, as one value.
pub fn reg_add_args(exe: &Path) -> Result<Vec<String>, String> {
    let p = exe.to_str().ok_or("the app path is not text")?;
    if p.chars().any(|c| c.is_control() || c == '"') {
        return Err("the app path has characters that cannot be quoted".into());
    }
    Ok(["add", RUN_KEY, "/v", "Freefall", "/t", "REG_SZ", "/d"]
        .iter()
        .map(|s| s.to_string())
        .chain([format!("\"{p}\""), "/f".into()])
        .collect())
}

impl Autostart for RegAutostart {
    fn enable(&self, exe: &Path) -> Result<(), String> {
        let status = std::process::Command::new("reg")
            .args(reg_add_args(exe)?)
            .status()
            .map_err(|e| e.to_string())?;
        if status.success() {
            Ok(())
        } else {
            Err("could not write the Run key".into())
        }
    }
    fn disable(&self) -> Result<(), String> {
        // Deleting a value that is not there fails; that is the state we want.
        let _ = std::process::Command::new("reg")
            .args(["delete", RUN_KEY, "/v", "Freefall", "/f"])
            .status();
        Ok(())
    }
    fn is_enabled(&self) -> bool {
        std::process::Command::new("reg")
            .args(["query", RUN_KEY, "/v", "Freefall"])
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false)
    }
}

/// The platform's autostart, None where there is none (macOS uses the Swift app).
pub fn system_autostart() -> Option<Box<dyn Autostart>> {
    #[cfg(windows)]
    {
        Some(Box::new(RegAutostart))
    }
    #[cfg(target_os = "linux")]
    {
        FileAutostart::xdg(&|k| std::env::var(k).ok()).map(|a| Box::new(a) as Box<dyn Autostart>)
    }
    #[cfg(not(any(windows, target_os = "linux")))]
    {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_entry_quotes_the_path_and_refuses_line_breaks() {
        let t = desktop_entry(Path::new("/opt/Free fall/app$1\"x")).unwrap();
        assert!(t.contains("Exec=\"/opt/Free fall/app\\$1\\\"x\"\n"), "{t}");
        assert!(desktop_entry(Path::new("/opt/a\nExec=evil")).is_err());
    }

    #[test]
    fn enable_and_disable_a_file_entry() {
        let dir = std::env::temp_dir().join(format!("ff-autostart-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let a = FileAutostart::new(&dir.join("autostart"));
        assert!(!a.is_enabled());
        a.enable(Path::new("/usr/bin/freefall-app")).unwrap();
        assert!(a.is_enabled());
        a.enable(Path::new("/usr/bin/freefall-app")).unwrap();
        a.disable().unwrap();
        assert!(!a.is_enabled());
        a.disable().unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_xdg_folder_follows_the_environment() {
        let home = |k: &str| (k == "HOME").then(|| "/home/u".to_string());
        assert_eq!(
            FileAutostart::xdg(&home).unwrap().path,
            PathBuf::from("/home/u/.config/autostart/freefall.desktop")
        );
        let xdg = |k: &str| match k {
            "XDG_CONFIG_HOME" => Some("/cfg".to_string()),
            _ => None,
        };
        assert_eq!(
            FileAutostart::xdg(&xdg).unwrap().path,
            PathBuf::from("/cfg/autostart/freefall.desktop")
        );
        assert!(FileAutostart::xdg(&|_: &str| None).is_none());
    }

    #[test]
    fn the_registry_value_is_the_quoted_path() {
        let a = reg_add_args(Path::new(r"C:\Program Files\Freefall\bin\freefall-app.exe")).unwrap();
        assert_eq!(a[7], r#""C:\Program Files\Freefall\bin\freefall-app.exe""#);
        assert!(reg_add_args(Path::new("C:\\a\"b.exe")).is_err());
    }
}
