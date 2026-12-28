# Performance tuning

ECHO runs two competing workloads against one inference backend: the **foreground**
(your message → agents → synthesis) and the **background** (curiosity, goals,
consolidation, wiki, proactive outreach). On a local model the background can
easily starve the foreground. These are the knobs that matter.

## Reducing perceived latency

| Setting | Default | Effect |
|---|---|---|
| `MAX_CONCURRENT_AGENT_CALLS` | `3` | Specialist agents deliberate in parallel. Serial execution multiplies your wait by the number of active agents — this matters most when agents do run. Match it to the parallel slots your backend exposes (LM Studio shows *Parallel N* next to the loaded model). |
| `AGENT_ROUTING` | `auto` | When specialist agents deliberate before the answer, each one an extra call. `auto`: at most 3, only for complex requests. `always`: on everything but greetings. `off`: one call per message. |
| `SELF_PREDICTION_INTERVAL` | `3` | Forecast the answer and compare it every N interactions. It runs alongside the answer and never delays it. |
| `PREDICT_TIMEOUT_S` | `300` | Caps the self-prediction call. It runs next to the answer, so a slow model costs nothing. |

The per-call rate limiter (`LLM_RATE_LIMIT_MIN_INTERVAL_S`, meant for the Cerebras
free tier) is **automatically bypassed for `lm_studio` and `ollama`** — it held a
lock while sleeping, which serialised every call and cancelled out the parallelism
above.

## Capping background load

| Setting | Default | Effect |
|---|---|---|
| `BACKGROUND_TOKEN_BUDGET_PER_HOUR` | `500000` | Sliding-hour ceiling on tokens (prompt and answer) used by autonomous work. Foreground calls are never counted. `0` disables it. |
| `CONSOLIDATION_LIGHT_INTERVAL_S` | `900` | Light heartbeat period. Each beat also drives curiosity, initiative and proactive checks. |
| `CURIOSITY_IDLE_THRESHOLD_SECONDS` | `900` | Idle time before curiosity may fire. |
| `DRIVE_SCORING_INTERVAL` | `3` | Run LLM drive scoring every N interactions. |
| `WIKI_UPDATE_MIN_CHARS` | `60` | Below this length a message is not queued for wiki/interest extraction. |

Rule of thumb for the budget: `<tokens per second of your backend> × 900` keeps the
idle duty cycle around 25 %.

**Priority shedding.** When the hourly budget runs low, autonomous work is dropped
from the bottom up so the cognitively essential loops keep running:

| Priority | Stops below |
|---|---|
| `PROACTIVE` — outreach | 50 % budget remaining |
| `CURIOSITY` — knowledge acquisition | 30 % remaining |
| `CONSOLIDATION` — memory hygiene | 10 % remaining |
| `REFLECTION` — identity upkeep | never starved |

**Reserved shares.** Before the floors, each level may spend its own share of the hour,
whatever the others used: curiosity 25 %, consolidation 15 %. Work runs inside
`background_budget.spending(priority)` so its calls are charged to that share; a scheduled
task that calls the model every few minutes can no longer leave curiosity nothing.
`GET /api/metrics` shows `background.by_priority`.

**Reasoning models.** The `ECHO_LLM_MAX_TOKENS_*` limits include the model's reasoning. With
a model that thinks before answering, a goal search with 1,200 tokens was cut in the middle
of its JSON. The defaults are generous (1,000–8,000 per call, 8,192 for the chat answer); a cut
answer keeps what was complete and is asked again once with twice the room. Lower them only for a
backend with a small context window, where prompt plus `max_tokens` must fit.

**Batched extraction.** Wiki fact extraction and interest inference are *not* run
per interaction. Exchanges are buffered (bounded at 20) and folded in with a single
LLM call by the consolidation heartbeat — cheaper, and the model sees more context
at once, which improves the extracted facts.

**Concurrent curiosity.** A curiosity cycle is dominated by network latency, so all
topics are searched together. Findings are still *stored* one at a time: novelty is
checked against what is already in the store, so concurrent writes would let two
topics each insert the same result.

**Bounded self-model.** Beliefs are retired, not just accumulated:

| Mechanism | Effect |
|---|---|
| `IdentityGraph.prune()` | drops weak, isolated beliefs; enforces the 300-belief cap |
| `resolve_contradictions()` | retires a belief driven below 0.15 confidence when only contradictions attach to it |
| Semantic-edge cache | the O(n²) similarity pass reruns only when a belief actually changes |

**Metacognition cadence.** Learning data is folded into the self-model on every light
heartbeat (no LLM cost). The LLM-based `deep_review()` runs at most every 4 hours, and
only when the background budget allows — previously it happened solely in the 12 h REM
cycle, leaving ECHO reasoning about itself from day-old figures.

**Tool payload budget.** Every connected MCP server contributes a full JSON schema per
tool, and a rich setup passes 100 tools easily. Attaching all of them to every request
costs more prompt tokens than the entire conversation, and on a local backend that is
paid in minutes of prompt processing before the first token is generated. ECHO ranks
tools against the current message and keeps at most `LLM_MAX_TOOLS` (default 32):

| Rule | Kept |
|---|---|
| ECHO's own `echo__*` tools | always — its only handle on its own scheduler |
| `echo-workspace__*` | always — its own file surface; dropping it makes ECHO deny it can write files |
| `brave_search`, `fetch`, `datetime` | always — small and broadly useful |
| Everything else | ranked by name/description overlap with the message; ties go to the smaller schema |

Set `LLM_MAX_TOOLS=0` to disable the cap. On a 112-tool setup the default cuts the tool
payload by roughly 75 %.

**Identity beliefs in the prompt.** Beliefs enter the graph at fixed confidences — the
bootstrap self-description at 0.6, reflection output at 0.5, facts promoted from episodic
memory at `min(0.6, salience)`. Ranking the prompt's belief block purely by confidence
therefore let abstract self-narrative, which reflection keeps reinforcing, crowd out the
concrete facts: ECHO would deny it could write files and forget the user's name. Selection
now runs in three tiers:

| Tier | Contents | Slots |
|---|---|---|
| Pinned | beliefs about the user, and beliefs describing ECHO's own capabilities | first 8, admitted from confidence 0.15 |
| Relevant | beliefs whose wording overlaps the current message | fills next |
| Fill | highest-confidence remainder, floor 0.3 | fills last |

Total is capped at 20. Pinned beliefs come first because LLMs weight earlier context more
heavily.

Because that block is a *selection*, ECHO cannot enumerate its own beliefs from it. The
internal tool `echo__list_beliefs` reads the identity graph directly — supporting `limit`,
`min_confidence` and `query` filters — and the synthesis prompt instructs the model to call
it whenever asked what it believes. Tools in the `echo__*` namespace are exempt from the
tool-payload cap, so it is always available.

**Read timeout.** `LLM_READ_TIMEOUT_S` (default 300) must cover *prompt processing*, not
just generation: the backend sends nothing at all while it ingests the prompt, so a
10k-token prompt at 150 tok/s stays silent for over a minute. Too low a value surfaces
as `httpx.ReadTimeout` mid-request. The connect timeout stays short (10 s) so an
unreachable backend still fails fast.

**Clean history.** Failed turns are dropped from the replayed conversation rather than
kept as a placeholder, and a question the user retried is collapsed to a single turn.
Replaying failures both wasted context slots and showed the model a transcript in which
its own recent answers were failures — which it went on to imitate.

## Variable naming

Every setting is accepted under **both** spellings — the bare field name and an
`ECHO_`-prefixed one:

```bash
LLM_MAX_TOKENS_AGENT=1024       # works
ECHO_LLM_MAX_TOKENS_AGENT=1024  # works too
```

If both are present the **bare name wins**. On startup ECHO logs a warning listing
any `.env` variable that matches no setting, so a typo can no longer sit unnoticed:

```
WARNING  2 variable(s) in .env match no setting and are IGNORED: ECHO_LLM_MAX_TOKEN, FOO
```

> ⚠️ **OS environment variables override `.env`.** If a value refuses to change,
> a stale export is almost certainly shadowing the file. Diagnose with:
> ```bash
> env | grep ECHO_          # list shadowing exports
> .venv/bin/python -c "from echo.core.config import settings; print(settings.llm_max_tokens_agent)"
> ```
> Open a fresh shell, or `unset` the offenders, to let `.env` take effect.

## Wiki in the prompt

Only the three pages closest to the message are included, 800 characters each. The full
index used to be sent with every message: about 10,000 tokens once the wiki had 240 pages.

## Embeddings

The first backend that answers (Ollama, LM Studio, HuggingFace) is recorded in
`data/chroma/embedding_backend.json` and only that one is used afterwards, because vectors
of different models cannot be compared. If it is unreachable, memories are stored without a
vector and embedded later. After changing `OLLAMA_EMBEDDING_MODEL` ECHO re-indexes at the
next start; to move to another backend, call `POST /api/memory/reindex`.

## Measuring

`GET /api/metrics?days=7` (the Dashboard page) reports calls, tokens and time per message.
To compare configurations on the same conversations, see [evaluation](evaluation.md).
