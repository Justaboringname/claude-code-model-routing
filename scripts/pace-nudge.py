#!/usr/bin/env python3
"""UserPromptSubmit hook: while the weekly bar is behind the even-burn line, tell the model every turn
to delegate real work to Opus subagents, instead of waiting for it to decide to spawn on its own.

Last updated: 2026-11-24. Part of the model-routing skill; uses pace.py next to it.
Register in ~/.claude/settings.json: hooks.UserPromptSubmit, matcher "", timeout 5.

Usage numbers come from the freshest of:
- ~/.cache/claude-model-routing/last_usage.json, written by pace.py runs inside Claude Code (weekly, top-tier, reset);
- each file in MODEL_ROUTING_USAGE_FILES (os.pathsep-separated), default the Claude Code Token Counter
  app's cache, ~/Library/Application Support/claude-code-token-counter/claude_quota.json
  ({"weekly": {"usedPct", "resetsAt"}, "fiveHour": ..., "fetchedAt"}). It has no top-tier bar.
Readings older than 45 min (or more than 5 min in the future) are ignored, each source is parsed on its own,
and a top-tier number is used only from a fresh last_usage.json of the same week. The fullest fresh 5-hour
reading counts, so the nudge stays quiet while that window is at 85% or more.

- Weekly bar more than the margin behind the line (pace.py "proactive") -> inject the push, and write
  this session's pace stamp so pace-gate.py lets the spawn straight through.
- Otherwise -> no output (and a leftover proactive stamp for this session is removed), so the need-only
  default applies again. No fresh numbers -> no output.
- Any error -> exit 0 with no output (fail open).
"""
import importlib.util
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WEEKLY_MAX_AGE = 45 * 60
# The top-tier bar only rises within a week, so an old reading always reads low and would tilt the
# verdict toward allowing top-tier subagents: hold it to the same freshness as the weekly bar.
TOP_MAX_AGE = WEEKLY_MAX_AGE
FUTURE_SKEW = 5 * 60
COUNTER_OK = (None, "ok")  # the app only writes the file on a good read; anything else is suspect
DEFAULT_SOURCES = [os.path.expanduser(
    "~/Library/Application Support/claude-code-token-counter/claude_quota.json")]


def load_pace():
    spec = importlib.util.spec_from_file_location("model_routing_pace", os.path.join(HERE, "pace.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_json(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def pct(value):
    value = float(value)
    if not 0 <= value <= 100:
        raise ValueError("percent out of range")
    return value


def opt_pct(value):
    return None if value is None else pct(value)


def parse_own(pace, data, now):
    """last_usage.json written by pace.py."""
    return (now - float(data["at"]), pct(data["weekly"]), pace.parse_time(data["resets_at"]),
            opt_pct(data.get("session")), opt_pct(data.get("top")))


def parse_counter(pace, data, now):
    """Token Counter's claude_quota.json (no top-tier bar)."""
    if data.get("status") not in COUNTER_OK:
        raise ValueError("status %r" % data.get("status"))
    weekly = data["weekly"]
    five = data.get("fiveHour") or {}
    return (now - pace.parse_time(data["fetchedAt"]).timestamp(), pct(weekly["usedPct"]),
            pace.parse_time(weekly["resetsAt"]), opt_pct(five.get("usedPct")), None)


def readings(pace):
    """Fresh readings, freshest first: [(age_s, weekly, resets_at, session_or_None, top_or_None)].

    Each source is parsed on its own, so one malformed file never hides the others.
    """
    now = time.time()
    sources = [(os.path.join(pace.state_dir(), "last_usage.json"), parse_own)]
    env = os.environ.get("MODEL_ROUTING_USAGE_FILES")
    for path in (env.split(os.pathsep) if env else DEFAULT_SOURCES):
        if path:
            sources.append((os.path.expanduser(path), parse_counter))
    found = []
    for path, parse in sources:
        data = read_json(path)
        if not isinstance(data, dict):
            continue
        try:
            reading = parse(pace, data, now)
        except Exception:
            continue
        if -FUTURE_SKEW <= reading[0] <= WEEKLY_MAX_AGE:
            found.append(reading)
    return sorted(found, key=lambda r: max(r[0], 0.0))


def clear_proactive_stamp(pace, session):
    """The weekly bar caught up: drop a stamp that still says 'delegate proactively'."""
    if not session or not session.replace("-", "").isalnum():
        return
    path = os.path.join(pace.state_dir(), session + ".json")
    stamp = read_json(path)
    if isinstance(stamp, dict) and stamp.get("proactive"):
        try:
            os.remove(path)
        except OSError:
            pass


def main():
    data = json.load(sys.stdin)
    if data.get("agent_id"):
        return
    pace = load_pace()
    found = readings(pace)
    if not found:
        return
    # Any fresh 5-hour reading counts: the fullest one wins, so a source without that bar can't hide it.
    sessions = [r[3] for r in found if r[3] is not None]
    session = max(sessions) if sessions else None
    out = top = None
    for _, weekly, resets, _, _ in found:
        top = next((t for age, _, their_resets, _, t in found
                    if t is not None and age <= TOP_MAX_AGE
                    and abs((their_resets - resets).total_seconds()) < 3600), None)
        try:
            out = pace.check(weekly, top, resets, session=session)
            break
        except ValueError:  # this reading is from a week that has already reset
            continue
    if out is None:
        return
    if not out["proactive"]:
        clear_proactive_stamp(pace, data.get("session_id"))
        return

    pace.write_stamp(out, data.get("session_id"))
    bar = out["bars"][0]
    proj = bar["projected"]
    verdict = out["verdict"]
    if top is None:
        top_note = "top-tier bar unknown, so no top-tier subagents"
    elif out["fanout"]["top_tier"]:
        top_note = ("top-tier bar %.0f%%: up to %d top-tier subagents for the hardest pieces (say so in one line)"
                    % (top, out["fanout"]["top_tier"]))
    else:
        top_note = "top-tier bar %.0f%%, so no top-tier subagents" % top
    extra = "" if verdict == "ROOM_OPUS" else " Verdict %s also says: %s" % (verdict, out["action"])
    msg = (
        "[model-routing nudge] Weekly all-models bar %.0f%% vs even-burn line %.0f%% (%.0f pts behind%s; resets in %s). "
        "The user asked (2026-11-24) that quota which would otherwise expire go to real delegated work, "
        "so for this turn the default flips from \"spawn only if needed\" to \"delegate to Opus whenever it helps\": "
        "(1) a sweep over several files, logs or long documents, or research across several pages -> Opus subagent(s), "
        "in parallel when the pieces are independent; "
        "(2) before calling a non-trivial change, diagnosis or analysis done -> one Opus subagent for an independent "
        "review or verification (hand it the code or sources, not your conclusion); "
        "(3) independent sub-tasks -> parallel Opus agents. "
        "Set model \"opus\" (workflow agent(): {model: 'opus'}), up to %d per fan-out; %s. "
        "Still answer chat, one-line fixes and single-lookup questions directly: no spawning just to burn quota.%s "
        "This note is this turn's pace check (refreshed every turn), so spawns need no separate pace.py run."
        % (bar["used"], out["line"], out["weekly_behind"],
           "" if proj is None else ", heading for about %.0f%% at the reset" % proj,
           out["resets_in"], out["fanout"]["opus"], top_note, extra))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": msg}},
                     ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
