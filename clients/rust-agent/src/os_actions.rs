//! Resolution-independent monitor discovery, instant OS-native fast-path commands (< 5ms,
//! zero LLM roundtrip), and lightweight compositor window context (Linux counterpart to macOS AX.swift).

use crate::uinput::VirtualMouse;
use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::process::{Command as Proc, Stdio};
use std::time::Duration;

#[derive(Clone, Debug)]
#[allow(dead_code)]
pub struct MonitorGeometry {
    pub x: i32,
    pub y: i32,
    pub logical_w: i32,
    pub logical_h: i32,
}

impl Default for MonitorGeometry {
    fn default() -> Self {
        Self {
            x: 0,
            y: 0,
            logical_w: 1920,
            logical_h: 1080,
        }
    }
}

pub fn hypr_socket_path() -> Option<String> {
    let sig = std::env::var("HYPRLAND_INSTANCE_SIGNATURE").ok()?;
    let xdg = std::env::var("XDG_RUNTIME_DIR").ok()?;
    Some(format!("{xdg}/hypr/{sig}/.socket.sock"))
}

pub fn hypr_ipc(cmd: &str) -> Option<String> {
    let path = hypr_socket_path()?;
    let mut s = UnixStream::connect(path).ok()?;
    s.set_read_timeout(Some(Duration::from_millis(50))).ok();
    s.write_all(cmd.as_bytes()).ok()?;
    let mut out = String::new();
    s.read_to_string(&mut out).ok()?;
    Some(out)
}

/// Resolution-independent focused monitor geometry (works on 1080p, 1440p, 4K, 5K, 5K2K, multi-monitor).
pub fn query_focused_monitor() -> MonitorGeometry {
    if let Some(raw) = hypr_ipc("j/monitors") {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(m) = v.as_array().and_then(|arr| {
                arr.iter()
                    .find(|m| m["focused"].as_bool() == Some(true))
                    .or_else(|| arr.first())
            }) {
                let w = m["width"].as_f64().unwrap_or(1920.0);
                let h = m["height"].as_f64().unwrap_or(1080.0);
                let sc = m["scale"].as_f64().unwrap_or(1.0);
                let x = m["x"].as_i64().unwrap_or(0) as i32;
                let y = m["y"].as_i64().unwrap_or(0) as i32;
                if sc > 0.0 {
                    return MonitorGeometry {
                        x,
                        y,
                        logical_w: (w / sc).round() as i32,
                        logical_h: (h / sc).round() as i32,
                    };
                }
            }
        }
    }
    MonitorGeometry::default()
}

/// Instant OS-native commands that bypass the Vision LLM completely (< 5 ms),
/// matching macOS Freefall's instant commands + Hyprland native window control.
pub fn try_instant_command(
    text: &str,
    allow_live: bool,
    vmouse: &mut Option<VirtualMouse>,
) -> Option<(String, String)> {
    let t = text.trim().to_ascii_lowercase();
    let orig = text.trim();

    if t == "scroll down" || orig == "下にスクロール" || orig == "下スクロール" {
        if allow_live {
            if let Some(m) = vmouse.as_mut() {
                let _ = m.scroll(-4);
            }
        }
        return Some(("scroll down 4".into(), "下にスクロールしました".into()));
    }
    if t == "scroll up" || orig == "上にスクロール" || orig == "上スクロール" {
        if allow_live {
            if let Some(m) = vmouse.as_mut() {
                let _ = m.scroll(4);
            }
        }
        return Some(("scroll up 4".into(), "上にスクロールしました".into()));
    }
    if t == "fullscreen" || orig == "フルスクリーン" || orig == "全画面" {
        if allow_live {
            let _ = hypr_ipc("dispatch fullscreen 1");
        }
        return Some(("hypr fullscreen".into(), "フルスクリーンを切り替えました".into()));
    }
    if t == "toggle float" || orig == "フローティング" {
        if allow_live {
            let _ = hypr_ipc("dispatch togglefloating");
        }
        return Some(("hypr togglefloating".into(), "フローティングを切り替えました".into()));
    }
    // Workspace switch: "workspace 2" / "ワークスペース2"
    if let Some(rest) = t
        .strip_prefix("workspace ")
        .or_else(|| orig.strip_prefix("ワークスペース"))
    {
        if let Ok(n) = rest.trim().parse::<u8>() {
            if (1..=10).contains(&n) {
                if allow_live {
                    let _ = hypr_ipc(&format!("dispatch workspace {n}"));
                }
                return Some((format!("hypr workspace {n}"), format!("ワークスペース {n} へ移動")));
            }
        }
    }
    None
}

/// Execute a key chord via `wtype` (e.g., `ctrl+c`, `alt+tab`, `enter`).
pub fn execute_key_chord(chord: &str) -> bool {
    let lower = chord.trim().to_ascii_lowercase();
    let parts: Vec<&str> = lower.split('+').map(|s| s.trim()).filter(|s| !s.is_empty()).collect();
    if parts.is_empty() {
        return false;
    }
    let mut args: Vec<String> = Vec::new();
    let (mods, key) = parts.split_at(parts.len() - 1);
    for m in mods {
        let mapped = match *m {
            "ctrl" | "control" => "ctrl",
            "alt" | "option" => "alt",
            "shift" => "shift",
            "super" | "cmd" | "meta" | "win" => "logo",
            other => other,
        };
        args.push("-M".into());
        args.push(mapped.into());
    }
    let k = match key[0] {
        "enter" | "return" => "Return",
        "esc" | "escape" => "Escape",
        "tab" => "Tab",
        "space" => "space",
        "backspace" => "BackSpace",
        other => other,
    };
    args.push("-k".into());
    args.push(k.into());
    for m in mods.iter().rev() {
        let mapped = match *m {
            "ctrl" | "control" => "ctrl",
            "alt" | "option" => "alt",
            "shift" => "shift",
            "super" | "cmd" | "meta" | "win" => "logo",
            other => other,
        };
        args.push("-m".into());
        args.push(mapped.into());
    }
    Proc::new("wtype")
        .args(&args)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

/// Structured multi-window context for the active workspace (works on any monitor resolution).
pub fn query_rich_window_context() -> String {
    let mut out = Vec::new();
    let mut active_ws: Option<i64> = None;
    if let Some(raw) = hypr_ipc("j/activewindow") {
        if let Ok(w) = serde_json::from_str::<serde_json::Value>(&raw) {
            let cls = w["class"].as_str().unwrap_or("");
            let title: String = w["title"].as_str().unwrap_or("").chars().take(50).collect();
            active_ws = w["workspace"]["id"].as_i64();
            if !cls.is_empty() || !title.is_empty() {
                let x = w["at"][0].as_i64().unwrap_or(0);
                let y = w["at"][1].as_i64().unwrap_or(0);
                let ww = w["size"][0].as_i64().unwrap_or(0);
                let hh = w["size"][1].as_i64().unwrap_or(0);
                out.push(format!("Active: {cls} \"{title}\" [{x},{y} {ww}x{hh}]"));
            }
        }
    }
    if let (Some(ws), Some(raw)) = (active_ws, hypr_ipc("j/clients")) {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(arr) = v.as_array() {
                let mut others = Vec::new();
                for c in arr {
                    if c["workspace"]["id"].as_i64() == Some(ws) && c["mapped"].as_bool() == Some(true) {
                        let cls = c["class"].as_str().unwrap_or("");
                        let x = c["at"][0].as_i64().unwrap_or(0);
                        let y = c["at"][1].as_i64().unwrap_or(0);
                        let ww = c["size"][0].as_i64().unwrap_or(0);
                        let hh = c["size"][1].as_i64().unwrap_or(0);
                        if !cls.is_empty() {
                            others.push(format!("{cls}[{x},{y} {ww}x{hh}]"));
                        }
                    }
                    if others.len() >= 6 {
                        break;
                    }
                }
                if !others.is_empty() {
                    out.push(format!("Visible: {}", others.join(", ")));
                }
            }
        }
    }
    out.join(" | ")
}
