"""Single-window X11 capture and pointer-free AT-SPI actions for the Qt client."""

import os
import uuid
from pathlib import Path
from PIL import Image
from Xlib import X, display
from Xlib.ext import composite
from freefall.elements import parse_table


def stamp(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def windows(d):
    root = d.screen().root
    prop = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
    wins = [d.create_resource_object("window", int(i)) for i in prop.value] if prop else root.query_tree().children
    for w in wins:
        try:
            cls = w.get_wm_class()
            pid = int(w.get_full_property(d.intern_atom("_NET_WM_PID"), X.AnyPropertyType).value[0])
            if cls and pid != os.getpid() and w.get_attributes().map_state == X.IsViewable:
                yield f"{cls[-1]} · {w.id:x}", w, pid
        except Exception:
            continue


def choices():
    d = display.Display()
    try:
        return sorted(label for label, _, _ in windows(d))
    finally:
        d.close()


class Target:
    def __init__(self, label):
        self.d = display.Display()
        self.label = label
        matches = [(w, p) for name, w, p in windows(self.d) if name == label]
        if len(matches) != 1:
            self.d.close()
            raise RuntimeError("Choose an open window in Settings → Privacy.")
        self.win, self.pid = matches[0]
        self.start = stamp(self.pid)
        self.table = None
        self.rows = []
        self.field = None
        if not self.d.has_extension("Composite"):
            raise RuntimeError("X11 Composite unavailable")
        self.win.composite_redirect_window(composite.RedirectAutomatic)
        self.d.sync()

    def check(self):
        w = self.win
        if (
            stamp(self.pid) != self.start
            or w.get_attributes().map_state != X.IsViewable
            or int(w.get_full_property(self.d.intern_atom("_NET_WM_PID"), X.AnyPropertyType).value[0]) != self.pid
        ):
            raise RuntimeError("stale_target")
        xy = self.d.screen().root.translate_coords(w, 0, 0)
        geom = w.get_geometry()
        return xy.x, xy.y, geom.width, geom.height

    def image(self, size):
        x, y, width, height = self.check()
        pix = self.win.composite_name_window_pixmap()
        try:
            raw = pix.get_image(0, 0, width, height, X.ZPixmap, 0xFFFFFFFF)
            if raw.depth not in (24, 32) or len(raw.data) != width * height * 4:
                raise RuntimeError("Unsupported window pixel format")
            view = Image.frombytes("RGB", (width, height), raw.data, "raw", "BGRX")
        finally:
            pix.free()
        if self.check() != (x, y, width, height):
            raise RuntimeError("stale_target")
        canvas = Image.new("RGB", size)
        canvas.paste(view, (x, y))
        return canvas

    def scan(self, size, display_size):
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi as A

        x, y, w, h = self.check()
        sx, sy = size[0] / display_size[0], size[1] / display_size[1]
        roles = {
            "push button": "AXButton",
            "button": "AXButton",
            "toggle button": "AXButton",
            "check box": "AXCheckBox",
            "radio button": "AXRadioButton",
            "link": "AXLink",
            "text": "AXTextField",
            "entry": "AXTextField",
            "page tab": "AXTab",
            "menu item": "AXMenuItem",
        }

        def children(node):
            for i in range(min(300, node.get_child_count())):
                child = node.get_child_at_index(i)
                if child and child.get_process_id() == self.pid:
                    yield child

        frames = []
        for app in children(A.get_desktop(0)):
            for top in children(app):
                if top.get_role_name() not in ("frame", "window", "dialog"):
                    continue
                b = top.get_extents(A.CoordType.SCREEN)
                if abs(b.x - x) < 32 and abs(b.y - y) < 80 and abs(b.width - w) < 64 and abs(b.height - h) < 100:
                    frames.append(top)
        if len(frames) != 1:
            return []
        rows = []
        todo = [frames[0]]
        for _ in range(600):
            if not todo or len(rows) >= 150:
                break
            obj = todo.pop()
            role = obj.get_role_name()
            if role == "password text":
                continue
            state = obj.get_state_set()
            if not state.contains(A.StateType.SHOWING):
                continue
            if role in roles:
                b = obj.get_extents(A.CoordType.SCREEN)
                if (
                    b.width > 0
                    and b.height > 0
                    and x <= b.x
                    and y <= b.y
                    and b.x + b.width <= x + w
                    and b.y + b.height <= y + h
                    and state.contains(A.StateType.ENABLED)
                ):
                    rows.append(
                        (
                            dict(
                                n=len(rows) + 1,
                                role=roles[role],
                                title=(obj.get_name() or "")[:200],
                                x=round(b.x * sx),
                                y=round(b.y * sy),
                                w=max(1, round(b.width * sx)),
                                h=max(1, round(b.height * sy)),
                            ),
                            obj,
                        )
                    )
            todo.extend(reversed(list(children(obj))))
        return rows

    def update(self, seq, size, display_size):
        self.size, self.display_size = size, display_size
        rows = self.scan(size, display_size)
        els = [r for r, _ in rows]
        if self.table and els == [r for r, _ in self.rows]:
            return None
        payload = dict(table=uuid.uuid4().hex, frame_seq=seq, frame=list(size), elements=els)
        self.table = parse_table(payload)
        self.rows = rows
        self.field = None
        return payload

    def act(self, cmd, verb, args):
        ref = cmd.get("element")
        if not self.table:
            raise ValueError("No accessible controls in selected window")
        if ref:
            n = ref["n"]
            if ref["table"] != self.table.table or args.get("el") != n:
                raise ValueError("stale_target")
        elif verb == "click":
            point = cmd.get("target") or args
            hits = [
                e["n"]
                for e, _ in self.rows
                if e["x"] <= point["x"] < e["x"] + e["w"] and e["y"] <= point["y"] < e["y"] + e["h"]
            ]
            if len(hits) != 1:
                raise ValueError("No unique accessible control here")
            n = hits[0]
        elif verb == "type" and self.field:
            n = self.field
        else:
            raise ValueError("Unsupported background action")
        if n not in self.table.elements:
            raise ValueError("stale_target")
        old, previous = self.rows[n - 1]
        current = self.scan(self.size, self.display_size)
        if len(current) < n or current[n - 1][0] != old or current[n - 1][1] != previous:
            raise ValueError("stale_target")
        obj = current[n - 1][1]
        self.check()
        if old["role"] == "AXTextField":
            if verb in ("click", "el_focus"):
                self.field = n
                return "ax-target"
            if verb in ("type", "el_type"):
                from gi.repository import Atspi

                if not obj.get_state_set().contains(Atspi.StateType.EDITABLE):
                    raise ValueError("Read-only field")
                text = args["text"]
                pos = obj.get_caret_offset()
                if pos >= 0 and obj.insert_text(pos, text, len(text.encode())):
                    return "ax-insert"
        elif verb in ("click", "el_press"):
            self.field = None
            for i in range(obj.get_n_actions()):
                if obj.get_action_name(i).lower() in ("click", "press", "activate", "toggle"):
                    if obj.do_action(i):
                        return "ax-press"
                    break
        raise ValueError("Control refused the background action")
