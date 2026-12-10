#!/usr/bin/env python3
"""Pace check for a Claude plan's usage bars.

Compares each bar against the even-burn line, which rises steadily to 100% half
an hour before the reset (--finish-before), and prints one verdict that says
whether to keep the default model split, back off, or escalate. The aim is to
use the whole quota and run out just before it resets.

    pace.py --weekly 5 --top 9 --resets-at 2026-11-25T05:00:00Z
    pace.py --weekly 40 --top 62 --resets-at 2026-11-25T05:00:00Z \
            --session 85 --session-resets-at 2026-11-20T19:00:00Z

It also prints how many subagents the next fan-out may start, sized from the
room left before a bar would cross its back-off threshold.

    pace.py --no-usage      # usage can't be read: default split, verdict NO_DATA

Inside Claude Code each run (except with --now) records a stamp that the
pace-gate.py hook next to this script checks before Agent / Workflow calls.
Each such run also caches its numbers (last_usage.json) for pace-nudge.py,
the per-prompt hook that flips to proactive Opus delegation while the weekly
bar is behind the line (verdict ROOM_OPUS, or "proactive" on other verdicts).

An early deadline (the user is away for the tail of the week) moves the point
where the line reaches 100%:

    pace.py --set-finish-at 2026-11-22T15:00:00-05:00   # saved in finish_at.json
    pace.py --clear-finish-at

It applies to every check (this script and the hooks) while it lies inside the
current window and has not passed yet; after that it is ignored, so it needs
no cleanup.

Standard library only. Python 3.8+. Last updated: 2026-12-10.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone


def parse_time(text):
    text = text.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Python < 3.11 only accepts 0, 3 or 6 fractional digits.
    if "." in text:
        head, rest = text.split(".", 1)
        digits = ""
        while rest and rest[0].isdigit():
            digits, rest = digits + rest[0], rest[1:]
        text = "%s.%s%s" % (head, (digits + "000000")[:6], rest)
    when = datetime.fromisoformat(text)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when


def percent(text):
    value = float(text)
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("percent must be between 0 and 100")
    return value


def span(delta):
    seconds = max(0, int(delta.total_seconds()))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    if days:
        return "%dd %dh" % (days, hours)
    return "%dh %dm" % (hours, rest // 60)


VERDICTS = {
    "SWITCH_MAIN": "Top-tier bar is nearly spent. Suggest the user switch the main "
                   "session to Opus. No top-tier subagents.",
    "MINIMUM": "Weekly bar is nearly spent. Do only what was asked; no fan-out "
               "beyond what the task cannot do without.",
    "SESSION_FULL": "Session window is nearly full. Finish the current step and "
                    "hold new fan-outs until it resets.",
    "BACK_OFF_ALL": "The whole week is burning ahead of the line. Fewer agents, "
                    "lower effort on mechanical stages, no top-tier subagents.",
    "BACK_OFF_TOP": "Top-tier is burning ahead of the line. Main session delegates "
                    "more to Opus and keeps its context small. No top-tier subagents.",
    "USE_IT": "Top-tier quota will expire unused. Escalate freely: top-tier "
              "subagents are fine for anything that benefits. Say so in one line.",
    "ROOM_TOP": "Top-tier is behind the line. Hard subtasks (review, stubborn "
                "bugs, final synthesis) may go to top-tier subagents. Say so in "
                "one line first.",
    "ROOM_OPUS": "The weekly bar is behind the line and the gap expires at the "
                 "reset. Delegate proactively to Opus subagents: sweeps over "
                 "several files, logs or long docs, multi-page research, an "
                 "independent review or verification before calling non-trivial "
                 "work done, and independent pieces in parallel. Still no "
                 "spawning for chat, one-line fixes or single lookups. No "
                 "top-tier subagents.",
    "HOLD": "On pace. Default split: main on the top-tier model, subagents on Opus.",
    "NO_DATA": "Usage unknown. Default split: main on the top-tier model, every "
               "subagent on Opus, no top-tier subagents.",
}

# Agents per fan-out when usage can't be read: a cautious middle, not a measurement.
NO_DATA_AGENTS = 5


def state_dir():
    return os.environ.get("MODEL_ROUTING_STATE_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "claude-model-routing")


def finish_file():
    """Where the user-set early deadline lives. Not in state_dir(): pace-gate.py prunes that."""
    return os.environ.get("MODEL_ROUTING_FINISH_AT_FILE") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "finish_at.json")


def saved_finish_at():
    """The saved early deadline as an aware datetime, or None."""
    try:
        with open(finish_file()) as fh:
            return parse_time(json.load(fh)["finish_at"])
    except Exception:
        return None


def _write_json(name, payload):
    folder = state_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path + ".tmp", "w") as fh:
        json.dump(payload, fh)
    os.replace(path + ".tmp", path)


def write_stamp(out, session=None):
    """Record this check for the pace-gate hook, keyed by the Claude Code session.

    `session` defaults to CLAUDE_CODE_SESSION_ID, so it only runs inside Claude
    Code. The hook lets Agent / Workflow calls through while a stamp is fresh.
    Failures are ignored: the check itself already printed.
    """
    session = session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session or not session.replace("-", "").isalnum():
        return
    try:
        _write_json(session + ".json", {
            "at": time.time(), "verdict": out["verdict"], "fanout": out["fanout"],
            "proactive": bool(out.get("proactive"))})
    except OSError:
        pass


def write_usage_cache(weekly, top, resets, session=None):
    """Cache the numbers this run was given, for pace-nudge.py. Failures are ignored.

    Like the stamp, only inside Claude Code: a run typed in a terminal (say, the README example)
    must not stand in for the real bars.
    """
    if not os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return
    try:
        _write_json("last_usage.json", {
            "at": time.time(), "weekly": weekly, "top": top,
            "resets_at": resets.isoformat(), "session": session})
    except OSError:
        pass


def decide(weekly, top, line, remaining_days, margin, session=None):
    """`line` is the percent the even-burn target says should be used by now.

    The 90% walls fire only for a bar that is also ahead of the line: on pace,
    every bar passes 90% late in the week, and that is the plan. `top` may be
    None (top-tier bar unknown): its checks are skipped and no top-tier
    escalation is offered.
    """
    known = top is not None
    if known and top >= 90 and top - line > margin:
        return "SWITCH_MAIN"
    if weekly >= 90 and weekly - line > margin:
        return "MINIMUM"
    if session is not None and session >= 85:
        return "SESSION_FULL"
    if weekly - line > margin:
        return "BACK_OFF_ALL"
    if known and top - line > margin:
        return "BACK_OFF_TOP"
    if known and remaining_days <= 1.0 and top < 70:
        return "USE_IT"
    if known and line - top > margin:
        return "ROOM_TOP"
    if line - weekly > margin:
        return "ROOM_OPUS"
    return "HOLD"


# Verdicts under which a weekly bar behind the line still means "delegate to
# Opus proactively". The others either already say so (ROOM_OPUS) or say to
# hold back for a reason the weekly gap doesn't override.
PROACTIVE_OK = ("ROOM_OPUS", "ROOM_TOP", "USE_IT", "BACK_OFF_TOP", "SWITCH_MAIN")


def fanout(verdict, weekly, top, line, margin, share, cost, top_cost, cap):
    """Subagents one fan-out may start, as (opus, top_tier, room_weekly, room_top).

    Room is the distance from a bar to the point where the verdict would turn
    to back-off (line + margin, never past 100). One fan-out may spend `share`
    of that room. `cost` is weekly-bar points per Opus agent and `top_cost` is
    top-tier-bar points per top-tier agent; both are rough per-account
    estimates. A top-tier agent also draws the weekly bar at half its
    top-tier-bar cost, because the top-tier bar spans half the allowance.
    """
    ceiling = min(line + margin, 100.0)
    room_w = max(0.0, ceiling - weekly)
    room_t = 0.0 if top is None else max(
        0.0, (100.0 if verdict == "USE_IT" else ceiling) - top)
    if verdict == "SESSION_FULL":
        return 0, 0, room_w, room_t
    if verdict == "MINIMUM":
        return min(1, cap), 0, room_w, room_t
    opus = int(room_w * share / cost)
    if verdict == "BACK_OFF_ALL":
        opus = min(opus, 3)
    opus = max(1 if verdict != "BACK_OFF_ALL" else 2, min(opus, cap))
    top_n = 0
    if verdict in ("ROOM_TOP", "USE_IT"):
        top_n = min(int(room_t * share / top_cost),
                    int(room_w * share / (top_cost * 0.5)), cap)
    return min(opus, cap), max(0, top_n), room_w, room_t


def check(weekly, top, resets, now=None, window_days=7.0, finish_before=0.5,
          margin=2.0, session=None, share=0.25, agent_cost=0.1,
          top_agent_cost=1.0, max_agents=10, finish_at=None):
    """The pace check as a dict. Shared by main() and pace-nudge.py.

    `top` may be None when the top-tier bar is unknown. Raises ValueError when
    `resets` is not within the next window or the window is shorter than
    `finish_before`.

    `finish_at` is an early deadline: the line reaches 100% there instead of at
    the reset. None reads the saved one (finish_at.json); False means none. It
    counts only while it is inside this window and still ahead of `now`.
    """
    now = now or datetime.now(timezone.utc)
    window = timedelta(days=window_days)
    left = resets - now
    if left > window or left.total_seconds() < 0:
        raise ValueError("--resets-at must be within the next %g days" % window_days)
    target = window - timedelta(hours=finish_before)
    if target.total_seconds() <= 0:
        raise ValueError("--finish-before must be shorter than the window")
    elapsed = 1.0 - left / window
    if finish_at is None:
        finish_at = saved_finish_at()
    deadline = None
    # A deadline inside the last finish_before hours would only move the 100% point later: ignore it.
    if finish_at and resets - window < finish_at < resets - timedelta(hours=finish_before) \
            and finish_at > now:
        deadline = finish_at
        target = deadline - (resets - window)
    # The even-burn line reaches 100% finish_before hours ahead of the reset,
    # or at the early deadline when one is set.
    line = min(100.0, 100.0 * (window - left) / target)
    # Time left to burn in: up to the early deadline when there is one.
    burn_left = (deadline - now) if deadline else left

    def row(name, used):
        # Where the bar ends up at the reset, or at the early deadline, at this rate.
        projected = ((used * (target / (window - left)) if deadline else used / elapsed)
                     if elapsed >= 0.05 else None)
        return {"bar": name, "used": used, "line": round(line, 1),
                "delta": round(used - line, 1) + 0.0,  # + 0.0 turns -0.0 into 0.0
                "projected": None if projected is None else round(projected, 1)}

    rows = [row("weekly", weekly)]
    if top is not None:
        rows.append(row("top-tier", top))
    verdict = decide(weekly, top, line, burn_left / timedelta(days=1), margin, session)
    opus_n, top_n, room_w, room_t = fanout(
        verdict, weekly, top, line, margin, share, agent_cost, top_agent_cost,
        max_agents)
    behind = line - weekly
    out = {"elapsed_percent": round(100.0 * elapsed, 1), "resets_in": span(left),
           "line": round(line, 1), "bars": rows, "verdict": verdict,
           "finish_at": deadline.isoformat() if deadline else None,
           "finish_in": span(burn_left) if deadline else None,
           "action": VERDICTS[verdict],
           # A nearly full 5-hour window blocks the push whatever the verdict says.
           "proactive": (behind > margin and verdict in PROACTIVE_OK
                         and not (session is not None and session >= 85)),
           "weekly_behind": round(behind, 1) + 0.0,
           "fanout": {"opus": opus_n, "top_tier": top_n,
                      "room_weekly": round(room_w, 1), "room_top": round(room_t, 1)}}
    if session is not None:
        out["session"] = {"used": session}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--weekly", type=percent,
                    help="weekly all-models bar, percent used")
    ap.add_argument("--top", "--fable", dest="top", type=percent,
                    help="weekly top-tier (Fable/Mythos) bar, percent used")
    ap.add_argument("--resets-at",
                    help="when the weekly bars reset, ISO 8601")
    ap.add_argument("--no-usage", action="store_true",
                    help="usage can't be read in this session: print the default split "
                         "(verdict NO_DATA) instead of a pace check")
    ap.add_argument("--session", type=percent,
                    help="5-hour session bar, percent used (plans that have one)")
    ap.add_argument("--session-resets-at", help="when the session bar resets")
    ap.add_argument("--window-days", type=float, default=7.0)
    ap.add_argument("--finish-before", type=float, default=0.5,
                    help="hours before the reset at which the line reaches 100%% (default 0.5)")
    ap.add_argument("--margin", type=float, default=2.0,
                    help="points off the line before the verdict changes (default 2; usage "
                         "is read in whole percents, and one point is about 1.7 h of a week)")
    ap.add_argument("--max-agents", type=int, default=10,
                    help="hard cap on agents per fan-out (default 10)")
    ap.add_argument("--share", type=float, default=0.25,
                    help="fraction of the remaining room one fan-out may spend (default 0.25)")
    ap.add_argument("--agent-cost", type=float, default=0.1,
                    help="weekly-bar points one Opus subagent costs, estimate (default 0.1)")
    ap.add_argument("--top-agent-cost", type=float, default=1.0,
                    help="top-tier-bar points one top-tier subagent costs, estimate (default 1.0)")
    ap.add_argument("--finish-at",
                    help="early deadline for this run (ISO 8601): the line reaches 100%% there "
                         "instead of at the reset; 'none' ignores the saved one")
    ap.add_argument("--set-finish-at", metavar="ISO",
                    help="save an early deadline for every later check, then exit")
    ap.add_argument("--clear-finish-at", action="store_true",
                    help="remove the saved early deadline, then exit")
    ap.add_argument("--now", help="override the current time (ISO 8601), for testing")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.clear_finish_at:
        try:
            os.remove(finish_file())
        except OSError:
            pass
        print("early deadline cleared")
        return 0
    if args.set_finish_at:
        when = parse_time(args.set_finish_at)
        with open(finish_file(), "w") as fh:
            json.dump({"finish_at": when.isoformat(), "set_at": time.time()}, fh)
        print("early deadline saved: %s" % when.isoformat())
        return 0
    if args.no_usage:
        opus_n = min(NO_DATA_AGENTS, args.max_agents)
        out = {"verdict": "NO_DATA", "action": VERDICTS["NO_DATA"],
               "fanout": {"opus": opus_n, "top_tier": 0}}
        if not args.now:
            write_stamp(out)
        if args.json:
            json.dump(out, sys.stdout, indent=2)
            print()
        else:
            print("verdict: NO_DATA")
            print("action:  %s" % VERDICTS["NO_DATA"])
            print("agents:  up to %d Opus and 0 top-tier per fan-out (usage unknown)" % opus_n)
        return 0
    missing = [flag for flag, value in (("--weekly", args.weekly), ("--top", args.top),
                                        ("--resets-at", args.resets_at)) if value is None]
    if missing:
        ap.error("%s required (or pass --no-usage when usage can't be read)"
                 % ", ".join(missing))

    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    resets = parse_time(args.resets_at)
    finish_at = None
    if args.finish_at:
        finish_at = False if args.finish_at.lower() == "none" else parse_time(args.finish_at)
    try:
        out = check(args.weekly, args.top, resets, now, window_days=args.window_days,
                    finish_before=args.finish_before, margin=args.margin,
                    session=args.session, share=args.share, agent_cost=args.agent_cost,
                    top_agent_cost=args.top_agent_cost, max_agents=args.max_agents,
                    finish_at=finish_at)
    except ValueError as err:
        ap.error(str(err))
    rows, verdict = out["bars"], out["verdict"]
    opus_n, top_n = out["fanout"]["opus"], out["fanout"]["top_tier"]
    room_w, room_t = out["fanout"]["room_weekly"], out["fanout"]["room_top"]
    if args.session is not None and args.session_resets_at:
        out["session"]["resets_in"] = span(parse_time(args.session_resets_at) - now)
    if not args.now:
        write_stamp(out)
        write_usage_cache(args.weekly, args.top, resets, args.session)

    if args.json:
        json.dump(out, sys.stdout, indent=2)
        print()
        return 0

    print("window: %.1f%% elapsed, resets in %s" % (out["elapsed_percent"], out["resets_in"]))
    if out["finish_at"]:
        print("deadline: early, the line reaches 100%% in %s (%s); projections are for then"
              % (out["finish_in"], parse_time(out["finish_at"]).astimezone().strftime("%a %H:%M")))
    print("%-9s %5s %5s %6s %10s" % ("bar", "used", "line", "delta", "projected"))
    for r in rows:
        proj = "n/a" if r["projected"] is None else "%.0f%%" % r["projected"]
        print("%-9s %4.0f%% %4.0f%% %+6.0f %10s"
              % (r["bar"], r["used"], r["line"], r["delta"], proj))
    if args.session is not None:
        tail = ", resets in %s" % out["session"]["resets_in"] \
            if "resets_in" in out["session"] else ""
        print("session   %4.0f%%%s" % (args.session, tail))
    print("verdict: %s" % verdict)
    print("action:  %s" % VERDICTS[verdict])
    if out["proactive"] and verdict != "ROOM_OPUS":
        print("also:    weekly bar %.0f pts behind the line: delegate to Opus "
              "proactively, as under ROOM_OPUS" % out["weekly_behind"])
    print("agents:  up to %d Opus and %d top-tier per fan-out "
          "(room before back-off: weekly %.0f pts, top-tier %.0f pts)"
          % (opus_n, top_n, room_w, room_t))
    return 0


if __name__ == "__main__":
    sys.exit(main())
