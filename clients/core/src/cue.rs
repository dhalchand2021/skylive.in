//! OS-neutral target-cue state machine and sink seam.
//!
//! The brain reports where a command will act on `computer.safety.started`
//! (`target` + `frame_seq`) and withdraws that preview on
//! `computer.safety.finished` (`withdrawn: true` or `outcome: block`). Clients
//! with an overlay plug a [`CueSink`] into [`crate::Client::set_cue`] or
//! [`crate::runner::RunHooks`]; headless runs and tests keep [`NoopCue`].

use std::cell::RefCell;
use std::rc::Rc;

use crate::lines::Line;
use crate::plan::Mapping;
use crate::protocol::{AxElement, ConfirmRequest, Mode, SafetyEvent, SafetyOutcome, Target, WireCommand};

/// Visual phase of the on-screen target cue.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CueKind {
    /// Safety gate is checking a line, or dry-run is showing where it would act.
    Preview,
    /// A command has been accepted and is acting at the target point.
    Acting,
    /// The brain asked the user to confirm this action.
    Confirm,
}

/// Current target-cue state handed to a [`CueSink`].
#[derive(Debug, Clone, PartialEq, Default)]
pub enum CueState {
    #[default]
    Hidden,
    Shown {
        cmd_id: String,
        kind: CueKind,
        /// Global coordinates (the space returned by [`Mapping::to_global`]).
        point: [f64; 2],
        display: Option<u32>,
    },
}

/// Destination for target-cue state transitions (e.g., an OS overlay window).
pub trait CueSink {
    fn apply(&mut self, state: &CueState);
}

/// Headless default: ignores cue updates.
pub struct NoopCue;

impl CueSink for NoopCue {
    fn apply(&mut self, _: &CueState) {}
}

/// Offline test fake that records every distinct [`CueState`] transition.
#[derive(Clone, Default)]
pub struct RecordingCue {
    states: Rc<RefCell<Vec<CueState>>>,
}

impl RecordingCue {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn states(&self) -> Vec<CueState> {
        self.states.borrow().clone()
    }
}

impl CueSink for RecordingCue {
    fn apply(&mut self, state: &CueState) {
        self.states.borrow_mut().push(state.clone());
    }
}

/// Map a frame-pixel [`Target`] to global coordinates using `mapping`.
/// Rejects non-finite or out-of-bounds coordinates.
pub fn map_target(target: Target, mapping: Mapping) -> Option<[f64; 2]> {
    if !target.x.is_finite() || !target.y.is_finite() {
        return None;
    }
    let [w, h] = mapping.frame;
    if w == 0 || h == 0 || target.x < 0.0 || target.y < 0.0 || target.x >= w as f64 || target.y >= h as f64 {
        return None;
    }
    let sx = mapping.region[2] / w as f64;
    let sy = mapping.region[3] / h as f64;
    let gx = mapping.region[0] + (target.x + 0.5).min(w as f64) * sx;
    let gy = mapping.region[1] + (target.y + 0.5).min(h as f64) * sy;
    if gx.is_finite() && gy.is_finite() {
        Some([gx, gy])
    } else {
        None
    }
}

fn line_pixel_target(line: &Line) -> Option<(i64, i64)> {
    match *line {
        Line::Move { x, y } | Line::Click { x, y, .. } | Line::Double { x, y } | Line::Scroll { x, y, .. } => {
            Some((x, y))
        }
        Line::Drag { x1, y1, .. } => Some((x1, y1)),
        _ => None,
    }
}

/// Tracks the active target cue from brain safety/command events and emits
/// only distinct state changes to its [`CueSink`].
pub struct CueTracker {
    state: CueState,
    sink: Box<dyn CueSink>,
}

impl Default for CueTracker {
    fn default() -> Self {
        Self::new(Box::new(NoopCue))
    }
}

impl CueTracker {
    pub fn new(sink: Box<dyn CueSink>) -> Self {
        CueTracker {
            state: CueState::Hidden,
            sink,
        }
    }

    pub fn state(&self) -> &CueState {
        &self.state
    }

    pub fn set_sink(&mut self, mut sink: Box<dyn CueSink>) {
        if self.state != CueState::Hidden {
            sink.apply(&self.state);
        }
        self.sink = sink;
    }

    fn set(&mut self, next: CueState) {
        if next != self.state {
            self.state = next;
            self.sink.apply(&self.state);
        }
    }

    /// Hide the cue immediately (Esc twice, takeover, task end, or drop).
    pub fn clear(&mut self) {
        self.set(CueState::Hidden);
    }

    /// Handle `computer.safety.started`: show a preview marker when `target`
    /// and `frame_seq` map cleanly to a known frame.
    pub fn safety_started(&mut self, ev: &SafetyEvent, mapping: impl Fn(u32) -> Option<Mapping>) {
        let (Some(target), Some(seq)) = (ev.target, ev.frame_seq) else {
            return;
        };
        let Some(m) = mapping(seq) else {
            return;
        };
        let Some(point) = map_target(target, m) else {
            return;
        };
        self.set(CueState::Shown {
            cmd_id: ev.cmd_id.clone(),
            kind: CueKind::Preview,
            point,
            display: target.display,
        });
    }

    /// Handle `computer.safety.finished`: hide on withdrawal or block; switch
    /// to confirmation state when the gate asks the user.
    pub fn safety_finished(&mut self, ev: &SafetyEvent) {
        let CueState::Shown {
            cmd_id, point, display, ..
        } = &self.state
        else {
            return;
        };
        if cmd_id != &ev.cmd_id {
            return;
        }
        if ev.withdrawn == Some(true) || ev.outcome == Some(SafetyOutcome::Block) {
            self.set(CueState::Hidden);
        } else if ev.outcome == Some(SafetyOutcome::Confirm) {
            self.set(CueState::Shown {
                cmd_id: cmd_id.clone(),
                kind: CueKind::Confirm,
                point: *point,
                display: *display,
            });
        }
    }

    /// Handle `confirm.request`: mark an active cue for the same command as
    /// waiting for confirmation.
    pub fn confirm_request(&mut self, req: &ConfirmRequest) {
        let CueState::Shown {
            cmd_id, point, display, ..
        } = &self.state
        else {
            return;
        };
        if req.cmd_id.as_deref() == Some(cmd_id.as_str()) {
            self.set(CueState::Shown {
                cmd_id: cmd_id.clone(),
                kind: CueKind::Confirm,
                point: *point,
                display: *display,
            });
        }
    }

    /// Update the cue as a command begins running. Dry-run stays in
    /// [`CueKind::Preview`]; Background and Drive transition to
    /// [`CueKind::Acting`]; Guide never shows an acting cue.
    pub fn command_started(
        &mut self,
        cmd: &WireCommand,
        line: &Line,
        mode: Mode,
        mapping: impl Fn(u32) -> Option<Mapping>,
        element: impl Fn(&str, u32) -> Option<(AxElement, Mapping)>,
    ) {
        if !line.posts_input() || mode == Mode::Guide {
            return;
        }
        let kind = match mode {
            Mode::DryRun => CueKind::Preview,
            Mode::Background | Mode::Drive => CueKind::Acting,
            Mode::Guide => return,
        };
        let resolved = cmd
            .target
            .and_then(|t| {
                cmd.frame_seq
                    .or(cmd.seq)
                    .and_then(&mapping)
                    .and_then(|m| map_target(t, m))
                    .map(|p| (p, t.display))
            })
            .or_else(|| match &self.state {
                CueState::Shown {
                    cmd_id, point, display, ..
                } if cmd_id == &cmd.cmd_id => Some((*point, *display)),
                _ => None,
            })
            .or_else(|| {
                let (px, py) = line_pixel_target(line)?;
                let m = cmd.frame_seq.or(cmd.seq).and_then(&mapping)?;
                let (gx, gy) = m.to_global(px, py).ok()?;
                Some(([gx, gy], None))
            })
            .or_else(|| {
                let r = cmd.element.as_ref()?;
                let (el, m) = element(&r.table, r.n)?;
                let t = Target {
                    x: (el.x + el.w / 2) as f64,
                    y: (el.y + el.h / 2) as f64,
                    display: None,
                };
                Some((map_target(t, m)?, None))
            });
        if let Some((point, display)) = resolved {
            self.set(CueState::Shown {
                cmd_id: cmd.cmd_id.clone(),
                kind,
                point,
                display,
            });
        }
    }

    /// Hide the cue if the command that owns it failed or was refused.
    pub fn command_finished(&mut self, cmd_id: &str, ok: bool) {
        if !ok && matches!(&self.state, CueState::Shown { cmd_id: active, .. } if active == cmd_id) {
            self.set(CueState::Hidden);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::parse;

    const MAP: Mapping = Mapping {
        region: [100.0, 200.0, 1280.0, 720.0],
        frame: [640, 360],
    };

    fn lookup(seq: u32) -> Option<Mapping> {
        (seq == 1).then_some(MAP)
    }

    #[test]
    fn safety_started_maps_target_and_withdrawn_hides_it() {
        let rec = RecordingCue::new();
        let mut tracker = CueTracker::new(Box::new(rec.clone()));
        tracker.safety_started(
            &SafetyEvent {
                cmd_id: "c1".into(),
                risk: None,
                outcome: None,
                reason: None,
                target: Some(Target {
                    x: 100.0,
                    y: 50.0,
                    display: Some(1),
                }),
                frame_seq: Some(1),
                withdrawn: None,
            },
            lookup,
        );
        assert_eq!(
            tracker.state(),
            &CueState::Shown {
                cmd_id: "c1".into(),
                kind: CueKind::Preview,
                // region.x + (100 + 0.5) * (1280 / 640) = 301.0
                // region.y + (50 + 0.5) * (720 / 360) = 301.0
                point: [301.0, 301.0],
                display: Some(1),
            }
        );

        // An unrelated command withdrawal must not hide c1.
        tracker.safety_finished(&SafetyEvent {
            cmd_id: "other".into(),
            risk: None,
            outcome: None,
            reason: None,
            target: None,
            frame_seq: None,
            withdrawn: Some(true),
        });
        assert!(matches!(tracker.state(), CueState::Shown { cmd_id, .. } if cmd_id == "c1"));

        // Withdrawing c1 hides it.
        tracker.safety_finished(&SafetyEvent {
            cmd_id: "c1".into(),
            risk: None,
            outcome: None,
            reason: None,
            target: None,
            frame_seq: None,
            withdrawn: Some(true),
        });
        assert_eq!(tracker.state(), &CueState::Hidden);
        assert_eq!(rec.states().len(), 2);
    }

    #[test]
    fn confirm_and_acting_transitions_deduplicate_and_clear() {
        let rec = RecordingCue::new();
        let mut tracker = CueTracker::new(Box::new(rec.clone()));
        tracker.safety_started(
            &SafetyEvent {
                cmd_id: "c2".into(),
                risk: None,
                outcome: None,
                reason: None,
                target: Some(Target {
                    x: 10.0,
                    y: 20.0,
                    display: Some(1),
                }),
                frame_seq: Some(1),
                withdrawn: None,
            },
            lookup,
        );
        tracker.safety_finished(&SafetyEvent {
            cmd_id: "c2".into(),
            risk: Some(0.8),
            outcome: Some(SafetyOutcome::Confirm),
            reason: Some("send".into()),
            target: None,
            frame_seq: None,
            withdrawn: None,
        });
        // ConfirmRequest for the same cmd_id is already Confirm: no duplicate emission.
        tracker.confirm_request(&ConfirmRequest {
            confirm_id: "cf1".into(),
            cmd_id: Some("c2".into()),
            summary: "click".into(),
            countdown_s: 30.0,
        });
        let cmd = WireCommand {
            cmd_id: "c2".into(),
            line: "click 10 20".into(),
            seq: None,
            frame_seq: Some(1),
            mode: None,
            target: None,
            element: None,
        };
        let line = parse(&cmd.line).unwrap();
        tracker.command_started(&cmd, &line, Mode::Background, lookup, |_, _| None);
        tracker.clear();

        let kinds: Vec<Option<CueKind>> = rec
            .states()
            .iter()
            .map(|s| match s {
                CueState::Hidden => None,
                CueState::Shown { kind, .. } => Some(*kind),
            })
            .collect();
        assert_eq!(
            kinds,
            vec![
                Some(CueKind::Preview),
                Some(CueKind::Confirm),
                Some(CueKind::Acting),
                None
            ]
        );
    }

    #[test]
    fn unknown_frame_and_out_of_bounds_targets_are_ignored() {
        let rec = RecordingCue::new();
        let mut tracker = CueTracker::new(Box::new(rec.clone()));
        for (seq, x, y) in [(99, 10.0, 10.0), (1, -1.0, 10.0), (1, 640.0, 10.0), (1, f64::NAN, 10.0)] {
            tracker.safety_started(
                &SafetyEvent {
                    cmd_id: "bad".into(),
                    risk: None,
                    outcome: None,
                    reason: None,
                    target: Some(Target { x, y, display: None }),
                    frame_seq: Some(seq),
                    withdrawn: None,
                },
                lookup,
            );
        }
        assert_eq!(tracker.state(), &CueState::Hidden);
        assert!(rec.states().is_empty());
    }

    #[test]
    fn negative_monitor_origin_maps_cleanly() {
        let left_monitor = Mapping {
            region: [-1920.0, 0.0, 1920.0, 1080.0],
            frame: [1920, 1080],
        };
        let pt = map_target(
            Target {
                x: 100.0,
                y: 200.0,
                display: Some(2),
            },
            left_monitor,
        )
        .unwrap();
        assert_eq!(pt, [-1819.5, 200.5]);
    }
}
