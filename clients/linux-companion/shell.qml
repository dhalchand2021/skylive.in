import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland

// Faithful Linux (Hyprland / Omarchy) clone of macOS Freefall:
// 1. Click-through Drop pointer (`DropShape` from BuddyViews.swift) floating beside your cursor
//    with spring physics, listening rings, thinking shimmer, flight to targets, SpeechBubble, and LabelPill.
// 2. Stationary top-right Popover (`PopoverView.swift`) that NEVER flees the cursor —
//    every button (Mic, Mode, TextInput, Stop, Close) is effortlessly clickable, with shortcut keycaps.
ShellRoot {
    id: root

    // Freefall Theme.Palette (dark mode tokens from Theme.swift)
    readonly property color canopy:       "#FF7246"
    readonly property color canopyHi:     "#FF9C73"
    readonly property color canopyDeep:   "#F0582B"
    readonly property color sky:          "#7EAFFF"
    readonly property color hold:         "#FFBB2E"
    readonly property color holdDeep:     "#E8A010"
    readonly property color cutaway:      "#FF5577"
    readonly property color landed:       "#38C98B"
    readonly property color ink:          "#F3F4F7"
    readonly property color ink2:         "#A4A9B5"
    readonly property color ink3:         "#6D7380"
    readonly property color surface:      "#F01D1F26"
    readonly property color surfaceSunken:"#15171C"
    readonly property color pillBg:       "#E01E2028"
    readonly property color hairline:     "#26FFFFFF"

    property string daemonUrl: "http://" + (Quickshell.env("FREEFALL_COMPANION_ADDR") || "127.0.0.1:8769")
    property int cursorX: 640
    property int cursorY: 360
    property int screenW: 1920
    property int screenH: 1080
    property string phase: "idle"        // idle | listening | thinking | working | done | error
    property string mode: "dry-run"      // dry-run | guide | live
    property bool expanded: false        // stationary top-right popover visibility
    property bool showSettings: false    // Settings modal window
    property bool showOnboarding: false  // 7-step Onboarding wizard
    property string cfgLlmUrl: "http://127.0.0.1:8000/v1"
    property string cfgModel: "default"
    property bool cfgHasApiKey: false
    property string cfgExecSpeed: "normal"
    property bool cfgShowBuddy: true
    property bool cfgFollowCursor: true
    property bool cfgDrawingOn: true
    property bool cfgDrawingsVisible: false
    property string cfgPointerSpeed: "normal"
    property bool cfgLaunchAtLogin: false
    property bool cfgUpdateDaily: true
    property string cfgSttUrl: ""
    property string cfgSttModel: "whisper-1"
    property string cfgVoiceLang: "auto"
    property bool cfgVoiceLocal: true
    property bool cfgVoiceOn: false
    property real cfgVoiceRate: 0.5
    property bool cfgConfirmRisky: true
    property int cfgCountdown: 5
    property bool cfgDriveConsent: false
    property string cfgPointerTolerance: "normal"
    property string cfgTalkKey: "SUPER + ALT + V"
    property string cfgTalkMode: "hold"
    property string cfgPanelKey: "SUPER + SHIFT + V"
    property string cfgStopKey: "SUPER + SHIFT + ESCAPE"
    property string cfgCaptureMode: "screen"
    property string cfgPrivateApp: ""
    property bool cfgLetModelSeeFreefall: false
    property bool cfgMemoryEnabled: false
    property bool cfgDisclosureAccepted: false
    property string labelText: ""
    property string bubbleStyle: "none"  // none | transcript | say
    property string bubbleText: ""
    property string liveTranscript: ""
    property string aiReply: ""
    property string plannedCmd: ""
    property string safetyStatus: "none"
    property string safetyReason: ""
    property int targetX: -1
    property int targetY: -1
    property string targetLabel: ""
    property real lastLatencyMs: 0
    property var recentTasks: []
    property string confirmSummary: ""
    property real confirmRemaining: 0
    property int confirmTotal: 5
    property int pollInFlight: 0
    property real animTime: 0
    property real flightU: 1.0
    property real flightStartX: 640
    property real flightStartY: 360
    property real flightCtrlX: 640
    property real flightCtrlY: 300
    property real flightEndX: 640
    property real flightEndY: 360
    property real rippleAge: 9.0
    property real rippleX: -100
    property real rippleY: -100
    property real errorShakeAge: 9.0

    function startFlight(toX, toY) {
        flightStartX = buddyAnchor.x + 3;
        flightStartY = buddyAnchor.y + 3;
        flightEndX = toX;
        flightEndY = toY;
        var dx = toX - flightStartX;
        var dy = toY - flightStartY;
        var dist = Math.max(1.0, Math.sqrt(dx * dx + dy * dy));
        var nx = -dy / dist;
        var ny = dx / dist;
        if (ny > 0 || (ny === 0 && nx > 0)) { nx = -nx; ny = -ny; }
        var lift = Math.min(dist * 0.22, 110.0);
        flightCtrlX = (flightStartX + toX) / 2.0 + nx * lift;
        flightCtrlY = (flightStartY + toY) / 2.0 + ny * lift;
        flightU = 0.0;
    }

    onTargetXChanged: {
        if (targetX >= 0 && targetY >= 0 && phase === "working") {
            startFlight(targetX, targetY);
        }
    }
    onPhaseChanged: {
        if (phase === "error") errorShakeAge = 0.0;
        if (phase === "working" && targetX >= 0 && targetY >= 0) startFlight(targetX, targetY);
    }

    function postAction(path, obj) {
        var xhr = new XMLHttpRequest();
        xhr.open("POST", daemonUrl + path);
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.send(obj ? JSON.stringify(obj) : "{}");
    }

    function pollState() {
        if (pollInFlight > 0) return;
        pollInFlight = 1;
        var xhr = new XMLHttpRequest();
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE) {
                pollInFlight = 0;
                if (xhr.status === 200) {
                    try {
                        var d = JSON.parse(xhr.responseText);
                        cursorX = d.cursor_x;
                        cursorY = d.cursor_y;
                        screenW = d.screen_w;
                        screenH = d.screen_h;
                        phase = d.phase;
                        mode = d.mode;
                        // Update config fields BEFORE toggling modal visibility so drafts are never stale
                        if (d.config) {
                            cfgLlmUrl = d.config.llm_url || cfgLlmUrl;
                            cfgModel = d.config.model || cfgModel;
                            cfgHasApiKey = !!d.config.has_api_key;
                            cfgExecSpeed = d.config.exec_speed || "normal";
                            cfgShowBuddy = (d.config.show_buddy !== undefined) ? !!d.config.show_buddy : true;
                            cfgFollowCursor = (d.config.follow_cursor !== undefined) ? !!d.config.follow_cursor : true;
                            cfgDrawingOn = (d.config.drawing_on !== undefined) ? !!d.config.drawing_on : true;
                            cfgDrawingsVisible = !!d.config.drawings_visible;
                            cfgPointerSpeed = d.config.pointer_speed || "normal";
                            cfgLaunchAtLogin = !!d.config.launch_at_login;
                            cfgUpdateDaily = (d.config.update_daily !== undefined) ? !!d.config.update_daily : true;
                            cfgSttUrl = d.config.stt_url !== undefined ? d.config.stt_url : cfgSttUrl;
                            cfgSttModel = d.config.stt_model || cfgSttModel;
                            cfgVoiceLang = d.config.voice_lang || cfgVoiceLang;
                            cfgVoiceLocal = (d.config.voice_local !== undefined) ? !!d.config.voice_local : true;
                            cfgVoiceOn = !!d.config.voice_on;
                            cfgVoiceRate = d.config.voice_rate !== undefined ? d.config.voice_rate : 0.5;
                            cfgConfirmRisky = (d.config.confirm_risky !== undefined) ? !!d.config.confirm_risky : true;
                            cfgCountdown = d.config.countdown || 5;
                            cfgDriveConsent = !!d.config.drive_consent;
                            cfgPointerTolerance = d.config.pointer_tolerance || "normal";
                            cfgTalkKey = d.config.talk_key || cfgTalkKey;
                            cfgTalkMode = d.config.talk_mode || cfgTalkMode;
                            cfgPanelKey = d.config.panel_key || cfgPanelKey;
                            cfgStopKey = d.config.stop_key || cfgStopKey;
                            cfgCaptureMode = d.config.capture_mode || "screen";
                            cfgPrivateApp = d.config.private_app || "";
                            cfgLetModelSeeFreefall = !!d.config.let_model_see_freefall;
                            cfgMemoryEnabled = !!d.config.memory_enabled;
                            cfgDisclosureAccepted = !!d.config.disclosure_accepted;
                        }
                        expanded = d.expanded;
                        showSettings = !!d.show_settings;
                        showOnboarding = !!d.show_onboarding;
                        labelText = d.label_text || "";
                        bubbleStyle = d.bubble_style || "none";
                        bubbleText = d.bubble_text || "";
                        liveTranscript = d.live_transcript || "";
                        aiReply = d.ai_reply || "";
                        plannedCmd = d.planned_cmd || "";
                        safetyStatus = d.safety_status || "none";
                        safetyReason = d.safety_reason || "";
                        targetX = d.target_x;
                        targetY = d.target_y;
                        targetLabel = d.target_label || "";
                        lastLatencyMs = d.last_latency_ms || 0;
                        recentTasks = d.recent || [];
                        if (d.confirm && d.confirm.summary) {
                            confirmSummary = d.confirm.summary;
                            confirmRemaining = d.confirm.remaining || 0;
                            confirmTotal = d.confirm.total || 5;
                        } else {
                            confirmSummary = "";
                            confirmRemaining = 0;
                        }
                    } catch (e) {}
                }
            }
        };
        xhr.open("GET", daemonUrl + "/state");
        xhr.send();
    }

    Timer {
        interval: 16
        running: true
        repeat: true
        onTriggered: {
            root.animTime += 0.016;
            if (root.flightU < 1.0) {
                root.flightU = Math.min(1.0, root.flightU + 0.032);
                if (root.flightU >= 1.0) {
                    root.rippleX = root.flightEndX;
                    root.rippleY = root.flightEndY;
                    root.rippleAge = 0.0;
                }
            }
            if (root.rippleAge < 1.0) root.rippleAge += 0.016;
            if (root.errorShakeAge < 1.0) root.errorShakeAge += 0.016;
            if (root.phase === "thinking") dropCanvas.requestPaint();
            root.pollState();
        }
    }

    PanelWindow {
        id: overlay
        anchors {
            top: true
            bottom: true
            left: true
            right: true
        }
        color: "transparent"
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.namespace: "freefall-companion"
        WlrLayershell.keyboardFocus: (root.expanded || root.showSettings || root.showOnboarding)
                                     ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

        // CRITICAL UX FIX:
        // The Drop pointer, SpeechBubble, and LabelPill are ALWAYS 100% click-through!
        // Only the active stationary surface (Onboarding, Settings, or Popover) accepts input.
        Item { id: emptyMask; x: 0; y: 0; width: 0; height: 0 }
        mask: Region {
            item: root.showOnboarding           ? onboardingModal
                : root.showSettings             ? settingsModal
                : root.expanded                 ? popoverCard
                : root.confirmSummary.length > 0 ? confirmPill
                : emptyMask
        }

        // =====================================================================
        // 1. Click-Through Target Highlight Ring (InkLayer + Click Ripple)
        // =====================================================================
        Item {
            id: targetRing
            visible: root.cfgDrawingOn && root.targetX >= 0 && root.targetY >= 0
            x: root.targetX - 24
            y: root.targetY - 24
            width: 48
            height: 48

            Rectangle {
                anchors.centerIn: parent
                width: 40
                height: 40
                radius: 20
                color: "#22FF7246"
                border.color: root.safetyStatus === "blocked" ? root.cutaway : root.canopy
                border.width: 2.2

                SequentialAnimation on scale {
                    running: targetRing.visible
                    loops: Animation.Infinite
                    NumberAnimation { from: 0.85; to: 1.25; duration: 650; easing.type: Easing.InOutQuad }
                    NumberAnimation { from: 1.25; to: 0.85; duration: 650; easing.type: Easing.InOutQuad }
                }
            }

            Rectangle {
                anchors.centerIn: parent
                width: 7
                height: 7
                radius: 3.5
                color: root.safetyStatus === "blocked" ? root.cutaway : root.canopy
            }

            // Ink target label pill (Overlay.swift InkLayer.label style)
            Rectangle {
                visible: root.targetLabel.length > 0
                anchors.left: parent.right
                anchors.leftMargin: 6
                anchors.verticalCenter: parent.verticalCenter
                width: inkLbl.implicitWidth + 14
                height: 22
                radius: 11
                color: root.safetyStatus === "blocked" ? root.cutaway : root.canopy
                Text {
                    id: inkLbl
                    anchors.centerIn: parent
                    text: root.targetLabel
                    color: "#FFFFFF"
                    font.pixelSize: 11
                    font.family: "monospace"
                    font.bold: true
                }
            }
        }

        // Interactive ConfirmPill (BuddyViews.swift ConfirmPill — centered bottom, clickable!)
        Rectangle {
            id: confirmPill
            visible: root.confirmSummary.length > 0
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 42
            width: confirmRow.implicitWidth + 20
            height: 38
            radius: 19
            color: "#1D1F26"
            border.color: root.hold
            border.width: 1.2

            RowLayout {
                id: confirmRow
                anchors.centerIn: parent
                spacing: 8

                Rectangle {
                    width: 22; height: 22; radius: 11
                    color: "#22FFBB2E"; border.color: root.hold; border.width: 1.5
                    Text { anchors.centerIn: parent; text: Math.ceil(root.confirmRemaining); color: root.ink; font.pixelSize: 11; font.bold: true }
                }
                Text { text: root.confirmSummary; color: root.ink; font.pixelSize: 12; font.weight: Font.DemiBold }
                Rectangle {
                    width: 56; height: 24; radius: 12; color: "#1AFFFFFF"
                    Text { anchors.centerIn: parent; text: "Cancel"; color: root.ink; font.pixelSize: 11; font.bold: true }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/confirm", { approved: false }) }
                }
                Rectangle {
                    width: 48; height: 24; radius: 12; color: root.canopy
                    Text { anchors.centerIn: parent; text: "Now"; color: "#FFFFFF"; font.pixelSize: 11; font.bold: true }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/confirm", { approved: true }) }
                }
            }
        }

        // 1.5 Curved Flight 12-Dot Canopy Trail & Landing Click Ripple (Flight.swift + Overlay.swift)
        Repeater {
            model: root.flightU < 1.0 ? 10 : 0
            delegate: Rectangle {
                property real uSample: Math.max(0.0, root.flightU - (index + 1) * 0.045)
                property real e: uSample < 0.5 ? 4 * uSample * uSample * uSample : 1 - Math.pow(-2 * uSample + 2, 3) / 2
                property real px: (1 - e) * (1 - e) * root.flightStartX + 2 * (1 - e) * e * root.flightCtrlX + e * e * root.flightEndX
                property real py: (1 - e) * (1 - e) * root.flightStartY + 2 * (1 - e) * e * root.flightCtrlY + e * e * root.flightEndY
                property real sz: Math.max(2, 7 - index * 0.55)
                x: px - sz / 2
                y: py - sz / 2
                width: sz; height: sz; radius: sz / 2
                color: root.canopy
                opacity: Math.max(0, 0.48 * (1 - index / 10.0))
            }
        }

        Rectangle {
            visible: root.rippleAge < 0.6
            property real k: Math.min(1.0, root.rippleAge / 0.6)
            x: root.rippleX - width / 2
            y: root.rippleY - height / 2
            width: 26; height: 26; radius: 13
            color: "transparent"
            border.color: root.canopy
            border.width: 2
            scale: 0.4 + 1.3 * k
            opacity: Math.max(0, 0.75 * (1 - k))
        }

        // =====================================================================
        // 2. Click-Through Buddy Drop Pointer (`DropShape` + `SpeechBubble` + `LabelPill`)
        //    Follows cursor with spring; flies on quadratic Bezier arc to targets!
        // =====================================================================
        Item {
            id: buddyAnchor
            visible: root.cfgShowBuddy
            property bool inFlight: root.flightU < 1.0
            property real eFlight: root.flightU < 0.5 ? 4 * root.flightU * root.flightU * root.flightU : 1 - Math.pow(-2 * root.flightU + 2, 3) / 2
            property real arcX: (1 - eFlight) * (1 - eFlight) * root.flightStartX + 2 * (1 - eFlight) * eFlight * root.flightCtrlX + eFlight * eFlight * root.flightEndX
            property real arcY: (1 - eFlight) * (1 - eFlight) * root.flightStartY + 2 * (1 - eFlight) * eFlight * root.flightCtrlY + eFlight * eFlight * root.flightEndY
            property real shakeDx: (root.errorShakeAge < 0.4)
                ? (6.0 * Math.sin((root.errorShakeAge / 0.4) * 3.0 * 2.0 * Math.PI) * (1.0 - root.errorShakeAge / 0.4))
                : 0.0
            property bool flyingToTarget: root.phase === "working" && root.targetX >= 0 && root.targetY >= 0
            property real tipX: inFlight ? arcX : (flyingToTarget ? root.targetX : (root.cfgFollowCursor ? (root.cursorX + 24) : (overlay.width - 64)))
            property real tipY: inFlight ? arcY : (flyingToTarget ? root.targetY : (root.cfgFollowCursor ? (root.cursorY + 20) : 72))

            x: Math.max(4, Math.min(overlay.width - 32, tipX - 3 + shakeDx))
            y: Math.max(4, Math.min(overlay.height - 32, tipY - 3))
            width: 28
            height: 28
            scale: inFlight ? (1.0 + 0.14 * Math.sin(Math.PI * root.flightU)) : 1.0

            Behavior on x { enabled: !buddyAnchor.inFlight; SpringAnimation { spring: 6.5; damping: 0.62 } }
            Behavior on y { enabled: !buddyAnchor.inFlight; SpringAnimation { spring: 6.5; damping: 0.62 } }

            // Listening concentric pulsing Canopy rings (BuddyViews.swift lines 75-89)
            Rectangle {
                visible: root.phase === "listening"
                x: 16 - width / 2
                y: 16 - height / 2
                width: 22
                height: 22
                radius: 11
                color: "transparent"
                border.color: root.canopy
                border.width: 1.6
                opacity: 0.65
                SequentialAnimation on scale {
                    running: root.phase === "listening"
                    loops: Animation.Infinite
                    NumberAnimation { from: 1.0; to: 1.65; duration: 600; easing.type: Easing.OutQuad }
                    NumberAnimation { from: 1.65; to: 1.0; duration: 600; easing.type: Easing.InQuad }
                }
            }
            Rectangle {
                visible: root.phase === "listening"
                x: 16 - width / 2
                y: 16 - height / 2
                width: 22
                height: 22
                radius: 11
                color: "transparent"
                border.color: root.canopy
                border.width: 1.2
                opacity: 0.28
                SequentialAnimation on scale {
                    running: root.phase === "listening"
                    loops: Animation.Infinite
                    NumberAnimation { from: 1.25; to: 2.15; duration: 900; easing.type: Easing.OutQuad }
                    NumberAnimation { from: 2.15; to: 1.25; duration: 900; easing.type: Easing.InQuad }
                }
            }

            // Done Landed-Green burst ring (BuddyViews.swift lines 90-96)
            Rectangle {
                visible: root.phase === "done"
                x: 16 - width / 2
                y: 16 - height / 2
                width: 22
                height: 22
                radius: 11
                color: "transparent"
                border.color: root.landed
                border.width: 2
                scale: 1.45
                opacity: 0.55
            }

            // Exact DropShape Canvas (28x28, circle r=9 at (16,16), tangent tip at (3,3))
            Canvas {
                id: dropCanvas
                width: 28
                height: 28
                property string currentPhase: root.phase
                onCurrentPhaseChanged: requestPaint()
                Component.onCompleted: requestPaint()

                // Subtle idle breathing (Theme.Buddy.breathPeriod = 3.6s)
                SequentialAnimation on scale {
                    running: root.phase === "idle"
                    loops: Animation.Infinite
                    NumberAnimation { from: 1.0; to: 1.045; duration: 1800; easing.type: Easing.InOutSine }
                    NumberAnimation { from: 1.045; to: 1.0; duration: 1800; easing.type: Easing.InOutSine }
                }

                onPaint: {
                    var ctx = getContext("2d");
                    ctx.reset();
                    ctx.clearRect(0, 0, width, height);

                    var a0 = Math.atan2(7.34 - 16.0, 18.43 - 16.0);
                    var a1 = Math.atan2(18.43 - 16.0, 7.34 - 16.0);

                    function traceDrop() {
                        ctx.beginPath();
                        ctx.moveTo(3, 3);
                        ctx.lineTo(18.43, 7.34);
                        ctx.arc(16, 16, 9, a0, a1, false);
                        ctx.closePath();
                    }

                    // Body gradient matching Theme.Gradient.body(for:)
                    var grad = ctx.createLinearGradient(3, 3, 25, 25);
                    if (currentPhase === "error") {
                        grad.addColorStop(0.0, "#FF7A94");
                        grad.addColorStop(0.5, "#FF5577");
                        grad.addColorStop(1.0, "#E3365A");
                    } else if (currentPhase === "done") {
                        grad.addColorStop(0.0, "#5EE2A8");
                        grad.addColorStop(0.5, "#38C98B");
                        grad.addColorStop(1.0, "#1FA971");
                    } else {
                        grad.addColorStop(0.0, "#FF9C73");
                        grad.addColorStop(0.5, "#FF7246");
                        grad.addColorStop(1.0, "#F0582B");
                    }

                    traceDrop();
                    ctx.fillStyle = grad;
                    ctx.fill();

                    // Thinking diagonal ShimmerBand (BuddyViews.swift lines 100-102, 126-138)
                    if (currentPhase === "thinking") {
                        ctx.save();
                        traceDrop();
                        ctx.clip();
                        var ph = (root.animTime % 1.1) / 1.1;
                        var sx = -18 + 54 * ph;
                        var sg = ctx.createLinearGradient(sx, 0, sx + 14, 10);
                        sg.addColorStop(0.0, "rgba(255,255,255,0)");
                        sg.addColorStop(0.5, "rgba(255,255,255,0.75)");
                        sg.addColorStop(0.75, "rgba(126,175,255,0.45)");
                        sg.addColorStop(1.0, "rgba(255,255,255,0)");
                        ctx.fillStyle = sg;
                        ctx.fillRect(0, 0, 28, 28);
                        ctx.restore();
                    }

                    // Specular white highlight ellipse at (12.5, 12.5) rotated -45 deg
                    ctx.save();
                    ctx.translate(12.5, 12.5);
                    ctx.rotate(-Math.PI / 4);
                    ctx.beginPath();
                    ctx.ellipse(-4.2, -2.6, 8.4, 5.2);
                    ctx.fillStyle = "rgba(255,255,255,0.34)";
                    ctx.fill();
                    ctx.restore();

                    // Crisp white stroke (1.6 pt)
                    traceDrop();
                    ctx.lineWidth = 1.6;
                    ctx.strokeStyle = "rgba(255,255,255,0.95)";
                    ctx.stroke();
                }

                // Inner glyph: checkmark on done, "!" on error (BuddyViews.swift lines 23-45)
                Text {
                    visible: root.phase === "done" || root.phase === "error"
                    x: 16 - width / 2
                    y: 16 - height / 2
                    text: root.phase === "done" ? "✓" : "!"
                    color: "#FFFFFF"
                    font.pixelSize: 10
                    font.bold: true
                }
            }

            // SpeechBubble next to the Drop (Overlay.swift lines 86-95)
            // Top-aligned to the Drop with generous horizontal gap so it never overlaps LabelPill.
            Rectangle {
                id: speechBubble
                visible: root.bubbleText.length > 0 && root.bubbleStyle !== "none"
                property bool flipLeft: (buddyAnchor.x + 42 + 260) > overlay.width
                x: flipLeft ? (-width - 14) : 42
                y: -6
                width: Math.min(256, bubbleTxt.implicitWidth + 28)
                height: Math.max(34, bubbleTxt.implicitHeight + 16)
                radius: 14
                color: root.surface
                border.color: root.bubbleStyle === "transcript" ? root.canopy : root.hairline
                border.width: root.bubbleStyle === "transcript" ? 1.2 : 0.8

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 12
                    anchors.rightMargin: 12
                    anchors.topMargin: 7
                    anchors.bottomMargin: 7
                    spacing: 2

                    Text {
                        id: bubbleTxt
                        Layout.maximumWidth: 218
                        text: root.bubbleText
                        color: root.bubbleStyle === "transcript" ? root.ink2 : root.ink
                        font.pixelSize: 13
                        font.weight: Font.Medium
                        wrapMode: Text.Wrap
                        maximumLineCount: 4
                        elide: Text.ElideRight
                    }

                    // Blinking Canopy orange caret for live speech transcript
                    Rectangle {
                        visible: root.bubbleStyle === "transcript"
                        width: 2
                        height: 14
                        radius: 1
                        color: root.canopy
                        opacity: (Math.floor(root.animTime * 2) % 2 === 0) ? 1.0 : 0.15
                    }
                }
            }

            // LabelPill directly under the Drop (BuddyViews.swift lines 141-193)
            // Automatically shifts below SpeechBubble when multi-line so they never collide.
            Rectangle {
                id: labelPill
                visible: root.phase !== "idle" && root.labelText.length > 0
                x: 16 - width / 2
                y: speechBubble.visible ? Math.max(38, speechBubble.y + speechBubble.height + 6) : 36
                width: pillRow.implicitWidth + 18
                height: 26
                radius: 13
                color: root.pillBg
                border.color: root.hairline
                border.width: 0.8

                RowLayout {
                    id: pillRow
                    anchors.centerIn: parent
                    spacing: 7

                    Rectangle {
                        width: 6
                        height: 6
                        radius: 3
                        color: root.phase === "error" ? root.cutaway
                             : root.phase === "done"  ? root.landed
                             : root.canopy
                        opacity: root.phase === "listening"
                                 ? (0.55 + 0.45 * Math.cos(2 * Math.PI * root.animTime / 1.2))
                                 : 1.0
                    }

                    Text {
                        text: root.labelText
                        color: root.ink
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                    }
                }
            }
        }

        // =====================================================================
        // 3. Stationary Top-Right Popover (1:1 macOS PopoverView.swift layout, 360px wide)
        // =====================================================================
        Rectangle {
            id: popoverCard
            visible: root.expanded
            x: overlay.width - width - 16
            y: 44
            width: 360
            height: popCol.implicitHeight
            radius: 14
            color: "#1D1F26"
            border.color: "#33FFFFFF"
            border.width: 1

            function prettyKey(raw) {
                return String(raw || "")
                    .replace(/code:590/gi, "Speak")
                    .replace(/ESCAPE/gi, "Esc")
                    .replace(/SUPER/gi, "Super")
                    .replace(/SHIFT/gi, "Shift")
                    .replace(/CTRL/gi, "Ctrl")
                    .replace(/ALT/gi, "Alt");
            }

            ColumnLayout {
                id: popCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                spacing: 0

                // 1. Header (DropMark + "Freefall" + status + Stop + Settings gear)
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14
                    Layout.topMargin: 12; Layout.bottomMargin: 10
                    spacing: 8

                    // Authentic DropMark (16x16)
                    Canvas {
                        width: 16; height: 16
                        Component.onCompleted: requestPaint()
                        onPaint: {
                            var ctx = getContext("2d");
                            ctx.reset();
                            var k = width / 28.0;
                            var a0 = Math.atan2(7.34 - 16.0, 18.43 - 16.0);
                            var a1 = Math.atan2(18.43 - 16.0, 7.34 - 16.0);
                            ctx.beginPath();
                            ctx.moveTo(3 * k, 3 * k);
                            ctx.lineTo(18.43 * k, 7.34 * k);
                            ctx.arc(16 * k, 16 * k, 9 * k, a0, a1, false);
                            ctx.closePath();
                            var g = ctx.createLinearGradient(3 * k, 3 * k, 25 * k, 25 * k);
                            g.addColorStop(0.0, "#FF9C73");
                            g.addColorStop(0.55, "#FF7246");
                            g.addColorStop(1.0, "#F0582B");
                            ctx.fillStyle = g;
                            ctx.fill();
                            ctx.lineWidth = 1.2;
                            ctx.strokeStyle = "rgba(255,255,255,0.92)";
                            ctx.stroke();
                        }
                    }

                    Text {
                        text: "Freefall"
                        color: root.ink
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        Layout.fillWidth: true
                    }

                    RowLayout {
                        spacing: 5
                        Rectangle {
                            width: 6; height: 6; radius: 3
                            color: root.phase === "idle" ? root.landed
                                 : root.phase === "error" ? root.cutaway
                                 : root.canopy
                        }
                        Text {
                            text: root.phase === "idle" ? "Ready" : (root.labelText || root.phase)
                            color: root.ink2
                            font.pixelSize: 11
                            font.weight: Font.Medium
                        }
                    }

                    // Stop button (only when busy)
                    Rectangle {
                        visible: root.phase !== "idle"
                        width: 22; height: 22; radius: 11
                        color: stopHover.containsMouse ? "#38FF5577" : "#1FFF5577"
                        Text { anchors.centerIn: parent; text: "■"; color: root.cutaway; font.pixelSize: 9 }
                        MouseArea { id: stopHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/abort") }
                    }

                    // Settings gear (PopoverView.swift line 122)
                    Rectangle {
                        width: 24; height: 24; radius: 6
                        color: gearHover.containsMouse ? "#18FFFFFF" : "transparent"
                        Text { anchors.centerIn: parent; text: "⚙"; color: root.ink2; font.pixelSize: 14 }
                        MouseArea { id: gearHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/window", { open: "settings" }) }
                    }
                }

                // 2. Sending status line (PopoverView.swift line 103)
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14; Layout.bottomMargin: 10
                    spacing: 6
                    Rectangle { width: 6; height: 6; radius: 3; color: root.canopy }
                    Text {
                        text: (root.cfgCaptureMode === "app" && root.cfgPrivateApp.length > 0
                               ? ("Private: " + root.cfgPrivateApp)
                               : "Whole screen") + " → " + root.cfgModel
                        color: root.ink2
                        font.pixelSize: 12
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                }

                // 3. Ask Field (height 40, sunken #15171C, Canopy mic button)
                Rectangle {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14
                    height: 40
                    radius: 8
                    color: root.surfaceSunken
                    border.color: askInput.activeFocus ? root.canopy : root.hairline
                    border.width: askInput.activeFocus ? 1.4 : 0.7

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 6; anchors.rightMargin: 10
                        spacing: 8

                        Rectangle {
                            width: 28; height: 28; radius: 14
                            color: root.phase === "listening" ? root.canopy
                                 : micMouse.containsMouse ? "#24FF7246" : "transparent"
                            border.color: root.canopy
                            border.width: 1.2
                            Text {
                                anchors.centerIn: parent
                                text: root.phase === "listening" ? "■" : "🎙"
                                color: root.phase === "listening" ? "#FFFFFF" : root.canopy
                                font.pixelSize: root.phase === "listening" ? 10 : 12
                            }
                            MouseArea {
                                id: micMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: root.postAction("/voice/toggle")
                            }
                        }

                        TextInput {
                            id: askInput
                            Layout.fillWidth: true
                            color: root.ink
                            font.pixelSize: 13
                            clip: true
                            selectByMouse: true
                            Keys.onReturnPressed: {
                                if (text.trim().length > 0) {
                                    root.postAction("/ask", { text: text.trim() });
                                    text = "";
                                }
                            }
                            Keys.onEscapePressed: root.postAction("/toggle")
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Ask Freefall to do something"
                                color: root.ink3
                                font.pixelSize: 13
                                visible: askInput.text.length === 0
                            }
                        }
                    }
                }

                // 4. Compact Talk Hint (PopoverView.swift line 160)
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14; Layout.topMargin: 7
                    spacing: 5
                    Text {
                        text: root.cfgTalkMode === "hold" ? "Hold" : "Press"
                        color: root.ink2; font.pixelSize: 11
                    }
                    Rectangle {
                        width: talkCap.implicitWidth + 10; height: 19; radius: 5
                        color: "#14FFFFFF"; border.color: "#22FFFFFF"; border.width: 0.7
                        Text {
                            id: talkCap; anchors.centerIn: parent
                            text: popoverCard.prettyKey(root.cfgTalkKey)
                            color: root.ink; font.pixelSize: 11; font.weight: Font.Medium
                        }
                    }
                    Text {
                        text: "to talk from any app"
                        color: root.ink2; font.pixelSize: 11
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }
                }

                // 5. Unified macOS Mode Segmented Control + Note (PopoverView.swift line 216)
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14
                    Layout.topMargin: 12; Layout.bottomMargin: 12
                    spacing: 6

                    Rectangle {
                        Layout.fillWidth: true
                        height: 30
                        radius: 8
                        color: root.surfaceSunken
                        border.color: root.hairline
                        border.width: 0.6

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 3
                            spacing: 2

                            Repeater {
                                model: [
                                    { id: "dry-run", label: "Dry-run" },
                                    { id: "guide",   label: "Guide" },
                                    { id: "live",    label: "Live" }
                                ]
                                delegate: Rectangle {
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    radius: 6
                                    property bool active: root.mode === modelData.id
                                    color: active ? (modelData.id === "live" ? "#38FF5577" : "#2D313D") : "transparent"
                                    border.color: active ? (modelData.id === "live" ? root.cutaway : "#28FFFFFF") : "transparent"
                                    border.width: active ? 0.8 : 0

                                    Text {
                                        anchors.centerIn: parent
                                        text: modelData.label
                                        color: active ? root.ink : root.ink2
                                        font.pixelSize: 12
                                        font.weight: active ? Font.DemiBold : Font.Normal
                                    }
                                    MouseArea {
                                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                        onClicked: root.postAction("/mode", { mode: modelData.id })
                                    }
                                }
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.mode === "dry-run" ? "Plans and shows rings — clicks nothing."
                            : root.mode === "guide"   ? "Flies the Drop to show you where to click."
                            : "Acts directly on your desktop. Press Stop anytime."
                        color: root.ink2
                        font.pixelSize: 12
                    }
                }

                // 6. Answer Card (PopoverView.swift line 228, only when present)
                Rectangle { visible: root.aiReply.length > 0; Layout.fillWidth: true; height: 1; color: root.hairline }
                ColumnLayout {
                    visible: root.aiReply.length > 0
                    Layout.fillWidth: true
                    Layout.margins: 14
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Answer"; color: root.ink2; font.pixelSize: 11; font.weight: Font.DemiBold; Layout.fillWidth: true }
                        Text {
                            text: "Dismiss"; color: root.canopy; font.pixelSize: 11
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/dismiss-answer") }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: ansCol.implicitHeight + 18
                        radius: 10
                        color: root.surfaceSunken

                        ColumnLayout {
                            id: ansCol
                            anchors.fill: parent; anchors.margins: 9; spacing: 7

                            Text {
                                Layout.fillWidth: true
                                text: root.aiReply
                                color: root.ink
                                font.pixelSize: 13
                                wrapMode: Text.Wrap
                            }

                            RowLayout {
                                Layout.fillWidth: true; spacing: 6
                                Rectangle {
                                    width: cpTxt.implicitWidth + 14; height: 22; radius: 6
                                    color: cpHover.containsMouse ? "#20FFFFFF" : "#12FFFFFF"
                                    Text { id: cpTxt; anchors.centerIn: parent; text: "Copy"; color: root.ink; font.pixelSize: 11 }
                                    MouseArea { id: cpHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/copy-answer") }
                                }
                                Rectangle {
                                    visible: root.plannedCmd.length > 0
                                    width: cmdBadge.implicitWidth + 10; height: 22; radius: 6
                                    color: "#167EAFFF"
                                    Text { id: cmdBadge; anchors.centerIn: parent; text: root.plannedCmd; color: root.sky; font.pixelSize: 11; font.family: "monospace" }
                                }
                                Text {
                                    visible: root.lastLatencyMs > 0
                                    text: Math.round(root.lastLatencyMs) + " ms"
                                    color: root.ink3; font.pixelSize: 10; font.family: "monospace"
                                    Layout.fillWidth: true; horizontalAlignment: Text.AlignRight
                                }
                            }
                        }
                    }
                }

                // 6.5 Recent Tasks (PopoverView.swift line 301)
                Rectangle { Layout.fillWidth: true; height: 1; color: root.hairline }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14
                    Layout.topMargin: 10; Layout.bottomMargin: 10
                    spacing: 5

                    Text { text: "Recent"; color: root.ink2; font.pixelSize: 11; font.weight: Font.DemiBold }
                    Text {
                        visible: root.recentTasks.length === 0
                        text: "Nothing yet. Ask for something above."
                        color: root.ink3; font.pixelSize: 12
                    }
                    Repeater {
                        model: root.recentTasks.slice(0, 4)
                        delegate: RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Rectangle { width: 6; height: 6; radius: 3; color: modelData.ok ? root.landed : root.cutaway }
                            Text { text: modelData.title; color: root.ink; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                            Text { text: Math.round(modelData.latency_ms) + " ms"; color: root.ink3; font.pixelSize: 10; font.family: "monospace" }
                        }
                    }
                }

                // 7. Footer (PopoverView.swift line 321: Onboarding | Settings  ...  Quit)
                Rectangle { Layout.fillWidth: true; height: 1; color: root.hairline }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 14; Layout.rightMargin: 14
                    Layout.topMargin: 10; Layout.bottomMargin: 10
                    spacing: 14

                    Text {
                        text: "Onboarding"
                        color: obFootHover.containsMouse ? root.ink : root.ink2
                        font.pixelSize: 12
                        MouseArea { id: obFootHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/window", { open: "onboarding" }) }
                    }
                    Text {
                        text: "Settings"
                        color: setFootHover.containsMouse ? root.ink : root.ink2
                        font.pixelSize: 12
                        MouseArea { id: setFootHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/window", { open: "settings" }) }
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: "Quit"
                        color: quitFootHover.containsMouse ? root.cutaway : root.ink2
                        font.pixelSize: 12
                        MouseArea { id: quitFootHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.postAction("/quit") }
                    }
                }
            }
        }

        // Esc always cleanly closes Settings, Onboarding, or Popover
        Shortcut {
            sequence: "Escape"
            enabled: root.showSettings || root.showOnboarding || root.expanded
            onActivated: root.postAction("/window", { open: "none" })
        }

        // =====================================================================
        // 4. Settings Modal (`SettingsModal.qml`, centered 720x540)
        // =====================================================================
        SettingsModal {
            id: settingsModal
            visible: root.showSettings
            anchors.centerIn: parent
            rootRef: root
        }

        // =====================================================================
        // 5. Onboarding Wizard (`OnboardingModal.qml`, centered 720x600)
        // =====================================================================
        OnboardingModal {
            id: onboardingModal
            visible: root.showOnboarding
            anchors.centerIn: parent
            rootRef: root
        }
    }
}
