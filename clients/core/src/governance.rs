//! Windows client policy. No model-supplied risk labels are trusted.
use crate::lines::Line;
use serde_json::Value;
use std::time::Duration;

#[derive(Debug, PartialEq, Eq)]
pub enum Decision {
    Allow,
    Confirm,
    Manual,
    Deny,
}

pub struct Policy(Value);

pub fn retry_key(line: &Line) -> Result<String, String> {
    match line {
        Line::Scroll { x, y, dx, dy } => Ok(format!("scroll:{x}:{y}:{dx}:{dy}")),
        Line::FocusElement { n } => Ok(format!("focus:{n}")),
        _ => Err("Windows action has no trusted classification".into()),
    }
}

pub fn trusted_image(name: &str, image: &str) -> bool {
    let path = image.to_ascii_lowercase();
    let n = name.to_ascii_lowercase();
    let n = n.strip_suffix(".exe").unwrap_or(&n);
    if n == "notepad" && path == r"c:\windows\system32\notepad.exe" {
        return true;
    }
    let Some(relative) = path.strip_prefix(r"c:\program files\windowsapps\") else {
        return false;
    };
    let Some((package, file)) = relative.split_once(char::from(92)) else {
        return false;
    };
    if !package.ends_with("_8wekyb3d8bbwe") {
        return false;
    }
    match n {
        "notepad" => {
            package.starts_with("microsoft.windowsnotepad_") && file == r"notepad\notepad.exe"
        }
        "calculatorapp" | "calculator" => {
            package.starts_with("microsoft.windowscalculator_")
                && matches!(file, "calculatorapp.exe" | "calculator.exe")
        }
        _ => false,
    }
}

impl Policy {
    pub fn load() -> Result<Self, String> {
        let v: Value = serde_json::from_str(include_str!("../security_policy.yaml"))
            .map_err(|_| "invalid Windows policy")?;
        if v["default_policy"] != "deny"
            || v["administrator_access"] != false
            || v["privacy"]["capture"] != "selected_application"
            || v["privacy"]["store_screenshots"] != false
            || v["privacy"]["store_prompts"] != false
        {
            return Err("unsafe Windows policy".into());
        }
        for (key, cap) in [
            ("max_steps", 30),
            ("max_retries", 3),
            ("timeout_seconds", 120),
        ] {
            if !v["limits"][key].as_u64().is_some_and(|n| n > 0 && n <= cap) {
                return Err("invalid execution limit".into());
            }
        }
        Ok(Self(v))
    }

    fn has(&self, table: &str, group: &str, key: &str) -> bool {
        self.0[table][group]
            .as_array()
            .is_some_and(|a| a.iter().any(|v| v == key))
    }

    pub fn app(&self, name: &str) -> Decision {
        let lower = name.to_ascii_lowercase();
        let key = lower.strip_suffix(".exe").unwrap_or(&lower);
        if self.has("apps", "block", key) {
            Decision::Deny
        } else if self.has("apps", "ask", key) {
            Decision::Confirm
        } else if self.has("apps", "allow", key) {
            Decision::Allow
        } else {
            Decision::Deny
        }
    }

    pub fn action(&self, key: &str) -> Decision {
        if self.has("actions", "block", key) {
            Decision::Deny
        } else if self.has("actions", "manual", key) {
            Decision::Manual
        } else if self.has("actions", "confirm", key) {
            Decision::Confirm
        } else if self.has("actions", "allow", key) {
            Decision::Allow
        } else {
            Decision::Deny
        }
    }

    pub fn timeout(&self) -> u64 {
        self.0["limits"]["timeout_seconds"].as_u64().unwrap_or(0)
    }

    pub fn check(
        &self,
        app: &str,
        line: &Line,
        elapsed: Duration,
        steps: u64,
        failures: u64,
    ) -> Result<(), String> {
        if elapsed.as_secs() >= self.timeout()
            || steps >= self.0["limits"]["max_steps"].as_u64().unwrap_or(0)
            || failures > self.0["limits"]["max_retries"].as_u64().unwrap_or(0)
        {
            return Err("Windows execution budget exhausted".into());
        }
        let action = match line {
            Line::Scroll { .. } => "scroll",
            Line::FocusElement { .. } => "focus_element",
            _ => return Err("Windows action has no trusted classification".into()),
        };
        if self.app(app) != Decision::Allow || self.action(action) != Decision::Allow {
            return Err("Windows policy denied input".into());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trusted_paths() {
        assert!(trusted_image("NOTEPAD", r"C:\Windows\System32\notepad.exe"));
        assert!(!trusted_image("notepad", r"C:\Users\test\notepad.exe"));
        assert!(!trusted_image(
            "calculator",
            r"C:\Windows\System32\notepad.exe"
        ));
    }

    #[test]
    fn permissions() {
        let p = Policy::load().unwrap();
        assert_eq!(p.app("Notepad.EXE"), Decision::Allow);
        assert_eq!(p.app("chrome"), Decision::Confirm);
        for app in [
            "pwsh",
            "powershell.exe",
            "cmd",
            "unknown",
            "C:/temp/notepad.exe",
        ] {
            assert_eq!(p.app(app), Decision::Deny);
        }
        assert_eq!(p.action("send_email"), Decision::Confirm);
        assert_eq!(p.action("enter_password"), Decision::Manual);
        assert_eq!(p.action("enter_otp"), Decision::Manual);
        assert_eq!(p.action("authorize_payment"), Decision::Manual);
        assert_eq!(p.action("modify_registry"), Decision::Deny);
        assert_eq!(p.action("unknown"), Decision::Deny);
    }

    #[test]
    fn budget_and_unclassified_input() {
        let p = Policy::load().unwrap();
        let line = Line::FocusElement { n: 1 };
        for (seconds, steps, failures) in [(120, 0, 0), (0, 30, 0), (0, 0, 4)] {
            assert!(
                p.check(
                    "notepad",
                    &line,
                    Duration::from_secs(seconds),
                    steps,
                    failures
                )
                .is_err()
            );
        }
        assert!(p.check("notepad", &line, Duration::ZERO, 29, 3).is_ok());
        let raw = Line::Type {
            text: "secret".into(),
        };
        assert!(p.check("notepad", &raw, Duration::ZERO, 0, 0).is_err());
    }
}
