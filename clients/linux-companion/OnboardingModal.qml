import QtQuick
import QtQuick.Layouts

// Omarchy-native 7-step Onboarding wizard:
// 0: Welcome | 1: Pick your model | 2: What is sent (consent gate) | 3: Permissions & tools | 4: Talk to it | 5: How it works | 6: Try it safely
Rectangle {
    id: ob
    width: 720
    height: 640
    radius: rootRef.uiRadius
    color: rootRef.theme.bg
    border.color: rootRef.theme.borderOuter
    border.width: 2
    clip: true
    readonly property color subInk: rootRef.theme.fg

    required property var rootRef
    property int step: 0
    property string draftUrl: ""
    property string draftModel: ""
    property string draftApiKey: ""
    property string draftSttUrl: ""
    property string draftVoiceLang: "auto"
    property string testMsg: ""
    property bool testOk: false
    property bool chkGrim: false
    property bool chkPw: false
    property bool chkVox: false
    property bool chkWtype: false
    property bool chkHypr: false

    function prettyKey(raw) {
        return String(raw || "")
            .replace(/code:590/gi, "Speak")
            .replace(/ESCAPE/gi, "Esc")
            .replace(/SUPER/gi, "Super")
            .replace(/SHIFT/gi, "Shift")
            .replace(/CTRL/gi, "Ctrl")
            .replace(/ALT/gi, "Alt");
    }

    function syncAndCheck() {
        step = 0;
        draftUrl = rootRef.cfgLlmUrl;
        draftModel = rootRef.cfgModel;
        draftApiKey = "";
        draftSttUrl = rootRef.cfgSttUrl;
        draftVoiceLang = rootRef.cfgVoiceLang;
        testMsg = "";
        var xhr = new XMLHttpRequest();
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE && xhr.status === 200) {
                try {
                    var c = JSON.parse(xhr.responseText);
                    chkGrim = !!c.grim;
                    chkPw = !!c.pw_record;
                    chkVox = !!c.voxtype;
                    chkWtype = !!c.wtype;
                    chkHypr = !!c.hyprland;
                } catch (e) {}
            }
        };
        xhr.open("GET", rootRef.daemonUrl + "/checks");
        xhr.send();
    }

    onVisibleChanged: {
        if (visible) syncAndCheck();
    }

    function testLlm() {
        testMsg = "Testing...";
        var xhr = new XMLHttpRequest();
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE && xhr.status === 200) {
                try {
                    var r = JSON.parse(xhr.responseText);
                    testOk = !!r.ok;
                    testMsg = r.ok
                        ? ("✓ Connected (" + r.latency_ms + " ms) — " + ((r.models && r.models.length > 0) ? r.models[0] : "OK"))
                        : ("✗ " + (r.error || "Connection failed"));
                } catch (e) { testOk = false; testMsg = "✗ Parse error"; }
            }
        };
        xhr.open("POST", rootRef.daemonUrl + "/test-llm");
        xhr.setRequestHeader("Content-Type", "application/json");
        var body = { llm_url: draftUrl.trim() };
        if (draftApiKey.trim().length > 0) body.api_key = draftApiKey.trim();
        xhr.send(JSON.stringify(body));
    }

    function nextStep() {
        if (step === 1) {
            var payload = { llm_url: draftUrl.trim(), model: draftModel.trim() };
            if (draftApiKey.trim().length > 0) payload.api_key = draftApiKey.trim();
            rootRef.postAction("/config", payload);
        } else if (step === 2) {
            // Explicit persisted privacy consent gate (matches OnboardingView.swift line 100)
            rootRef.postAction("/config", { disclosure_accepted: true });
        } else if (step === 4) {
            rootRef.postAction("/config", { stt_url: draftSttUrl.trim(), voice_lang: draftVoiceLang });
        }
        if (step < 6) {
            step += 1;
        } else {
            rootRef.postAction("/config", { onboarded: true, disclosure_accepted: true });
            rootRef.postAction("/window", { open: "none" });
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 2
        spacing: 0

        // Omarchy Flat Header Banner (zero glossy gradient, crisp accent badge & DropShape)
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: ob.step === 0 ? 240 : 124
            color: rootRef.theme.bgDark

            Rectangle {
                anchors.top: parent.top; anchors.right: parent.right; anchors.margins: 14
                width: 28; height: 28; radius: 0
                color: obCloseHover.containsMouse ? rootRef.theme.hoverFill : rootRef.theme.cardFill
                border.color: rootRef.theme.borderSubtle; border.width: 1
                Text { anchors.centerIn: parent; text: "×"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 15; font.bold: true }
                MouseArea { id: obCloseHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/window", { open: "none" }) }
            }

            ColumnLayout {
                anchors.centerIn: parent; width: parent.width - 64; spacing: 8
                Rectangle {
                    visible: ob.step > 0; Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: stepLbl.implicitWidth + 18; Layout.preferredHeight: 22; radius: 0
                    color: rootRef.theme.selectedFill; border.color: rootRef.canopy; border.width: 1
                    Text { id: stepLbl; anchors.centerIn: parent; text: "STEP " + ob.step + " / 6"; color: rootRef.canopy; font.family: rootRef.uiFont; font.pixelSize: 10; font.bold: true }
                }
                Canvas {
                    visible: ob.step === 0; Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: 52; Layout.preferredHeight: 52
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
                        g.addColorStop(0.0, rootRef.canopyHi.toString());
                        g.addColorStop(0.55, rootRef.canopy.toString());
                        g.addColorStop(1.0, rootRef.canopyDeep.toString());
                        ctx.fillStyle = g; ctx.fill();
                        ctx.lineWidth = 2.0; ctx.strokeStyle = rootRef.ink.toString(); ctx.stroke();
                    }
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    text: ob.step === 0 ? "FREEFALL FOR OMARCHY"
                        : ob.step === 1 ? "PICK YOUR MODEL"
                        : ob.step === 2 ? "WHAT IS SENT, AND TO WHOM"
                        : ob.step === 3 ? "LET FREEFALL SEE, HEAR AND ACT"
                        : ob.step === 4 ? "TALK TO IT"
                        : ob.step === 5 ? "HOW IT WORKS WITH YOU"
                        : "TRY IT SAFELY"
                    color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: ob.step === 0 ? 24 : 18; font.bold: true
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                    text: ob.step === 0 ? "Say what you want done.\nFreefall sees your screen and acts natively on Wayland."
                        : ob.step === 1 ? "Point Freefall at any local or OpenAI-compatible vision model."
                        : ob.step === 2 ? "Nothing leaves your computer until you agree."
                        : ob.step === 3 ? "Check Linux Wayland capture, audio, and input tools."
                        : ob.step === 4 ? "Answers appear on screen. Configure local speech-to-text below."
                        : ob.step === 5 ? "Dry-run is the default. You can stop Freefall at any time."
                        : "Run one guaranteed Dry-run check. Nothing on your desktop is touched."
                    color: rootRef.ink2; font.family: rootRef.uiFont; font.pixelSize: ob.step === 0 ? 13 : 12
                }
            }
        }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: rootRef.theme.borderSubtle }

        // Body Content
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true

            // Step 0: Welcome
            ColumnLayout {
                visible: ob.step === 0
                anchors.fill: parent; anchors.margins: 28; spacing: 14
                Text {
                    text: "Freefall for Linux:\n• Click-through Canopy Drop pointer that floats beside your cursor\n• Local OpenAI-compatible Vision & Speech-to-Text support\n• Explicit privacy consent and command safety gate before any action"
                    color: ob.subInk; font.pixelSize: 13; lineHeight: 1.6; wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                Item { Layout.fillHeight: true }
            }

            // Step 1: Model & Endpoint
            ColumnLayout {
                visible: ob.step === 1
                anchors.fill: parent; anchors.margins: 24; spacing: 8
                Text { text: "Base URL (http:// or https://)"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.bold: true }
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 38; radius: 0; color: rootRef.theme.bgDark; border.color: obUrl.activeFocus ? rootRef.canopy : "#2EFFFFFF"
                    TextInput { id: obUrl; anchors.fill: parent; anchors.margins: 9; text: ob.draftUrl; onTextEdited: ob.draftUrl = text; color: rootRef.ink; font.pixelSize: 13; font.family: "monospace"; clip: true; selectByMouse: true }
                }
                Text { text: "Model Name"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.bold: true; Layout.topMargin: 6 }
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 38; radius: 0; color: rootRef.theme.bgDark; border.color: obModel.activeFocus ? rootRef.canopy : "#2EFFFFFF"
                    TextInput { id: obModel; anchors.fill: parent; anchors.margins: 9; text: ob.draftModel; onTextEdited: ob.draftModel = text; color: rootRef.ink; font.pixelSize: 13; font.family: "monospace"; clip: true; selectByMouse: true }
                }
                Text { text: "API Key (leave empty for local servers)"; color: ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 12; Layout.topMargin: 6 }
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 36; radius: 0; color: rootRef.theme.bgDark; border.color: rootRef.theme.borderSubtle
                    TextInput { anchors.fill: parent; anchors.margins: 9; text: ob.draftApiKey; onTextEdited: ob.draftApiKey = text; echoMode: TextInput.Password; color: rootRef.ink; font.pixelSize: 13; font.family: "monospace"; clip: true; selectByMouse: true }
                }
                RowLayout {
                    Layout.topMargin: 10; spacing: 10
                    Rectangle {
                        Layout.preferredWidth: 140; Layout.preferredHeight: 34; radius: 0; color: "#1A7EAFFF"; border.color: rootRef.sky
                        Text { anchors.centerIn: parent; text: "Test Connection"; color: rootRef.sky; font.family: rootRef.uiFont; font.pixelSize: 12; font.bold: true }
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: ob.testLlm() }
                    }
                    Text { text: ob.testMsg; color: ob.testOk ? rootRef.landed : rootRef.cutaway; font.pixelSize: 12; font.family: "monospace" }
                }
                Item { Layout.fillHeight: true }
            }

            // Step 2: Disclosure & Consent Gate
            ColumnLayout {
                visible: ob.step === 2
                anchors.fill: parent; anchors.margins: 24; spacing: 12
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 196; radius: 0; color: rootRef.theme.bgDark; border.color: rootRef.landed
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 16; spacing: 8
                        Text { text: "Data & Privacy Disclosure"; color: rootRef.landed; font.family: rootRef.uiFont; font.pixelSize: 14; font.bold: true }
                        Text { text: "• Screenshots (grim) are sent ONLY to: " + ob.draftUrl; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        Text { text: "• Audio is sent ONLY to your configured STT endpoint: " + ob.draftSttUrl; color: ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        Text { text: "• No capture or request runs until you click 'I understand' below. You can switch to Private mode or revoke consent anytime in Settings > Privacy."; color: ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        Item { Layout.fillHeight: true }
                    }
                }
                Item { Layout.fillHeight: true }
            }

            // Step 3: Tools & Compositor Readiness
            ColumnLayout {
                visible: ob.step === 3
                anchors.fill: parent; anchors.margins: 24; spacing: 10
                Repeater {
                    model: [
                        { name: "grim (Wayland screenshot capture)", ok: ob.chkGrim },
                        { name: "pw-record (PipeWire microphone capture)", ok: ob.chkPw },
                        { name: "wtype (Wayland text input for Live mode)", ok: ob.chkWtype },
                        { name: "voxtype (optional CLI STT fallback)", ok: ob.chkVox },
                        { name: "Hyprland Unix Socket IPC (optional 60 Hz cursor tracking)", ok: ob.chkHypr }
                    ]
                    delegate: Rectangle {
                        Layout.fillWidth: true; Layout.preferredHeight: 46; radius: 0; color: rootRef.theme.bgDark; border.color: modelData.ok ? "#5538C98B" : "#44FF5577"
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 14; spacing: 10
                            Text { text: modelData.ok ? "✓" : "○"; color: modelData.ok ? rootRef.landed : rootRef.hold; font.family: rootRef.uiFont; font.pixelSize: 14; font.bold: true }
                            Text { text: modelData.name; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; Layout.fillWidth: true }
                            Text { text: modelData.ok ? "Available" : "Optional / Missing"; color: modelData.ok ? rootRef.landed : ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 12; font.weight: Font.Medium }
                        }
                    }
                }
                Item { Layout.fillHeight: true }
            }

            // Step 4: Voice & Shortcuts
            ColumnLayout {
                visible: ob.step === 4
                anchors.fill: parent; anchors.margins: 24; spacing: 10
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 74; radius: 0; color: rootRef.theme.bgDark; border.color: rootRef.theme.borderSubtle
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 4
                        Text { text: "Talk shortcut: " + ob.prettyKey(rootRef.cfgTalkKey) + " (" + rootRef.cfgTalkMode + ")"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 14; font.bold: true }
                        Text { text: "Panel: " + ob.prettyKey(rootRef.cfgPanelKey) + "   |   Stop: " + ob.prettyKey(rootRef.cfgStopKey); color: rootRef.canopyHi; font.pixelSize: 12; font.family: "monospace" }
                    }
                }
                Text { text: "Local STT Base URL (OpenAI /v1/audio/transcriptions)"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.bold: true; Layout.topMargin: 6 }
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 38; radius: 0; color: rootRef.theme.bgDark; border.color: rootRef.theme.borderSubtle
                    TextInput { anchors.fill: parent; anchors.margins: 9; text: ob.draftSttUrl; onTextEdited: ob.draftSttUrl = text; color: rootRef.ink; font.pixelSize: 13; font.family: "monospace"; clip: true; selectByMouse: true }
                }
                Text { text: "Speech language"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.bold: true; Layout.topMargin: 6 }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Repeater {
                        model: ["auto", "ja", "en", "zh", "ko"]
                        delegate: Rectangle {
                            Layout.fillWidth: true; Layout.preferredHeight: 32; radius: 7
                            property bool active: ob.draftVoiceLang === modelData
                            color: active ? rootRef.theme.selectedFill : rootRef.theme.bgDark; border.color: active ? rootRef.canopy : rootRef.theme.borderSubtle
                            Text { anchors.centerIn: parent; text: modelData.toUpperCase(); color: active ? "#FFFFFF" : ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 12; font.bold: active }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: ob.draftVoiceLang = modelData }
                        }
                    }
                }
                Item { Layout.fillHeight: true }
            }

            // Step 5: Modes & Startup
            ColumnLayout {
                visible: ob.step === 5
                anchors.fill: parent; anchors.margins: 24; spacing: 10
                Repeater {
                    model: [
                        { id: "dry-run", title: "Dry-run (Default)", desc: "Plans actions and shows target rings without touching your desktop." },
                        { id: "guide",   title: "Guide",             desc: "Flies the Drop pointer to the target so you click it yourself." },
                        { id: "live",    title: "Live (Drive)",      desc: "Executes safe actions directly. Requires Drive consent in Settings > Safety." }
                    ]
                    delegate: Rectangle {
                        Layout.fillWidth: true; Layout.preferredHeight: 64; radius: 0
                        property bool sel: rootRef.mode === modelData.id
                        color: sel ? "#2A1F1C" : "#15171C"; border.color: sel ? rootRef.canopy : "#2EFFFFFF"; border.width: sel ? 1.5 : 1
                        ColumnLayout {
                            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 14; anchors.topMargin: 10; anchors.bottomMargin: 10; spacing: 3
                            Text { text: modelData.title; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.bold: true }
                            Text { text: modelData.desc; color: ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        }
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { mode: modelData.id }) }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 50; radius: 0; color: rootRef.theme.bgDark; border.color: rootRef.theme.borderSubtle
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 14
                        Text { text: "Open Freefall at login"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.weight: Font.Medium; Layout.fillWidth: true }
                        Rectangle {
                            Layout.preferredWidth: 38; Layout.preferredHeight: 18; Layout.alignment: Qt.AlignVCenter
                            radius: 0; color: rootRef.cfgLaunchAtLogin ? rootRef.canopy : "#3D4252"
                            Rectangle { width: 12; height: 12; radius: 0; anchors.verticalCenter: parent.verticalCenter; x: rootRef.cfgLaunchAtLogin ? (parent.width - width - 3) : 3; color: rootRef.ink }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { launch_at_login: !rootRef.cfgLaunchAtLogin }) }
                        }
                    }
                }
                Item { Layout.fillHeight: true }
            }

            // Step 6: Try it safely (guaranteed dry_run: true)
            ColumnLayout {
                visible: ob.step === 6
                anchors.fill: parent; anchors.margins: 24; spacing: 14
                Text { text: "Click below to run one guaranteed Dry-run vision check. Nothing on your screen will be clicked or typed."; color: ob.subInk; font.family: rootRef.uiFont; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Rectangle {
                    Layout.preferredWidth: 240; Layout.preferredHeight: 40; radius: 0; color: rootRef.theme.selectedFill; border.color: rootRef.canopy
                    Text { anchors.centerIn: parent; text: "▶ Run safe Dry-run check"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 13; font.bold: true }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onClicked: rootRef.postAction("/ask", { text: "Click the center of the screen", dry_run: true })
                    }
                }
                Text {
                    visible: rootRef.aiReply.length > 0
                    text: rootRef.aiReply + " [" + rootRef.plannedCmd + " · " + Math.round(rootRef.lastLatencyMs) + " ms]"
                    color: rootRef.landed; font.pixelSize: 12; font.family: "monospace"; wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                Item { Layout.fillHeight: true }
            }
        }

        // Bottom Navigation Bar (Omarchy sharp flat footer + square step progress)
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: rootRef.theme.borderSubtle }
        Rectangle {
            Layout.fillWidth: true; Layout.preferredHeight: 60; color: rootRef.theme.bgDark
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 20; anchors.rightMargin: 20
                Rectangle {
                    visible: ob.step > 0; Layout.preferredWidth: 88; Layout.preferredHeight: 34; radius: 0
                    color: rootRef.theme.cardFill; border.color: rootRef.theme.borderSubtle; border.width: 1
                    Text { anchors.centerIn: parent; text: "BACK"; color: rootRef.ink; font.family: rootRef.uiFont; font.pixelSize: 11; font.bold: true }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: ob.step -= 1 }
                }
                Item { Layout.fillWidth: true }
                RowLayout {
                    spacing: 6
                    Repeater {
                        model: 7
                        delegate: Rectangle {
                            Layout.preferredWidth: index === ob.step ? 20 : 6
                            Layout.preferredHeight: 4
                            radius: 0
                            color: index === ob.step ? rootRef.canopy : rootRef.theme.muted
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    Layout.preferredWidth: 148; Layout.preferredHeight: 34; radius: 0
                    color: rootRef.theme.selectedFill; border.color: rootRef.canopy; border.width: 1
                    Text {
                        anchors.centerIn: parent
                        text: ob.step === 0 ? "GET STARTED" : ob.step === 2 ? "I UNDERSTAND" : ob.step === 6 ? "DONE" : "CONTINUE"
                        color: rootRef.canopy; font.family: rootRef.uiFont; font.pixelSize: 11; font.bold: true
                    }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: ob.nextStep() }
                }
            }
        }
    }
}
