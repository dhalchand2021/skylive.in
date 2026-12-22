//! The AT-SPI bus over zbus (Linux only): the registry's applications, the
//! pid behind each connection, and per-object Accessible, Component, Text,
//! Action and EditableText calls. The walk rules live in `atspi`.
//!
//! Never run on real Linux by its author: cross-checked from macOS; the Xvfb
//! end-to-end test exercises it against at-spi2-core and a GTK app.

use std::time::Duration;

use serde::Serialize;
use serde::de::DeserializeOwned;
use zbus::blocking::Connection;
use zbus::zvariant::{DynamicType, OwnedObjectPath, OwnedValue, Type, Value};

use crate::atspi::{NodeInfo, ObjRef, Source, press_action_index};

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

/// AT-SPI has no replace-range call. Insert *after* the selection first:
/// a refused or partial insert must never cost the user the selected text.
/// Only read the affected span, never rewrite the entire document.
fn replace_selection(
    (start, end): (i32, i32),
    text: &str,
    qt: bool,
    count: impl Fn() -> Result<i32, String>,
    read: impl Fn(i32, i32) -> Result<String, String>,
    insert: impl Fn(i32, i32) -> Result<bool, String>,
    delete: impl Fn(i32, i32) -> Result<bool, String>,
) -> Result<i32, String> {
    let invalid = "bad_command: cannot verify the text selection";
    let size = count()?;
    if start < 0 || start >= end || end > size || end - start > crate::atspi::MAX_TEXT || text.is_empty() {
        return Err(invalid.into());
    }
    // Qt's AT-SPI bridge uses QString units for both offsets and length.
    // GTK uses character offsets but takes a UTF-8 byte length for InsertText.
    let units = |s: &str| {
        let n = if qt {
            s.encode_utf16().count()
        } else {
            s.chars().count()
        };
        i32::try_from(n).map_err(|_| invalid)
    };
    let old = read(start, end)?;
    if units(&old)? != end - start {
        return Err(invalid.into());
    }
    let added = units(text)?;
    let length = if qt {
        added
    } else {
        i32::try_from(text.len()).map_err(|_| invalid)?
    };
    let expanded = size.checked_add(added).ok_or(invalid)?;
    if !insert(end, length)? {
        return Err("bad_command: the field refused the text".into());
    }
    // A toolkit may have already replaced the selection or truncated the
    // insert. Never delete by stale offsets or retry an uncertain write.
    if count()? != expanded || read(start, end + added)? != old + text {
        return Err("bad_command: insertion unverified; stopped before deleting the selection".into());
    }
    if !delete(start, end)? || count()? != expanded - (end - start) || read(start, start + added)? != text {
        return Err("bad_command: could not verify the selection replacement".into());
    }
    Ok(start + added)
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
        if actions.is_empty() {
            return Err("bad_command: the element has no action".into());
        }
        // GetActions lists the names in the desktop's language; GetName(i)
        // is the untranslated one that `preferred` holds (#1142).
        let localized: Vec<String> = actions.iter().map(|a| a.0.clone()).collect();
        let untranslated = |i: i32| -> Option<String> { self.call(&o.bus, &o.path, ACTION, "GetName", &(i,)).ok() };
        // Only a known press-like action: the first action of an unknown
        // element could do anything (delete, expand, open a menu).
        let index = press_action_index(actions.len(), &localized, untranslated, preferred)
            .ok_or("bad_command: the element has no press action (click, press, activate, toggle, jump or open)")?;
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
        let (b, p) = (o.bus.as_str(), o.path.as_str());
        let info = self.info(o)?;
        if info.secure() || !info.has("EditableText") {
            return Err("bad_command: cannot type into this field".into());
        }
        let selections: i32 = self.call(b, p, TEXT, "GetNSelections", &())?;
        if selections == 1 {
            let range: (i32, i32) = self.call(b, p, TEXT, "GetSelection", &(0i32,))?;
            // Kate can report one collapsed range after a deletion.
            if range.0 != range.1 {
                let toolkit: String = self.prop(b, ROOT, "org.a11y.atspi.Application", "ToolkitName")?;
                let next = replace_selection(
                    range,
                    text,
                    toolkit.eq_ignore_ascii_case("qt"),
                    || self.prop(b, p, TEXT, "CharacterCount"),
                    |a, z| self.call(b, p, TEXT, "GetText", &(a, z)),
                    |at, len| {
                        let current: (i32, i32) = self.call(b, p, TEXT, "GetSelection", &(0i32,))?;
                        if current != range {
                            return Err("stale_target".into());
                        }
                        self.call(b, p, EDITABLE, "InsertText", &(at, text, len))
                    },
                    |a, z| self.call(b, p, EDITABLE, "DeleteText", &(a, z)),
                )?;
                // A backwards selection can leave the caret at its start.
                if self.prop::<i32>(b, p, TEXT, "CaretOffset")? != next {
                    let moved: bool = self.call(b, p, TEXT, "SetCaretOffset", &(next,))?;
                    if !moved {
                        return Err("bad_command: text replaced but the caret could not be moved".into());
                    }
                }
                return Ok(());
            }
        } else if selections != 0 {
            return Err("bad_command: expected at most one text selection".into());
        }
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
    use super::replace_selection;
    use std::cell::{Cell, RefCell};

    #[test]
    fn selection_replacement_preserves_surrounding_text_and_returns_the_next_caret() {
        // 甲[你好]乙 -> 甲[你好]中🙂乙 -> 甲中🙂乙.
        for (qt, added, length) in [(true, 3, 3), (false, 2, 7)] {
            let value = RefCell::new("甲你好乙".to_string());
            let units = |s: &str| {
                (if qt {
                    s.encode_utf16().count()
                } else {
                    s.chars().count()
                }) as i32
            };
            let byte = |s: &str, offset| s.char_indices().find(|(i, _)| units(&s[..*i]) == offset).unwrap().0;
            let next = replace_selection(
                (1, 3),
                "中🙂",
                qt,
                || Ok(units(&value.borrow())),
                |a, b| {
                    let s = value.borrow();
                    Ok(s[byte(&s, a)..byte(&s, b)].to_string())
                },
                |at, len| {
                    assert_eq!((at, len), (3, length));
                    let mut s = value.borrow_mut();
                    let i = byte(&s, at);
                    s.insert_str(i, "中🙂");
                    Ok(true)
                },
                |a, b| {
                    let mut s = value.borrow_mut();
                    let range = byte(&s, a)..byte(&s, b);
                    s.replace_range(range, "");
                    Ok(true)
                },
            );
            assert_eq!(value.into_inner(), "甲中🙂乙");
            assert_eq!(next, Ok(1 + added));
        }
    }

    #[test]
    fn invalid_or_oversized_selections_never_touch_text() {
        for range in [(-1, 2), (2, 1), (0, 501), (999, 1001)] {
            assert!(
                replace_selection(
                    range,
                    "x",
                    false,
                    || Ok(1000),
                    |_, _| panic!("invalid read"),
                    |_, _| panic!("invalid insert"),
                    |_, _| panic!("invalid delete"),
                )
                .is_err()
            );
        }
    }

    #[test]
    fn never_delete_after_a_refusal_truncation_or_concurrent_change() {
        for (accepted, after) in [(false, "ab"), (true, "abx"), (true, "acxy"), (true, "abzz")] {
            let value = Cell::new("ab");
            let result = replace_selection(
                (0, 2),
                "xy",
                false,
                || Ok(value.get().len() as i32),
                |_, _| Ok(value.get().into()),
                |_, _| {
                    value.set(after);
                    Ok(accepted)
                },
                |_, _| panic!("the original must be preserved"),
            );
            assert!(result.is_err());
        }
    }
}
