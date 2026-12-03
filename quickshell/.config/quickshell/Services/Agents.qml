pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons

// Coding agents (Claude Code, Codex, OpenCode, …), the Omarchy way: usage
// of the default agent's account in the bar, a panel with plan, limits and
// token counts, right-click to launch. Data comes from
// `orrery-agent usage-update` (~/.local/state/orrery/agents.json),
// refreshed every 15 minutes (5 while a limit is past 60%, and right after a
// busy one resets) and whenever the panel opens.
//
// One agent can have several accounts (shell.json › agents.profiles: work and
// personal). Each is an account with id "claude" or "claude:work"; the panel
// shows one tab per agent, and `scope` picks one of its accounts or all.
Singleton {
    id: root
    readonly property string bin: Quickshell.env("HOME") + "/.local/bin/orrery-agent"
    readonly property string file: Quickshell.env("HOME") + "/.local/state/orrery/agents.json"

    property var data: ({ updated: 0, accounts: [], tokens: { days: [], models: [] } })
    readonly property var accounts: data.accounts || []
    readonly property var noTokens: ({ days: [], models: [], messages: 0, sessions: 0 })
    // the accounts grouped by agent, in the data's order: [{ agent, name, accounts }]
    readonly property var groups: {
        const out = []
        for (const a of accounts) {
            const k = a.agent || a.id
            let g = out.find(x => x.agent === k)
            if (!g) { g = { agent: k, name: a.name, accounts: [] }; out.push(g) }
            g.accounts.push(a)
        }
        return out
    }
    function agentOf(id) { return String(id || "").split(":")[0] }
    // The panel can look at any agent without changing the default (the one
    // the bar shows and Launch starts); `viewing` is that agent, "" = the
    // default's. `scope` is one of its accounts, "" = all of them.
    property string viewing: ""
    property string scope: ""
    function view(agent) { viewing = agent; scope = "" }
    readonly property string viewAgent: groups.some(g => g.agent === viewing) ? viewing
                                        : defaultAgent ? agentOf(defaultAgent) : ""
    readonly property var viewGroup: groups.find(g => g.agent === viewAgent) || null
    readonly property bool multi: !!viewGroup && viewGroup.accounts.length > 1
    readonly property var viewAccounts: {
        if (!viewGroup) return []
        const one = viewGroup.accounts.filter(a => a.id === scope)
        return one.length ? one : viewGroup.accounts
    }
    // the one account shown (an agent with one account, or one picked), else null
    readonly property var viewAccount: viewAccounts.length === 1 ? viewAccounts[0] : null
    // what Launch and the star act on: the account shown, else the default
    // when it is this agent's, else the agent's first account
    readonly property string viewId: viewAccount ? viewAccount.id
                                     : !viewGroup ? ""
                                     : viewGroup.accounts.some(a => a.id === defaultAgent) ? defaultAgent
                                     : viewGroup.accounts[0].id
    readonly property var viewAccountOrFirst: viewAccount || viewAccounts[0] || null
    function account(id) { return accounts.find(a => a.id === id) || null }
    // the viewed accounts' own numbers, summed when there are several
    function tokensOf(id) { return (data.tokensByAgent || {})[id] || noTokens }
    readonly property var tokenParts: viewAccounts.map(a => tokensOf(a.id))
    readonly property var tokens: tokenParts.length === 1 ? tokenParts[0] : mergeTokens(tokenParts)
    readonly property var viewStats: {
        if (viewAccount) return viewAccount.stats || []
        const out = []
        for (const a of viewAccounts)
            (a.stats || []).forEach((s, i) => {
                if (!out[i]) out[i] = Object.assign({}, s)
                else if (out[i].kind === s.kind) out[i].value += s.value
            })
        return out
    }
    function mergeTokens(parts) {
        const days = [], models = {}
        for (let i = 0; i < 7; i++) {
            const d = { date: "", total: 0, output: 0 }
            for (const t of parts) {
                const x = (t.days || [])[i]
                if (x) { d.date = d.date || x.date; d.total += x.total; d.output += x.output }
            }
            days.push(d)
        }
        for (const t of parts)
            for (const m of t.models || []) {
                const x = models[m.model] || (models[m.model] = { model: m.model, total: 0, output: 0 })
                x.total += m.total; x.output += m.output
            }
        return { days: days, models: Object.values(models).sort((a, b) => b.total - a.total),
                 messages: parts.reduce((s, t) => s + (t.messages || 0), 0),
                 sessions: parts.reduce((s, t) => s + (t.sessions || 0), 0) }
    }
    readonly property bool present: accounts.length > 0
    readonly property var primary: accounts.find(a => a.id === defaultAgent) || null
    // the default agent's real session quota, if it has one (Claude's 5h, Codex's 5h)
    readonly property var session: primary ? (primary.limits || []).find(l => l.name.indexOf("Session") === 0) || null : null
    // the configured default, or the first agent found when it is not installed (any more)
    readonly property string configured: (Config.data.agents && Config.data.agents.default) || ""
    readonly property string defaultAgent: accounts.some(a => a.id === configured) ? configured : (accounts[0] ? accounts[0].id : "")
    function icon(id) { const a = agentOf(id); return a === "claude" ? "󰛄" : a === "opencode" ? "code" : a === "codex" ? "terminal" : "smart_toy" }
    // The bar's text. It is always something, so the pill (and the panel
    // hanging from it) keeps one width whichever agent is selected: the
    // session quota if there is one, else the busiest limit, else today's tokens.
    readonly property string barText: {
        if (!primary) return ""
        if (session) return session.percent + "%"
        const ls = primary.limits || []
        if (ls.length) return Math.max(...ls.map(l => l.percent)) + "%"
        const st = (primary.stats || []).find(x => x.kind === "tokens")
        return st ? (st.value > 0 ? fmtTokens(st.value) : "–") : ""
    }
    readonly property real barPercent: {
        if (!primary) return -1
        const ls = primary.limits || []
        return session ? session.percent : ls.length ? Math.max(...ls.map(l => l.percent)) : -1
    }
    property bool busy: false
    readonly property int updated: data.updated || 0

    function refresh() { if (!busy) { busy = true; update.running = true } }
    function launch(name) { Quickshell.execDetached([bin, "launch"].concat(name ? [name] : [])) }
    // the usage panel's look: "detailed" or "minimal"
    readonly property string style: ((Config.data.agents || {}).style === "minimal") ? "minimal" : "detailed"
    function setStyle(name) { if (name === "minimal" || name === "detailed") Config.set("agents.style", name) }
    function openUrl(url) { if (url) Quickshell.execDetached(["xdg-open", url]) }
    function setDefault(name) { Config.set("agents.default", name) }

    function fmtStat(s) {
        if (s.kind === "usd") return "$" + s.value.toFixed(2)
        return s.kind === "tokens" ? fmtTokens(s.value) : String(s.value)
    }
    function fmtTokens(n) {
        if (n >= 1e9) return (n / 1e9).toFixed(1) + "B"
        if (n >= 1e6) return (n / 1e6).toFixed(1) + "M"
        if (n >= 1e3) return Math.round(n / 1e3) + "K"
        return String(n)
    }
    function resetsIn(iso) {
        if (!iso) return ""
        const ms = new Date(iso).getTime() - Date.now()
        if (isNaN(ms) || ms <= 0) return "resets now"
        const m = Math.round(ms / 60000), h = Math.floor(m / 60), d = Math.floor(h / 24)
        if (d >= 1) return "resets in " + d + "d " + (h % 24) + "h"
        if (h >= 1) return "resets in " + h + "h " + (m % 60) + "m"
        return "resets in " + m + "m"
    }
    function ago() {
        if (!updated) return "never"
        const m = Math.round((Date.now() / 1000 - updated) / 60)
        return m < 1 ? "just now" : m < 60 ? m + "m ago" : Math.round(m / 60) + "h ago"
    }

    Process {
        id: update
        command: [root.bin, "usage-update"]
        onExited: root.busy = false
    }
    FileView {
        id: view
        path: root.file
        watchChanges: true
        onFileChanged: reload()
        onLoaded: { try { root.data = JSON.parse(text()) } catch (e) { console.warn("Agents: " + e) } }
        onLoadFailed: root.refresh()
    }
    // An agent installed or removed shows up (or goes) within a minute, not
    // after the next 15-minute refresh: compare `orrery-agent list` with what
    // the data file knows.
    Process {
        id: detect
        command: [root.bin, "list"]
        stdout: StdioCollector {
            onStreamFinished: {
                const found = text.split("\n").map(l => l.replace(/^[* ]+/, "").split(/\s+/)[0]).filter(x => x).sort().join(",")
                const known = root.accounts.map(a => a.id).sort().join(",")
                if (found !== known) root.refresh()
            }
        }
    }
    Timer { interval: 60 * 1000; running: true; repeat: true; onTriggered: if (!detect.running) detect.running = true }
    // Fresh numbers matter while a limit is busy: the alerts (usage.py) at 80
    // and 95% come from comparing one refresh with the next.
    readonly property var liveLimits: accounts.filter(a => !a.error && !a.sameAccountAs)
                                              .reduce((all, a) => all.concat(a.limits || []), [])
    readonly property bool busyLimit: liveLimits.some(l => l.percent >= 60)
    Timer { interval: (root.busyLimit ? 5 : 15) * 60 * 1000; running: true; repeat: true; onTriggered: root.refresh() }
    // and once more just after a limit at 80% or more resets ("free again")
    Timer {
        id: resetTick
        repeat: false
        onTriggered: root.refresh()
    }
    onDataChanged: {
        const t = (liveLimits || []).filter(l => l.percent >= 80 && l.resets_at)
                            .map(l => new Date(l.resets_at).getTime()).filter(x => !isNaN(x) && x > Date.now())
        resetTick.stop()
        if (t.length) { resetTick.interval = Math.min(...t) - Date.now() + 30000; resetTick.start() }
    }
    Component.onCompleted: refresh()

    IpcHandler {
        target: "agents"
        function refresh(): void { root.refresh() }
        function launch(): void { root.launch("") }
        function style(name: string): void { root.setStyle(name) }
        function session(): string { return root.session ? root.session.percent + "%" : "" }
        // show one agent in the open panel, and one of its accounts ("" = all)
        function view(agent: string, account: string): void { root.view(agent); root.scope = account }
    }
}
