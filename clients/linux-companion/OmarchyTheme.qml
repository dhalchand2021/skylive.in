import QtQuick
import Quickshell
import Quickshell.Io

// Live Omarchy theme palette reader (~/.local/state/omarchy/current/theme/colors.toml).
// Automatically follows `omarchy theme set ...` without restarting Freefall Companion.
QtObject {
    id: root

    readonly property string home: Quickshell.env("HOME") || ""
    readonly property string colorsPath: home + "/.local/state/omarchy/current/theme/colors.toml"

    // Default Tokyo Night palette (overwritten live from colors.toml)
    property color bg: "#1a1b26"
    property color bgDark: "#13141c"
    property color bgDeep: "#0e0e14"
    property color bgLight: "#24283b"
    property color selection: "#292e42"
    property color muted: "#414868"

    property color fg: "#a9b1d6"
    property color fgDim: "#565f89"
    property color fgBright: "#c0caf5"

    property color accent: "#7aa2f7"
    property color red: "#f7768e"
    property color green: "#9ece6a"
    property color yellow: "#e0af68"
    property color orange: "#eb927b"
    property color cyan: "#449dab"
    property color magenta: "#ad8ee6"

    // Omarchy structural tokens (sharp Hyprland corners + system monospace alias)
    property int radius: 0
    property string fontFamily: "monospace"

    // Derived interactive surface tokens (mirroring Omarchy shell.toml [controls])
    readonly property color borderOuter: accent
    readonly property color borderSubtle: Qt.rgba(fg.r, fg.g, fg.b, 0.22)
    readonly property color borderFaint: Qt.rgba(fg.r, fg.g, fg.b, 0.12)
    readonly property color cardFill: Qt.rgba(fg.r, fg.g, fg.b, 0.04)
    readonly property color hoverFill: Qt.rgba(fg.r, fg.g, fg.b, 0.09)
    readonly property color selectedFill: Qt.rgba(accent.r, accent.g, accent.b, 0.18)
    readonly property color dangerFill: Qt.rgba(red.r, red.g, red.b, 0.16)
    readonly property color okFill: Qt.rgba(green.r, green.g, green.b, 0.14)

    function parseColorsToml(raw) {
        if (!raw || raw.length === 0) return
        var map = {}
        var lines = raw.split(/\r?\n/)
        for (var i = 0; i < lines.length; i++) {
            var m = lines[i].match(/^\s*([a-zA-Z0-9_]+)\s*=\s*"(#[0-9a-fA-F]{6})"\s*$/)
            if (m) map[m[1]] = m[2]
        }
        if (map.background) bg = map.background
        if (map.dark_background) bgDark = map.dark_background
        else if (map.background) bgDark = Qt.darker(map.background, 1.18)
        if (map.darker_background) bgDeep = map.darker_background
        else bgDeep = Qt.darker(bgDark, 1.15)
        if (map.lighter_background) bgLight = map.lighter_background
        else bgLight = Qt.lighter(bg, 1.2)
        if (map.selection) selection = map.selection
        if (map.muted) muted = map.muted

        if (map.foreground) fg = map.foreground
        if (map.dark_foreground) fgDim = map.dark_foreground
        if (map.bright_foreground) fgBright = map.bright_foreground
        else if (map.foreground) fgBright = Qt.lighter(map.foreground, 1.12)

        if (map.accent) accent = map.accent
        if (map.red) red = map.red
        if (map.green) green = map.green
        if (map.yellow) yellow = map.yellow
        if (map.orange) orange = map.orange
        else if (map.bright_yellow) orange = map.bright_yellow
        if (map.cyan) cyan = map.cyan
        if (map.magenta) magenta = map.magenta
    }

    property FileView _watcher: FileView {
        path: root.colorsPath
        watchChanges: true
        onLoaded: root.parseColorsToml(text())
        onFileChanged: reload()
    }
}
