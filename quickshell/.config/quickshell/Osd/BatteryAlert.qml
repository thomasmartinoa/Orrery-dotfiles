import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Bar
import qs.Panels
import qs.Services

// The critical-battery card (Services/BatteryWatch.qml): the middle of every
// screen, above fullscreen apps, shown even with Do Not Disturb on. It takes
// no keyboard focus, so typing goes on; at the last stage it counts down to
// hibernation with Cancel and Hibernate now.
Variants {
    model: Quickshell.screens
    PanelWindow {
        id: win
        required property var modelData
        screen: modelData
        readonly property bool want: BatteryWatch.cardOpen
        visible: want || card.opacity > 0
        readonly property bool counting: BatteryWatch.countdown > 0
        implicitWidth: 420
        implicitHeight: body.implicitHeight + 40
        color: "transparent"
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.namespace: "orrery-battery"
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

        readonly property color alarm: Theme.hued ? Theme.c.critical : Theme.c.accentBright

        Rectangle {
            id: card
            anchors.fill: parent
            radius: Theme.radius
            color: Theme.c.bg0
            border.width: 1
            border.color: Theme.hued ? Theme.alpha(Theme.c.critical, 0.6) : Theme.c.borderStrong
            // fades in growing from 96% (the shell's centred-card arrival), fades out in place
            opacity: win.want ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: Motion.fadeMs } }
            Connections { target: win; function onWantChanged() { if (win.want) pop.restart() } }
            NumberAnimation { id: pop; target: card; property: "scale"; from: 0.96; to: 1; duration: Motion.growMs
                              easing.type: Easing.BezierSpline; easing.bezierCurve: Motion.growCurve }

            Column {
                id: body
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 20
                spacing: 14

                Row {
                    width: parent.width; spacing: 14
                    // the battery, blinking while it is this low
                    Item {
                        width: 40; height: 40
                        anchors.verticalCenter: parent.verticalCenter
                        Rectangle { anchors.fill: parent; radius: Theme.radius; color: Theme.alpha(win.alarm, 0.14) }
                        Icon {
                            id: ic
                            anchors.centerIn: parent; icon: "battery_alert"; size: Theme.fs(24); color: win.alarm
                            SequentialAnimation on opacity {
                                running: win.want; loops: Animation.Infinite
                                NumberAnimation { to: 0.35; duration: 600 }
                                NumberAnimation { to: 1.0; duration: 600 }
                                onRunningChanged: if (!running) ic.opacity = 1
                            }
                        }
                    }
                    Column {
                        width: parent.width - 54; spacing: 3
                        anchors.verticalCenter: parent.verticalCenter
                        Label { text: "Battery " + BatteryWatch.pct + "%"; font.pixelSize: Theme.fs(15); font.weight: Font.DemiBold; color: Theme.c.fg }
                        Label {
                            width: parent.width; wrapMode: Text.Wrap; font.pixelSize: Theme.fs(12); color: Theme.c.accentLight
                            text: (BatteryWatch.minutes >= 0 ? "About " + BatteryWatch.minutes + " min left. " : "")
                                  + "Plug in the charger now."
                        }
                    }
                }

                // the last stage: what happens, and when
                Column {
                    visible: win.counting
                    width: parent.width; spacing: 6
                    Label { width: parent.width; wrapMode: Text.Wrap; font.pixelSize: Theme.fs(12); color: Theme.c.fg
                            text: BatteryWatch.actionWord + " in " + BatteryWatch.countdown + " s, so your work is kept." }
                    Rectangle {
                        width: parent.width; height: 4; radius: 2; color: Theme.c.bg3
                        Rectangle {
                            height: parent.height; radius: 2; color: win.alarm
                            width: parent.width * BatteryWatch.countdown / Math.max(1, BatteryWatch.cfg.countdown)
                            Behavior on width { NumberAnimation { duration: 1000 } }
                        }
                    }
                }

                Row {
                    anchors.right: parent.right; spacing: 8
                    PanelButton { visible: win.counting; text: "Cancel"; onClicked: BatteryWatch.cancel() }
                    PanelButton { visible: win.counting; primary: true
                                  text: BatteryWatch.action === "suspend" ? "Sleep now" : "Hibernate now"
                                  onClicked: BatteryWatch.act() }
                    PanelButton { visible: !win.counting; text: "Dismiss"; onClicked: BatteryWatch.dismiss() }
                }
            }
        }
    }
}
