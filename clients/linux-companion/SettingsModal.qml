import QtQuick
import QtQuick.Layouts

// Full macOS Freefall SettingsView.swift parity (7 panes: General, Models, Voice, Safety, Shortcuts, Privacy, About).
Rectangle {
    id: win
    width: 760
    height: 640
    radius: 14
    color: "#1D1F26"
    border.color: "#38FFFFFF"
    border.width: 1
    readonly property color subInk: "#C4C9D4"

    required property var rootRef
    property string activePane: "general" // general | models | voice | safety | shortcuts | privacy | about

    // Draft fields (synced on open, never clobbered by 60Hz polling)
    property string draftUrl: ""
    property string draftModel: ""
    property string draftApiKey: ""
    property bool replacingKey: false
    property string draftSttUrl: ""
    property string draftSttModel: ""
    property string draftVoiceLang: "auto"
    property string draftPrivateApp: ""
    property string draftTalkKey: ""
    property string draftTalkMode: "hold"
    property string draftPanelKey: ""
    property string draftStopKey: ""

    property string testStatus: ""
    property bool testOk: false
    property bool testBusy: false
    property string saveStatus: ""
    property bool saveOk: true
    property string shortcutStatus: ""
    property bool shortcutOk: false

    function syncFromConfig() {
        draftUrl = rootRef.cfgLlmUrl;
        draftModel = rootRef.cfgModel;
        draftApiKey = "";
        replacingKey = !rootRef.cfgHasApiKey;
        draftSttUrl = rootRef.cfgSttUrl;
        draftSttModel = rootRef.cfgSttModel;
        draftVoiceLang = rootRef.cfgVoiceLang;
        draftPrivateApp = rootRef.cfgPrivateApp;
        draftTalkKey = rootRef.cfgTalkKey;
        draftTalkMode = rootRef.cfgTalkMode;
        draftPanelKey = rootRef.cfgPanelKey;
        draftStopKey = rootRef.cfgStopKey;
        saveStatus = "";
        testStatus = "";
        shortcutStatus = "";
    }

    onVisibleChanged: {
        if (visible) syncFromConfig();
    }

    function postConfigChecked(payload, okMsg) {
        saveStatus = "Saving...";
        var xhr = new XMLHttpRequest();
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE) {
                if (xhr.status === 200) {
                    try {
                        var r = JSON.parse(xhr.responseText);
                        saveOk = !!r.ok;
                        saveStatus = r.ok ? ("✓ " + okMsg) : ("✗ " + (r.error || "Save failed"));
                    } catch (e) { saveOk = false; saveStatus = "✗ Invalid response"; }
                } else {
                    saveOk = false;
                    saveStatus = "✗ HTTP " + xhr.status;
                }
            }
        };
        xhr.open("POST", rootRef.daemonUrl + "/config");
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.send(JSON.stringify(payload));
    }

    function saveModels() {
        var payload = {
            llm_url: draftUrl.trim(),
            model: draftModel.trim()
        };
        if (replacingKey && draftApiKey.trim().length > 0) {
            payload.api_key = draftApiKey.trim();
        }
        postConfigChecked(payload, "Saved (" + draftUrl.trim() + ")");
        if (replacingKey && draftApiKey.trim().length > 0) {
            draftApiKey = "";
            replacingKey = false;
        }
    }

    function saveVoice() {
        postConfigChecked({
            stt_url: draftSttUrl.trim(),
            stt_model: draftSttModel.trim(),
            voice_lang: draftVoiceLang
        }, "Voice settings saved");
    }

    function runConnectionTest() {
        testBusy = true;
        testStatus = "Testing connection...";
        var xhr = new XMLHttpRequest();
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE) {
                testBusy = false;
                if (xhr.status === 200) {
                    try {
                        var r = JSON.parse(xhr.responseText);
                        testOk = !!r.ok;
                        if (r.ok) {
                            var mlist = (r.models && r.models.length > 0) ? (" — " + r.models.slice(0, 3).join(", ")) : "";
                            testStatus = "✓ Connected (" + r.latency_ms + " ms)" + mlist;
                        } else {
                            testStatus = "✗ " + (r.error || "Connection failed");
                        }
                    } catch (e) { testOk = false; testStatus = "✗ Parse error"; }
                } else {
                    testOk = false;
                    testStatus = "✗ Daemon error (" + xhr.status + ")";
                }
            }
        };
        xhr.open("POST", rootRef.daemonUrl + "/test-llm");
        xhr.setRequestHeader("Content-Type", "application/json");
        var body = { llm_url: draftUrl.trim() };
        if (draftApiKey.trim().length > 0) body.api_key = draftApiKey.trim();
        xhr.send(JSON.stringify(body));
    }

    function saveShortcuts() {
        shortcutStatus = "Applying shortcuts...";
        var xhr = new XMLHttpRequest();
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE) {
                if (xhr.status === 200) {
                    try {
                        var r = JSON.parse(xhr.responseText);
                        shortcutOk = !!r.ok;
                        shortcutStatus = r.ok
                            ? ("✓ " + (r.note || ("Applied (" + r.talk_key + ")")))
                            : ("✗ " + (r.error || "Apply failed"));
                    } catch (e) { shortcutOk = false; shortcutStatus = "✗ Parse error"; }
                } else {
                    shortcutOk = false;
                    shortcutStatus = "✗ Invalid key specification";
                }
            }
        };
        xhr.open("POST", rootRef.daemonUrl + "/shortcuts");
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.send(JSON.stringify({
            talk_key: draftTalkKey.trim(),
            talk_mode: draftTalkMode,
            panel_key: draftPanelKey.trim(),
            stop_key: draftStopKey.trim()
        }));
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        // Left Sidebar (7 panes matching macOS SettingsView.swift)
        Rectangle {
            Layout.preferredWidth: 180
            Layout.fillHeight: true
            color: "#15171C"
            radius: 14

            Rectangle {
                anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
                width: 14; color: "#15171C"
            }

            ColumnLayout {
                anchors.fill: parent; anchors.margins: 12; spacing: 4

                RowLayout {
                    Layout.fillWidth: true; Layout.bottomMargin: 8; spacing: 8
                    Rectangle { width: 14; height: 14; radius: 7; color: rootRef.canopy; border.color: "#FFFFFF"; border.width: 1.2 }
                    Text { text: "Freefall Settings"; color: rootRef.ink; font.pixelSize: 13; font.bold: true }
                }

                Repeater {
                    model: [
                        { id: "general",   label: "General",   badge: "⚙", col: "#6D7380" },
                        { id: "models",    label: "Models",    badge: "◈", col: "#7EAFFF" },
                        { id: "voice",     label: "Voice",     badge: "🎙", col: "#FF7246" },
                        { id: "safety",    label: "Safety",    badge: "🛡", col: "#FFBB2E" },
                        { id: "shortcuts", label: "Shortcuts", badge: "⌘", col: "#6D7380" },
                        { id: "privacy",   label: "Privacy",   badge: "🔒", col: "#38C98B" },
                        { id: "about",     label: "About",     badge: "i", col: "#6D7380" }
                    ]
                    delegate: Rectangle {
                        Layout.fillWidth: true; height: 32; radius: 8
                        property bool sel: win.activePane === modelData.id
                        color: sel ? "#24FF7246" : (sideHover.containsMouse ? "#12FFFFFF" : "transparent")
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8; spacing: 8
                            Rectangle {
                                width: 20; height: 20; radius: 5; color: modelData.col
                                Text { anchors.centerIn: parent; text: modelData.badge; color: "#FFFFFF"; font.pixelSize: 10; font.bold: true }
                            }
                            Text { text: modelData.label; color: sel ? rootRef.ink : rootRef.ink2; font.pixelSize: 13; font.weight: sel ? Font.DemiBold : Font.Normal; Layout.fillWidth: true }
                        }
                        MouseArea { id: sideHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: win.activePane = modelData.id }
                    }
                }

                Item { Layout.fillHeight: true }
                Text { text: "$XDG_CONFIG_HOME/freefall"; color: rootRef.ink3; font.pixelSize: 9; font.family: "monospace" }
            }
        }

        // Right Detail Pane (Scrollable via Flickable for full macOS parity without clipping)
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 18
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: win.activePane === "general" ? "General"
                        : win.activePane === "models" ? "Models & Local LLM"
                        : win.activePane === "voice" ? "Voice"
                        : win.activePane === "safety" ? "Safety"
                        : win.activePane === "shortcuts" ? "Shortcuts"
                        : win.activePane === "privacy" ? "Privacy"
                        : "About Freefall"
                    color: rootRef.ink; font.pixelSize: 17; font.bold: true; Layout.fillWidth: true
                }
                Rectangle {
                    width: 26; height: 26; radius: 13
                    color: closeHover.containsMouse ? "#28FFFFFF" : "#14FFFFFF"
                    Text { anchors.centerIn: parent; text: "×"; color: rootRef.ink; font.pixelSize: 16; font.bold: true }
                    MouseArea { id: closeHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/window", { open: "none" }) }
                }
            }

            Flickable {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: width
                contentHeight: detailStack.implicitHeight + 12

                ColumnLayout {
                    id: detailStack
                    width: parent.width
                    spacing: 10

                    // =========================================================
                    // 1. GENERAL (Full macOS SettingsView.general parity)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "general"
                        Layout.fillWidth: true; spacing: 10

                        Text { text: "Input mode"; color: win.subInk; font.pixelSize: 13; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; Layout.preferredHeight: 34; radius: 8; color: "#15171C"; border.color: "#2EFFFFFF"; border.width: 1
                            RowLayout {
                                anchors.fill: parent; anchors.margins: 3; spacing: 3
                                Repeater {
                                    model: [
                                        { id: "dry-run", label: "Dry-run" },
                                        { id: "guide",   label: "Guide" },
                                        { id: "live",    label: "Live (Drive)" }
                                    ]
                                    delegate: Rectangle {
                                        Layout.fillWidth: true; Layout.fillHeight: true; radius: 6
                                        property bool active: rootRef.mode === modelData.id
                                        color: active ? (modelData.id === "live" ? "#4A202D" : "#323746") : "transparent"
                                        border.color: active ? (modelData.id === "live" ? rootRef.cutaway : "#40FFFFFF") : "transparent"
                                        border.width: active ? 1 : 0
                                        Text { anchors.centerIn: parent; text: modelData.label; color: active ? "#FFFFFF" : win.subInk; font.pixelSize: 12; font.bold: active }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { mode: modelData.id }) }
                                    }
                                }
                            }
                        }

                        Text { text: "Execution speed & pointer speed"; color: win.subInk; font.pixelSize: 13; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; Layout.preferredHeight: 32; radius: 8; color: "#15171C"; border.color: "#2EFFFFFF"; border.width: 1
                            RowLayout {
                                anchors.fill: parent; anchors.margins: 3; spacing: 3
                                Repeater {
                                    model: ["careful", "normal", "fast"]
                                    delegate: Rectangle {
                                        Layout.fillWidth: true; Layout.fillHeight: true; radius: 6
                                        property bool active: rootRef.cfgExecSpeed === modelData
                                        color: active ? "#323746" : "transparent"
                                        border.color: active ? "#40FFFFFF" : "transparent"
                                        border.width: active ? 1 : 0
                                        Text { anchors.centerIn: parent; text: modelData.charAt(0).toUpperCase() + modelData.slice(1); color: active ? "#FFFFFF" : win.subInk; font.pixelSize: 12; font.bold: active }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { exec_speed: modelData, pointer_speed: modelData === "careful" ? "slow" : modelData }) }
                                    }
                                }
                            }
                        }

                        Repeater {
                            model: [
                                { key: "show_buddy",       title: "Show the buddy",                  sub: "Display the Drop pointer overlay",                             val: rootRef.cfgShowBuddy },
                                { key: "follow_cursor",    title: "Follow my cursor when idle",      sub: "Float next to the pointer with spring motion",                 val: rootRef.cfgFollowCursor },
                                { key: "drawing_on",       title: "Let Freefall draw on my screen",  sub: "Show target rings and overlays for planned actions",           val: rootRef.cfgDrawingOn },
                                { key: "drawings_visible", title: "Let the model see its drawings",  sub: "Include drawn overlays in screenshots",                        val: rootRef.cfgDrawingsVisible },
                                { key: "launch_at_login",  title: "Open Freefall at login",          sub: "Manage $XDG_CONFIG_HOME/autostart/freefall-companion.desktop", val: rootRef.cfgLaunchAtLogin },
                                { key: "update_daily",     title: "Check for updates once a day",    sub: "Notify when a newer release is available",                     val: rootRef.cfgUpdateDaily }
                            ]
                            delegate: Rectangle {
                                Layout.fillWidth: true; Layout.preferredHeight: 54; radius: 9; color: "#15171C"; border.color: "#28FFFFFF"
                                RowLayout {
                                    anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12; spacing: 12
                                    ColumnLayout {
                                        Layout.fillWidth: true; Layout.alignment: Qt.AlignVCenter; spacing: 2
                                        Text { text: modelData.title; color: "#FFFFFF"; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                                        Text { text: modelData.sub; color: win.subInk; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 44; Layout.preferredHeight: 24; Layout.alignment: Qt.AlignVCenter
                                        radius: 12; color: modelData.val ? rootRef.canopy : "#3D4252"
                                        Rectangle {
                                            width: 18; height: 18; radius: 9
                                            anchors.verticalCenter: parent.verticalCenter
                                            x: modelData.val ? (parent.width - width - 3) : 3
                                            color: "#FFFFFF"
                                            Behavior on x { NumberAnimation { duration: 110 } }
                                        }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { var o = {}; o[modelData.key] = !modelData.val; rootRef.postAction("/config", o); } }
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true; Layout.preferredHeight: 48; radius: 9; color: "#15171C"; border.color: "#28FFFFFF"
                            RowLayout {
                                anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12
                                Text { text: "First-run setup"; color: "#FFFFFF"; font.pixelSize: 13; font.weight: Font.Medium; Layout.fillWidth: true }
                                Rectangle {
                                    Layout.preferredWidth: 156; Layout.preferredHeight: 30; Layout.alignment: Qt.AlignVCenter
                                    radius: 7; color: "#28FF7246"; border.color: rootRef.canopy
                                    Text { anchors.centerIn: parent; text: "Run onboarding again"; color: "#FFFFFF"; font.pixelSize: 12; font.bold: true }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/window", { open: "onboarding" }) }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // 2. MODELS (Local & Cloud OpenAI-compatible URL + TLS + Key)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "models"
                        Layout.fillWidth: true; spacing: 9

                        Text { text: "Connect to any OpenAI-compatible vision endpoint (local vLLM, llama.cpp, Ollama, or HTTPS cloud API)."; color: rootRef.ink2; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }

                        Text { text: "Base URL"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: urlField.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: urlField; anchors.fill: parent; anchors.margins: 8; text: win.draftUrl; onTextEdited: win.draftUrl = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Text { text: "Presets:"; color: rootRef.ink3; font.pixelSize: 11 }
                            Repeater {
                                model: [
                                    { label: "vLLM :8000",      url: "http://127.0.0.1:8000/v1" },
                                    { label: "llama.cpp :8080", url: "http://127.0.0.1:8080/v1" },
                                    { label: "Ollama :11434",   url: "http://127.0.0.1:11434/v1" }
                                ]
                                delegate: Rectangle {
                                    width: pTxt.implicitWidth + 14; height: 22; radius: 6; color: "#18FFFFFF"; border.color: rootRef.hairline
                                    Text { id: pTxt; anchors.centerIn: parent; text: modelData.label; color: rootRef.ink2; font.pixelSize: 10 }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.draftUrl = modelData.url }
                                }
                            }
                        }

                        Text { text: "Model"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: modelField.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: modelField; anchors.fill: parent; anchors.margins: 8; text: win.draftModel; onTextEdited: win.draftModel = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        // Credential management (matches macOS Keychain replace/clear flow — never echoes saved key)
                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "API Key (optional for local servers)"; color: rootRef.ink; font.pixelSize: 12; font.bold: true; Layout.fillWidth: true }
                            Text { visible: rootRef.cfgHasApiKey && !win.replacingKey; text: "Saved (0600)"; color: rootRef.landed; font.pixelSize: 11 }
                        }
                        RowLayout {
                            visible: rootRef.cfgHasApiKey && !win.replacingKey
                            Layout.fillWidth: true; spacing: 8
                            Rectangle {
                                width: 90; height: 28; radius: 7; color: "#18FFFFFF"; border.color: rootRef.hairline
                                Text { anchors.centerIn: parent; text: "Replace"; color: rootRef.ink; font.pixelSize: 11 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.replacingKey = true }
                            }
                            Rectangle {
                                width: 90; height: 28; radius: 7; color: "#22FF5577"; border.color: rootRef.cutaway
                                Text { anchors.centerIn: parent; text: "Clear key"; color: rootRef.cutaway; font.pixelSize: 11 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.postConfigChecked({ clear_api_key: true }, "API key cleared") }
                            }
                        }
                        Rectangle {
                            visible: win.replacingKey || !rootRef.cfgHasApiKey
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: keyField.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: keyField; anchors.fill: parent; anchors.margins: 8; text: win.draftApiKey; onTextEdited: win.draftApiKey = text; echoMode: TextInput.Password; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        RowLayout {
                            Layout.fillWidth: true; spacing: 10; Layout.topMargin: 4
                            Rectangle {
                                width: 136; height: 34; radius: 8; color: "#18FFFFFF"; border.color: rootRef.sky
                                Text { anchors.centerIn: parent; text: win.testBusy ? "Testing..." : "Test Connection"; color: rootRef.sky; font.pixelSize: 12; font.bold: true }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.runConnectionTest() }
                            }
                            Rectangle {
                                width: 120; height: 34; radius: 8; color: rootRef.canopy
                                Text { anchors.centerIn: parent; text: "Save"; color: "#FFFFFF"; font.pixelSize: 12; font.bold: true }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.saveModels() }
                            }
                        }

                        Text { visible: win.testStatus.length > 0; text: win.testStatus; color: win.testOk ? rootRef.landed : rootRef.cutaway; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        Text { visible: win.saveStatus.length > 0; text: win.saveStatus; color: win.saveOk ? rootRef.landed : rootRef.cutaway; font.pixelSize: 11; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    }

                    // =========================================================
                    // 3. VOICE (Full macOS SettingsView.voice parity)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "voice"
                        Layout.fillWidth: true; spacing: 9

                        Text { text: "Speech-to-Text Base URL (OpenAI /v1/audio/transcriptions)"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: sttUrlField.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: sttUrlField; anchors.fill: parent; anchors.margins: 8; text: win.draftSttUrl; onTextEdited: win.draftSttUrl = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        Text { text: "STT Model"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: sttModelField.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: sttModelField; anchors.fill: parent; anchors.margins: 8; text: win.draftSttModel; onTextEdited: win.draftSttModel = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        Text { text: "Language"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Repeater {
                                model: ["auto", "ja", "en", "zh", "ko"]
                                delegate: Rectangle {
                                    Layout.fillWidth: true; height: 28; radius: 7
                                    property bool active: win.draftVoiceLang === modelData
                                    color: active ? "#26FF7246" : "#12FFFFFF"; border.color: active ? rootRef.canopy : rootRef.hairline
                                    Text { anchors.centerIn: parent; text: modelData.toUpperCase(); color: active ? rootRef.ink : rootRef.ink2; font.pixelSize: 11; font.bold: active }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.draftVoiceLang = modelData }
                                }
                            }
                        }

                        Repeater {
                            model: [
                                { key: "voice_local", title: "Voice stays on this computer", sub: "Use local PipeWire + local STT endpoint instead of cloud STT", val: rootRef.cfgVoiceLocal },
                                { key: "voice_on",    title: "Speak replies",                sub: "Read assistant replies aloud (off by default)",                val: rootRef.cfgVoiceOn }
                            ]
                            delegate: Rectangle {
                                Layout.fillWidth: true; Layout.preferredHeight: 54; radius: 9; color: "#15171C"; border.color: "#28FFFFFF"
                                RowLayout {
                                    anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12; spacing: 12
                                    ColumnLayout {
                                        Layout.fillWidth: true; Layout.alignment: Qt.AlignVCenter; spacing: 2
                                        Text { text: modelData.title; color: "#FFFFFF"; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                                        Text { text: modelData.sub; color: win.subInk; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 44; Layout.preferredHeight: 24; Layout.alignment: Qt.AlignVCenter
                                        radius: 12; color: modelData.val ? rootRef.canopy : "#3D4252"
                                        Rectangle { width: 18; height: 18; radius: 9; anchors.verticalCenter: parent.verticalCenter; x: modelData.val ? (parent.width - width - 3) : 3; color: "#FFFFFF" }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { var o = {}; o[modelData.key] = !modelData.val; rootRef.postAction("/config", o); } }
                                    }
                                }
                            }
                        }

                        RowLayout {
                            spacing: 10
                            Rectangle {
                                width: 120; height: 32; radius: 8; color: rootRef.canopy
                                Text { anchors.centerIn: parent; text: "Save Voice"; color: "#FFFFFF"; font.pixelSize: 12; font.bold: true }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.saveVoice() }
                            }
                            Rectangle {
                                width: 130; height: 32; radius: 8; color: "#18FFFFFF"; border.color: rootRef.canopy
                                Text { anchors.centerIn: parent; text: "🎙 Test Mic"; color: rootRef.ink; font.pixelSize: 12 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/voice/toggle") }
                            }
                        }
                        Text { visible: win.saveStatus.length > 0; text: win.saveStatus; color: win.saveOk ? rootRef.landed : rootRef.cutaway; font.pixelSize: 11 }
                    }

                    // =========================================================
                    // 4. SAFETY (Full macOS SettingsView.safetySection parity)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "safety"
                        Layout.fillWidth: true; spacing: 10

                        Repeater {
                            model: [
                                { key: "confirm_risky", title: "Ask before sending, deleting, paying or entering a password", sub: "Blocks risky commands via the Rust safety gate", val: rootRef.cfgConfirmRisky },
                                { key: "drive_consent", title: "Allow Live (Drive) mode", sub: "Explicit opt-in before Live mode can type or act on your desktop", val: rootRef.cfgDriveConsent }
                            ]
                            delegate: Rectangle {
                                Layout.fillWidth: true; Layout.preferredHeight: 54; radius: 9; color: "#15171C"; border.color: "#28FFFFFF"
                                RowLayout {
                                    anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12; spacing: 12
                                    ColumnLayout {
                                        Layout.fillWidth: true; Layout.alignment: Qt.AlignVCenter; spacing: 2
                                        Text { text: modelData.title; color: "#FFFFFF"; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                                        Text { text: modelData.sub; color: win.subInk; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 44; Layout.preferredHeight: 24; Layout.alignment: Qt.AlignVCenter
                                        radius: 12; color: modelData.val ? rootRef.canopy : "#3D4252"
                                        Rectangle { width: 18; height: 18; radius: 9; anchors.verticalCenter: parent.verticalCenter; x: modelData.val ? (parent.width - width - 3) : 3; color: "#FFFFFF" }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { var o = {}; o[modelData.key] = !modelData.val; rootRef.postAction("/config", o); } }
                                    }
                                }
                            }
                        }

                        // Countdown stepper (1..10 s)
                        Rectangle {
                            Layout.fillWidth: true; height: 48; radius: 9; color: "#15171C"; border.color: rootRef.hairline
                            RowLayout {
                                anchors.fill: parent; anchors.margins: 10; spacing: 8
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 1
                                    Text { text: "Confirmation countdown"; color: rootRef.ink; font.pixelSize: 12; font.weight: Font.Medium }
                                    Text { text: "Seconds to wait before cancelling unconfirmed actions"; color: rootRef.ink2; font.pixelSize: 10 }
                                }
                                Rectangle {
                                    width: 26; height: 26; radius: 6; color: "#18FFFFFF"
                                    Text { anchors.centerIn: parent; text: "−"; color: rootRef.ink; font.pixelSize: 14; font.bold: true }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { countdown: Math.max(1, rootRef.cfgCountdown - 1) }) }
                                }
                                Text { text: rootRef.cfgCountdown + " s"; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; font.bold: true }
                                Rectangle {
                                    width: 26; height: 26; radius: 6; color: "#18FFFFFF"
                                    Text { anchors.centerIn: parent; text: "+"; color: rootRef.ink; font.pixelSize: 14; font.bold: true }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { countdown: Math.min(10, rootRef.cfgCountdown + 1) }) }
                                }
                            }
                        }

                        Text { text: "Pointer tolerance"; color: rootRef.ink2; font.pixelSize: 12; font.bold: true }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Repeater {
                                model: ["strict", "normal", "relaxed"]
                                delegate: Rectangle {
                                    Layout.fillWidth: true; height: 28; radius: 7
                                    property bool active: rootRef.cfgPointerTolerance === modelData
                                    color: active ? "#22FF7246" : "#12FFFFFF"; border.color: active ? rootRef.canopy : rootRef.hairline
                                    Text { anchors.centerIn: parent; text: modelData.charAt(0).toUpperCase() + modelData.slice(1); color: active ? rootRef.ink : rootRef.ink2; font.pixelSize: 11; font.bold: active }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { pointer_tolerance: modelData }) }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // 5. SHORTCUTS (Editable + Conflict Check + Restore Defaults)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "shortcuts"
                        Layout.fillWidth: true; spacing: 9

                        Text { text: "Customize global shortcuts. On Hyprland with bindings.lua, conflicts are checked and applied automatically."; color: rootRef.ink2; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }

                        Text { text: "Talk key"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Rectangle {
                                Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: talkKeyInput.activeFocus ? rootRef.canopy : rootRef.hairline
                                TextInput { id: talkKeyInput; anchors.fill: parent; anchors.margins: 8; text: win.draftTalkKey; onTextEdited: win.draftTalkKey = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                            }
                            Repeater {
                                model: [ { id: "hold", label: "Hold" }, { id: "toggle", label: "Toggle" } ]
                                delegate: Rectangle {
                                    width: 68; height: 34; radius: 8
                                    property bool sel: win.draftTalkMode === modelData.id
                                    color: sel ? "#26FF7246" : "#15171C"; border.color: sel ? rootRef.canopy : rootRef.hairline
                                    Text { anchors.centerIn: parent; text: modelData.label; color: sel ? rootRef.ink : rootRef.ink2; font.pixelSize: 11; font.bold: sel }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.draftTalkMode = modelData.id }
                                }
                            }
                        }

                        Text { text: "Open command panel"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: panelKeyInput.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: panelKeyInput; anchors.fill: parent; anchors.margins: 8; text: win.draftPanelKey; onTextEdited: win.draftPanelKey = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        Text { text: "Stop / abort"; color: rootRef.ink; font.pixelSize: 12; font.bold: true }
                        Rectangle {
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: stopKeyInput.activeFocus ? rootRef.canopy : rootRef.hairline
                            TextInput { id: stopKeyInput; anchors.fill: parent; anchors.margins: 8; text: win.draftStopKey; onTextEdited: win.draftStopKey = text; color: rootRef.ink; font.pixelSize: 12; font.family: "monospace"; clip: true; selectByMouse: true }
                        }

                        RowLayout {
                            spacing: 10; Layout.topMargin: 4
                            Rectangle {
                                width: 170; height: 34; radius: 8; color: rootRef.canopy
                                Text { anchors.centerIn: parent; text: "Save & Apply"; color: "#FFFFFF"; font.pixelSize: 12; font.bold: true }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: win.saveShortcuts() }
                            }
                            Rectangle {
                                width: 130; height: 34; radius: 8; color: "#18FFFFFF"; border.color: rootRef.hairline
                                Text { anchors.centerIn: parent; text: "Restore Defaults"; color: rootRef.ink2; font.pixelSize: 11 }
                                MouseArea {
                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        win.draftTalkKey = "SUPER + ALT + V";
                                        win.draftTalkMode = "hold";
                                        win.draftPanelKey = "SUPER + SHIFT + V";
                                        win.draftStopKey = "SUPER + SHIFT + ESCAPE";
                                    }
                                }
                            }
                        }
                        Text { visible: win.shortcutStatus.length > 0; text: win.shortcutStatus; color: win.shortcutOk ? rootRef.landed : rootRef.cutaway; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    }

                    // =========================================================
                    // 6. PRIVACY (Full macOS SettingsView.privacy parity)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "privacy"
                        Layout.fillWidth: true; spacing: 9

                        Text { text: "What leaves your computer"; color: rootRef.ink2; font.pixelSize: 12; font.bold: true }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Repeater {
                                model: [ { id: "screen", label: "Whole screen" }, { id: "app", label: "Private mode: one app" } ]
                                delegate: Rectangle {
                                    Layout.fillWidth: true; height: 30; radius: 7
                                    property bool active: rootRef.cfgCaptureMode === modelData.id
                                    color: active ? "#22FF7246" : "#12FFFFFF"; border.color: active ? rootRef.canopy : rootRef.hairline
                                    Text { anchors.centerIn: parent; text: modelData.label; color: active ? rootRef.ink : rootRef.ink2; font.pixelSize: 12; font.bold: active }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rootRef.postAction("/config", { capture_mode: modelData.id }) }
                                }
                            }
                        }

                        Rectangle {
                            visible: rootRef.cfgCaptureMode === "app"
                            Layout.fillWidth: true; height: 34; radius: 8; color: "#15171C"; border.color: rootRef.hairline
                            TextInput {
                                anchors.fill: parent; anchors.margins: 8
                                text: win.draftPrivateApp
                                onTextEdited: win.draftPrivateApp = text
                                onEditingFinished: rootRef.postAction("/config", { private_app: win.draftPrivateApp })
                                color: rootRef.ink; font.pixelSize: 12; clip: true; selectByMouse: true
                                Text { anchors.verticalCenter: parent.verticalCenter; text: "App class / name to share..."; color: rootRef.ink3; visible: parent.text.length === 0 }
                            }
                        }

                        Repeater {
                            model: [
                                { key: "let_model_see_freefall", title: "Let the model see Freefall", sub: "Off: keep overlays minimal during capture", val: rootRef.cfgLetModelSeeFreefall },
                                { key: "memory_enabled",         title: "Remember recent tasks and preferences", sub: "Stored locally in $XDG_CONFIG_HOME/freefall/", val: rootRef.cfgMemoryEnabled },
                                { key: "disclosure_accepted",    title: "Screen sharing disclosure accepted", sub: "Required before any screenshot is sent to " + rootRef.cfgLlmUrl, val: rootRef.cfgDisclosureAccepted }
                            ]
                            delegate: Rectangle {
                                Layout.fillWidth: true; Layout.preferredHeight: 54; radius: 9; color: "#15171C"; border.color: "#28FFFFFF"
                                RowLayout {
                                    anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12; spacing: 12
                                    ColumnLayout {
                                        Layout.fillWidth: true; Layout.alignment: Qt.AlignVCenter; spacing: 2
                                        Text { text: modelData.title; color: "#FFFFFF"; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                                        Text { text: modelData.sub; color: win.subInk; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 44; Layout.preferredHeight: 24; Layout.alignment: Qt.AlignVCenter
                                        radius: 12; color: modelData.val ? rootRef.landed : "#3D4252"
                                        Rectangle { width: 18; height: 18; radius: 9; anchors.verticalCenter: parent.verticalCenter; x: modelData.val ? (parent.width - width - 3) : 3; color: "#FFFFFF" }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { var o = {}; o[modelData.key] = !modelData.val; rootRef.postAction("/config", o); } }
                                    }
                                }
                            }
                        }
                    }

                    // =========================================================
                    // 7. ABOUT (Clean OSS model-agnostic info)
                    // =========================================================
                    ColumnLayout {
                        visible: win.activePane === "about"
                        Layout.fillWidth: true; spacing: 10
                        RowLayout {
                            spacing: 12
                            Rectangle { width: 36; height: 36; radius: 18; color: rootRef.canopy; border.color: "#FFFFFF"; border.width: 2 }
                            ColumnLayout {
                                spacing: 2
                                Text { text: "Freefall for Linux"; color: rootRef.ink; font.pixelSize: 16; font.bold: true }
                                Text { text: "Open source, model-agnostic desktop companion (Wayland / Quickshell + Rust)."; color: rootRef.ink2; font.pixelSize: 12 }
                            }
                        }
                        Text { text: "Active LLM endpoint: " + rootRef.cfgLlmUrl + " (" + rootRef.cfgModel + ")"; color: rootRef.ink3; font.pixelSize: 11; font.family: "monospace" }
                        Text { text: "Active STT endpoint: " + rootRef.cfgSttUrl + " (" + rootRef.cfgSttModel + ")"; color: rootRef.ink3; font.pixelSize: 11; font.family: "monospace" }
                    }
                }
            }
        }
    }
}
