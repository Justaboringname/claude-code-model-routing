#!/usr/bin/env python3
"""PreToolUse hook (Agent | Task | Workflow): make the model-routing pace check run before subagents spawn.

Last updated: 2026-11-24. Part of the model-routing skill; pace.py (and the pace-nudge.py prompt hook, while
the weekly bar is behind the line) writes the stamp read here, keyed by session, under ~/.cache/claude-model-routing/.
Register in ~/.claude/settings.json: hooks.PreToolUse, matcher "Agent|Task|Workflow", timeout 5.

- Main-session spawn and no pace check in this session within FRESH_SECONDS -> deny, with the exact steps.
- Fresh check -> pass and remind the verdict and agent cap. No permissionDecision is set on this path, so
  the normal permission flow still applies.
- Calls made inside subagents / workflow agents, and agent types that stand in for a single tool, pass silently.
- Any error -> exit 0 with no output (fail open).
"""
import json
import os
import sys
import time

FRESH_SECONDS = 30 * 60
STATE_DIR = os.environ.get("MODEL_ROUTING_STATE_DIR") or os.path.expanduser("~/.cache/claude-model-routing")
EXEMPT_TYPES = {"web-fetch", "claude-code-guide", "statusline-setup"}
TOP_TIER = ("mythos", "fable")
PACE = "python3 ~/.claude/skills/model-routing/scripts/pace.py"


def emit(fields):
    print(json.dumps({"hookSpecificOutput": dict(hookEventName="PreToolUse", **fields)}, ensure_ascii=False))


def main_model(transcript_path):
    """Model of the main session's latest reply, read from the transcript tail."""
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


def prune():
    """Drop stamps older than three days."""
    try:
        cutoff = time.time() - 3 * 86400
        for name in os.listdir(STATE_DIR):
            path = os.path.join(STATE_DIR, name)
            if name.endswith(".json") and os.path.getmtime(path) < cutoff:
                os.remove(path)
    except OSError:
        pass


def main():
    data = json.load(sys.stdin)
    transcript = data.get("transcript_path") or ""
    if data.get("agent_id") or "/subagents/" in transcript:
        return
    tool_input = data.get("tool_input") or {}
    if data.get("tool_name") in ("Agent", "Task") and tool_input.get("subagent_type") in EXEMPT_TYPES:
        return

    session = data.get("session_id") or ""
    stamp = None
    if session and session.replace("-", "").isalnum():
        try:
            with open(os.path.join(STATE_DIR, session + ".json")) as fh:
                stamp = json.load(fh)
        except (OSError, ValueError):
            stamp = None
    age = time.time() - float(stamp["at"]) if stamp and "at" in stamp else None

    if age is None or age > FRESH_SECONDS:
        last = "none in this session" if age is None else "%d min ago (%s)" % (age // 60, stamp.get("verdict"))
        emit({"permissionDecision": "deny", "permissionDecisionReason": (
            "[model-routing pace gate] First ask whether this needs a subagent at all: if a lookup in a known file "
            "or a few tool calls would do, do that in the main session and skip both the spawn and the check "
            "(unless the verdict turns out ROOM_OPUS or prints \"also: ... delegate to Opus proactively\": then sweeps, "
            "multi-page research, independent reviews and parallel pieces should go to Opus subagents). "
            "Otherwise run the pace check before spawning (last check: %s). "
            "1) Load and call the usage tool: ToolSearch query \"select:mcp__ccd_session_mgmt__get_usage\", then call it "
            "(weekly all-models %%, weekly top-tier/Fable %%, their reset time, the 5-hour %% and reset if shown). "
            "2) Run: %s --weekly <W> --top <T> --resets-at <ISO> [--session <S> --session-resets-at <ISO>] "
            "3) Follow the verdict and the agent cap it prints (rules: ~/.claude/skills/model-routing/SKILL.md), "
            "then retry this same call. With no usage tool, ask the user for the numbers from /usage; in an unattended "
            "run, or if they can't give them, run %s --no-usage instead, then retry. "
            "Mention the verdict to the user in one line only if it is not HOLD."
            % (last, PACE, PACE))})
    else:
        fan = stamp.get("fanout") or {}
        why = ("weekly quota is behind the line and expires at the reset: delegating real work to Opus is wanted; "
               "still no spawning just to burn" if stamp.get("proactive")
               else "a ceiling, not a target: start only the agents the task needs")
        note = ("[model-routing] pace check %d min ago: %s; this fan-out up to %s Opus / %s top-tier subagents "
                "(%s)." % (age // 60, stamp.get("verdict"), fan.get("opus", "?"), fan.get("top_tier", "?"), why))
        model = main_model(transcript)
        if any(tier in model for tier in TOP_TIER):
            note += (" Main session is %s: give each spawn model \"opus\" (workflow agent(): {model: 'opus'}) "
                     "unless the user said subagents should follow the model picker." % model)
        note += (" The per-turn nudge refreshes this check every turn." if stamp.get("proactive")
                 else " Re-run pace.py before another fan-out of 3+ agents.")
        emit({"additionalContext": note})
    prune()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
