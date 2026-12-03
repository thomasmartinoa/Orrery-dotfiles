pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.Commons

// Low-battery warnings, so the laptop never dies unannounced. Three stages,
// each reached by the percentage or by the minutes left at the current draw,
// whichever comes first (a laptop drawing 30 W loses 1% every ~40 s, and 10%
// is then five minutes):
//   low        a notification that stays in the bell's list
//   critical   a card in the middle of every screen (Osd/BatteryAlert.qml),
//              shown through Do Not Disturb and over fullscreen apps, with a
//              warning sound; dismissed, it comes back 3% lower
//   last       the card counts down and then hibernates (or sleeps, or
//              nothing: shell.json › battery.action), with an alarm sound;
//              Cancel stops it, Hibernate now skips the wait
// Plugging in ends it all. UPower's own action at 2% stays as the net under it.
// `qs ipc call battery test low|critical|last` shows a stage without a flat
// battery (the countdown then only says what it would do); `test off` ends it.
Singleton {
    id: root
    readonly property var dev: UPower.displayDevice
    readonly property bool laptop: !!dev && dev.isLaptopBattery
    // shell.json › battery, over these
    readonly property var cfg: Object.assign({ low: 20, critical: 10, last: 4,
                                               lowMinutes: 20, criticalMinutes: 8, lastMinutes: 3,
                                               action: "hibernate", countdown: 30, sound: true },
                                             Config.data.battery || {})

    property string test: ""                     // "", "low", "critical", "last"
    readonly property bool testing: test !== ""
    readonly property bool discharging: testing || (laptop && (dev.state === UPowerDeviceState.Discharging
                                                                || dev.state === UPowerDeviceState.Empty))
    readonly property int pct: test === "low" ? 18 : test === "critical" ? 8 : test === "last" ? 3
                             : laptop ? Math.round(dev.percentage * 100) : 100
    // UPower's estimate at the present draw; -1 while there is none
    readonly property int minutes: test === "low" ? 14 : test === "critical" ? 5 : test === "last" ? 2
                                 : laptop && dev.timeToEmpty > 0 ? Math.round(dev.timeToEmpty / 60) : -1

    // what the card shows
    property int level: 0                        // the highest stage reached since unplugging
    property bool cardOpen: false
    property int countdown: 0                    // seconds left before the action; 0 = not counting
    property bool cancelled: false
    property int dismissedAt: -1                 // the % the card was dismissed at
    readonly property string action: {
        const a = cfg.action
        return a === "hibernate" ? (canHibernate ? "hibernate" : "") : a === "suspend" ? "suspend" : ""
    }
    readonly property string actionWord: action === "hibernate" ? "Hibernating" : action === "suspend" ? "Going to sleep" : ""

    // hibernate needs a disk sleep state and swap to write memory to (as the power menu checks)
    property bool canHibernate: false
    Process {
        running: true
        command: ["sh", "-c", "grep -qw disk /sys/power/state && [ -n \"$(swapon --show --noheadings)\" ]"]
        onExited: (code) => root.canHibernate = code === 0
    }

    // the minutes only count once UPower has a steady figure: a minute after
    // unplugging, below half charge, and saying so for 20 s running
    property real since: 0
    property real minutesSince: 0
    // checked once the readings have settled (a change of percentage and of
    // minutes arrive one after the other)
    onDischargingChanged: {
        if (discharging) { since = Date.now(); Qt.callLater(evaluate) }
        else reset()
    }
    onPctChanged: Qt.callLater(evaluate)
    onMinutesChanged: Qt.callLater(evaluate)
    // started (or restarted) while already on battery
    Component.onCompleted: if (discharging) { since = Date.now(); Qt.callLater(evaluate) }
    Timer { interval: 15000; running: root.discharging; repeat: true; onTriggered: root.evaluate() }

    function stageFor(pc, low, crit, last) { return pc <= last ? 3 : pc <= crit ? 2 : pc <= low ? 1 : 0 }
    function evaluate() {
        if (!discharging) return
        const c = cfg
        const byPct = stageFor(pct, c.low, c.critical, c.last)
        const steady = testing || (Date.now() - since >= 60000 && pct <= 50)
        const byMin = steady && minutes >= 0 ? stageFor(minutes, c.lowMinutes, c.criticalMinutes, c.lastMinutes) : 0
        if (byMin > byPct) { if (!minutesSince) minutesSince = Date.now() }
        else minutesSince = 0
        const lv = Math.max(byPct, minutesSince && (testing || Date.now() - minutesSince >= 20000) ? byMin : 0)
        if (lv > level) raise(lv)
        else if (level >= 2 && !cardOpen && dismissedAt >= 0 && pct <= dismissedAt - 3) {
            dismissedAt = -1; cardOpen = true; play("dialog-warning")
        }
    }

    function left() { return minutes >= 0 ? "About " + minutes + " min left. " : "" }
    function raise(lv) {
        const from = level
        level = lv
        if (lv === 1) {
            notify("normal", "Battery low · " + pct + "%", left() + "Plug in soon.")
            return
        }
        if (from < 2) notify("critical", "Battery critical · " + pct + "%", left() + "Plug in now.")
        dismissedAt = -1
        cardOpen = true
        if (lv === 3 && action !== "" && !cancelled) {
            countdown = Math.max(5, cfg.countdown)
            tick.start()
            play("alarm-clock-elapsed")
        } else play("dialog-warning")
    }
    function reset() {
        tick.stop()
        level = 0; countdown = 0; cardOpen = false; cancelled = false; dismissedAt = -1; minutesSince = 0
    }

    Timer {
        id: tick
        interval: 1000; repeat: true
        onTriggered: {
            root.countdown--
            if (root.countdown === 10) root.play("alarm-clock-elapsed")
            if (root.countdown <= 0) root.act()
        }
    }

    // ---- what the card's buttons do -----------------------------------
    function act() {
        tick.stop()
        countdown = 0
        const what = action
        if (testing) {
            notify("normal", "Battery test", "Now it would " + (what || "do nothing") + ". Nothing was done.")
            test = ""; reset()
            return
        }
        cardOpen = false
        cancelled = true          // once: back from hibernation still on battery, it asks again only 3% lower
        dismissedAt = pct
        if (what) Quickshell.execDetached(["systemctl", what])
    }
    function cancel() { tick.stop(); countdown = 0; cancelled = true }
    function dismiss() { if (countdown > 0) cancel(); cardOpen = false; dismissedAt = pct }

    function notify(urgency, title, body) {
        Quickshell.execDetached(["notify-send", "-a", "Battery", "-u", urgency,
                                 "-i", urgency === "critical" ? "battery-caution" : "battery-low", title, body])
    }
    function play(name) {
        if (cfg.sound === false) return
        Quickshell.execDetached(["pw-play", "/usr/share/sounds/freedesktop/stereo/" + name + ".oga"])
    }

    IpcHandler {
        target: "battery"
        // show a stage without a flat battery: low | critical | last | off
        function test(stage: string): string {
            root.test = ""
            root.reset()
            if (stage === "low" || stage === "critical" || stage === "last") {
                root.test = stage
                root.since = Date.now()
                Qt.callLater(root.evaluate)
            }
            return root.test || "off"
        }
        function dismiss(): void { root.dismiss() }
        function status(): string {
            return root.pct + "% " + (root.discharging ? "on battery" : "plugged in")
                 + (root.minutes >= 0 ? ", " + root.minutes + " min left" : "") + ", stage " + root.level
        }
    }
}
