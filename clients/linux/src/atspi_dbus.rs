//! The AT-SPI bus over zbus (Linux only): the registry's applications, the
//! pid behind each connection, and per-object Accessible, Component, Text,
//! Action and EditableText calls. The walk rules live in `atspi`.
//!
//! Never run on real Linux by its author: cross-checked from macOS; the Xvfb
//! end-to-end test exercises it against at-spi2-core and a GTK app.

use std::collections::HashMap;
use std::time::Duration;

use serde::Serialize;
use serde::de::DeserializeOwned;
use zbus::blocking::Connection;
use zbus::zvariant::{DynamicType, OwnedObjectPath, OwnedValue, Type, Value};

use crate::atspi::{NodeInfo, ObjRef, Source};

const REGISTRY: &str = "org.a11y.atspi.Registry";
const ROOT: &str = "/org/a11y/atspi/accessible/root";
const ACCESSIBLE: &str = "org.a11y.atspi.Accessible";
const COMPONENT: &str = "org.a11y.atspi.Component";
const TEXT: &str = "org.a11y.atspi.Text";
const EDITABLE: &str = "org.a11y.atspi.EditableText";
const ACTION: &str = "org.a11y.atspi.Action";
/// ATSPI_COORD_TYPE_SCREEN.
const COORD_SCREEN: u32 = 0;
/// A busy application must not stall the client.
const CALL_TIMEOUT: Duration = Duration::from_millis(1500);

fn e<E: std::fmt::Display>(err: E) -> String {
    format!("at-spi: {err}")
}

/// Choose by canonical GetName values, never the localized GetActions labels.
fn press_action_index(
    count: usize,
    preferred: &[&str],
    mut get_name: impl FnMut(i32) -> Result<String, String>,
) -> Result<i32, String> {
    if count == 0 {
        return Err("bad_command: the element has no action".into());
    }
    let count = i32::try_from(count).map_err(|_| "bad_command: too many actions")?;
    let names: HashMap<String, i32> = (0..count)
        .map(|index| get_name(index).map(|name| (name.to_lowercase(), index)))
        .collect::<Result<_, _>>()?;
    // Action 0 could delete, expand, or open a menu: only known press actions.
    preferred
        .iter()
        .find_map(|name| names.get(*name).copied())
        .ok_or_else(|| {
            "bad_command: the element has no press action (click, press, activate, toggle, jump or open)".into()
        })
}

pub struct DbusSource {
    conn: Connection,
}

impl DbusSource {
    /// Connect to the accessibility bus (its address comes from the session
    /// bus), turning toolkit accessibility on for apps that wait for it.
    /// Called only for Private mode (an element table of the bound target);
    /// full-screen sessions never connect, so they never switch it on.
    pub fn connect() -> Result<DbusSource, String> {
        let session = Connection::session().map_err(e)?;
        // org.a11y.Status.IsEnabled = true: GTK4 and Qt only expose their
        // trees once an assistive technology is announced. Best effort.
        let _ = session.call_method(
            Some("org.a11y.Bus"),
            "/org/a11y/bus",
            Some("org.freedesktop.DBus.Properties"),
            "Set",
            &("org.a11y.Status", "IsEnabled", Value::from(true)),
        );
        let address: String = session
            .call_method(
                Some("org.a11y.Bus"),
                "/org/a11y/bus",
                Some("org.a11y.Bus"),
                "GetAddress",
                &(),
            )
            .map_err(e)?
            .body()
            .deserialize()
            .map_err(e)?;
        let conn = zbus::blocking::connection::Builder::address(address.as_str())
            .map_err(e)?
            .method_timeout(CALL_TIMEOUT)
            .build()
            .map_err(e)?;
        Ok(DbusSource { conn })
    }

    fn call<B, R>(&self, dest: &str, path: &str, iface: &str, method: &str, body: &B) -> Result<R, String>
    where
        B: Serialize + DynamicType,
        R: DeserializeOwned + Type,
    {
        self.conn
            .call_method(Some(dest), path, Some(iface), method, body)
            .map_err(e)?
            .body()
            .deserialize::<R>()
            .map_err(e)
    }

    fn prop<T>(&self, dest: &str, path: &str, iface: &str, name: &str) -> Result<T, String>
    where
        T: TryFrom<OwnedValue>,
        T::Error: std::fmt::Display,
    {
        let v: OwnedValue = self.call(dest, path, "org.freedesktop.DBus.Properties", "Get", &(iface, name))?;
        T::try_from(v).map_err(e)
    }

    /// Application names for `--private`, with each application's pid.
    pub fn app_names(&mut self) -> Vec<(u32, String)> {
        let mut out = Vec::new();
        for app in self.apps().unwrap_or_default() {
            if let (Some(pid), Some(name)) = (
                self.pid(&app.bus),
                self.prop::<String>(&app.bus, &app.path, ACCESSIBLE, "Name").ok(),
            ) {
                out.push((pid, name));
            }
        }
        out
    }
}

impl Source for DbusSource {
    fn apps(&mut self) -> Result<Vec<ObjRef>, String> {
        let kids: Vec<(String, OwnedObjectPath)> = self.call(REGISTRY, ROOT, ACCESSIBLE, "GetChildren", &())?;
        Ok(kids
            .into_iter()
            .map(|(bus, path)| ObjRef {
                bus,
                path: path.as_str().to_string(),
            })
            .collect())
    }

    fn pid(&mut self, bus: &str) -> Option<u32> {
        self.call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            &(bus,),
        )
        .ok()
    }

    fn info(&mut self, o: &ObjRef) -> Result<NodeInfo, String> {
        let (b, p) = (o.bus.as_str(), o.path.as_str());
        let interfaces: Vec<String> = self.call(b, p, ACCESSIBLE, "GetInterfaces", &())?;
        let extents = if interfaces.iter().any(|i| i == COMPONENT) {
            self.call::<_, (i32, i32, i32, i32)>(b, p, COMPONENT, "GetExtents", &(COORD_SCREEN,))
                .ok()
                .map(|(x, y, w, h)| [x, y, w, h])
        } else {
            None
        };
        Ok(NodeInfo {
            role: self.call(b, p, ACCESSIBLE, "GetRole", &())?,
            role_name: self.call(b, p, ACCESSIBLE, "GetRoleName", &())?,
            name: self.prop(b, p, ACCESSIBLE, "Name").unwrap_or_default(),
            description: self.prop(b, p, ACCESSIBLE, "Description").unwrap_or_default(),
            states: self.call(b, p, ACCESSIBLE, "GetState", &())?,
            interfaces,
            extents,
        })
    }

    fn children(&mut self, o: &ObjRef) -> Result<Vec<ObjRef>, String> {
        let kids: Vec<(String, OwnedObjectPath)> = self.call(&o.bus, &o.path, ACCESSIBLE, "GetChildren", &())?;
        Ok(kids
            .into_iter()
            .map(|(bus, path)| ObjRef {
                bus,
                path: path.as_str().to_string(),
            })
            .collect())
    }

    fn text(&mut self, o: &ObjRef, max: i32) -> Option<String> {
        self.call(&o.bus, &o.path, TEXT, "GetText", &(0i32, max)).ok()
    }

    fn do_action(&mut self, o: &ObjRef, preferred: &[&str]) -> Result<(), String> {
        let actions: Vec<(String, String, String)> = self.call(&o.bus, &o.path, ACTION, "GetActions", &())?;
        let index = press_action_index(actions.len(), preferred, |index| {
            self.call(&o.bus, &o.path, ACTION, "GetName", &(index,))
        })?;
        let ok: bool = self.call(&o.bus, &o.path, ACTION, "DoAction", &(index,))?;
        if ok {
            Ok(())
        } else {
            Err("bad_command: the action was refused".into())
        }
    }

    fn grab_focus(&mut self, o: &ObjRef) -> Result<(), String> {
        let ok: bool = self.call(&o.bus, &o.path, COMPONENT, "GrabFocus", &())?;
        if ok {
            Ok(())
        } else {
            Err("bad_command: focus was refused".into())
        }
    }

    fn insert_text(&mut self, o: &ObjRef, text: &str) -> Result<(), String> {
        let caret: i32 = self.prop(&o.bus, &o.path, TEXT, "CaretOffset").unwrap_or(-1);
        let position = if caret >= 0 {
            caret
        } else {
            self.prop(&o.bus, &o.path, TEXT, "CharacterCount").unwrap_or(0)
        };
        let length = text.chars().count() as i32;
        let ok: bool = self.call(&o.bus, &o.path, EDITABLE, "InsertText", &(position, text, length))?;
        if ok {
            Ok(())
        } else {
            Err("bad_command: the field refused the text".into())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::atspi::PRESS_ACTIONS;

    #[test]
    fn canonical_names_do_not_depend_on_the_localized_label() {
        for (localized, canonical) in [
            ("Click", "click"),
            ("clicar", "click"),
            ("klicken", "click"),
            ("pulsar", "click"),
            ("cliquer", "click"),
            ("Clicar", "CLICK"),
        ] {
            let mut queried = Vec::new();
            let index = press_action_index(1, &PRESS_ACTIONS, |index| {
                queried.push(index);
                Ok(canonical.into())
            });
            assert_eq!(index, Ok(0), "localized label: {localized}");
            assert_eq!(queried, [0]);
        }
    }

    #[test]
    fn preference_order_wins_over_the_default_slot() {
        let names = ["press", "click", "open"];
        let index = press_action_index(names.len(), &PRESS_ACTIONS, |index| Ok(names[index as usize].into()));
        assert_eq!(index, Ok(1));
    }

    #[test]
    fn unknown_canonical_names_do_not_fall_back_to_localized_names_or_action_zero() {
        let actions = [("click", "delete"), ("press", "dismiss")];
        let index = press_action_index(actions.len(), &PRESS_ACTIONS, |index| {
            Ok(actions[index as usize].1.into())
        });
        assert!(index.unwrap_err().contains("no press action"));
    }

    #[test]
    fn duplicate_names_preserve_the_last_index() {
        let names = ["click", "press", "click"];
        let index = press_action_index(names.len(), &PRESS_ACTIONS, |index| Ok(names[index as usize].into()));
        assert_eq!(index, Ok(2));
    }

    #[test]
    fn name_query_failure_prevents_a_partial_selection() {
        let mut queried = Vec::new();
        let index = press_action_index(3, &PRESS_ACTIONS, |index| {
            queried.push(index);
            if index == 0 {
                Ok("click".into())
            } else {
                Err("fixture name query failure".into())
            }
        });
        assert_eq!(index, Err("fixture name query failure".into()));
        assert_eq!(queried, [0, 1]);
    }

    #[test]
    fn an_empty_action_list_does_not_query_names() {
        let index = press_action_index(0, &PRESS_ACTIONS, |_| panic!("no name query expected"));
        assert_eq!(index, Err("bad_command: the element has no action".into()));
    }

    #[test]
    fn action_count_must_fit_the_protocol_index_type() {
        let index = press_action_index(i32::MAX as usize + 1, &PRESS_ACTIONS, |_| {
            panic!("no name query expected")
        });
        assert_eq!(index, Err("bad_command: too many actions".into()));
    }
}
