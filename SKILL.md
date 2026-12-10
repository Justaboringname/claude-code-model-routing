---
name: model-routing
description: Split Claude Code work between a top-tier main session (Mythos / Fable) and Opus subagents, and pace it against the plan's weekly usage bars. Use before spawning subagents or a workflow on any multi-step task, and when the user asks about model split, quota pacing, 模型分工 or 额度配速.
---

# Model routing: top-tier main session, Opus workers

_Last updated: 2026-12-10_

## Why two tiers

On a Claude subscription the top-tier models (Mythos 5.2, Fable 5.2) drain the plan far faster than Opus 5.5:

- List price is 2× Opus for input, output and cache writes ($8 / $40 against $4 / $20 per million tokens). Cache reads cost the same ($0.20).
- Each list-price dollar of top-tier usage takes about 2.5× as much of the plan's bars as a dollar of Opus.
- Together that is about 4× per token for a typical cache-heavy Claude Code session, and 5× at most.
- Top-tier models can use at most half of the weekly allowance. A week spent only on the top tier leaves the other half unused.

The 2.5× and 4× figures were measured on one account in November 2026. Treat them as estimates.

So the top-tier model does the part only it does well, and Opus does the rest. There is no third tier: Sonnet and Haiku save little against the plan's bars and cost quality.

## The split

| Who | Model | Does |
|---|---|---|
| Main session | whatever top-tier model the user picked | decomposes the task, decides the approach, accepts or rejects results, talks to the user |
| Subagents and workflow agents | Opus 5.5 | everything else: reading, searching, web fetching, writing code, debugging, review, drafting |

Rules:

0. **Spawn only when the task needs it.** A subagent starts from nothing, re-reads its brief and hands back a summary, so it costs more than the work it does. Spawn for work that is large (a sweep over many files, long documents or logs, a research pass over many pages) or that splits into independent pieces worth running in parallel. Do everything else in the main session: a lookup in a known file, a handful of tool calls, a check you could run inline. Never spawn only to re-confirm work already done. The split below says which model a spawn runs on; it is not a reason to spawn.
   **Exception: weekly quota behind the line (`ROOM_OPUS`, or an `also: … proactively` line on another verdict).** That gap expires at the reset, so the default flips to "delegate to Opus whenever it helps": sweeps over several files, logs or long documents and research across several pages go to Opus subagents (in parallel when independent), non-trivial changes, diagnoses and analyses get one independent Opus review or verification before they are called done, and independent sub-tasks run as parallel Opus agents. Chat, one-line fixes and single lookups still stay in the main session: no spawning just to burn quota. The `pace-nudge.py` hook says so at the top of every turn while it holds.
1. **Name the model on every spawn.** `Agent` calls take `model: "opus"`. Workflow `agent()` calls take `{ model: 'opus' }`. A spawn with no model inherits the main session's model.
2. **The main session reads little.** Every main-session turn re-reads its whole context at top-tier rates. Hand large file sweeps, long documents, logs and many web pages to an Opus subagent and keep the conclusion. A single known file or a short page is cheaper to read here than to delegate.
3. **Opus first, top tier second.** Give the work to Opus. If the result fails acceptance (tests fail, the agent says it is unsure, a spot check finds a mistake), redo that piece in the main session or with a top-tier subagent.
4. **Top-tier subagents are the exception.** Use one only when the user names it, or when the pace check below says there is room. Say so in one line before spawning.
5. If the main session is already on Opus, everything runs on Opus and only the pace check applies.
6. **The user's word wins.** If the user names a model for the subagents, or says subagents should follow the model picker, do that for the session and keep only the pace check.

## Pace check

Run it before the first spawn of a task, and again before each further fan-out of three or more agents.

1. Read the plan's usage: the weekly all-models bar, the weekly top-tier bar (labelled Fable), and when they reset. In the Claude desktop app, call `mcp__ccd_session_mgmt__get_usage`. Elsewhere, use whatever usage tool the session has, or ask the user for the numbers from `/usage`.
2. Run the script with those numbers:

   ```bash
   python3 ~/.claude/skills/model-routing/scripts/pace.py --weekly 5 --top 9 --resets-at 2026-11-25T05:00:00Z
   ```

   On a plan with a 5-hour window, add `--session <percent> --session-resets-at <time>`.
3. Follow the verdict.

The aim is to use the whole quota and run out about half an hour before it resets: unused quota expires, and running out early locks the work. The script compares each bar with the even-burn line, which rises steadily to 100% at the reset minus `--finish-before` (default 0.5 hours). A bar more than 2 points off the line changes the verdict (`--margin` adjusts this). Usage is read in whole percents and one point is about 1.7 hours of a week, so the margin is what sets the real precision, not the half hour.

**Early deadline.** When the user is away for the tail of the week (a flight, a trip), move the point where the line reaches 100%:

```bash
python3 ~/.claude/skills/model-routing/scripts/pace.py --set-finish-at 2026-11-22T15:00:00-05:00
```

It is saved in `finish_at.json` next to `scripts/` and applies to every check, the two hooks included, while it lies inside the current window and has not passed. After that it is ignored (the line goes back to the reset), so it needs no cleanup; `--clear-finish-at` removes it sooner, and `--finish-at <ISO|none>` overrides it for one run. Projections and the "less than a day left" test use the deadline too.

| Verdict | Meaning | What to do |
|---|---|---|
| `HOLD` | On pace | Default split |
| `ROOM_TOP` | Top-tier bar is behind the line | Hard subtasks (review, stubborn bugs, final synthesis) may go to top-tier subagents |
| `ROOM_OPUS` | Weekly bar is behind the line (top-tier on pace or unknown) | Delegate proactively to Opus (rule 0's exception); no top-tier subagents |
| `USE_IT` | Less than a day to reset with top-tier quota left | Escalate freely; unused quota expires |
| `BACK_OFF_TOP` | Top-tier bar is ahead of the line | Main session delegates more and keeps its context small; no top-tier subagents |
| `BACK_OFF_ALL` | Weekly bar is ahead of the line | Fewer agents, lower effort on mechanical stages, no top-tier subagents |
| `SESSION_FULL` | 5-hour window at 85% or more | Finish the current step; hold new fan-outs until it resets |
| `MINIMUM` | Weekly bar at 90% or more and ahead of the line | Only what was asked, no extra fan-out |
| `SWITCH_MAIN` | Top-tier bar at 90% or more and ahead of the line | Suggest the user switch the main session to Opus |

When the weekly bar is behind the line under `ROOM_TOP`, `USE_IT`, `BACK_OFF_TOP` or `SWITCH_MAIN`, the script adds an `also:` line: the Opus side of `ROOM_OPUS` applies on top of that verdict.

Report the verdict to the user in one short line when it is anything other than `HOLD`.

## Enforcement hook

`scripts/pace-gate.py` is a `PreToolUse` hook that makes the pace check happen instead of relying on memory. Register it in `~/.claude/settings.json`:

```json
{ "matcher": "Agent|Task|Workflow",
  "hooks": [{ "type": "command", "command": "~/.claude/skills/model-routing/scripts/pace-gate.py", "timeout": 5 }] }
```

- Each `pace.py` run inside Claude Code writes a stamp for the session (`~/.cache/claude-model-routing/<session>.json`). Runs with `--now` don't.
- A main-session `Agent` or `Workflow` call with no stamp from the last 30 minutes is denied. The reason spells out the steps: read usage, run `pace.py`, retry the same call.
- With a fresh stamp the call goes through and the verdict and agent cap are added to context. When the main session is top-tier, a reminder to name `opus` is added too. The hook only checks that a pace check ran. It doesn't block a spawn with no `model`.
- The pass path sets no permission decision, so normal permission prompts still apply.
- These pass silently: calls made inside subagents and workflow agents, and the `web-fetch`, `claude-code-guide` and `statusline-setup` agent types.
- Any error in the hook lets the call through.

## Per-turn nudge

The gate only fires once the model has already reached for `Agent`, so on its own it can hold spawning back but never push for it. `scripts/pace-nudge.py` is a `UserPromptSubmit` hook that does the pushing:

```json
{ "matcher": "",
  "hooks": [{ "type": "command", "command": "~/.claude/skills/model-routing/scripts/pace-nudge.py", "timeout": 5 }] }
```

- It reads the freshest usage it can find: `last_usage.json`, which `pace.py` runs inside Claude Code (without `--now`) write next to the stamps, and the files in `MODEL_ROUTING_USAGE_FILES` (default: the Claude Code Token Counter app's `claude_quota.json`, which refreshes every minute and has the weekly bar but not the top-tier one). Each source is parsed on its own; readings older than 45 minutes or more than 5 minutes in the future are ignored, and a top-tier number from those sources counts only if it is that fresh and from the same week (the top-tier bar only rises, so an old reading would wrongly allow top-tier agents).
- While the weekly bar is more than the margin behind the line (and no fresh 5-hour reading is at 85% or more), it adds the `ROOM_OPUS` instructions, the agent cap and, under another verdict, that verdict's own action (top-tier allowance under `ROOM_TOP` / `USE_IT`, the switch suggestion under `SWITCH_MAIN`) to the turn, and writes the session's pace stamp, so the gate lets the spawn through without another check.
- It reads the top-tier bar from Token Counter's `week_meters.json` too (`MODEL_ROUTING_METERS_FILES`), using only the entry keyed by the current week's start and assuming the top tier is 50% of the weekly allowance. That file changes only when its numbers do, so it may be hours old and read low. It is used only to spot a bar that is ahead, never to grant top-tier agents on its own: if it alone would give `ROOM_TOP` or `USE_IT`, the top-tier bar counts as unknown.
- While the top-tier bar is more than the margin ahead of its line (and below 100%), the main session is known to run on a top-tier model, the week is at least 5% gone, the weekly bar isn't ahead and the 5-hour window is below 85%, it adds a second note: almost all top-tier spend is the main session's own context, so hand sweeps, long documents, research and mechanical implementation to Opus, read slices instead of whole files, keep big tool output out of the context. It says when the bar runs out at this pace. The first time in a session it asks the model to tell the user, in one line, that routine work could move to Opus in the model picker; later turns say not to repeat it (`<session>.top-warned.json`). It never switches the model. This note alone writes no pace stamp, so the gate still asks for a `pace.py` run before a spawn.
- Otherwise it prints nothing, removes a leftover proactive stamp for the session, and rule 0's need-only default applies. It fails open.

## How many agents

The script's last line sizes the next fan-out:

```text
agents:  up to 7 Opus and 0 top-tier per fan-out (room before back-off: weekly 3 pts, top-tier 0 pts)
```

- Treat both numbers as ceilings for one fan-out (one batch of `Agent` calls, or one workflow), never as targets. Start only the agents the task needs, which is often none (rule 0). Room to spare alone is not a reason to spawn; under `ROOM_OPUS`, though, the bar for "the task needs it" drops to "it helps" (rule 0's exception).
- Room is how far a bar is from the point where the verdict turns to back-off: the even-burn line plus the margin, and never past 100%. With the default margin of 2, a bar exactly on the line leaves room for about 5 Opus agents. One fan-out may spend a quarter of it (`--share`).
- The count assumes one Opus subagent costs about 0.1 points of the weekly bar and one top-tier subagent about 1 point of the top-tier bar. These are rough estimates from one Ultra account; set `--agent-cost` and `--top-agent-cost` when your agents are heavier or lighter. `--max-agents` (default 10) caps the result.
- Top-tier agents are only offered under `ROOM_TOP` and `USE_IT`. `SESSION_FULL` gives 0, `MINIMUM` gives 1, `BACK_OFF_ALL` gives at most 3.
- Run the script again before each further fan-out: the bars have moved.

## When usage can't be read

Use the default split and skip the escalations: main session on the top-tier model, every subagent on Opus, no top-tier subagents. Run `pace.py --no-usage`: it prints that verdict (`NO_DATA`, up to 5 Opus agents per fan-out) and satisfies the hook.
