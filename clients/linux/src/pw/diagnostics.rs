//! Local startup diagnostics only. Never log pixels, portal handles, raw
//! environment values or device paths. No I/O on the PipeWire thread.
use std::sync::{Arc, Mutex};
use std::time::Duration;

use pipewire::spa::buffer::DataType;

#[derive(Clone, Copy)]
struct Observation {
    buffer: &'static str,
    stage: &'static str,
}

#[derive(Clone, Default)]
pub(super) struct Diagnostics(Option<Arc<Mutex<Observation>>>);

impl Diagnostics {
    pub(super) fn new(setting: Option<&str>) -> Self {
        Self((setting == Some("1")).then(|| {
            Arc::new(Mutex::new(Observation {
                buffer: "none",
                stage: "starting",
            }))
        }))
    }

    pub(super) fn note(&self, kind: Option<DataType>, stage: &'static str) {
        let Some(state) = &self.0 else { return };
        if let Ok(mut last) = state.try_lock() {
            let buffer = match kind {
                Some(DataType::MemFd) => "MemFd",
                Some(DataType::MemPtr) => "MemPtr",
                Some(DataType::DmaBuf) => "DmaBuf",
                Some(_) => "other",
                None => "none",
            };
            *last = Observation { buffer, stage };
        }
    }

    fn summary(&self, ready: bool, elapsed: Duration) -> Option<String> {
        let last = *self.0.as_ref()?.lock().ok()?;
        let result = if ready { "ready" } else { "failed" };
        Some(format!(
            "pipewire: first_frame={result} elapsed_ms={} buffer={} stage={}",
            elapsed.as_millis(),
            last.buffer,
            last.stage
        ))
    }

    pub(super) fn report(&self, ready: bool, elapsed: Duration) {
        if let Some(line) = self.summary(ready, elapsed) {
            use std::io::Write;
            let desktop = std::env::var("XDG_CURRENT_DESKTOP").unwrap_or_default();
            let _ = writeln!(
                std::io::stderr(),
                "{line} portal=ScreenCast desktop={} drm_drivers={}",
                desktop_hint(&desktop),
                drm_drivers()
            );
        }
    }
}

// These are hints, not a claim about which GPU produced a frame.
fn desktop_hint(value: &str) -> &'static str {
    ["Hyprland", "GNOME", "KDE", "sway", "niri", "COSMIC"]
        .into_iter()
        .find(|name| value.split(':').any(|part| part.eq_ignore_ascii_case(name)))
        .unwrap_or("unknown")
}

fn drm_drivers() -> String {
    let mut names = std::collections::BTreeSet::new();
    let Ok(nodes) = std::fs::read_dir("/sys/class/drm") else {
        return "unknown".into();
    };
    for node in nodes.flatten() {
        if !node.file_name().as_encoded_bytes().starts_with(b"renderD") {
            continue;
        }
        let Ok(path) = std::fs::read_link(node.path().join("device/driver")) else {
            continue;
        };
        if let Some(name) = ["amdgpu", "i915", "xe", "nouveau", "nvidia", "virtio_gpu"]
            .into_iter()
            .find(|name| path.ends_with(name))
        {
            names.insert(name);
        }
    }
    if names.is_empty() {
        return "unknown".into();
    }
    names.into_iter().collect::<Vec<_>>().join(",")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn desktop_hint_does_not_echo_arbitrary_text() {
        assert_eq!(desktop_hint("custom:hyprland"), "Hyprland");
        assert_eq!(desktop_hint("GNOME\nsecret"), "unknown");
    }

    #[test]
    fn before_a_buffer_arrives() {
        let d = Diagnostics::new(Some("1"));
        d.note(None, "negotiating");
        assert_eq!(
            d.summary(false, Duration::ZERO).unwrap(),
            "pipewire: first_frame=failed elapsed_ms=0 buffer=none stage=negotiating"
        );
    }

    #[test]
    fn diagnostics_require_explicit_opt_in() {
        for setting in [None, Some(""), Some("0"), Some("true")] {
            let d = Diagnostics::new(setting);
            d.note(Some(DataType::MemFd), "copied");
            assert_eq!(d.summary(true, Duration::ZERO), None);
        }
    }

    #[test]
    fn report_the_usable_buffer_not_an_earlier_rejection() {
        let d = Diagnostics::new(Some("1"));
        let worker = d.clone();
        worker.note(Some(DataType::DmaBuf), "read-failed");
        assert_eq!(
            d.summary(false, Duration::from_secs(5)).unwrap(),
            "pipewire: first_frame=failed elapsed_ms=5000 buffer=DmaBuf stage=read-failed"
        );
        worker.note(Some(DataType::MemFd), "copied");
        assert_eq!(
            d.summary(true, Duration::from_millis(17)).unwrap(),
            "pipewire: first_frame=ready elapsed_ms=17 buffer=MemFd stage=copied"
        );
    }
}
