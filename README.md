# ECHO: Persistent Self-Modifying Cognitive Architecture

ECHO is an assistant that keeps its memory between sessions and changes with use. Every
conversation is stored, scored and reflected upon; what comes out of it shifts its drives,
its beliefs about itself and the weight of its agents. When idle it researches topics on its
own and consolidates what it has learned. If you let it, it also improves itself: it finds a weak
point, tries a change on a copy, keeps it if the answers get better, and can take it back.

**Version:** 0.8.0

## Quick start

You need Python 3.12 or later with [uv](https://docs.astral.sh/uv/), Node.js 20.19 or later,
and one LLM provider (below).

```bash
git clone https://github.com/Invernomut0/echo.git
cd echo
cp .env.example .env    # choose LLM_PROVIDER and set its key
./start.sh
```

Open http://localhost:5173. If the chat does not answer, the banner at the top of the page
says what the provider replied; the same check is at `GET /health/llm`.

**LLM providers:** OpenCode (default), OpenRouter, OpenAI, Anthropic, Groq, Cerebras, GitHub
Copilot, or a local model through LM Studio, Ollama or Unsloth. You can switch from
**Impostazioni** without restarting.

**Embeddings** let ECHO search its memories by meaning. Install [Ollama](https://ollama.com)
and run `ollama pull nomic-embed-text`, or use LM Studio, or set `HF_TOKEN`. Without any of
them ECHO searches by words, which finds much less.

## How a message is handled

1. **Recall.** ECHO combines MemKernel facts, similar episodes and semantic memories, linked
   memories and the closest wiki pages. Recent memories without a vector can still match by words.
   Missing vectors are retried at startup and during consolidation.
2. **Workspace.** They compete for seven slots with drives, the current goal, learning hints and
   curiosity findings. The strongest reach the answer.
3. **Answer.** Complex requests go through up to three specialist agents first
   (`AGENT_ROUTING`); the others are answered directly, in one call.
4. **Learning.** In the background, in independent steps: store the memory, score the drives,
   update agent weights and mood, and every third message reflect.

| Part | Where | What it does |
|---|---|---|
| Pipeline | `core/pipeline.py`, `core/post_interaction.py` | the four steps above |
| Models | `core/llm_client.py`, `core/llm_providers.py`, `core/embeddings.py` | one tool loop, one adapter per wire format |
| Conversation memory | `memory/kernel.py`, `data/memkernel/` | facts extracted by [MemKernel](https://github.com/flufy3d/MemKernel), 128 KB, corrected as they change |
| Memory | `memory/` | episodic, semantic, autobiographical (SQLite and ChromaDB), wiki, goals |
| Identity | `self_model/` | belief graph, drives, metacognition, `data/echo.md` |
| Calibration | `calibration/` | predictions ECHO makes about itself, checked one session later |
| Agents | `agents/`, `workspace/` | six specialists and the global workspace |
| Learning | `learning/`, `plasticity/`, `motivation/`, `reflection/` | weights, drives, personal style |
| Idle time | `consolidation/`, `curiosity/`, `initiative/`, `cron/` | sleep cycles, research, proactive messages, scheduled tasks |
| Evolution | `evolution/`, `self_modification/`, `scripts/echo_guard.py` | trials on itself, promotion and rollback |
| Tools | `mcp/`, `data/mcp.json` | MCP servers and ECHO's internal tools |
| Inner heartbeat | `autonomy/`, `core/activity.py` | While nobody talks to it, ECHO goes through a checklist (tasks, goals, curiosity, drawing, journal, personality, memories, calibration, wiki, tools, evolution), chooses 1–3 activities and does them; live status in the chat |
| Python tools | `pytools/` | tools ECHO writes in Python and runs in a separate process; enabled or disabled from the **Tools** page |
| Gallery | `gallery/` | self-portraits, ideas and paintings ECHO draws in SVG, with title and explanation |
| Interface | `api/`, `frontend/` | FastAPI and React |

Details are in [docs/](docs/README.md).

## Security

- ECHO answers only to this computer. To use it from another device set `API_TOKEN` in `.env`
  (`openssl rand -hex 24`) and start with `ECHO_LAN=1 ./start.sh`; the page asks for the token.
- MCP servers receive only the environment variables they are configured with, never the rest
  of `.env`. The `bash` server is off by default and `filesystem` sees only `/tmp`: widen them
  from Impostazioni if you need to, knowing that ECHO also reads web pages written by others.
- ECHO changes nothing in itself unless `EVOLUTION_ENABLED=true`, nor its code unless
  `SELF_MODIFICATION_ENABLED=true` too. Then it does so **without asking**: a change that passes
  tests and evaluation is merged into the current branch and pushed, and from then on runs with
  your user's rights. It cannot touch the evaluation, the existing tests, the guard or the
  permissions. Read [how it works](docs/modules/20-evolution.md) before turning it on.

## Evolution

```env
EVOLUTION_ENABLED=true
SELF_MODIFICATION_ENABLED=true
```

The page **Evoluzione** shows what ECHO is working on, every trial with its results and the button
to go back. A version that does not start is undone by a separate process started by `start.sh`.

## Telegram

Create a bot with `@BotFather` and set in `.env`:

```env
TELEGRAM_ENABLED=true
TELEGRAM_BOT_TOKEN=<token>
TELEGRAM_ALLOWED_CHAT_IDS=[123456789]
```

The bridge starts with ECHO. Answers given in the web chat are copied there, together with
proactive messages and completed goals (`TELEGRAM_GOAL_NOTIFICATIONS_ENABLED`).

## Configuration

`.env.example` lists the common settings and [configuration](docs/development/configuration.md)
all of them. Every setting is also accepted with an `ECHO_` prefix; without it wins. A variable
that matches no setting is reported in the log at startup. Variables exported in the shell
override `.env`.

If it is slow or uses too many tokens, see [performance](docs/development/performance.md).

## Development

```bash
uv sync --extra dev
uv run pytest -m "not integration and not e2e"    # no LLM needed
uv run mypy
cd frontend && npm run build                      # type check and build
```

`./start.sh` reloads the backend and the page when a file changes. CI runs the same checks on
every pull request. To find out whether agents and memory actually improve the answers, run the
[evaluation](docs/development/evaluation.md): `uv run python -m echo.evaluation`.

Changes are listed in [CHANGELOG.md](CHANGELOG.md).
