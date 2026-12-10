#!/usr/bin/env python3
"""UserPromptSubmit hook: while the weekly bar is behind the even-burn line, tell the model every turn
to delegate real work to Opus subagents, instead of waiting for it to decide to spawn on its own; and while
the top-tier (Fable/Mythos) bar is ahead of its line, tell a top-tier main session to shrink its own burn.

Last updated: 2026-12-10. Part of the model-routing skill; uses pace.py next to it.
Register in ~/.claude/settings.json: hooks.UserPromptSubmit, matcher "", timeout 5.

Usage numbers come from the freshest of:
- ~/.cache/claude-model-routing/last_usage.json, written by pace.py runs inside Claude Code (weekly, top-tier, reset);
- each file in MODEL_ROUTING_USAGE_FILES (os.pathsep-separated), default the Claude Code Token Counter
  app's cache, ~/Library/Application Support/claude-code-token-counter/claude_quota.json
  ({"weekly": {"usedPct", "resetsAt"}, "fiveHour": ..., "fetchedAt"}). It has no top-tier bar.
Readings older than 45 min (or more than 5 min in the future) are ignored, each source is parsed on its own,
and a fresh top-tier number comes only from a last_usage.json of the same week.

The top-tier bar also comes from Token Counter's week_meters.json (MODEL_ROUTING_METERS_FILES), keyed by week
start; only the current week's entry counts. That file is rewritten only when its numbers change, so it may be
hours old, and the bar only rises within a week: an old reading reads low. So it is used in the restrictive
direction only (spotting a bar that is ahead), never to grant top-tier subagents on its own. The fullest fresh 5-hour
reading counts, so the nudge stays quiet while that window is at 85% or more.

- Weekly bar more than the margin behind the line (pace.py "proactive") -> inject the push, and write
  this session's pace stamp so pace-gate.py lets the spawn straight through.
- Top-tier bar more than the margin ahead of its line (and below 100%), main session known to run on a
  top-tier model, at least 5% into the week, weekly bar not ahead and 5-hour window below 85% -> tell it to keep
  its own context small and hand reading/implementation to Opus, and to tell the user once per session that
  routine work could move to Opus in the model picker. It never switches the model itself. This note alone
  writes no pace stamp, so the gate still asks for a pace.py run before a spawn. Added 2026-12-08: Mythos ran out at 72% of that week while the weekly bar ended near 90%,
  and with no top-tier reading the hook could not see it.
- Otherwise -> no output (and a leftover proactive stamp for this session is removed), so the need-only
  default applies again. No fresh numbers -> no output.
- Any error -> exit 0 with no output (fail open).
"""
import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
WEEKLY_MAX_AGE = 45 * 60
# The top-tier bar only rises within a week, so an old reading always reads low and would tilt the
# verdict toward allowing top-tier subagents: hold it to the same freshness as the weekly bar.
TOP_MAX_AGE = WEEKLY_MAX_AGE
FUTURE_SKEW = 5 * 60
COUNTER_OK = (None, "ok")  # the app only writes the file on a good read; anything else is suspect
DEFAULT_SOURCES = [os.path.expanduser(
    "~/Library/Application Support/claude-code-token-counter/claude_quota.json")]
DEFAULT_METERS = [os.path.expanduser(
    "~/Library/Application Support/claude-code-token-counter/week_meters.json")]
# week_meters.json stores the top-tier use as a percent of the weekly allowance. The top-tier tier is capped at
# half the weekly allowance on Max and Ultra (2026-11), so its own bar is that number times 100/50.
TOP_ALLOWANCE = 50.0
MARGIN = 2.0  # pace.check's default margin, named here so the top-tier test below uses the same one
TOP_TIER = ("mythos", "fable")
GRANTS_TOP = ("ROOM_TOP", "USE_IT")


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


def meters_top(pace, resets):
    """Top-tier bar (percent) from Token Counter's week_meters.json for the week ending at `resets`, or None.

    Only an entry keyed by this week's start (reset minus 7 days, within an hour) counts. Possibly hours old.
    """
    env = os.environ.get("MODEL_ROUTING_METERS_FILES")
    start = resets - timedelta(days=7)
    best = None
    for path in (env.split(os.pathsep) if env else DEFAULT_METERS):
        data = read_json(os.path.expanduser(path)) if path else None
        if not isinstance(data, dict):
            continue
        for key, meter in data.items():
            try:
                if abs((pace.parse_time(key) - start).total_seconds()) > 3600:
                    continue
                top = min(100.0, max(0.0, float(meter["scopedPctOfWeekly"]) * 100.0 / TOP_ALLOWANCE))
            except Exception:
                continue
            best = top if best is None else max(best, top)
    return best


def main_model(transcript_path):
    """Model of the main session's latest reply, from the transcript tail; "" when there is none yet."""
    try:
        with open(transcript_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 512 * 1024))
            lines = fh.read().splitlines()
    except (OSError, TypeError):
        return ""
    for raw in reversed(lines):
        if b'"assistant"' not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        model = (entry.get("message") or {}).get("model") if entry.get("type") == "assistant" else None
        if model and not model.startswith("<"):
            return model
    return ""


def first_warning(pace, session):
    """True the first time this session gets the top-tier warning; records it so later turns don't repeat."""
    if not session or not session.replace("-", "").isalnum():
        return True
    path = os.path.join(pace.state_dir(), session + ".top-warned.json")
    if os.path.exists(path):
        return False
    try:
        pace._write_json(session + ".top-warned.json", {"at": time.time()})
    except OSError:
        pass
    return True


def local_time(when):
    return when.astimezone().strftime("%a %H:%M")


def top_message(pace, out, top, resets, top_fresh, first):
    """The per-turn note for a top-tier main session while the top-tier bar is ahead of its line."""
    now = datetime.now(timezone.utc)
    window = timedelta(days=7)
    spent = window - (resets - now)
    runout = ""
    if spent.total_seconds() > 0 and top > 0:
        to_full = spent * (100.0 - top) / top
        end = datetime.fromisoformat(out["finish_at"]) if out.get("finish_at") else resets
        early = end - (now + to_full)
        if early.total_seconds() > 0:
            runout = (" At this pace it runs out around %s local time, %s before %s, and from then on "
                      "every session runs on Opus." % (local_time(now + to_full), pace.span(early),
                                                       "the user's early deadline" if out.get("finish_at") else "the reset"))
    source = "" if top_fresh else " (read from Token Counter's week meters, may be a few hours old, so if anything low)"
    if first:
        tell = ("Once in this session, which is now: end your reply with one short line telling the user the "
                "Mythos/Fable bar is ahead of pace and that, if the rest of this session is routine, they could "
                "switch it to Opus in the model picker. Never switch the model yourself.")
    else:
        tell = ("You already told the user about this in this session: don't repeat it. "
                "Never switch the model yourself.")
    return (
        "[model-routing top-tier pace] Weekly top-tier (Fable/Mythos) bar %.0f%%%s vs its even-burn line %.0f%% "
        "(%.0f pts ahead).%s The user asked (2026-12-08) that the top-tier quota last until %s instead of running out mid-week. If this session "
        "runs on a top-tier model, cut its own burn: almost all top-tier spend is the main session's own context "
        "being re-read and re-cached every turn. Hand file sweeps, long documents and logs, web research and "
        "mechanical implementation to Opus subagents (model \"opus\") and keep only their conclusions; read "
        "slices of files rather than whole large ones; don't pull big tool outputs into this context; keep replies "
        "tight. %s"
        % (top, source, out["line"], top - out["line"], runout,
           "their early deadline (they are away after it)" if out.get("finish_at") else "the reset", tell))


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


def proactive_message(out, top):
    """The per-turn push while the weekly bar is behind the line."""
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
    return (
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
           "" if proj is None else ", heading for about %.0f%% %s" % (
               proj, "by the user's early deadline" if out.get("finish_at") else "at the reset"),
           out["resets_in"] if not out.get("finish_at") else
           "%s, but the user set an early deadline %s away (%s local): they are away after it, "
           "so the line reaches 100%% there" % (
               out["resets_in"], out["finish_in"],
               datetime.fromisoformat(out["finish_at"]).astimezone().strftime("%a %H:%M")), out["fanout"]["opus"], top_note, extra))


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
    top_fresh = False
    for _, weekly, resets, _, _ in found:
        fresh = next((t for age, _, their_resets, _, t in found
                      if t is not None and age <= TOP_MAX_AGE
                      and abs((their_resets - resets).total_seconds()) < 3600), None)
        metered = meters_top(pace, resets)
        # The bar only rises within a week, so the higher of two same-week readings is the newer one.
        top = fresh if metered is None or (fresh is not None and fresh >= metered) else metered
        top_fresh = fresh is not None and top == fresh
        try:
            out = pace.check(weekly, top, resets, margin=MARGIN, session=session)
        except ValueError:  # this reading is from a week that has already reset
            continue
        if fresh is None and top is not None and out["verdict"] in GRANTS_TOP:
            # Only the possibly old meters reading says the bar is behind: never let it grant top-tier agents.
            top = None
            out = pace.check(weekly, None, resets, margin=MARGIN, session=session)
        break
    if out is None:
        return

    model = main_model(data.get("transcript_path"))
    top_ahead = (top is not None and top < 100.0 and top - out["line"] > MARGIN
                 # Only a main session known to be top-tier: on a first turn the model isn't known yet.
                 and any(t in model for t in TOP_TIER)
                 # Too early in the week for the pace to mean much (pace.py's projection guard).
                 and out["elapsed_percent"] >= 5.0
                 # Hold back while the weekly bar is ahead or the 5-hour window is nearly full: those
                 # verdicts say fewer agents, and this note says hand work to Opus.
                 and out["bars"][0]["delta"] <= MARGIN
                 and not (session is not None and session >= 85))
    if not out["proactive"]:
        clear_proactive_stamp(pace, data.get("session_id"))
        if not top_ahead:
            return
    else:
        # Only the weekly-behind push stands in for a pace check. A top-tier-only note writes no stamp, so
        # the gate still makes the model run pace.py (with a fresh top-tier reading) before it spawns.
        pace.write_stamp(out, data.get("session_id"))
    parts = []
    if out["proactive"]:
        parts.append(proactive_message(out, top))
    if top_ahead:
        parts.append(top_message(pace, out, top, resets, top_fresh, first_warning(pace, data.get("session_id"))))
    msg = " ".join(parts)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": msg}},
                     ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
