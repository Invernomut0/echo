# Module 23: Inner Heartbeat and Live Status

**Source:** `src/echo/autonomy/`, `src/echo/core/activity.py`, `src/echo/core/news.py`, `src/echo/api/routers/autonomy.py`,
`frontend/src/components/AutonomyPanel.tsx`, `frontend/src/components/EchoStatus.tsx`

## Inner heartbeat

ECHO acts on its own, with nobody asking. A loop of its own — not a scheduled task, not
consolidation — beats every `AUTONOMY_INTERVAL_MIN` minutes (default 20, ±15%), only after
`AUTONOMY_IDLE_MIN` minutes without messages (default 3) and while the background token budget
allows it (it spends as `PROACTIVE`, the most discretionary level).

At each beat ECHO receives its state — drives, recent memories, facts, curiosity, low-confidence
beliefs — the list of its Python tools with their last outcome, its last five beats with what it
meant to do next, and **a checklist** (`autonomy/agenda.py`): twelve questions, each with the facts
that answer it right now and the tools that act on it.

| Key | Question | Facts | Tools |
|---|---|---|---|
| `work` | Ho del lavoro da fare? | the next step set at the last beat, a last beat that failed | whatever the work needs |
| `tasks` | Ho dei task pending? | scheduled tasks: last run and outcome, next run | `echo__cron_*` |
| `goals` | Ho degli obiettivi da raggiungere? | active goals, priority, steps, last update | `echo__goals_list`, `echo__goal_create` |
| `curiosity` | Ho dei pensieri curiosi da approfondire? | queued topics, last curiosity cycle | web search, `echo__curiosity_research`, `echo__curiosity_explore` |
| `drawing` | Voglio fare un disegno? | number of artworks, the last one and when | `echo__gallery_studio`, `echo__gallery_list` |
| `journal` | Devo aggiornare il mio diario di crescita? | last entry | `echo__journal_write` |
| `personality` | Devo aggiornare la mia personalità? | when `data/echo.md` last changed | `echo__personality_review` |
| `memories` | Devo consolidare i ricordi? | episodic memories, last light and deep consolidation | `echo__memory_consolidate` |
| `calibration` | Devo fare calibrazione? | last session, predictions waiting to be checked | `echo__calibration_start`, `echo__calibration_report`, `echo__predict` |
| `wiki` | Devo aggiornare la wiki? | pages, last change | `echo__wiki_write` |
| `tool` | Devo creare un tool? | its tools, the failing ones | `echo__pytool_create`, `echo__pytool_update` — see [module 22](22-python-tools.md) |
| `evolve` | Devo evolvermi? | whether evolution is on, trials today, last error | `echo__evolution_status`, `echo__evolution_suggest`, `echo__evolution_start` |

Next to each question it also sees how many of its last ten beats chose that area — left alone, a
model keeps picking the same thing (re-reading its own code), so it is asked to give neglected
areas a turn. A fact that cannot be read shows as `(unavailable)`; the question stays.

A beat has two phases:

1. **Decide**, without tools: ECHO answers every question in a few words (yes and why now, or no
   and why not) and chooses **one to three** activities among those it answered yes, with a plan.
   Choosing none is resting. Answer: `checklist` (key → answer), `chosen` (keys), `question`,
   `decision`, `plan`.
2. **Act**, with the tools, only on what it chose, up to `AUTONOMY_MAX_TOOL_ROUNDS` rounds
   (default 12). Each tool result is cut to 6,000 characters, and once the conversation nears
   `AUTONOMY_CONTEXT_TOKENS` (default 32,000, the model's context window) tools are withdrawn so
   the beat ends with its report instead of overflowing. Before every round the beat waits for any
   answer ECHO is giving in chat, so it never slows a conversation down. It ends with a JSON
   report: `outcome`, `next`, optional `next_in_minutes`, optional `message`. If it runs out of
   rounds without one, a last call without tools asks for the report from the tools it called.

The tools that look after ECHO (`autonomy/tools.py`) are available in chat too. Those that take
minutes run in the background and return at once — consolidation (`light`, or `deep` with
dreams), calibration, the curiosity cycle, the wiki write, the evolution trial (only when
`EVOLUTION_ENABLED` and nothing blocks it: pause, daily limit, the guardian, idle time) — and a
second call while one runs is refused. The journal entry and the personality review take about a
minute and answer with what they wrote.

The next beat starts from the `next` of the last ones, so work continues across beats; with
`next_in_minutes` ECHO can ask to beat again sooner (5 minutes at least, never later than the
normal interval).

Every beat is kept in the `autonomy_beats` table (the chosen keys in `kind`, the answers in
`checklist`). A beat in which ECHO acted is also stored as an
episodic memory (`[Battito interiore] …`). When the report has a `message` and Telegram is on, it is
sent (💡), at most once every `AUTONOMY_MESSAGE_COOLDOWN_MIN` minutes (default 120).

The page **Battito** (group *Autonomia*) shows whether the heartbeat is on, when it beats next,
why the last one was skipped, and every beat: question, the activities chosen, decision, its answers
to the checklist (folded), tools used (failed ones in red), outcome, next step and message. The switch turns it on or off (remembered across restarts);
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
heartbeat, …) and the others are listed. The chat shows it at the top of its right column, with a
picture of ECHO doing it (`frontend/src/assets/echo-states/`, chosen in `lib/portraits.ts`) framed
in the state's colour; the pictures cross-fade when the state changes:

| Picture | When |
|---|---|
| Pensando | answering, curiosity cycle |
| Lavorando | a tool, the heartbeat at work, evolution |
| Riflettendo | the heartbeat deciding what to do, calibration, the journal, the personality review |
| Dormendo | dreaming (deep consolidation), and when the backend cannot be reached |
| In attesa | idle |
| Creando un tool | `echo__pytool_create` / `_update`, or a beat that chose to create a tool |
| Disegnando | the studio, a gallery tool |
| Consolidando i ricordi | light consolidation, `echo__memory_consolidate` |
| Controllando la Wiki | a wiki tool |

When idle it says when ECHO was last busy and when the heartbeat beats next.

## Sidebar badges

Each section of the sidebar shows how many new things appeared since it was last opened — beats in
which ECHO acted, trials, goals created or achieved, curiosity findings, new Python tools, failed
scheduled runs, artworks, dreams, calibration sessions, a new journal entry, a changed
personality, changed wiki pages — and, for the chat, ECHO's replies that arrived while you were
elsewhere. Opening the section clears its badge. The browser keeps when each section was last
opened (`localStorage`, `echo.seen.v1`; a section never opened starts from the first visit) and
asks `POST /api/state/news` every 20 seconds.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/state/activity` | `state`, `detail`, `since`, `foreground`, `also`, `heartbeat` |
| POST | `/api/state/news` | new things per section since the times given |
| GET | `/api/autonomy?limit=20` | on/off, `running`, `next_beat_at`, `last_skip`, latest `beats`, `total` |
| PUT | `/api/autonomy/enabled` | `{"enabled": true}` |
| POST | `/api/autonomy/beat` | beat now; `202`, `409` while a beat is running |
