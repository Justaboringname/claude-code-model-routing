<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img src="assets/hero-light.svg" width="100%" alt="model-routing, a Claude Code skill. The top-tier model decides. Opus does the work. The week stays on pace.">
</picture>

<br>

[![License: MIT](https://img.shields.io/badge/license-MIT-788c5d?style=flat-square)](LICENSE)
![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-788c5d?style=flat-square)
![Claude Code skill](https://img.shields.io/badge/Claude%20Code-skill-d97757?style=flat-square)

**English** · [简体中文](README.zh.md)

</div>

## Why

On a Claude subscription, Mythos 5.2 and Fable 5.2 use up the plan much faster than Opus 5.5.

| | Mythos / Fable 5.2 | Opus 5.5 | Ratio |
|:--|:-:|:-:|:-:|
| Input / output list price, per million tokens | $8 / $40 | $4 / $20 | 2× |
| Cache read list price | $0.20 | $0.20 | 1× |
| Plan usage taken per list-price dollar | | | about 2.5× |
| **Per token, in a cache-heavy Claude Code session** | | | **about 4×** |

The top-tier models can also use at most half of the weekly allowance. A week spent only on them leaves the other half unused.

So the top-tier model does the part only it does well, and Opus does everything else.

## The split

| | Model | Does |
|:--|:--|:--|
| **Main session** | Mythos or Fable | Breaks the task down, decides the approach, accepts or rejects results, talks to you |
| **Subagents and workflow agents** | Opus 5.5 | Reading, searching, web fetching, writing code, debugging, review, drafting |

- **Every spawn names its model.** A subagent with no model inherits the main session's.
- **The main session reads little.** Each of its turns re-reads the whole context at top-tier rates, so file sweeps, long documents and logs go to Opus.
- **Opus first, top tier second.** A piece is redone on the top tier only when the Opus result fails acceptance.
- **Two tiers, no third.** Sonnet and Haiku save little against the plan's bars and cost quality.

## The pace check

The goal is to use the whole quota and run out about half an hour before it resets. Unused quota expires, and running out early stops the work.

Before fanning out, the skill compares each usage bar with the even-burn line, which rises steadily from 0% at the start of the week to 100% half an hour before the reset.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/pace-dark.svg">
  <img src="assets/pace-light.svg" width="100%" alt="Chart of quota used against week elapsed. A dashed diagonal is the even-burn line with a band of two points either side. A top-tier bar at 70% halfway through the week is above the band, verdict BACK_OFF_TOP. A weekly bar at 49% is inside the band, on pace. A bar at 90% that is also ahead of the line stops spending.">
</picture>

A bar more than 2 points above the line means back off. More than 2 points below means there is room to escalate. Usage is read in whole percents, and one point is about 1.7 hours of a week, so 2 points is close to the finest control the readings allow. The script turns that into one verdict:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/terminal-dark.svg">
  <img src="assets/terminal-light.svg" width="100%" alt="Terminal output of pace.py for weekly 49% and top-tier 70% at mid-week: verdict BACK_OFF_TOP, up to 7 Opus and no top-tier subagents.">
</picture>

| Verdict | When | What Claude does |
|:--|:--|:--|
| `HOLD` | Both bars within the margin | Default split |
| `ROOM_TOP` | Top-tier bar behind the line | Hard subtasks may go to top-tier subagents |
| `ROOM_OPUS` | Weekly bar behind the line, top-tier on pace | Delegates proactively to Opus: sweeps, research, independent reviews, parallel pieces |
| `USE_IT` | Under a day to reset with top-tier quota left | Escalates freely; unused quota expires |
| `BACK_OFF_TOP` | Top-tier bar ahead of the line | Delegates more, no top-tier subagents |
| `BACK_OFF_ALL` | Weekly bar ahead of the line | Fewer agents, lower effort on mechanical stages |
| `SESSION_FULL` | 5-hour window at 85% or more | Holds new fan-outs until it resets |
| `MINIMUM` | Weekly bar at 90% or more and ahead of the line | Only what was asked |
| `SWITCH_MAIN` | Top-tier bar at 90% or more and ahead of the line | Suggests switching the main session to Opus |

If the weekly bar is behind the line under `ROOM_TOP`, `USE_IT`, `BACK_OFF_TOP` or `SWITCH_MAIN`, the script adds an `also:` line: the Opus side of `ROOM_OPUS` applies too.

## Install

```bash
git clone https://github.com/Justaboringname/claude-code-model-routing ~/.claude/skills/model-routing
```

Start a new Claude Code session. The skill loads when Claude judges that a task is about to spawn subagents, or when you ask about model split or quota pacing.

## Make the check automatic

Loading a skill is Claude's call, so a fan-out can still skip the pace check. The `pace-gate.py` hook makes the check a rule. Add this entry to `hooks.PreToolUse` in `~/.claude/settings.json`:

```json
{
  "matcher": "Agent|Task|Workflow",
  "hooks": [
    { "type": "command", "command": "~/.claude/skills/model-routing/scripts/pace-gate.py", "timeout": 5 }
  ]
}
```

- **No check in the last 30 minutes:** the hook blocks the main session's `Agent` or `Workflow` call and tells Claude what to do: read the usage bars, run `pace.py`, then retry the same call. Claude Code shows this as a `PreToolUse:Agent hook error`. That means the hook is working.
- **After a check:** calls go through, and the verdict and agent cap are added to Claude's context.
- **Reading usage:** in the desktop app, Claude reads the bars with its usage tool. Elsewhere it asks you for the numbers from `/usage`. In an unattended run it uses `pace.py --no-usage`, which prints the default split.
- **What it leaves alone:**
  - It doesn't check that a spawn names a model, and it doesn't count agents.
  - It never approves a call, so permission prompts work as before.
  - Calls from inside subagents pass, as do the `web-fetch`, `claude-code-guide` and `statusline-setup` agents.
  - If the hook itself fails, the call goes through.

Each `pace.py` run inside Claude Code leaves a small stamp in `~/.cache/claude-model-routing/`, one per session. The hook reads that stamp. Runs with `--now` leave none.

## Push when quota would expire

The gate only runs once Claude has already decided to spawn, so it can hold spawning back but never ask for more. If the weekly bar falls behind the line, the gap expires at the reset and nothing tells Claude to use it. The `pace-nudge.py` hook does that. Add it to `hooks.UserPromptSubmit`:

```json
{
  "matcher": "",
  "hooks": [
    { "type": "command", "command": "~/.claude/skills/model-routing/scripts/pace-nudge.py", "timeout": 5 }
  ]
}
```

- **Where the numbers come from:** the last `pace.py` run inside Claude Code (it caches its inputs in `last_usage.json`), and any JSON file in `MODEL_ROUTING_USAGE_FILES` with the shape `{"weekly": {"usedPct", "resetsAt"}, "fetchedAt"}`. The default is the cache of [Claude Code Token Counter](https://github.com/Justaboringname/claude-code-codex-token-counter), which refreshes every minute. Readings older than 45 minutes are ignored, and so is everything while a fresh 5-hour reading is at 85% or more.
- **Weekly bar behind the line:** every prompt gets a short note that flips the default from "spawn only if needed" to "delegate to Opus whenever it helps": sweeps and multi-page research go to Opus subagents, non-trivial work gets one independent Opus review before it is called done, and independent pieces run in parallel. Chat, one-line fixes and single lookups still stay in the main session. The note also counts as the pace check, so the gate lets the spawn through.
- **Otherwise,** or with no fresh numbers, it prints nothing.

## Leaving before the reset

If you will be away for the end of the week, the quota you want to use has to be spent before you go, not before the reset. Set an early deadline and the even-burn line reaches 100% there instead:

```bash
python3 ~/.claude/skills/model-routing/scripts/pace.py --set-finish-at 2026-11-22T15:00:00-05:00
```

It is saved in `finish_at.json` in the skill folder and applies to every check, both hooks included, while it lies inside the current week and has not passed. After that it is ignored and the line goes back to the reset, so there is nothing to clean up. Projections are for the deadline too.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/deadline-dark.svg">
  <img src="assets/deadline-light.svg" width="100%" alt="Chart of quota used against week elapsed with an early deadline. The dashed even-burn line reaches 100% when you leave, about two thirds into the week, instead of at the reset, and the days after that are shaded as away. A weekly bar at 35% is on pace for the reset but 19 points behind the early line: verdict ROOM_OPUS while the top-tier bar is on pace or unknown.">
</picture>

## Run the script yourself

```bash
python3 ~/.claude/skills/model-routing/scripts/pace.py --weekly 49 --top 70 --resets-at 2026-11-25T05:00:00Z
```

`--weekly` is the all-models bar from `/usage` and `--top` is the Fable bar.

The last line of the output says how many subagents the next fan-out may start, sized from the room left before a bar would cross its back-off threshold:

```text
agents:  up to 7 Opus and 0 top-tier per fan-out (room before back-off: weekly 3 pts, top-tier 0 pts)
```

| Option | Use |
|:--|:--|
| `--no-usage` | Usage can't be read: prints the default split (verdict `NO_DATA`, up to 5 Opus agents) |
| `--session`, `--session-resets-at` | Plans with a 5-hour window |
| `--margin` | Points off the line before the verdict changes (default 2) |
| `--finish-before` | Hours before the reset at which the line reaches 100% (default 0.5) |
| `--finish-at` | Early deadline for one run (ISO 8601); `none` ignores the saved one |
| `--set-finish-at`, `--clear-finish-at` | Save or remove the early deadline used by every later check |
| `--max-agents`, `--share` | Cap on agents per fan-out (default 10) and the fraction of the remaining room one fan-out may spend (default 0.25) |
| `--agent-cost`, `--top-agent-cost` | Estimated cost of one subagent: weekly-bar points per Opus agent (default 0.1), top-tier-bar points per top-tier agent (default 1.0) |
| `--json` | Machine-readable output |

Python 3.8 or later, standard library only.

## Where the numbers come from

The 2.5× and 4× figures come from one account's usage logs in November 2026. Anthropic does not publish them, so treat them as estimates. List prices are from Anthropic's pricing page.

## License

[MIT](LICENSE)
