import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Native Omarchy bar widget for Freefall Companion:
// - Uses Omarchy's WidgetButton + PopupCard + live Commons.Color / Style tokens
// - Left click: toggles the Freefall Popover (starts companion if stopped)
// - Right click: opens a native Omarchy PopupCard for quick controls
BarWidget {
  id: root
  moduleName: "freefall.companion"

  readonly property string daemonUrl: "http://" + (Quickshell.env("FREEFALL_COMPANION_ADDR") || "127.0.0.1:8769")

  property bool popupOpen: false
  property bool isRunning: false
  property string buddyPhase: "idle"
  property string execMode: "dry-run"
  property bool pollBusy: false

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function close() {
    popupOpen = false
  }

  function refreshStatus() {
    if (pollBusy) return
    pollBusy = true
    var xhr = new XMLHttpRequest()
    xhr.onreadystatechange = function() {
      if (xhr.readyState === XMLHttpRequest.DONE) {
        pollBusy = false
        if (xhr.status === 200) {
          try {
            var d = JSON.parse(xhr.responseText)
            root.isRunning = true
            root.buddyPhase = String(d.phase || "idle")
            root.execMode = String(d.mode || "dry-run")
          } catch (e) {
            root.isRunning = false
          }
        } else {
          root.isRunning = false
          root.buddyPhase = "idle"
        }
      }
    }
    xhr.open("GET", daemonUrl + "/state")
    xhr.send()
  }

  function postDaemon(path, bodyObj) {
    var xhr = new XMLHttpRequest()
    xhr.onreadystatechange = function() {
      if (xhr.readyState === XMLHttpRequest.DONE) root.refreshStatus()
    }
    xhr.open("POST", daemonUrl + path)
    xhr.setRequestHeader("Content-Type", "application/json")
    xhr.send(bodyObj ? JSON.stringify(bodyObj) : "{}")
  }

  function runCli(args) {
    Util.execArgv(["freefall-companion"].concat(args))
    delayedRefresh.restart()
  }

  Timer {
    interval: 4000
    running: true
    repeat: true
    onTriggered: root.refreshStatus()
  }

  Timer {
    id: delayedRefresh
    interval: 700
    running: false
    repeat: false
    onTriggered: root.refreshStatus()
  }

  Component.onCompleted: refreshStatus()

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // Material Design water/drop icon (nf-md-water / U+F058C), matches Omarchy's md-* bar set
    text: root.isRunning ? "\u{F058C}" : "\u{F058D}"
    active: root.isRunning && (root.buddyPhase === "listening" || root.buddyPhase === "error" || root.buddyPhase === "working")
    tooltipText: root.isRunning
      ? strings.t("tooltip.running").arg(root.execMode)
      : strings.t("tooltip.stopped")

    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        root.popupOpen = !root.popupOpen
        if (root.popupOpen) root.refreshStatus()
      } else {
        root.popupOpen = false
        if (root.isRunning) {
          root.postDaemon("/toggle")
        } else {
          root.runCli(["open"])
        }
      }
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(220))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Column {
      id: column
      width: parent.width
      spacing: Style.space(6)

      // Header: wordmark + live state badge
      RowLayout {
        width: parent.width
        spacing: Style.space(8)

        Text {
          textFormat: Text.PlainText
          text: "\u{F058C} FREEFALL"
          color: Commons.Color.accent
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          font.bold: true
          Layout.fillWidth: true
        }

        Text {
          textFormat: Text.PlainText
          text: root.isRunning ? ("[" + root.execMode.toUpperCase() + "]") : "[OFF]"
          color: root.isRunning
            ? (root.execMode === "live" ? Commons.Color.urgent : Commons.Color.popups.text)
            : Commons.Color.muted
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
          font.bold: true
        }
      }

      Rectangle {
        width: parent.width
        height: 1
        color: Commons.Color.muted
        opacity: 0.45
      }

      // Action rows styled with Omarchy menu tokens
      Column {
        width: parent.width
        spacing: Style.space(2)

        Repeater {
          model: [
            { id: "panel",      icon: "\u{F018D}", label: strings.t("action.panel"),      show: root.isRunning, danger: false },
            { id: "voice",      icon: "\u{F036C}", label: strings.t("action.voice"),      show: root.isRunning, danger: false },
            { id: "settings",   icon: "\u{F0493}", label: strings.t("action.settings"),   show: root.isRunning, danger: false },
            { id: "onboarding", icon: "\u{F04D2}", label: strings.t("action.onboarding"), show: root.isRunning, danger: false },
            { id: "power",      icon: "\u{F0425}", label: root.isRunning ? strings.t("action.stop") : strings.t("action.start"), show: true, danger: root.isRunning }
          ]
          delegate: Rectangle {
            visible: modelData.show
            width: parent.width
            height: Style.space(28)
            radius: Style.cornerRadius
            color: rowMouse.containsMouse ? Commons.Color.menu.selectedBackground : "transparent"

            RowLayout {
              anchors.fill: parent
              anchors.leftMargin: Style.space(8)
              anchors.rightMargin: Style.space(8)
              spacing: Style.space(8)

              Text {
                textFormat: Text.PlainText
                text: modelData.icon
                color: modelData.danger
                  ? Commons.Color.urgent
                  : (rowMouse.containsMouse ? Commons.Color.menu.selectedText : Commons.Color.muted)
                font.family: Style.font.family
                font.pixelSize: Style.font.body
              }

              Text {
                textFormat: Text.PlainText
                text: modelData.label
                color: modelData.danger
                  ? Commons.Color.urgent
                  : (rowMouse.containsMouse ? Commons.Color.menu.selectedText : Commons.Color.popups.text)
                font.family: Style.font.family
                font.pixelSize: Style.font.body
                Layout.fillWidth: true
                elide: Text.ElideRight
              }
            }

            MouseArea {
              id: rowMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: {
                root.popupOpen = false
                if (modelData.id === "panel") root.postDaemon("/toggle")
                else if (modelData.id === "voice") root.postDaemon("/voice/toggle")
                else if (modelData.id === "settings") root.postDaemon("/window", { open: "settings" })
                else if (modelData.id === "onboarding") root.postDaemon("/window", { open: "onboarding" })
                else root.runCli([root.isRunning ? "stop" : "start"])
              }
            }
          }
        }
      }
    }
  }
}
