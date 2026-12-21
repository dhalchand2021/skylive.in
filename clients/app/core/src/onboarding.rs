//! The first-run flow as a pure state machine, so its gates are tested. Ported
//! from `app/Sources/FreefallCore/Onboarding.swift`: Agent, What is sent,
//! Permissions, Voice, Practice, then a closing Done page.
//!
//! Two pages are gates that Skip never passes:
//! - `Share`: the disclosure (what is sent, and to whom). Nothing moves past it
//!   until the consent covers every company that would receive data.
//! - `Permissions`: what this OS needs (see `permissions`). Continue works
//!   without a grant: each can be fixed later. When everything is already in
//!   order the page is passed over (counted as shown).
//!
//! Anything that may send (the practice dry run) comes after both and needs
//! the consent at that moment.

use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Step {
    Agent,
    Share,
    Permissions,
    Voice,
    Practice,
    Done,
}

pub const STEPS: [Step; 6] = [
    Step::Agent,
    Step::Share,
    Step::Permissions,
    Step::Voice,
    Step::Practice,
    Step::Done,
];

impl Step {
    pub fn key(self) -> &'static str {
        match self {
            Step::Agent => "agent",
            Step::Share => "share",
            Step::Permissions => "permissions",
            Step::Voice => "voice",
            Step::Practice => "practice",
            Step::Done => "done",
        }
    }

    pub fn from_key(k: &str) -> Option<Step> {
        STEPS.into_iter().find(|s| s.key() == k)
    }

    pub fn is_gate(self) -> bool {
        matches!(self, Step::Share | Step::Permissions)
    }

    fn next(self) -> Option<Step> {
        STEPS.get(self as usize + 1).copied()
    }

    fn prev(self) -> Option<Step> {
        (self as usize).checked_sub(1).map(|i| STEPS[i])
    }
}

/// What the app knows right now. Read fresh on every move.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Facts {
    /// The accepted consent covers everyone who would receive data now.
    pub consent_covered: bool,
    /// Every permission this OS needs is already in order.
    pub permissions_ok: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Flow {
    pub step: Step,
    pub seen: Vec<Step>,
    pub finished: bool,
}

impl Default for Flow {
    fn default() -> Self {
        Flow {
            step: Step::Agent,
            seen: vec![Step::Agent],
            finished: false,
        }
    }
}

impl Flow {
    fn see(&mut self, s: Step) {
        self.step = s;
        if !self.seen.contains(&s) {
            self.seen.push(s);
        }
    }

    pub fn can_go_back(&self) -> bool {
        self.step != Step::Agent && !self.finished
    }

    /// Skip is offered on the agent page (it lands on the disclosure) and on
    /// Voice (it lands on Practice). Never on a gate.
    pub fn can_skip(&self) -> bool {
        matches!(self.step, Step::Agent | Step::Voice) && !self.finished
    }

    pub fn can_finish(&self, f: Facts) -> bool {
        f.consent_covered && self.seen.contains(&Step::Share) && self.seen.contains(&Step::Permissions)
    }

    pub fn can_continue(&self, f: Facts) -> bool {
        if self.finished {
            return false;
        }
        match self.step {
            Step::Share => f.consent_covered,
            Step::Practice | Step::Done => self.can_finish(f),
            _ => true,
        }
    }

    /// May anything be sent (a frame, audio, a request to the model)?
    pub fn may_send(&self, f: Facts) -> bool {
        f.consent_covered && self.seen.contains(&Step::Share) && self.step > Step::Share
    }

    /// Everything after the share page needs the consent.
    pub fn can_enter(&self, s: Step, f: Facts) -> bool {
        s <= Step::Share || (f.consent_covered && self.seen.contains(&Step::Share))
    }

    /// Continue. On the last page it finishes. False when refused.
    pub fn next(&mut self, f: Facts) -> bool {
        if !self.can_continue(f) {
            return false;
        }
        let Some(mut n) = self.step.next() else {
            self.finished = true;
            return true;
        };
        if !self.can_enter(n, f) {
            return false;
        }
        if n == Step::Permissions && f.permissions_ok {
            if !self.seen.contains(&n) {
                self.seen.push(n);
            }
            n = Step::Voice;
        }
        self.see(n);
        true
    }

    pub fn back(&mut self) -> bool {
        match self.step.prev() {
            Some(p) if self.can_go_back() => {
                self.see(p);
                true
            }
            _ => false,
        }
    }

    /// Where Skip goes: the next gate, else Practice. Never past a gate.
    pub fn skip_target(&self) -> Option<Step> {
        self.can_skip().then(|| {
            STEPS
                .into_iter()
                .find(|s| *s > self.step && s.is_gate())
                .unwrap_or(Step::Practice)
        })
    }

    pub fn skip(&mut self, f: Facts) -> bool {
        match self.skip_target() {
            Some(t) if self.can_enter(t, f) => {
                self.see(t);
                true
            }
            _ => false,
        }
    }

    /// Where a first run left off, reached through the same moves and gates as
    /// by hand: without the consent it stops at the disclosure.
    pub fn resume(saved: Option<&str>, f: Facts) -> Flow {
        let mut flow = Flow::default();
        let Some(target) = saved.and_then(Step::from_key) else {
            return flow;
        };
        while flow.step < target && flow.next(f) {}
        flow
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const OK: Facts = Facts {
        consent_covered: true,
        permissions_ok: false,
    };
    const NO_CONSENT: Facts = Facts {
        consent_covered: false,
        permissions_ok: false,
    };

    #[test]
    fn the_disclosure_is_a_gate_nothing_passes_without_consent() {
        let mut f = Flow::default();
        assert!(f.next(NO_CONSENT)); // agent -> share
        assert_eq!(f.step, Step::Share);
        assert!(!f.next(NO_CONSENT));
        assert!(!f.may_send(NO_CONSENT));
        assert!(!f.can_skip());
        assert!(f.next(OK));
        assert_eq!(f.step, Step::Permissions);
        assert!(f.may_send(OK));
    }

    #[test]
    fn skip_lands_on_the_next_gate_and_never_past_one() {
        let mut f = Flow::default();
        assert_eq!(f.skip_target(), Some(Step::Share));
        assert!(f.skip(NO_CONSENT));
        assert_eq!(f.step, Step::Share);
        let mut v = Flow::resume(Some("voice"), OK);
        assert_eq!(v.step, Step::Voice);
        assert_eq!(v.skip_target(), Some(Step::Practice));
        assert!(v.skip(OK));
        assert_eq!(v.step, Step::Practice);
        assert!(!v.can_skip());
    }

    #[test]
    fn an_all_clear_permissions_page_is_passed_over() {
        let ok = Facts {
            consent_covered: true,
            permissions_ok: true,
        };
        let mut f = Flow::default();
        f.next(ok);
        assert!(f.next(ok));
        assert_eq!(f.step, Step::Voice);
        assert!(f.seen.contains(&Step::Permissions));
    }

    #[test]
    fn done_needs_the_consent_and_both_gates_shown() {
        let mut f = Flow::default();
        while f.step != Step::Done {
            assert!(f.next(OK), "{:?}", f.step);
        }
        assert!(f.can_finish(OK));
        assert!(!f.can_finish(NO_CONSENT));
        assert!(f.next(OK));
        assert!(f.finished);
        assert!(!f.can_go_back() && !f.next(OK));
    }

    #[test]
    fn back_walks_one_page() {
        let mut f = Flow::resume(Some("voice"), OK);
        assert!(f.back());
        assert_eq!(f.step, Step::Permissions);
        let mut a = Flow::default();
        assert!(!a.back());
    }

    #[test]
    fn resume_stops_at_the_disclosure_without_consent() {
        assert_eq!(Flow::resume(Some("practice"), NO_CONSENT).step, Step::Share);
        assert_eq!(Flow::resume(Some("practice"), OK).step, Step::Practice);
        assert_eq!(Flow::resume(Some("nonsense"), OK).step, Step::Agent);
        assert_eq!(Flow::resume(None, OK).step, Step::Agent);
    }

    #[test]
    fn keys_round_trip() {
        for s in STEPS {
            assert_eq!(Step::from_key(s.key()), Some(s));
        }
    }
}
