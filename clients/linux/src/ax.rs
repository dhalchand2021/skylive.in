//! The core's `Accessibility` over AT-SPI: read the bound target's tree, and
//! act on its elements without the pointer (Action, Component.GrabFocus,
//! EditableText). Generic over the D-Bus seam so it is tested on any OS.

use freefall_client_core::backend::{Accessibility, AxAction};
use freefall_client_core::privacy::{AxNode, ProcessProbe, TargetBinding};
use freefall_client_core::protocol::AxElement;

use crate::atspi::{self, Listed, PRESS_ACTIONS, Source};

pub struct AtspiAx<S: Source> {
    pub src: S,
    probe: Box<dyn ProcessProbe>,
    /// Objects behind the last tree read (the session re-reads right before acting).
    listed: Vec<Listed>,
    last_target: Option<TargetBinding>,
}

impl<S: Source> AtspiAx<S> {
    pub fn new(src: S, probe: Box<dyn ProcessProbe>) -> Self {
        AtspiAx {
            src,
            probe,
            listed: Vec::new(),
            last_target: None,
        }
    }
}

impl<S: Source> Accessibility for AtspiAx<S> {
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        let (roots, listed) = atspi::read_tree(&mut self.src, target, self.probe.as_ref(), region, frame)?;
        self.listed = listed;
        self.last_target = Some(target);
        Ok(roots)
    }

    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        if self.last_target != Some(target) || self.probe.start_time(target.pid) != Some(target.start_time) {
            return Err("stale_target".into());
        }
        let rect = [element.x, element.y, element.w, element.h];
        let found = atspi::find(
            &self.listed,
            &element.role,
            element.title.as_ref(),
            element.label.as_ref(),
            rect,
        )
        .ok_or("stale_target")?
        .obj
        .clone();
        match action {
            AxAction::Press => self.src.do_action(&found, &PRESS_ACTIONS).map(|_| "ax-press"),
            AxAction::Focus => self.src.grab_focus(&found).map(|_| "ax-focus"),
            // Qt's AT-SPI bridge answers EditableText.InsertText with true on
            // objects that have no EditableText at all (KWrite's File menu
            // item, a toolbar button): the text goes nowhere and the planner
            // would be told it was typed. Only an object that lists
            // EditableText gets the call.
            AxAction::Insert(text) => match self.src.info(&found) {
                Ok(info) if info.has("EditableText") => self.src.insert_text(&found, text).map(|_| "ax-insert"),
                Ok(_) => Err("bad_command: that element does not take text; type into a text field".into()),
                Err(_) => Err("stale_target".into()),
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::atspi::tests::{Alive, FakeBus, obj};
    use freefall_client_core::privacy::element_table;
    use std::collections::HashMap;

    #[test]
    fn acts_on_the_listed_object_and_refuses_stale_ones() {
        let target = TargetBinding { pid: 10, start_time: 7 };
        let mut ax = AtspiAx::new(FakeBus::fixture(), Box::new(Alive(HashMap::from([(10, 7)]))));
        let region = [100.0, 100.0, 400.0, 300.0];
        let roots = ax.tree(target, region, [400, 300]).unwrap();
        let (table, _) = element_table(&roots, target, [400, 300]);
        let go = table.iter().find(|e| e.title.as_deref() == Some("Go")).unwrap().clone();
        let name = table
            .iter()
            .find(|e| e.title.as_deref() == Some("Name"))
            .unwrap()
            .clone();
        assert_eq!(ax.act(target, &go, &AxAction::Press), Ok("ax-press"));
        assert_eq!(ax.act(target, &name, &AxAction::Focus), Ok("ax-focus"));
        assert_eq!(ax.act(target, &name, &AxAction::Insert("hi".into())), Ok("ax-insert"));
        assert_eq!(
            ax.src.acted,
            vec![
                ("press".into(), obj(":1.5", "/go")),
                ("focus".into(), obj(":1.5", "/name")),
                ("insert hi".into(), obj(":1.5", "/name"))
            ]
        );
        // A button has no EditableText: typing into it is refused, never
        // reported as typed (Qt answers InsertText with true there).
        assert_eq!(
            ax.act(target, &go, &AxAction::Insert("hi".into())),
            Err("bad_command: that element does not take text; type into a text field".into())
        );
        assert_eq!(ax.src.acted.len(), 3, "no InsertText call for the button");
        let mut moved = go.clone();
        moved.x += 5;
        assert_eq!(ax.act(target, &moved, &AxAction::Press), Err("stale_target".into()));
        let other = TargetBinding { pid: 20, start_time: 9 };
        assert_eq!(ax.act(other, &go, &AxAction::Press), Err("stale_target".into()));
        // A password field is never in the table, so it can not be typed into.
        let pw = AxElement {
            role: "field".into(),
            title: Some("Password".into()),
            x: 10,
            y: 40,
            w: 200,
            h: 24,
            ..Default::default()
        };
        assert_eq!(
            ax.act(target, &pw, &AxAction::Insert("x".into())),
            Err("stale_target".into())
        );
    }

    #[test]
    fn identical_buttons_on_different_paths_are_ambiguous() {
        let target = TargetBinding { pid: 10, start_time: 7 };
        let mut bus = FakeBus::fixture();
        let other = obj(":1.5", "/other");
        bus.nodes.insert(other.clone(), bus.nodes[&obj(":1.5", "/go")].clone());
        bus.nodes.get_mut(&obj(":1.5", "/w")).unwrap().1.push(other);
        let mut ax = AtspiAx::new(bus, Box::new(Alive(HashMap::from([(10, 7)]))));
        let roots = ax.tree(target, [100.0, 100.0, 400.0, 300.0], [400, 300]).unwrap();
        let (table, _) = element_table(&roots, target, [400, 300]);
        let buttons: Vec<_> = table.iter().filter(|e| e.title.as_deref() == Some("Go")).collect();
        assert_eq!(buttons.len(), 2);
        for action in [AxAction::Press, AxAction::Focus, AxAction::Insert("text".into())] {
            assert_eq!(ax.act(target, buttons[1], &action), Err("stale_target".into()));
        }
        assert!(ax.src.acted.is_empty());

        // The same object reachable twice is still one target.
        *ax.src.nodes.get_mut(&obj(":1.5", "/w")).unwrap().1.last_mut().unwrap() = obj(":1.5", "/go");
        ax.tree(target, [100.0, 100.0, 400.0, 300.0], [400, 300]).unwrap();
        assert_eq!(ax.act(target, buttons[1], &AxAction::Press), Ok("ax-press"));
        assert_eq!(ax.src.acted, vec![("press".into(), obj(":1.5", "/go"))]);
    }
}
