// FreeFall Windows: a tiny session-bus API over the window list (GNOME Wayland gives
// ordinary clients no way to list, raise or close other apps' windows).
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Mtk from 'gi://Mtk';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const BUS_NAME = 'org.freefall.Windows';
const OBJ_PATH = '/org/freefall/Windows';
const IFACE = `<node><interface name="org.freefall.Windows">
  <method name="List"><arg type="s" direction="out" name="json"/></method>
  <method name="Activate"><arg type="t" direction="in" name="id"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Close"><arg type="t" direction="in" name="id"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Minimize"><arg type="t" direction="in" name="id"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Version"><arg type="u" direction="out" name="v"/></method>
  <method name="Pointer"><arg type="s" direction="out" name="json"/></method>
  <method name="Geometry"><arg type="s" direction="out" name="json"/></method>
  <method name="Screenshot"><arg type="s" direction="in" name="path"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Click"><arg type="d" direction="in" name="x"/><arg type="d" direction="in" name="y"/><arg type="u" direction="in" name="button"/><arg type="u" direction="in" name="count"/><arg type="b" direction="out" name="ok"/></method>
  <method name="ClickHolding"><arg type="d" direction="in" name="x"/><arg type="d" direction="in" name="y"/><arg type="u" direction="in" name="button"/><arg type="u" direction="in" name="count"/><arg type="au" direction="in" name="held"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Move"><arg type="d" direction="in" name="x"/><arg type="d" direction="in" name="y"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Drag"><arg type="d" direction="in" name="x1"/><arg type="d" direction="in" name="y1"/><arg type="d" direction="in" name="x2"/><arg type="d" direction="in" name="y2"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Path"><arg type="a(dd)" direction="in" name="points"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Scroll"><arg type="d" direction="in" name="x"/><arg type="d" direction="in" name="y"/><arg type="i" direction="in" name="steps"/><arg type="b" direction="out" name="ok"/></method>
  <method name="TypeText"><arg type="s" direction="in" name="text"/><arg type="b" direction="out" name="ok"/></method>
  <method name="Keys"><arg type="au" direction="in" name="keyvals"/><arg type="b" direction="out" name="ok"/></method>
  <method name="UserIdle"><arg type="t" direction="out" name="ms"/></method>
</interface></node>`;

function windows() {
    return global.get_window_actors()
        .map(a => a.meta_window)
        .filter(w => w && w.get_window_type() === Meta.WindowType.NORMAL && !w.is_skip_taskbar());
}

function find(id) {
    return windows().find(w => String(w.get_id()) === String(id)) ?? null;
}

Gio._promisify(Shell.Screenshot.prototype, 'screenshot');

const now = () => GLib.get_monotonic_time();
const sleep = ms => new Promise(r => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
    r();
    return GLib.SOURCE_REMOVE;
}));

let devices = null;
function dev(at = global.get_pointer()) {
    if (!devices) {
        const seat = Clutter.get_default_backend().get_default_seat();
        devices = {
            ptr: seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE),
            kbd: seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE),
            made: now(),
        };
        // a new device loses part of its first event (measured first motion x=0, first key dropped)
        const [x, y] = at;
        devices.ptr.notify_absolute_motion(now(), x, y);
        devices.ptr.notify_absolute_motion(now(), x, y);
        devices.ptr.notify_button(now(), 8, Clutter.ButtonState.PRESSED); // side button: does nothing
        devices.ptr.notify_button(now(), 8, Clutter.ButtonState.RELEASED);
        devices.kbd.notify_keyval(now(), Clutter.KEY_Shift_L, Clutter.KeyState.PRESSED);
        devices.kbd.notify_keyval(now(), Clutter.KEY_Shift_L, Clutter.KeyState.RELEASED);
    }
    return devices;
}

// A focused app drops the first keys of a keyboard it has only just been told about ("keep" became "ep").
// Only typing waits: a pointer resting at 0,0 for that long is in the hot corner and opens the overview.
const KEYBOARD_READY_US = 200000;
async function keyboard() {
    const {kbd, made} = dev();
    const left = made + KEYBOARD_READY_US - now();
    if (left > 0)
        await sleep(Math.ceil(left / 1000));
    return kbd;
}

// The agent never sees or clicks its own overlay: hide it while capturing or pointing under it.
function overlayActors() {
    return global.get_window_actors().filter(a => a.meta_window?.get_wm_class() === OVERLAY_CLASS && a.visible);
}

async function withOverlayHidden(fn) {
    const hidden = overlayActors();
    hidden.forEach(a => a.hide());
    try {
        return await fn();
    } finally {
        if (hidden.length)
            await sleep(40);
        hidden.forEach(a => a.show());
    }
}

function asyncMethod(fn, sig) {
    return (params, invocation) => {
        fn(...params).then(v => invocation.return_value(new GLib.Variant(sig, [v])))
            .catch(e => invocation.return_dbus_error('org.freefall.Windows.Error', String(e?.message ?? e)));
    };
}

const BUTTONS = {1: Clutter.BUTTON_PRIMARY, 2: Clutter.BUTTON_MIDDLE, 3: Clutter.BUTTON_SECONDARY};

class Api {
    constructor() {
        this.ScreenshotAsync = asyncMethod(async path => {
            const file = Gio.File.new_for_path(path);
            const stream = file.replace(null, false, Gio.FileCreateFlags.REPLACE_DESTINATION, null);
            try {
                await withOverlayHidden(async () => {
                    await sleep(20); // let the hide reach a painted frame
                    await new Shell.Screenshot().screenshot(false, stream);
                });
            } finally {
                stream.close(null);
            }
            return true;
        }, '(b)');
        const click = async (x, y, button, count) => {
            const {ptr} = dev();
            const b = BUTTONS[button] ?? Clutter.BUTTON_PRIMARY;
            await withOverlayHidden(async () => {
                ptr.notify_absolute_motion(now(), x, y);
                await sleep(30);
                for (let i = 0; i < Math.max(1, Math.min(3, count)); i++) {
                    ptr.notify_button(now(), b, Clutter.ButtonState.PRESSED);
                    ptr.notify_button(now(), b, Clutter.ButtonState.RELEASED);
                    await sleep(25);
                }
            });
            return true;
        };
        this.ClickAsync = asyncMethod(click, '(b)');
        // ctrl+click, shift+click: the keys are let go whatever happens
        this.ClickHoldingAsync = asyncMethod(async (x, y, button, count, held) => {
            const kbd = await keyboard();
            held.forEach(k => kbd.notify_keyval(now(), k, Clutter.KeyState.PRESSED));
            try {
                await sleep(30);
                return await click(x, y, button, count);
            } finally {
                held.reverse().forEach(k => kbd.notify_keyval(now(), k, Clutter.KeyState.RELEASED));
            }
        }, '(b)');
        this.DragAsync = asyncMethod(async (x1, y1, x2, y2) => {
            const {ptr} = dev();
            await withOverlayHidden(async () => {
                ptr.notify_absolute_motion(now(), x1, y1);
                await sleep(30);
                ptr.notify_button(now(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
                for (let i = 1; i <= 12; i++) {
                    await sleep(16);
                    ptr.notify_absolute_motion(now(), x1 + (x2 - x1) * i / 12, y1 + (y2 - y1) * i / 12);
                }
                await sleep(30);
                ptr.notify_button(now(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
            });
            return true;
        }, '(b)');
        // one stroke through all points, button held: short steps, so a paint app sees a line and not a few jumps
        this.PathAsync = asyncMethod(async points => {
            const {ptr} = dev();
            await withOverlayHidden(async () => {
                let [x, y] = points[0];
                ptr.notify_absolute_motion(now(), x, y);
                await sleep(30);
                ptr.notify_button(now(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
                try {
                    for (const [tx, ty] of points.slice(1)) {
                        const steps = Math.max(1, Math.ceil(Math.hypot(tx - x, ty - y) / 12));
                        for (let i = 1; i <= steps; i++) {
                            await sleep(5);
                            ptr.notify_absolute_motion(now(), x + (tx - x) * i / steps, y + (ty - y) * i / steps);
                        }
                        [x, y] = [tx, ty];
                    }
                    await sleep(30);
                } finally {
                    ptr.notify_button(now(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
                }
            });
            return true;
        }, '(b)');
        this.ScrollAsync = asyncMethod(async (x, y, steps) => {
            const {ptr} = dev();
            ptr.notify_absolute_motion(now(), x, y);
            await sleep(20);
            const dir = steps > 0 ? Clutter.ScrollDirection.DOWN : Clutter.ScrollDirection.UP;
            for (let i = 0; i < Math.min(30, Math.abs(steps)); i++) {
                ptr.notify_discrete_scroll(now(), dir, Clutter.ScrollSource.WHEEL);
                await sleep(12);
            }
            return true;
        }, '(b)');
        this.TypeTextAsync = asyncMethod(async text => {
            const kbd = await keyboard();
            for (const ch of text) {
                const cp = ch.codePointAt(0);
                const keyval = ch === '\n' ? Clutter.KEY_Return : ch === '\t' ? Clutter.KEY_Tab : Clutter.unicode_to_keysym(cp);
                kbd.notify_keyval(now(), keyval, Clutter.KeyState.PRESSED);
                kbd.notify_keyval(now(), keyval, Clutter.KeyState.RELEASED);
                await sleep(4);
            }
            return true;
        }, '(b)');
        this.KeysAsync = asyncMethod(async keyvals => {
            const kbd = await keyboard();
            for (const k of keyvals) {
                kbd.notify_keyval(now(), k, Clutter.KeyState.PRESSED);
                await sleep(8);
            }
            for (const k of [...keyvals].reverse()) {
                kbd.notify_keyval(now(), k, Clutter.KeyState.RELEASED);
                await sleep(8);
            }
            return true;
        }, '(b)');
    }

    Pointer() {
        const [x, y] = global.get_pointer();
        return JSON.stringify([x, y]);
    }

    Geometry() {
        const [w, h] = global.display.get_size();
        return JSON.stringify({width: w, height: h,
            display: GLib.getenv('DISPLAY') ?? '', xauthority: GLib.getenv('XAUTHORITY') ?? '', scale: global.display.get_monitor_scale(global.display.get_primary_monitor())});
    }

    Move(x, y) {
        dev().ptr.notify_absolute_motion(now(), x, y);
        return true;
    }

    UserIdle() {
        // ms since the owner's last real input: the agent yields the moment the user touches mouse or keyboard
        return global.backend.get_core_idle_monitor().get_idletime();
    }

    List() {
        const tracker = Shell.WindowTracker.get_default();
        return JSON.stringify(windows().map(w => {
            const app = tracker.get_window_app(w);
            const r = w.get_frame_rect();
            return {
                id: String(w.get_id()),
                title: w.get_title() ?? '',
                wm_class: w.get_wm_class() ?? '',
                app_id: app ? app.get_id() : '',
                app_name: app ? app.get_name() : '',
                pid: w.get_pid(),
                focus: w.has_focus(),
                minimized: w.minimized,
                user_time: w.get_user_time(),
                above: w.is_above(),
                maximized: w.is_maximized(),
                frame: [r.x, r.y, r.width, r.height],
            };
        }));
    }

    Activate(id) {
        const w = find(id);
        if (!w)
            return false;
        Main.activateWindow(w);
        return true;
    }

    Close(id) {
        const w = find(id);
        if (!w)
            return false;
        w.delete(global.get_current_time());
        return true;
    }

    Minimize(id) {
        const w = find(id);
        if (!w)
            return false;
        w.minimize();
        return true;
    }

    Version() {
        return 6;
    }
}

// The assistant overlay : always above other windows, on every workspace, and parked
// in the bottom-right corner when it first appears. Only the shell can do this on Wayland.
const OVERLAY_CLASS = 'com.freefall.assistant';
const MARGIN = 16;
const pinned = new Map(); // window -> its signal handlers

function pinOverlay(w) {
    if (!w || w.get_wm_class() !== OVERLAY_CLASS)
        return;
    if (w.is_maximized())  // GNOME never keeps a maximized window above the others
        w.unmaximize();
    if (!w.is_above())
        w.make_above();
    if (!w.is_on_all_workspaces())
        w.stick();
}

// Pin now, when a late window class says it is the overlay after all, and whenever anything un-pins it.
function keepPinned(w) {
    pinOverlay(w);
    const later = () => GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
        if (w.get_compositor_private())
            pinOverlay(w);
        return GLib.SOURCE_REMOVE;
    });
    const follow = () => holdCorner(w);
    const ids = ['wm-class', 'above', 'on-all-workspaces', 'maximized-horizontally', 'maximized-vertically']
        .map(p => w.connect(`notify::${p}`, later));
    pinned.set(w, ids);
    ids.push(w.connect('size-changed', follow), w.connect('position-changed', follow));
    ids.push(w.connect('unmanaged', () => {
        pinned.delete(w);
        corners.delete(w);
    }));
}

// A window that changes its own size keeps its top-left corner, and GNOME pushes it back when it would leave the
// screen. The overlay lives in the bottom-right corner, so that is the corner it keeps: bigger and smaller again
// ends exactly where it was. Only a move by the user (same size, new place) or a resize by hand sets a new corner.
const corners = new Map(); // window -> {right, bottom} to keep, and the last frame {x, y, width, height}
let placing = false;

// Where a frame goes to keep its corner, pushed inside the work area only as far as needed.
function cornerSpot({right, bottom}, {width, height}, area) {
    const fit = (end, size, from, room) => Math.max(from, Math.min(end, from + room) - size);
    return [fit(right, width, area.x, area.width), fit(bottom, height, area.y, area.height)];
}

function holdCorner(w) {
    if (placing || w.get_wm_class() !== OVERLAY_CLASS || !w.get_compositor_private())
        return;
    const r = w.get_frame_rect();
    const c = corners.get(w);
    const keep = ({right, bottom}) => {
        const {x, y, width, height} = w.get_frame_rect();
        corners.set(w, {right, bottom, x, y, width, height});
    };
    const sameSize = c && c.width === r.width && c.height === r.height;
    if (sameSize && c.x === r.x && c.y === r.y)
        return;
    if (!c || sameSize || global.display.is_grabbed()) {
        keep({right: r.x + r.width, bottom: r.y + r.height});
        return;
    }
    const at = new Mtk.Rectangle({x: c.right - 1, y: c.bottom - 1, width: 1, height: 1});
    const monitor = global.display.get_monitor_index_for_rect(at);
    const area = monitor < 0 ? w.get_work_area_current_monitor() : w.get_work_area_for_monitor(monitor);
    if (r.height < area.height) { // as tall as the screen = snapped to a side, or no room: leave it there for now
        placing = true;
        try {
            w.move_frame(false, ...cornerSpot(c, r, area));
        } finally {
            placing = false;
        }
    }
    keep(c);
}

function parkOverlay(w) {
    if (!w || w.get_wm_class() !== OVERLAY_CLASS)
        return;
    const wa = w.get_work_area_current_monitor();
    const r = w.get_frame_rect();
    w.move_frame(true, wa.x + wa.width - r.width - MARGIN, wa.y + wa.height - r.height - MARGIN);
}

// FreeFall's own small desktop: an app gets all of it, so nothing half hidden lies around to mis-click.
// Small tools (calculator) and dialogs keep their size.
function useWholeDesk(w) {
    if (w.get_window_type() === Meta.WindowType.NORMAL && !w.get_transient_for() && w.can_maximize() &&
        w.get_frame_rect().width >= 600)
        w.maximize();
}

export default class FreeFallWindows extends Extension {
    enable() {
        this._created = global.display.connect('window-created', (_d, w) => {
            const id = w.connect('shown', () => {
                w.disconnect(id);
                keepPinned(w);
                if (this._desk)
                    useWholeDesk(w);
                // the first frame has its real size only after layout settles
                GLib.timeout_add(GLib.PRIORITY_DEFAULT, 150, () => {
                    parkOverlay(w);
                    return GLib.SOURCE_REMOVE;
                });
            });
        });
        windows().forEach(keepPinned);
        if (GLib.getenv('FREEFALL_DESK')) {
            // FreeFall's own desktop is always streamed to its window: no "screen is shared" pill to mis-click
            const pill = Main.panel.statusArea.screenSharing;
            if (pill) {
                pill.hide();
                this._pill = [pill, pill.connect('show', () => pill.hide())];
            }
            if (Main.overview.visible)
                Main.overview.hide();
            // No hardware here: an app that starts before our mouse and keyboard exist loses the first click or letters
            // (first click lost in 4 of 4 fresh desktops). Parked in the middle, away from the hot corner.
            const {width, height} = Main.layoutManager.primaryMonitor;
            dev([width / 2, height / 2]);
            this._desk = true;
            // Nobody else works here: a window that only says "is ready" behind the others comes to the front
            this._attention = ['window-demands-attention', 'window-marked-urgent'].map(
                s => global.display.connect(s, (_d, w) => w.has_focus() || Main.activateWindow(w)));
        }
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, new Api());
        this._dbus.export(Gio.DBus.session, OBJ_PATH);
        this._owner = Gio.bus_own_name_on_connection(Gio.DBus.session, BUS_NAME,
            Gio.BusNameOwnerFlags.NONE, null, null);
    }

    disable() {
        this._attention?.forEach(id => global.display.disconnect(id));
        this._attention = null;
        devices = null;
        pinned.forEach((ids, w) => ids.forEach(id => w.disconnect(id)));
        pinned.clear();
        corners.clear();
        this._pill?.[0].disconnect(this._pill[1]);
        this._pill = null;
        if (this._created) {
            global.display.disconnect(this._created);
            this._created = 0;
        }
        if (this._owner) {
            Gio.bus_unown_name(this._owner);
            this._owner = 0;
        }
        if (this._dbus) {
            this._dbus.unexport();
            this._dbus = null;
        }
    }
}
