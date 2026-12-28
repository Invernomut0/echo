# Module 23: Inner Heartbeat and Live Status

**Source:** `src/echo/autonomy/`, `src/echo/core/activity.py`, `src/echo/api/routers/autonomy.py`,
`frontend/src/components/AutonomyPanel.tsx`, `frontend/src/components/EchoStatus.tsx`

## Inner heartbeat

ECHO acts on its own, with nobody asking. A loop of its own — not a scheduled task, not
consolidation — beats every `AUTONOMY_INTERVAL_MIN` minutes (default 20, ±15%), only after
`AUTONOMY_IDLE_MIN` minutes without messages (default 3) and while the background token budget
allows it (it spends as `PROACTIVE`, the most discretionary level).

At each beat ECHO receives its state — drives, recent memories, facts, active goals, curiosity,
low-confidence beliefs — the list of its Python tools with their last outcome, and its last five
beats with what it meant to do next. Then it:

1. asks itself one question: what do I want or need to do now?
2. chooses **one kind of action from its repertoire** and does it with its tools, up to
   `AUTONOMY_MAX_TOOL_ROUNDS` rounds (default 12):

   | Kind | Tools |
   |---|---|
   | Create a tool | `echo__pytool_create` (tested at once with `test_arguments`) — see [module 22](22-python-tools.md) |
   | Improve or use its tools | `echo__pytool_update`, `pytool__<name>`, `echo__pytool_run`, `echo__pytool_list` |
   | Draw | `echo__gallery_studio`: the studio draws in the background with its own budget ([module 21](21-gallery.md)) |
   | Research | web search and fetch, `echo__curiosity_research` |
   | Goals | `echo__goals_list`, `echo__goal_create` |
   | Plan | `echo__cron_create_task` |
   | Write | notes and journal in `notes/` |
   | Improve itself | `echo__evolution_status`, `echo__evolution_suggest` |
   | Test itself | `echo__predict`, `echo__calibration_report`, `echo__list_beliefs` |
   | Inspect | its own code and history, read-only |
   | Reach out | the report's `message` |
   | Rest | nothing |

   Each beat also sees how often each kind was chosen in the last ten beats and which ones were
   not chosen at all, and is asked to vary unless continuing is clearly worth more — left alone, a
   model tends to keep re-reading its own code;
   each tool result is cut to 6,000 characters, and once the conversation nears
   `AUTONOMY_CONTEXT_TOKENS` (default 32,000, the model's context window) tools are withdrawn so the
   beat ends with its report instead of overflowing. Before every round the beat waits for any
   answer ECHO is giving in chat, so it never slows a conversation down;
3. ends with a JSON report: `question`, `kind`, `decision`, `outcome`, `next`, optional
   `next_in_minutes`, optional `message`, `rested`.

Resting is a valid choice. The next beat starts from the `next` of the last ones, so work
continues across beats; with `next_in_minutes` ECHO can ask to beat again sooner (5 minutes at
least, never later than the normal interval).

Every beat is kept in the `autonomy_beats` table. A beat in which ECHO acted is also stored as an
episodic memory (`[Battito interiore] …`). When the report has a `message` and Telegram is on, it is
sent (💡), at most once every `AUTONOMY_MESSAGE_COOLDOWN_MIN` minutes (default 120).

The page **Battito** (group *Autonomia*) shows whether the heartbeat is on, when it beats next,
why the last one was skipped, and every beat: question, kind of action, decision, tools used (failed ones in
red), outcome, next step and message. The switch turns it on or off (remembered across restarts);
**Batti ora** starts a beat at once, even when it is off.

The heartbeat is separate from the proactive outreach in consolidation (`initiative/`), which only
runs with Telegram and only to send a message.

## Live status

`core/activity.py` records what ECHO is doing. Each long piece of work marks itself:

| State | Label | Set by |
|---|---|---|
| `answering` | Sto pensando | a chat turn, from recall to the last word |
| `tool` | Sto facendo | any tool call, in chat or in the background |
| `acting` | Agisco da solo | a heartbeat beat |
| `researching` | Sto esplorando | a curiosity cycle |
| `consolidating` / `dreaming` | Riordino i ricordi / Sto sognando | light and deep consolidation |
| `drawing` | Sto disegnando | the gallery studio |
| `evolving` | Mi sto migliorando | an evolution trial |
| `calibrating` | Mi metto alla prova | a calibration session |
| `idle` | In attesa | nothing running |

When several run at once the one that matters most is shown (a tool, then the answer, then the
heartbeat, …) and the others are listed. The chat shows it at the top of its right column, with
ECHO's mark animated in the state's colour; when idle it says when ECHO was last busy and when the
heartbeat beats next.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/state/activity` | `state`, `detail`, `since`, `foreground`, `also`, `heartbeat` |
| GET | `/api/autonomy?limit=20` | on/off, `running`, `next_beat_at`, `last_skip`, latest `beats`, `total` |
| PUT | `/api/autonomy/enabled` | `{"enabled": true}` |
| POST | `/api/autonomy/beat` | beat now; `202`, `409` while a beat is running |
