import QtQuick
import qs.Commons
import qs.Bar
import qs.Services

// One usage limit in half a panel's width (the agents panel's "All" view):
// its name, the percent and, unless `slim`, when it resets; under it the bar,
// with the window's elapsed time as the lighter stretch of the track.
Column {
    id: hl
    property var lim: ({})
    property int tick: 0
    property bool slim: false
    spacing: 4
    Row {
        width: parent.width
        Label { text: hl.lim.name || ""; font.pixelSize: Theme.fs(11); color: Theme.c.fg; elide: Text.ElideRight
                width: Math.max(0, parent.width - hr.width) }
        Label { id: hr; font.pixelSize: Theme.fs(11)
                text: { void hl.tick; const r = hl.slim ? "" : Agents.resetsIn(hl.lim.resets_at).replace("resets in ", "")
                        return (hl.lim.percent || 0) + "%" + (r ? "  " + r : "") }
                font.weight: (hl.lim.percent || 0) >= 75 || !hl.slim ? Font.DemiBold : Font.Normal
                color: hl.slim && (hl.lim.percent || 0) < 75 ? Theme.c.accentMid : hl.tone(hl.lim.percent || 0) }
    }
    function tone(pc) { return Theme.hued ? (pc >= 90 ? Theme.c.critical : pc >= 75 ? Theme.c.warning : Theme.c.accentBright)
                                          : (pc >= 90 ? Theme.c.accentDim : Theme.c.accentBright) }
    Rectangle {
        width: parent.width; height: hl.slim ? 4 : 6; radius: height / 2; color: Theme.c.bg2
        Rectangle { visible: hl.lim.elapsed !== undefined; height: parent.height; radius: parent.radius
                    width: parent.width * (hl.lim.elapsed || 0) / 100
                    color: Theme.alpha(Theme.c.accentMid, 0.22) }
        Rectangle { width: Math.max(parent.height, parent.width * Math.min(100, hl.lim.percent || 0) / 100)
                    height: parent.height; radius: parent.radius; color: hl.tone(hl.lim.percent || 0)
                    Behavior on width { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } } }
    }
}
