#!/usr/bin/env python3
"""orrery-agent usage-update: collect coding-agent usage into one JSON file.

Writes ~/.local/state/orrery/agents.json:
  {
    "updated": <epoch>,
    "accounts": [ { id, agent, profile, profileLabel, name, plan, url, note, warn, error,
                    providerDetail, sameAccountAs?, limitsAt?,
                    limits: [ {name, percent, resets_at, elapsed?} ],
                    extra: {enabled, used, limit} | null,
                    stats: [ {label, value, kind} x3 ] } ],
    "tokensByAgent": { <account id>: { days: [ {date, total, output} x7 ],
                                       models: [ {model, total, output} ], messages, sessions } },
    "tokens": <Claude's, for older readers>
  }

An agent appears when its command is on PATH and goes when it is removed. Quotas
come from the agent's own service (Claude: the account usage endpoint; OpenCode:
OpenRouter's key endpoint; Codex: `codex app-server`, or else the rate limits
it logs locally); token counts are always read from the agent's local logs.
Credential files are only read, never written: if a token has expired the
account says so, and running the agent once refreshes it.

Profiles: one machine can keep a second set of accounts (work and personal)
by giving an agent another home folder. They are listed in shell.json:

  "agents": { "profiles": [ { "id": "work", "label": "Work", "dir": "~/Work",
      "claude": "~/Work/.claude",          a string: the agent's home folder
      "codex":  "~/Work/.codex",           (CLAUDE_CONFIG_DIR, CODEX_HOME, QWEN_HOME)
      "opencode": { "XDG_DATA_HOME": "~/Work/.opencode/data" } } ] }   or the env itself

Every agent a profile names becomes one more account, id "<agent>:<profile>",
next to the plain one (the "Personal" profile). `usage.py --env <id>` prints
how to start that account: its folder, then KEY=VALUE lines and -KEY for a
variable to unset; `usage.py --profiles` lists the profile accounts.

To add an agent: write a function that returns its tokens (use Tally) and add
a block to collect().
"""
import glob, json, os, re, select, shutil, sqlite3, subprocess, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".local/state/orrery")
OUT = os.path.join(STATE, "agents.json")
CONF = os.path.join(HOME, ".config/orrery/shell.json")

# agent command → the variable that moves its whole home folder
HOME_VARS = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "qwen": "QWEN_HOME"}
# every variable a reader below looks at, per agent
READ_VARS = {"claude": ["CLAUDE_CONFIG_DIR"], "codex": ["CODEX_HOME"], "qwen": ["QWEN_HOME"],
             "opencode": ["XDG_DATA_HOME"]}
NAMES = {"claude": "Claude Code", "opencode": "OpenCode", "codex": "Codex", "qwen": "Qwen Code",
         "gemini": "Gemini CLI", "copilot": "GitHub Copilot", "crush": "Crush", "grok": "Grok",
         "pi": "Pi", "ori": "Ori", "aider": "Aider", "goose": "Goose"}


def config():
    try:
        return json.load(open(CONF)).get("agents") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def expand(p):
    return os.path.expanduser(os.path.expandvars(str(p)))


def profiles(cfg=None):
    """The configured extra profiles: [{id, label, dir, agents: {cmd: env}}]."""
    out = []
    for p in (cfg if cfg is not None else config()).get("profiles") or []:
        if not isinstance(p, dict) or not re.fullmatch(r"[a-z0-9_-]+", str(p.get("id", ""))):
            continue
        agents = {}
        for k, v in p.items():
            if k in ("id", "label", "dir") or k not in NAMES:
                continue
            if isinstance(v, str) and k in HOME_VARS:
                agents[k] = {HOME_VARS[k]: expand(v)}
            elif isinstance(v, dict):
                agents[k] = {str(a): expand(b) for a, b in v.items()}
        out.append({"id": p["id"], "label": str(p.get("label") or p["id"].title()),
                    "dir": expand(p.get("dir") or "~"), "agents": agents})
    return out


def env_for(agent, prof, profs):
    """(env to set, variables to unset) for one account. The plain account
    keeps what the environment says, unless that is a profile's folder (the
    collector or a launch started from inside a work shell)."""
    if prof:
        return dict(prof["agents"].get(agent) or {}), []
    keys = set(READ_VARS.get(agent, [])) | {k for p in profs for k in (p["agents"].get(agent) or {})}
    env, unset = {}, []
    for k in sorted(keys):
        v = os.environ.get(k)
        if v is None:
            continue
        if any((p["agents"].get(agent) or {}).get(k) == v for p in profs):
            unset.append(k)
        else:
            env[k] = v
    return env, unset


def installed(cmd):
    return shutil.which(cmd) is not None     # the same test orrery-agent list uses


# ---------------------------------------------------------------- Claude Code
def claude(home):
    acct = {"plan": "", "limits": [], "extra": None, "error": "", "url": "https://claude.ai/settings/usage"}
    cred = os.path.join(home, ".credentials.json")
    if not os.path.exists(cred):
        acct["error"] = "Not signed in: run claude"
        return acct
    try:
        oauth = json.load(open(cred)).get("claudeAiOauth") or {}
    except (OSError, ValueError) as e:
        acct["error"] = f"credentials unreadable: {e}"
        return acct
    plan = oauth.get("subscriptionType") or ""
    acct["plan"] = {"pro": "Pro", "max": "Max", "team": "Team", "enterprise": "Enterprise"}.get(plan, plan.title())
    token = oauth.get("accessToken")
    if not token:
        acct["error"] = "Not signed in: run claude"
        return acct
    if oauth.get("expiresAt", 0) / 1000 < time.time():
        acct["error"] = "Sign-in expired: run claude once to refresh it"
        return acct
    req = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/usage",
        headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
                 "Accept": "application/json", "User-Agent": "orrery-agent"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.load(r)
    except Exception as e:  # network, 401, 429, …
        code = getattr(e, "code", None)
        acct["error"] = ("Usage is rate-limited for a moment; it refreshes on its own" if code == 429
                         else "Sign-in expired: run claude once to refresh it" if code in (401, 403)
                         else f"Couldn't reach the usage service ({code})" if code
                         else "Couldn't reach the usage service (offline?)")
        return acct
    windows = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}
    names = {"five_hour": "Session (5h)", "seven_day": "Weekly", "seven_day_opus": "Weekly · Opus",
             "seven_day_sonnet": "Weekly · Sonnet", "seven_day_oauth_apps": "Weekly · apps"}
    for key, label in names.items():
        v = d.get(key)
        if isinstance(v, dict) and v.get("utilization") is not None:
            lim = {"name": label, "percent": round(v["utilization"]), "resets_at": v.get("resets_at") or ""}
            if key in windows and lim["resets_at"]:
                elapsed = window_elapsed(lim["resets_at"], windows[key])
                if elapsed is not None:
                    lim["elapsed"] = elapsed
            acct["limits"].append(lim)
    acct["limitsAt"] = int(time.time())
    acct["note"] = pace_note(acct["limits"])
    x = d.get("extra_usage") or {}
    if not x.get("is_enabled"):
        acct["providerDetail"] = "Extra usage is off"
    if x.get("is_enabled"):
        acct["extra"] = {"enabled": True, "used": x.get("used_credits"), "limit": x.get("monthly_limit"),
                         "percent": x.get("utilization"), "currency": x.get("currency") or "USD"}
    return acct


def window_elapsed(resets_at, seconds):
    """How far through its window a limit is (0..100), for the pace tick."""
    try:
        left = datetime.fromisoformat(resets_at).timestamp() - time.time()
    except (ValueError, TypeError):
        return None
    return max(0, min(100, round(100 * (1 - left / seconds))))


def pace_note(limits):
    first = limits[0] if limits else None
    if not first or "elapsed" not in first:
        return ""
    what = "session" if first["name"].startswith("Session") else first["name"].lower() + " limit"
    # Codex starts a window at the first request, so an idle one is always "new"
    return ("" if first["percent"] == 0 and first["elapsed"] < 5
            else f"Using the {what} faster than time passes: ease off"
            if first["percent"] >= first["elapsed"] + 15 and first["percent"] >= 50
            else f"{what[0].upper() + what[1:]} just started" if first["elapsed"] < 5
            else f"On pace: {first['percent']}% used, {first['elapsed']}% of the window gone")


def stale(limits):
    """Last known limits, shown while the service can't be asked: a window
    that has reset since is back at 0."""
    out = []
    for l in limits:
        l = dict(l)
        try:
            passed = l.get("resets_at") and datetime.fromisoformat(l["resets_at"]).timestamp() <= time.time()
        except (ValueError, TypeError):
            passed = False
        if passed:
            l.update(percent=0, resets_at="")
            l.pop("elapsed", None)
        out.append(l)
    return out


class Tally:
    """Tokens by day and by model, plus message/session counts, for one agent."""
    def __init__(self, days=7):
        self.n, self.by_day, self.by_model, self.sessions, self.messages = days, {}, {}, set(), 0
        self.since = datetime.now(timezone.utc) - timedelta(days=days)

    def add(self, t, total, out, model, session=None):
        if t < self.since or not total:
            return
        day = t.astimezone().strftime("%Y-%m-%d")
        dd = self.by_day.setdefault(day, {"date": day, "total": 0, "output": 0})
        dd["total"] += total; dd["output"] += out
        mm = self.by_model.setdefault(model, {"model": model, "total": 0, "output": 0})
        mm["total"] += total; mm["output"] += out
        self.messages += 1
        if session:
            self.sessions.add(session)

    def result(self):
        today = datetime.now().date()
        days = []
        for i in range(self.n - 1, -1, -1):
            d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
            days.append(self.by_day.get(d, {"date": d, "total": 0, "output": 0}))
        return {"days": days, "models": sorted(self.by_model.values(), key=lambda x: -x["total"]),
                "messages": self.messages, "sessions": len(self.sessions)}


def stats(tokens, cost=None):
    """Three small facts for the panel: today, messages, sessions (or cost)."""
    days = tokens.get("days") or []
    out = [{"label": "Today", "value": days[-1]["total"] if days else 0, "kind": "tokens"},
           {"label": "Replies", "value": tokens.get("messages", 0), "kind": "count"},
           {"label": "Sessions", "value": tokens.get("sessions", 0), "kind": "count"}]
    if cost:
        out[2] = {"label": "Cost 7d", "value": round(cost, 2), "kind": "usd"}
    return out


# --------------------------------------------------- local token counts (Claude)
def claude_tokens(home, days=7):
    """Sum token usage from Claude Code's transcripts (<home>/projects).
    Streams are written as several lines per response sharing a requestId,
    so count each once."""
    tally, seen = Tally(days), set()
    for f in glob.glob(os.path.join(home, "projects/**/*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(f) < tally.since.timestamp():
                continue
            with open(f, "rb") as fh:
                for line in fh:
                    if b'"usage"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    m = e.get("message") or {}
                    u = m.get("usage")
                    if not u or e.get("type") != "assistant":
                        continue
                    key = e.get("requestId") or m.get("id")
                    if key in seen:
                        continue
                    seen.add(key)
                    model = (m.get("model") or "unknown").replace("claude-", "")
                    if model.startswith("<"):   # <synthetic>: no tokens
                        continue
                    try:
                        t = datetime.fromisoformat(e.get("timestamp", "").replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    out = u.get("output_tokens", 0)
                    total = (u.get("input_tokens", 0) + out + u.get("cache_read_input_tokens", 0)
                             + u.get("cache_creation_input_tokens", 0))
                    tally.add(t, total, out, model, e.get("sessionId"))
        except OSError:
            continue
    return tally.result()


# ------------------------------------------------------------ OpenCode usage
def opencode_db(env):
    return os.path.join(env.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share"), "opencode/opencode.db")


def opencode_tokens(db_path, days=7):
    """Read OpenCode's local SQLite message usage (never its credentials).
    Returns (tokens, cost, notice, providers)."""
    tally, cost, limit_until, providers = Tally(days), 0.0, 0, []
    try:
        db = sqlite3.connect("file:" + db_path + "?mode=ro", uri=True, timeout=2)
        since_ms = int(tally.since.timestamp() * 1000)
        rows = db.execute("SELECT time_created, session_id, data FROM session_message "
                          "WHERE type='assistant' AND time_created >= ? ORDER BY time_created", (since_ms,))
        for created, sid, raw in rows:
            try:
                msg = json.loads(raw)
                t = datetime.fromtimestamp((msg.get("time") or {}).get("created", created) / 1000, timezone.utc)
                err = msg.get("error") or {}
                if err.get("type") == "provider.free-limit":
                    limit_until = t.timestamp() + (err.get("retryAfterMs") or 0) / 1000
                elif not err:
                    limit_until = 0     # a later reply worked: the limit is over
                usage = msg.get("tokens") or {}
                out = int(usage.get("output", 0) or 0)
                cache = usage.get("cache") or {}
                total = (sum(int(usage.get(k, 0) or 0) for k in ("input", "output", "reasoning"))
                         + int(cache.get("read", 0) or 0) + int(cache.get("write", 0) or 0))
                cost += float(msg.get("cost") or 0)
                tally.add(t, total, out, (msg.get("model") or {}).get("id") or "unknown", sid)
            except (ValueError, TypeError, AttributeError):
                continue
        providers = [r[0] for r in db.execute("SELECT integration_id FROM credential WHERE active=1")]
        db.close()
    except (sqlite3.Error, OSError, ValueError, TypeError):
        pass
    left = limit_until - time.time()
    notice = (f"Free models rate-limited · back in {int(left // 3600)}h {int(left % 3600 // 60)}m"
              if left > 0 else "")
    return tally.result(), cost, notice, providers


def opencode_credential(db_path, provider):
    """Return one provider credential from OpenCode's DB without logging it."""
    try:
        db = sqlite3.connect("file:" + db_path + "?mode=ro", uri=True, timeout=2)
        row = db.execute("SELECT value FROM credential WHERE integration_id=? AND active=1 LIMIT 1",
                         (provider,)).fetchone()
        db.close()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return None


def openrouter_limits(db_path):
    """Fetch OpenRouter's documented key/budget quota using its own API key."""
    auth = opencode_credential(db_path, "openrouter") or {}
    key = auth.get("key")
    if auth.get("type") != "key" or not key:
        return None, "OpenRouter quota needs an API-key login"
    req = urllib.request.Request("https://openrouter.ai/api/v1/key",
                                 headers={"Authorization": "Bearer " + key,
                                          "Accept": "application/json", "User-Agent": "orrery-agent"})
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.load(response).get("data") or {}
    except Exception as e:
        code = getattr(e, "code", None)
        return None, f"OpenRouter quota unavailable (HTTP {code})" if code else "OpenRouter quota unavailable (offline?)"

    limits = []
    # This is the key-level spend cap. Null means the key has no configured cap.
    cap, remaining = data.get("limit"), data.get("limit_remaining")
    try:
        if cap is not None and remaining is not None and float(cap) > 0:
            pct = round(100 * (float(cap) - float(remaining)) / float(cap))
            limits.append({"name": "OpenRouter key budget", "percent": max(0, min(100, pct)),
                           "resets_at": ""})
    except (ValueError, TypeError):
        pass

    # effective_budget is the budget that will block next (workspace/member/key).
    budget = data.get("effective_budget") or {}
    try:
        budget_cap, spent = float(budget.get("limit_usd")), float(budget.get("spend_usd"))
        budget_is_key_cap = (cap is not None and remaining is not None
                             and abs(budget_cap - float(cap)) < 0.01
                             and abs(spent - (float(cap) - float(remaining))) < 0.01)
        if budget_cap > 0 and not budget_is_key_cap:
            pct = round(100 * spent / budget_cap)
            scope = str(budget.get("scope") or "account").replace("_", " ").title()
            limits.append({"name": "OpenRouter · " + scope, "percent": max(0, min(100, pct)),
                           "resets_at": budget.get("resets_at") or ""})
    except (ValueError, TypeError):
        pass

    free = data.get("free_model_daily_requests") or {}
    try:
        cap, used = int(free.get("limit", 0)), int(free.get("used", 0))
        if cap > 0:
            midnight = (datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
                        + timedelta(days=1)).isoformat()
            limits.append({"name": f"OpenRouter free {used}/{cap}", "percent": max(0, min(100, round(100 * used / cap))),
                           "resets_at": midnight})
    except (ValueError, TypeError):
        pass

    detail = ""
    try:
        if data.get("limit") is not None:
            detail = f"OpenRouter key: ${float(data.get('usage', 0)):.2f} used · ${float(data['limit_remaining']):.2f} remaining"
        elif budget:
            detail = f"OpenRouter budget: ${float(budget.get('spend_usd', 0)):.2f} / ${float(budget.get('limit_usd', 0)):.2f}"
    except (ValueError, TypeError):
        pass
    return {"limits": limits, "detail": detail}, ""


# --------------------------------------------------------------- Codex usage
CODEX_PLANS = {"free": "Free", "go": "Go", "plus": "Plus", "pro": "Pro", "prolite": "Pro Lite",
               "team": "Team", "business": "Business", "enterprise": "Enterprise", "edu": "Edu"}


def codex_window(name, used, minutes, resets):
    """One Codex rate-limit window as a panel limit."""
    resets_iso = datetime.fromtimestamp(resets, timezone.utc).isoformat() if resets else ""
    lim = {"name": "Weekly" if (minutes or 0) >= 10080 else name,
           "percent": round(used), "resets_at": resets_iso}
    if resets_iso and minutes:
        elapsed = window_elapsed(resets_iso, minutes * 60)
        if elapsed is not None:
            lim["elapsed"] = elapsed
    return lim


def codex_usage(home, days=7):
    """Codex writes one rollout file per session (<home>/sessions/**/rollout-*.jsonl).
    Its token_count events carry the tokens of that turn and the account's
    rate limits as they were then. An event is sometimes written twice: the
    cumulative total then repeats, and it is counted once.
    Returns (tokens, limits, plan)."""
    tally, limits, plan, newest = Tally(days), [], "", 0
    for f in glob.glob(os.path.join(home, "sessions/**/rollout-*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(f) < tally.since.timestamp():
                continue
            model, sid, last_total = "codex", os.path.basename(f), None
            with open(f, "rb") as fh:
                for line in fh:
                    if b'"turn_context"' in line:
                        try:
                            model = json.loads(line).get("payload", {}).get("model") or model
                        except ValueError:
                            pass
                        continue
                    if b'"token_count"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                        pl = e.get("payload") or {}
                        t = datetime.fromisoformat(e.get("timestamp", "").replace("Z", "+00:00"))
                    except (ValueError, AttributeError):
                        continue
                    info = pl.get("info") or {}
                    cumulative = info.get("total_token_usage")
                    if cumulative is None or cumulative != last_total:
                        last = info.get("last_token_usage") or {}
                        # output_tokens already includes the reasoning tokens
                        tally.add(t, int(last.get("total_tokens", 0) or 0), int(last.get("output_tokens", 0) or 0),
                                  model, sid)
                    last_total = cumulative
                    rl = pl.get("rate_limits") or {}
                    if rl and t.timestamp() >= newest:
                        newest, plan = t.timestamp(), rl.get("plan_type") or plan
                        limits = []
                        for key, label in (("primary", "Session (5h)"), ("secondary", "Weekly")):
                            w = rl.get(key) or {}
                            if w.get("used_percent") is None:
                                continue
                            resets = w.get("resets_at")
                            if resets is None and w.get("resets_in_seconds") is not None:
                                resets = t.timestamp() + w["resets_in_seconds"]
                            limits.append(codex_window(label, w["used_percent"], w.get("window_minutes"), resets))
        except OSError:
            continue
    return tally.result(), stale(limits), plan


def codex_live(home, timeout=12):
    """Ask Codex itself for the account's rate limits (`codex app-server`,
    method account/rateLimits/read). Codex refreshes its own sign-in.
    Returns (limits, plan, reset_credits) or None when it can't answer."""
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"clientInfo": {"name": "orrery-agent", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read"}]
    try:
        p = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=dict(os.environ, CODEX_HOME=home), cwd=HOME)
    except OSError:
        return None
    result, buf, deadline = None, b"", time.time() + timeout
    try:
        p.stdin.write((json.dumps(msgs[0]) + "\n").encode()); p.stdin.flush()
        sent = False
        while time.time() < deadline and result is None:
            r, _, _ = select.select([p.stdout], [], [], max(0.05, deadline - time.time()))
            if not r:
                break
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if m.get("id") == 1 and not sent:
                    p.stdin.write((json.dumps(msgs[1]) + "\n" + json.dumps(msgs[2]) + "\n").encode())
                    p.stdin.flush()
                    sent = True
                elif m.get("id") == 2:
                    result = m.get("result")
                    break
    except (OSError, ValueError):
        result = None
    finally:
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    rl = (result or {}).get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(rl, dict):
        return None
    limits = []
    for key, label in (("primary", "Session (5h)"), ("secondary", "Weekly")):
        w = rl.get(key) or {}
        if w.get("usedPercent") is None:
            continue
        limits.append(codex_window(label, w["usedPercent"], w.get("windowDurationMins"), w.get("resetsAt")))
    credits = ((result.get("rateLimitResetCredits") or {}).get("availableCount")) or 0
    return limits, rl.get("planType") or "", int(credits)


def codex_account_id(home):
    try:
        return (json.load(open(os.path.join(home, "auth.json"))).get("tokens") or {}).get("account_id") or ""
    except (OSError, ValueError, AttributeError):
        return ""


# ---------------------------------------------------------------- Qwen Code
def qwen_tokens(home, days=7):
    """Qwen Code's session logs (<home>/projects/*/chats/*.jsonl) carry a
    usageMetadata block on each model reply."""
    tally = Tally(days)
    for f in glob.glob(os.path.join(home, "projects/*/chats/*.jsonl")):
        try:
            if os.path.getmtime(f) < tally.since.timestamp():
                continue
            with open(f, "rb") as fh:
                for line in fh:
                    if b"usageMetadata" not in line:
                        continue
                    try:
                        e = json.loads(line)
                        u = e.get("usageMetadata") or {}
                        t = datetime.fromisoformat(e.get("timestamp", "").replace("Z", "+00:00"))
                    except (ValueError, AttributeError):
                        continue
                    total = int(u.get("totalTokenCount") or (u.get("promptTokenCount", 0) + u.get("candidatesTokenCount", 0)))
                    tally.add(t, total, int(u.get("candidatesTokenCount", 0) or 0),
                              e.get("model") or "qwen", e.get("sessionId"))
        except OSError:
            continue
    return tally.result()


EMPTY = {"days": [], "models": [], "messages": 0, "sessions": 0}


def safe(fn, *args):
    """One agent's logs being odd must not take the others down."""
    try:
        return fn(*args)
    except Exception:
        return dict(EMPTY)


# ------------------------------------------------------------- one account
def collect(aid, agent, env, previous, codex_cache):
    """(account fields, tokens) for one agent in one profile."""
    a = {"plan": "", "limits": [], "extra": None, "error": "", "note": ""}
    if agent == "claude":
        home = env.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
        try:
            a.update(claude(home))
        except Exception as e:
            a["error"] = str(e)
        if a["error"] and not a["limits"] and previous and previous.get("limits"):
            # the usage service said no (rate limit, offline, sign-in expired): the last numbers we had
            a["limits"], a["plan"] = stale(previous["limits"]), a["plan"] or previous.get("plan", "")
            if previous.get("limitsAt"):
                a["limitsAt"] = previous["limitsAt"]
                a["note"] = "Last known, from " + datetime.fromtimestamp(previous["limitsAt"]).strftime("%a %H:%M")
        tok = safe(claude_tokens, home)
        a["stats"] = stats(tok)
    elif agent == "opencode":
        db = opencode_db(env)
        try:
            tok, cost, notice, providers = opencode_tokens(db)
        except Exception:
            tok, cost, notice, providers = dict(EMPTY), 0, "", []
        quota, quota_err = openrouter_limits(db) if "openrouter" in providers else (None, "")
        a.update(plan="Local usage", note=notice or quota_err or "Local token counts; quotas vary by provider.",
                 limits=quota["limits"] if quota else [], providerDetail=quota["detail"] if quota else "",
                 providers=providers, warn=bool(notice),
                 url="https://openrouter.ai/settings/credits" if "openrouter" in providers else "https://opencode.ai")
        a["stats"] = stats(tok, cost)
    elif agent == "codex":
        home = env.get("CODEX_HOME") or os.path.join(HOME, ".codex")
        try:
            tok, limits, plan = codex_usage(home)
        except Exception:
            tok, limits, plan = dict(EMPTY), [], ""
        acc = codex_account_id(home)
        if acc and acc in codex_cache:            # the same ChatGPT account as one already read
            live, a["sameAccountAs"] = codex_cache[acc]
        else:
            live = codex_live(home) if os.path.exists(os.path.join(home, "auth.json")) else None
            if acc:
                codex_cache[acc] = (live, aid)
        if live:
            limits, plan, credits = live[0], live[1] or plan, live[2]
            if credits:
                a["providerDetail"] = f"{credits} limit reset{'s' if credits != 1 else ''} available"
        a.update(plan=CODEX_PLANS.get(plan, plan.title()) or "Local usage", limits=limits,
                 url="https://chatgpt.com/codex/settings/usage",
                 note=pace_note(limits) or ("" if tok["models"]
                                            else "No usage in the last 7 days." if os.path.isdir(os.path.join(home, "sessions"))
                                            else "No usage recorded yet. Run codex once."))
        a["stats"] = stats(tok)
    elif agent == "qwen":
        tok = safe(qwen_tokens, env.get("QWEN_HOME") or os.path.join(HOME, ".qwen"))
        a.update(plan="Local usage", note="" if tok["models"] else "No usage recorded yet.")
        a["stats"] = stats(tok)
    else:
        tok = dict(EMPTY)
        a.update(note=f"Usage isn't tracked for {NAMES.get(agent, agent)} yet.", stats=stats(tok))
    return a, tok


# ---------------------------------------------------------------- alerts
ALERT_AT = (80, 95)


def alerts(old_accounts, accounts):
    """A notification when a limit crosses 80% or 95%, and one when a limit
    that was at 80% or more has reset. Only fresh numbers count."""
    old = {a.get("id"): a for a in old_accounts}
    for a in accounts:
        prev = old.get(a["id"])
        if not prev or a.get("error") or a.get("sameAccountAs"):
            continue
        before = {l.get("name"): l.get("percent", 0) for l in prev.get("limits") or []}
        who = a["name"] + (f" · {a['profileLabel']}" if a.get("multi") else "")
        for l in a.get("limits") or []:
            was, now = before.get(l["name"]), l.get("percent", 0)
            if was is None:
                continue
            crossed = [t for t in ALERT_AT if was < t <= now]
            if crossed:
                when = reset_words(l.get("resets_at"))
                notify(f"{who}: {l['name'].lower()} at {now}%", f"Resets {when}." if when else "",
                       "critical" if crossed[-1] >= 95 else "normal")
            elif was >= ALERT_AT[0] and now < 50:
                notify(f"{who}: {l['name'].lower()} has reset", f"Back to {now}%: it's free again.", "normal")


def reset_words(iso):
    try:
        left = datetime.fromisoformat(iso).timestamp() - time.time()
    except (ValueError, TypeError):
        return ""
    if left <= 0:
        return ""
    m = round(left / 60)
    return f"in {m // 1440}d {m % 1440 // 60}h" if m >= 1440 else f"in {m // 60}h {m % 60}m" if m >= 60 else f"in {m}m"


def notify(title, body, urgency):
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.Popen(["notify-send", "-a", "Coding agents", "-u", urgency, title] + ([body] if body else []),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


# ------------------------------------------------------------------ main
def accounts_plan(cfg):
    """[(id, agent, profile or None)] for every account this machine has."""
    profs = profiles(cfg)
    out = [(cmd, cmd, None) for cmd in NAMES if installed(cmd)]
    for p in profs:
        out += [(f"{cmd}:{p['id']}", cmd, p) for cmd in NAMES if cmd in p["agents"] and installed(cmd)]
    return out, profs


def main():
    cfg = config()
    plan, profs = accounts_plan(cfg)
    try:
        previous = json.load(open(OUT))
    except (OSError, ValueError):
        previous = {}
    old = {a.get("id"): a for a in previous.get("accounts", [])}
    personal = str(cfg.get("personalLabel") or "Personal")
    counts = {}
    for _, agent, _ in plan:
        counts[agent] = counts.get(agent, 0) + 1
    accounts, tokens, codex_cache = [], {}, {}
    for aid, agent, prof in plan:
        env, _ = env_for(agent, prof, profs)
        fields, tok = collect(aid, agent, env, old.get(aid), codex_cache)
        acct = {"id": aid, "agent": agent, "profile": prof["id"] if prof else "",
                "profileLabel": prof["label"] if prof else personal, "multi": counts[agent] > 1,
                "name": NAMES[agent]}
        acct.update(fields)
        accounts.append(acct)
        tokens[aid] = tok
    if cfg.get("alerts", True) is not False and previous:
        alerts(previous.get("accounts", []), accounts)
    data = {"updated": int(time.time()), "accounts": accounts,
            "tokens": tokens.get("claude", {"days": [], "models": []}), "tokensByAgent": tokens}
    os.makedirs(STATE, exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh)
    os.replace(tmp, OUT)
    if "--print" in sys.argv:
        print(json.dumps(data, indent=2))


def launch_env(aid):
    """For orrery-agent launch: the folder, then KEY=VALUE / -KEY lines."""
    agent, _, pid = aid.partition(":")
    profs = profiles()
    prof = next((p for p in profs if p["id"] == pid), None) if pid else None
    if pid and (not prof or agent not in prof["agents"]):
        print(f"usage.py: no profile {pid!r} for {agent}", file=sys.stderr)
        sys.exit(1)
    env, unset = env_for(agent, prof, profs)
    print(prof["dir"] if prof else HOME)
    for k, v in env.items():
        print(f"{k}={v}")
    for k in unset:
        print(f"-{k}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--env":
        launch_env(sys.argv[2])
    elif len(sys.argv) > 1 and sys.argv[1] == "--profiles":
        for aid, agent, prof in accounts_plan(config())[0]:
            if prof:
                print(f"{aid}\t{NAMES[agent]} · {prof['label']}")
    else:
        main()
