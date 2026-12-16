import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// macOS-faithful Freefall menubar icon:
// - Left click: directly toggles the unified macOS-style Freefall Popover (starts Freefall if stopped)
// - Right click: minimal native context menu (Settings, Onboarding, Start/Quit)
BarWidget {
  id: root
  moduleName: "freefall.companion"

  readonly property string daemonUrl: "http://" + (Quickshell.env("FREEFALL_COMPANION_ADDR") || "127.0.0.1:8769")
  readonly property color canopy: "#FF7246"
  readonly property color landed: "#38C98B"
  readonly property color cutaway: "#FF5577"
  readonly property color textMuted: "#A4A9B5"

  property bool menuOpen: false
  property bool isRunning: false
  property string buddyPhase: "idle"
  property string execMode: "dry-run"
  property bool pollBusy: false

  implicitWidth: Style.bar.iconSlot
  implicitHeight: barSize

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function close() {
    menuOpen = false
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
        dropIcon.requestPaint()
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

  // Authentic DropShape icon in the top bar
  Canvas {
    id: dropIcon
    anchors.centerIn: parent
    width: Style.space(18)
    height: Style.space(18)
    property bool activeFlag: root.isRunning
    property string phaseFlag: root.buddyPhase
    onActiveFlagChanged: requestPaint()
    onPhaseFlagChanged: requestPaint()

    onPaint: {
      var ctx = getContext("2d")
      ctx.reset()
      ctx.clearRect(0, 0, width, height)
      var k = width / 28.0
      var a0 = Math.atan2(7.34 - 16.0, 18.43 - 16.0)
      var a1 = Math.atan2(18.43 - 16.0, 7.34 - 16.0)

      ctx.beginPath()
      ctx.moveTo(3 * k, 3 * k)
      ctx.lineTo(18.43 * k, 7.34 * k)
      ctx.arc(16 * k, 16 * k, 9 * k, a0, a1, false)
      ctx.closePath()

      if (!activeFlag) {
        ctx.fillStyle = "rgba(164, 169, 181, 0.42)"
        ctx.fill()
        ctx.lineWidth = 1.4
        ctx.strokeStyle = "rgba(243, 244, 247, 0.45)"
        ctx.stroke()
        return
      }

      var grad = ctx.createLinearGradient(3 * k, 3 * k, 25 * k, 25 * k)
      if (phaseFlag === "error") {
        grad.addColorStop(0.0, "#FF7A94")
        grad.addColorStop(1.0, "#E3365A")
      } else if (phaseFlag === "done") {
        grad.addColorStop(0.0, "#5EE2A8")
        grad.addColorStop(1.0, "#1FA971")
      } else {
        grad.addColorStop(0.0, "#FF9C73")
        grad.addColorStop(0.55, "#FF7246")
        grad.addColorStop(1.0, "#F0582B")
      }
      ctx.fillStyle = grad
      ctx.fill()
      ctx.lineWidth = 1.3
      ctx.strokeStyle = "rgba(255, 255, 255, 0.92)"
      ctx.stroke()
    }
  }

  MouseArea {
    anchors.fill: parent
    hoverEnabled: true
    acceptedButtons: Qt.LeftButton | Qt.RightButton
    cursorShape: Qt.PointingHandCursor

    onClicked: function(mouse) {
      if (mouse.button === Qt.RightButton) {
        root.menuOpen = !root.menuOpen
        if (root.menuOpen) root.refreshStatus()
      } else {
        // macOS behavior: Left-click directly toggles the unified Freefall Popover!
        root.menuOpen = false
        if (root.isRunning) {
          root.postDaemon("/toggle")
        } else {
          root.runCli(["open"])
        }
      }
    }
    onEntered: {
      if (root.bar) {
        var tip = root.isRunning
          ? strings.t("tooltip.running").arg(root.execMode)
          : strings.t("tooltip.stopped")
        root.bar.showTooltip(root, tip)
      }
    }
    onExited: if (root.bar) root.bar.hideTooltip(root)
  }

  // Minimal macOS-style right-click context menu only (no duplicate popover!)
  PopupWindow {
    id: ctxMenu
    visible: root.menuOpen
    color: "transparent"
    implicitWidth: Style.space(184)
    implicitHeight: ctxCol.implicitHeight + Style.space(12)

    anchor {
      item: root
      adjustment: PopupAdjustment.Slide
      edges: Edges.Top | Edges.Left
      gravity: Edges.Bottom | Edges.Right
      rect.x: (root.width - implicitWidth) / 2
      rect.y: root.height + Style.space(6)
    }

    Rectangle {
      anchors.fill: parent
      radius: 10
      color: "#1D1F26"
      border.width: 1
      border.color: "#33FFFFFF"

      ColumnLayout {
        id: ctxCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: Style.space(6)
        spacing: Style.space(2)

        Repeater {
          model: [
            { id: "settings",   label: "Settings...",   show: root.isRunning },
            { id: "onboarding", label: "Onboarding...", show: root.isRunning },
            { id: "power",      label: root.isRunning ? "Quit Freefall" : "Start Freefall", show: true }
          ]
          delegate: Rectangle {
            visible: modelData.show
            Layout.fillWidth: true
            height: Style.space(26)
            radius: 6
            color: rowMouse.containsMouse ? "#20FFFFFF" : "transparent"

            Text {
              anchors.verticalCenter: parent.verticalCenter
              anchors.left: parent.left; anchors.leftMargin: Style.space(8)
              textFormat: Text.PlainText
              text: modelData.label
              color: modelData.id === "power" && root.isRunning ? root.cutaway : Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: Style.font.body
            }

            MouseArea {
              id: rowMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: {
                root.menuOpen = false
                if (modelData.id === "settings") root.postDaemon("/window", { open: "settings" })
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
