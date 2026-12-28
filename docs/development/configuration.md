# Configuration

ECHO reads environment variables and the `.env` file in the project root. Each setting is a
field of `Settings` in `src/echo/core/config.py`, and its variable is the field name in upper
case, with or without the `ECHO_` prefix: `AGENT_ROUTING` and `ECHO_AGENT_ROUTING` are the same.
`config.py` is the complete list. This page covers the settings worth knowing.

Provider, embeddings, agents and Telegram can also be changed from **Impostazioni** in the web
interface, which writes them to `.env` and applies them at once.

## Model

Set `LLM_PROVIDER`, then the key and model of that provider.

| `LLM_PROVIDER` | Key | Model (default) |
|---|---|---|
| `opencode` (default) | `OPENCODE_API_KEY` | `OPENCODE_MODEL` (`big-pickle`) |
| `openai` | `OPENAI_API_KEY` | `OPENAI_MODEL` (`gpt-4o-mini`) |
| `anthropic` | `ANTHROPIC_API_KEY` | `ANTHROPIC_MODEL` (`claude-haiku-5-5`) |
| `groq` | `GROQ_API_KEY` | `GROQ_MODEL` (`llama-3.3-70b-versatile`) |
| `openrouter` | `OPENROUTER_API_KEY` | `OPENROUTER_MODEL` (`openai/gpt-4o-mini`) |
| `cerebras` | `CEREBRAS_API_KEY` | `CEREBRAS_MODEL` (`llama-3.3-70b`) |
| `copilot` | `GITHUB_TOKEN` | `COPILOT_MODEL` (`gpt-4o`) |
| `ollama` | none | `OLLAMA_CHAT_MODEL` (`llama3.2`) |
| `lm_studio` | none | `LM_STUDIO_MODEL` |
| `unsloth` | none | `UNSLOTH_MODEL` |

`GET /health/llm` sends a real request and reports the provider's error, for example an expired key.

## Embeddings

ECHO tries Ollama, then LM Studio, then HuggingFace, and keeps using the first one that worked:
vectors of different models cannot be compared. If that backend is down, search by meaning pauses
instead of mixing models. To switch on purpose, use `POST /api/memory/reindex`.

| Variable | Default |
|---|---|
| `OLLAMA_BASE_URL`, `OLLAMA_EMBEDDING_MODEL` | `http://localhost:11434`, `nomic-embed-text` |
| `LM_STUDIO_BASE_URL`, `LM_STUDIO_EMBEDDING_MODEL` | `http://localhost:1234/v1`, `text-embedding-nomic-embed-text-v1.5` |
| `HF_TOKEN`, `HF_EMBEDDING_MODEL` | empty, `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` |

## Speed and cost

| Variable | Default | Effect |
|---|---|---|
| `AGENT_ROUTING` | `auto` | `auto`: up to 3 agents, only for complex requests. `always`: for every message except greetings. `off`: one call per message |
| `MAX_CONCURRENT_AGENT_CALLS` | `3` | Agents running at the same time |
| `SELF_PREDICTION_INTERVAL` | `3` | Forecast the answer every N messages |
| `REFLECTION_TRIGGER_INTERVAL` | `3` | Reflect every N messages |
| `DRIVE_SCORING_INTERVAL` | `3` | Score the drives with the model every N messages |
| `LLM_MAX_TOOLS` | `32` | Tool schemas attached to a request |
| `LLM_RATE_LIMIT_MIN_INTERVAL_S` | `1.1` | Pause between calls. Set `0` for providers without a strict limit |
| `BACKGROUND_TOKEN_BUDGET_PER_HOUR` | `500000` | Ceiling for autonomous work, prompts included; curiosity keeps 25% and consolidation 15% for themselves; `0` removes it |
| `CALIBRATION_AUTO` | `true` | Run a calibration session when ECHO has been idle for 15 minutes |
| `CALIBRATION_INTERVAL_H` | `20` | Hours between automatic sessions, about 14 calls each |
| `PYTOOLS_TIMEOUT_S` | `300` | Seconds a [Python tool](../modules/22-python-tools.md) may run before it is killed (1–600) |
| `PYTOOLS_WORKDIR` | `data/tools` | Working folder of the Python tools |
| `AUTONOMY_ENABLED` | `true` | Inner heartbeat on at the first start; then the switch on the Battito page decides |
| `AUTONOMY_INTERVAL_MIN` | `20` | Minutes between beats (5–1440); ECHO can ask for an earlier one |
| `AUTONOMY_IDLE_MIN` | `3` | Minutes without messages before a beat |
| `AUTONOMY_MAX_TOOL_ROUNDS` | `12` | Tool rounds within one beat |
| `AUTONOMY_MAX_TOKENS` | `8192` | Room for what a beat writes: the code of a tool it creates and its report |
| `AUTONOMY_CONTEXT_TOKENS` | `32000` | Context window of the loaded model (LM Studio: *Context Length*). A beat stops using tools before it fills it, and each tool result it reads is cut to 6,000 characters |
| `AUTONOMY_MESSAGE_COOLDOWN_MIN` | `120` | Shortest gap between Telegram messages from the heartbeat |
| `PYTOOLS_AUTO_ENABLE` | `true` | `false`: the tools ECHO writes start disabled until you enable them on the Tools page |

See [Performance](performance.md) for what each one costs.

## Access and safety

| Variable | Default | Effect |
|---|---|---|
| `API_HOST` | `127.0.0.1` | Address used by `python -m echo` |
| `API_TOKEN` | empty | Required for access from other devices. The web interface asks for it once |
| `ECHO_LAN=1` | off | Read by `start.sh`: serves the local network, and refuses to start without `API_TOKEN` |
| `EVOLUTION_ENABLED` | `false` | ECHO tries changes to its own parameters and keeps those that help. Only from `.env` |
| `SELF_MODIFICATION_ENABLED` | `false` | It may change its code too, without asking. Only from `.env`. See [Evolution](../modules/20-evolution.md) |
| `EVOLUTION_PUSH` | `true` | Publish the changes it promotes to its code |
| `EVOLUTION_MAX_TRIALS_PER_DAY` | `4` | Each is from 40 to 160 messages, not counted in the background budget |
| `EVOLUTION_IDLE_MINUTES` | `15` | Quiet time before a trial starts |
| `EVOLUTION_CODE_MODEL` | empty | Another model of the same provider for writing code |
| `EVOLUTION_TIMEOUT_S` | `3600` | Longest one step of a trial may take: an evaluation, a check (tests, mypy, frontend build) or one model call. Raise it for slow local models |
| `TELEGRAM_ALLOWED_CHAT_IDS` | empty | Empty lets anyone who finds the bot use it |

External tools are listed in `data/mcp.json`.

## Data

| Variable | Default |
|---|---|
| `SQLITE_PATH` | `data/sqlite/echo.db` |
| `CHROMA_PATH` | `data/chroma` |
| `MEMORY_BACKEND` | `memkernel`; `echo` uses only ECHO's own memory |
| `MEMKERNEL_PATH` | `data/memkernel` |
| `MEMKERNEL_RETRIEVAL` | `llama_cpp`; `cpu_hash` matches words only and is meant for tests |

The schema is migrated at startup; the version is in SQLite's `user_version`.
