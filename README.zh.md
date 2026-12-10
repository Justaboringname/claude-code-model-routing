<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img src="assets/hero-light.svg" width="100%" alt="model-routing,一个 Claude Code skill:顶配模型做决定,Opus 干活,一周的额度匀速用完。">
</picture>

<br>

[![License: MIT](https://img.shields.io/badge/license-MIT-788c5d?style=flat-square)](LICENSE)
![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-788c5d?style=flat-square)
![Claude Code skill](https://img.shields.io/badge/Claude%20Code-skill-d97757?style=flat-square)

[English](README.md) · **简体中文**

**顶配模型做决定,Opus 干活,一周的额度匀速用完。**

</div>

## 为什么

在 Claude 订阅里,Mythos 5.2 和 Fable 5.2 吃额度比 Opus 5.5 快得多。

| | Mythos / Fable 5.2 | Opus 5.5 | 倍数 |
|:--|:-:|:-:|:-:|
| 输入 / 输出标价(每百万 token) | $8 / $40 | $4 / $20 | 2× |
| 缓存读标价 | $0.20 | $0.20 | 1× |
| 每 1 美元标价吃掉的额度 | | | 约 2.5× |
| **Claude Code 这种缓存读占大头的用法,每个 token** | | | **约 4×** |

顶配模型还最多只能用周额度的一半。一周只用它,另一半额度就白扔了。

所以顶配模型只做非它不可的那部分,其余全交给 Opus。

## 怎么分工

| | 模型 | 负责 |
|:--|:--|:--|
| **主会话** | Mythos 或 Fable | 拆任务、定方案、验收结果、跟你对话 |
| **子 agent 和 workflow agent** | Opus 5.5 | 读文件、搜索、抓网页、写代码、调试、审查、起草 |

- **每次起 agent 都写明模型。** 不写就会继承主会话的模型。
- **主会话少读东西。** 它每一轮都要按顶配价格重读整个上下文,所以扫文件、长文档、日志都交给 Opus。
- **先 Opus,后顶配。** Opus 的结果没过验收,才用顶配重做那一块。
- **只有两档。** Sonnet 和 Haiku 省不了多少额度,还要赔上质量。

## 配速检查

目标是把额度用满,在重置前半小时左右刚好用完。没用完的额度会过期作废,提前用完则干不了活。

起多个 agent 之前,skill 会把每条额度和匀速线比一下。匀速线从周初的 0% 匀速涨到重置前半小时的 100%。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/pace-dark.svg">
  <img src="assets/pace-light.svg" width="100%" alt="额度已用对本周已过的图。虚线对角线是匀速线,上下各有 2 个点的容差带。周中顶配条用到 70%,在容差带上方,结论 BACK_OFF_TOP;周条 49%,在带内,节奏正常。用到 90% 且超线的条就停止花。">
</picture>

高出匀速线 2 个点以上就收一收,低于 2 个点以上说明有富余可以升档。用量读数只到整数百分比,一个点约等于一周里的 1.7 小时,所以 2 个点已经接近读数能做到的最细控制。脚本把这些归成一个结论:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/terminal-dark.svg">
  <img src="assets/terminal-light.svg" width="100%" alt="pace.py 的终端输出:周中周条 49%、顶配条 70%,结论 BACK_OFF_TOP,最多开 7 个 Opus、不开顶配子 agent。">
</picture>

| 结论 | 什么时候 | Claude 怎么做 |
|:--|:--|:--|
| `HOLD` | 两条都在容差内 | 照常分工 |
| `ROOM_TOP` | 顶配条落后于匀速线 | 难的子任务可以交给顶配子 agent |
| `ROOM_OPUS` | 周条落后于匀速线,顶配条正常 | 主动派 Opus:排查、调研、独立复核、可并行的块 |
| `USE_IT` | 离重置不到一天,顶配额度还有剩 | 放开升档,不用就过期了 |
| `BACK_OFF_TOP` | 顶配条超前 | 多下放,不开顶配子 agent |
| `BACK_OFF_ALL` | 周条超前 | 少开 agent,机械活降 effort |
| `SESSION_FULL` | 5 小时窗口用到 85% 以上 | 等重置再开新一批 agent |
| `MINIMUM` | 周条用到 90% 以上且超线 | 只做被要求的 |
| `SWITCH_MAIN` | 顶配条用到 90% 以上且超线 | 建议把主会话切到 Opus |

结论是 `ROOM_TOP`、`USE_IT`、`BACK_OFF_TOP` 或 `SWITCH_MAIN`、同时周条又落后时,脚本会多打一行 `also:`,表示 `ROOM_OPUS` 里关于 Opus 的那部分也适用。

## 安装

```bash
git clone https://github.com/Justaboringname/claude-code-model-routing ~/.claude/skills/model-routing
```

开一个新的 Claude Code 会话即可。Claude 判断任务要起子 agent,或者你问到模型分工、额度配速时,skill 会自动加载。

## 让检查自动发生

加不加载 skill 由 Claude 自己判断,所以开子 agent 之前仍可能漏掉配速检查。`pace-gate.py` 这个 hook 把检查变成硬规则。在 `~/.claude/settings.json` 的 `hooks.PreToolUse` 里加一项:

```json
{
  "matcher": "Agent|Task|Workflow",
  "hooks": [
    { "type": "command", "command": "~/.claude/skills/model-routing/scripts/pace-gate.py", "timeout": 5 }
  ]
}
```

- **30 分钟内没查过:** hook 拦下主会话的 `Agent` 或 `Workflow` 调用,并告诉 Claude 该做什么:读额度条、跑 `pace.py`、原样重试。Claude Code 里会显示一条 `PreToolUse:Agent hook error`,这说明 hook 在正常工作。
- **查过之后:** 调用照常放行,结论和 agent 上限会加进 Claude 的上下文。
- **怎么读用量:** 桌面 app 里,Claude 用自带的用量工具读;别的地方它会问你要 `/usage` 里的数;无人值守时改跑 `pace.py --no-usage`,按默认分工走。
- **它不管的事:**
  - 不检查子 agent 有没有写模型,也不数 agent 个数。
  - 从不替你批准调用,权限确认照旧。
  - 子 agent 内部的调用,以及 `web-fetch`、`claude-code-guide`、`statusline-setup` 这几类 agent,直接放行。
  - hook 自己出错时也放行。

`pace.py` 在 Claude Code 里每跑一次,会在 `~/.cache/claude-model-routing/` 按会话留一个小记录,hook 就是读它来判断的。带 `--now` 跑不留记录。

## 额度要过期时主动推

上面的 gate 只在 Claude 已经决定开子 agent 时才跑,所以只能拦,不能催。周条落后于匀速线时,差出来的那部分到重置就作废,却没有任何东西提醒 Claude 去用。`pace-nudge.py` 这个 hook 补上这一环。在 `hooks.UserPromptSubmit` 里加一项:

```json
{
  "matcher": "",
  "hooks": [
    { "type": "command", "command": "~/.claude/skills/model-routing/scripts/pace-nudge.py", "timeout": 5 }
  ]
}
```

- **数据从哪来:** Claude Code 里最近一次 `pace.py` 的输入(缓存在 `last_usage.json`),以及 `MODEL_ROUTING_USAGE_FILES` 里列出的 JSON 文件,格式是 `{"weekly": {"usedPct", "resetsAt"}, "fetchedAt"}`。默认读 [Claude Code Token Counter](https://github.com/Justaboringname/claude-code-codex-token-counter) 的缓存,它每分钟刷新一次。超过 45 分钟的读数不用;5 小时窗口的新鲜读数到了 85% 以上时,整个提醒也不出。
- **周条落后时:** 每条消息前面加一小段提示,把默认做法从「需要才开」翻成「能派就派 Opus」:排查和多页调研交给 Opus 子 agent,不算小的改动在说「做完」之前开一个 Opus 独立复核,独立的块并行跑。闲聊、一行修改、单次查找仍在主会话做。这段提示同时算作配速检查,gate 会直接放行。
- **其他情况,** 或者没有新鲜数据时,它什么都不输出。

## 重置前就要离开时

如果这周的后半段你不在(出差、赶飞机),想用的额度得在走之前花完,而不是在重置之前。设一个提前截止点,匀速线就改成在那里到 100%:

```bash
python3 ~/.claude/skills/model-routing/scripts/pace.py --set-finish-at 2026-11-22T15:00:00-05:00
```

它存在 skill 目录下的 `finish_at.json` 里,对之后的每次检查都生效,两个 hook 也算在内。条件是它落在本周之内而且还没过。过了之后自动失效,匀速线回到重置点,不用清理。预测值也按截止点算。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/deadline-dark.svg">
  <img src="assets/deadline-light.svg" width="100%" alt="设了提前截止点之后,额度已用对本周已过的图。虚线匀速线改在你离开的时候到 100%,大约是一周过了三分之二,而不是等到重置;之后的几天标成不在。周条 35%,按重置算节奏正常,按提前截止线落后 19 个点;顶配条节奏正常或读不到时,结论是 ROOM_OPUS。">
</picture>

## 单独跑脚本

```bash
python3 ~/.claude/skills/model-routing/scripts/pace.py --weekly 49 --top 70 --resets-at 2026-11-25T05:00:00Z
```

`--weekly` 填 `/usage` 里的全模型周条,`--top` 填 Fable 条。

输出的最后一行给出下一轮最多开几个子 agent,按「离退让线还剩多少余量」来算:

```text
agents:  up to 7 Opus and 0 top-tier per fan-out (room before back-off: weekly 3 pts, top-tier 0 pts)
```

| 参数 | 用途 |
|:--|:--|
| `--no-usage` | 读不到用量时用:按默认分工输出(结论 `NO_DATA`,最多 5 个 Opus agent) |
| `--session`、`--session-resets-at` | 有 5 小时窗口的套餐 |
| `--margin` | 偏离匀速线多少个点才改结论(默认 2) |
| `--finish-before` | 匀速线在重置前几小时到 100%(默认 0.5) |
| `--finish-at` | 只对这一次生效的提前截止点(ISO 8601);填 `none` 则忽略已保存的 |
| `--set-finish-at`、`--clear-finish-at` | 保存或删除提前截止点,之后每次检查都用它 |
| `--max-agents`、`--share` | 每轮最多开几个 agent(默认 10),以及每轮最多花掉剩余余量的多少(默认 0.25) |
| `--agent-cost`、`--top-agent-cost` | 单个子 agent 的估算开销:一个 Opus agent 占周额度多少个点(默认 0.1),一个顶配 agent 占顶配额度条多少个点(默认 1.0) |
| `--json` | 输出 JSON |

需要 Python 3.8 以上,只用标准库。

## 数字从哪来

2.5 倍和 4 倍来自一个账号 2026 年 11 月的用量日志。Anthropic 没有公布过这两个数,请当作估算。标价来自 Anthropic 的定价页。

## License

[MIT](LICENSE)
