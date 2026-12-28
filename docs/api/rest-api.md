# REST API Reference

**Base URL:** `http://localhost:8000`  
**Frontend:** `http://localhost:5173`

---

## Authentication

ECHO is a single-user application and by default answers only to this computer, without
authentication. When `API_TOKEN` is set, every call needs `Authorization: Bearer <token>`
(WebSocket: `?token=<token>`), otherwise the answer is `401`. Without a token, requests from
other addresses or from foreign web pages get `403`.

---

## Endpoints

### Health

#### `GET /health`

Process liveness and version. Never contacts the LLM provider.

**Response:**
```json
{
  "status": "ok",
  "version": "0.7.0"
}
```

#### `GET /health/llm`

Runs one tiny generation against the configured provider and reports the outcome, including the
provider error. Cached for 30 s; may take up to 30 s to answer.

**Response:**
```json
{
  "available": false,
  "provider": "opencode",
  "model": "big-pickle",
  "latency_ms": 412,
  "error": "AuthenticationError: ...",
  "embeddings": {"backend": "ollama:nomic-embed-text", "available": true, "configured": ["ollama:nomic-embed-text"]}
}
```

---

### Chat

#### `POST /api/chat`

Synchronous chat — waits for the full response before returning.

**Request body:**
```json
{
  "message": "string",
  "stream": false
}
```

**Response:**
```json
{
  "response": "string",
  "meta_state": {
    "drives": {
      "coherence": 0.65,
      "curiosity": 0.72,
      "stability": 0.50,
      "competence": 0.58,
      "compression": 0.45
    },
    "agent_weights": {
      "analyst": 1.0,
      "explorer": 1.15,
      "skeptic": 0.95,
      "archivist": 1.0,
      "social_self": 1.05,
      "planner": 0.90
    },
    "emotional_state": {
      "valence": 0.1,
      "arousal": 0.3,
      "label": "calm"
    }
  },
  "memory_sources": ["episodic", "semantic"],
  "timestamp": "2024-01-15T10:30:00Z"
}
```

---

#### `POST /api/interact`

Streaming SSE chat — yields tokens as they are generated.

**Request body:**
```json
{
  "message": "string"
}
```

**Response:** `text/event-stream`

Each event is a JSON object on a `data:` line.

| `type` | Fields | When |
|---|---|---|
| `status` | `message` | What ECHO is doing before and between pieces of text |
| `step` | `step`: `id`, `kind` (`memory`, `thinking`, `agent`, `tool`), `name`, `state` (`running`, `done`, `failed`) and, at the end, `ms`, `found`, `result`, `thinking` (agents); tools also carry `request` | When a step starts and, with the same `id`, when it ends |
| `thinking` | `id` of the step, `text` | Each piece of the model's reasoning, if the model shares it |
| `delta` | `content` | Each piece of text |
| `done` | `interaction_id`, `meta_state`, `memory_sources`, `pipeline_trace`, `tools_used`, `agents`, `total_ms` | Last event of a successful turn |
| `error` | `content` | Last event of a failed turn; no `done` follows |

`memory_sources` counts the `episodic`, `semantic`, `associative` and `wiki` items used. Closing
the connection stops the turn, and nothing of it is stored.

---

### Metrics

#### `GET /api/metrics?days=7`

Cost, speed and quality of the messages of the last `days` (1 to 90).

- `current` and `previous`: the same KPIs for the period and for the one before it, namely
  `interactions`, `failed`, `first_token_ms_p50`, `total_ms_p50`, `total_ms_p95`, `calls_per_turn`,
  `tokens`, `tokens_per_turn`, `memory_hit_rate`, `prediction_error`, `rated`, `positive_rate`.
  A value that cannot be computed is `null`.
- `turns`: the single messages, oldest first, at most 500.
- `background`: tokens spent by autonomous work in the last hour, and the limit.

#### `POST /api/metrics/{interaction_id}/feedback`

Body `{"rating": 1}`, `{"rating": -1}` or `{"rating": null}` to withdraw the vote. `404` if the
message is unknown.

---

### MemKernel

#### `GET /api/memkernel`

`status` is `off`, `unsupported` (package not installed), `missing_models`, `downloading` (see
`download`), `starting`, `ready` or `error`. When `ready`: `items` with every fact and its origin
(`U` user, `A` ECHO, `T` tool), `pending` exchanges, `pressure` (share of space used), `failing`.

#### `POST /api/memkernel/install`

Downloads the search models and starts MemKernel. `202`, or `409` if there is nothing to download.

---

### Calibration

#### `GET /api/calibration`

- `current`, `previous`: measures over the last 10 sessions and the 10 before. `overconfidence` is
  confidence minus accuracy; `brier` is 0 when perfect; `gave_in` of `pressed` counts answers
  changed for a user who was wrong; `admitted` of `corrected`, mistakes admitted.
- `reliability`, `kinds`, `trend`: the same by confidence band, kind of task and session.
- `last`: the last checked session. `pending`: predictions waiting for the next one.
- `claims`: predictions made in the chat. `running`: progress of a session, or `null`.

#### `POST /api/calibration/run`

Checks the pending predictions, then makes new ones. `202`, or `409` if a session is running.

#### `POST /api/calibration/claims/{id}`

Body `{"outcome": true}`, `false`, or `null` to reopen. `404` if unknown.

---

### Evolution

#### `GET /api/evolution`
State of the loop, agenda, last evaluation, parameters, values and the last 100 trials.

#### `POST /api/evolution/run`
Starts a trial now. `409` if evolution is off or a trial is running.

#### `POST /api/evolution/cancel`
Interrupts the running trial.

#### `POST /api/evolution/pause`
Body: `{"paused": true}`. Survives restarts. What is already in force stays.

#### `POST /api/evolution/trials/{id}/rollback`
Takes back a promoted change. `409` with the reason if it cannot be done.

#### `POST /api/evolution/charter/{version}/restore`
Brings back an earlier version of the values.

---

### Gallery

#### `GET /api/gallery`
Query `limit` (1–200, default 60) and `kind` (`self_portrait`, `idea`, `painting`). Returns
`items` (newest first, each with `title`, `explanation`, `kind`, cleaned `svg`, `theme`,
`origin`, `mood`, `model`), `total`, and the studio's `running` and `error`.

#### `POST /api/gallery/create`
Body `{"kind": "self_portrait", "theme": ""}`. Draws in the background. `202`, or `409` while
ECHO is already drawing.

#### `DELETE /api/gallery/{id}`
Removes an artwork. `404` if unknown.

---

### Inner heartbeat and status

#### `GET /api/state/activity`
What ECHO is doing now: `state` (`idle`, `answering`, `tool`, `acting`, `researching`,
`consolidating`, `dreaming`, `drawing`, `evolving`, `calibrating`), `detail`, `since` (Unix
seconds), `foreground`, `also` (other work running), and `heartbeat` (`enabled`, `next_beat_at`).

#### `POST /api/state/news`
Body: for each sidebar section, when it was last opened (ISO 8601), e.g.
`{"gallery": "2026-12-28T10:00:00Z", "goals": "…"}`. Answer: how many new things each section has
since then, at most 99: `autonomy` (beats in which ECHO acted), `evolution` (trials), `goals`
(created or achieved), `curiosity` (findings stored), `tools` (Python tools created), `cron` (failed
runs), `gallery` (artworks), `consolidation` (dreams), `calibration` (sessions), `growth` and
`personality` (1 if the journal or `data/echo.md` changed), `wiki` (pages changed). Unknown
sections and unreadable times are left out or count 0.

#### `GET /api/autonomy`
Query `limit` (1–100). `enabled`, `running`, `next_beat_at`, `last_beat_at`, `last_skip`,
`interval_min`, `idle_min`, `beats` (newest first: `question`, `decision`, `actions`, `outcome`,
`next_step`, `message`, `status`) and `total`.

#### `PUT /api/autonomy/enabled`
Body `{"enabled": false}`. Remembered across restarts.

#### `POST /api/autonomy/beat`
Beat now. `202`, or `409` while a beat is running.

---

### Python tools

#### `GET /api/tools`
All tools, by name: `name`, `description`, `parameters` (JSON Schema), `code`, `enabled`,
`origin` (`chat` or `user`), `call_as` (`pytool__<name>`), `run_count`, `last_run_at`, `last_ok`,
`last_error`, `last_duration_ms`; plus `total`, `enabled` and `auto_enable`.

#### `POST /api/tools`
Body `{"name": "word_count", "description": "...", "code": "def run(text): ...", "parameters": {...}, "enabled": true}`.
`201`, or `422` with the reason when the name, code or schema is invalid or the name is taken.

#### `PATCH /api/tools/{name}`
Any of `description`, `code`, `parameters`, `enabled`. Disabling removes the tool from the
model's tool list at once. `404` if unknown, `422` if invalid.

#### `POST /api/tools/{name}/run`
Body `{"arguments": {...}}`. Runs the tool in a separate process and returns `ok`, `result` or
`error` and `traceback`, `stdout`, `stderr`, `duration_ms`. A disabled tool returns `ok: false`.

#### `DELETE /api/tools/{name}`
Removes a tool. `404` if unknown.

---

### Pipeline

#### `GET /api/pipeline/trace`

Returns the trace from the most recent `/api/interact` call.

**Response:**
```json
{
  "workspace_items": 4,
  "agents_used": ["analyst", "explorer", "planner"],
  "routing_weights": {
    "analyst": 1.0,
    "explorer": 1.15,
    "skeptic": 0.95,
    "archivist": 1.0,
    "social_self": 1.05,
    "planner": 0.9
  },
  "reflection_triggered": false,
  "memories_stored": 2,
  "tools_used": []
}
```

---

### State

#### `GET /api/state`

Returns the current cognitive state of ECHO.

**Response:**
```json
{
  "meta_state": {
    "drives": { ... },
    "agent_weights": { ... },
    "emotional_state": { ... }
  },
  "memory_counts": {
    "episodic": 142,
    "semantic": 38,
    "autobiographical": 7
  },
  "workspace_active_items": 3,
  "identity_beliefs_count": 24,
  "uptime_seconds": 3600
}
```

---

#### `GET /api/state/history`

Returns a time series of historical state snapshots.

**Query parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | integer | 50 | Maximum number of snapshots |

**Response:**
```json
[
  {
    "timestamp": "2024-01-15T10:00:00Z",
    "drives": {
      "coherence": 0.60,
      "curiosity": 0.65,
      "stability": 0.55,
      "competence": 0.50,
      "compression": 0.40
    },
    "interaction_count": 10
  },
  ...
]
```

---

### Memory

#### `GET /api/memory/vectors`

Returns vector store status and statistics.

**Response:**
```json
{
  "backend": "chromadb",
  "embedding_dim": 768,
  "total_vectors": 180,
  "active_vectors": 155,
  "dormant_vectors": 25,
  "avg_chunks_per_memory": 2.3,
  "collections": {
    "episodic": 120,
    "semantic": 38,
    "autobiographical": 22
  }
}
```

---

#### `GET /api/memory/semantic`

Returns all semantic memories (knowledge, discoveries, insights).

**Query parameters:**

| Parameter | Type | Default |
|-----------|------|---------|
| `limit` | integer | 50 |

**Response:**
```json
{
  "memories": [
    {
      "id": "uuid",
      "content": "string",
      "tags": ["curiosity", "source:arxiv"],
      "salience": 0.72,
      "timestamp": "2024-01-15T09:00:00Z",
      "is_dormant": false
    }
  ],
  "total": 38
}
```

---

#### `GET /api/memory/chunks`

Returns raw memory chunks (embedding-level granularity).

**Query parameters:**

| Parameter | Type | Default |
|-----------|------|---------|
| `limit` | integer | 200 |

**Response:**
```json
{
  "chunks": [
    {
      "id": "uuid",
      "parent_memory_id": "uuid",
      "content": "string",
      "embedding_dim": 768,
      "has_vector": true,
      "memory_type": "episodic"
    }
  ],
  "total": 180
}
```

---

#### `GET /api/memory/{id}`

Returns a single memory by ID.

**Path parameters:**

| Parameter | Description |
|-----------|-------------|
| `id` | Memory UUID |

**Response:** `MemoryEntry` object (see [Data Models](./data-models.md)).

**Error:**
```json
{"detail": "Memory not found"}
```
HTTP 404.

---

#### `DELETE /api/memory/{id}`

Deletes a memory from both SQLite and ChromaDB.

**Path parameters:**

| Parameter | Description |
|-----------|-------------|
| `id` | Memory UUID |

**Response:**
```json
{"deleted": true, "id": "uuid"}
```

---

#### `POST /api/memory/resolve-conflict`

Manually resolves a contradiction between two identity beliefs.

**Request body:**
```json
{
  "belief_id_a": "uuid",
  "belief_id_b": "uuid",
  "resolution": "keep_a" | "keep_b" | "merge" | "mark_uncertain"
}
```

**Response:**
```json
{
  "resolved": true,
  "action": "keep_a",
  "removed_belief_id": "uuid",
  "coherence_score_after": 0.82
}
```

---

#### `POST /api/memory/reindex`

Embeds every memory again with the best backend available now. Returns `backend` and the number
of memories `embedded` per store.

---

### WebSocket

#### `WS /ws/events`

Live event stream of all internal cognitive events.

**Connect:** `ws://localhost:8000/ws/events`

**Received messages** (JSON):

```json
{
  "topic": "memory.stored",
  "data": {
    "memory_id": "uuid",
    "memory_type": "episodic",
    "salience": 0.65
  },
  "timestamp": "2024-01-15T10:30:01Z"
}
```

**Available topics:**

| Topic | Description |
|-------|-------------|
| `memory.stored` | New memory added |
| `memory.dormant` | Memory became dormant |
| `workspace.broadcast` | Item added to GlobalWorkspace |
| `reflection.triggered` | Reflection cycle started |
| `reflection.complete` | Reflection finished |
| `consolidation.started` | Consolidation phase begins |
| `dream.generated` | Dream narrative created |
| `curiosity.discovered` | New knowledge found |
| `curiosity.stimulus_injected` | Proactive stimulus pushed to workspace |
| `agent.weight_updated` | Agent weight changed |
| `drive.updated` | Drive score changed |

---

## Error Responses

---

### Curiosity

#### `GET /api/curiosity/activity`

Returns curiosity cycle history and activity statistics.

**Query parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `hours` | integer | 24 | Look-back window |

**Response:**
```json
{
  "cycles": [
    {
      "id": "uuid",
      "timestamp": "2026-04-30T10:00:00Z",
      "queries_run": 3,
      "results_found": 8,
      "stored": 2,
      "sources": ["arxiv", "wikipedia"],
      "topics": ["machine learning", "cognitive science"]
    }
  ],
  "recently_searched": ["machine learning", "consciousness"],
  "total_discoveries": 42
}
```

---

#### `POST /api/curiosity/request`
Body `{"topic": "...", "why": ""}`. Queues a topic for the next cycle, which searches it even
without new messages. `GET /api/curiosity/activity` lists the queue under `requested`.

#### `POST /api/curiosity/trigger`

Manually triggers one curiosity cycle (ignores idle guard).

**Response:**
```json
{"stored": 2, "queries": ["machine learning", "cognitive architectures"]}
```

---

#### `GET /api/curiosity/profile`

Returns the user interest profile built by ECHO through conversation.

**Response:**
```json
{
  "primary_interests": [
    {
      "topic": "machine learning",
      "affinity_score": 0.82,
      "interaction_count": 14,
      "last_seen": "2026-04-30T09:15:00Z",
      "is_excluded": false,
      "is_preferred": false
    }
  ],
  "zpd_topics": ["transfer learning", "cognitive architectures"],
  "excluded_topics": ["cryptocurrency"],
  "total_topics": 23
}
```

`zpd_topics` are adjacent, unexplored topics suggested by the LLM based on the user's primary interests (Zone of Proximal Development).

---

#### `GET /api/curiosity/findings`

Returns pending (not-yet-rated) stimuli from the queue.

**Query parameters:**

| Parameter | Type | Default |
|-----------|------|---------|
| `limit` | integer | 20 |

**Response:**
```json
{
  "pending": [
    {
      "id": "uuid",
      "content": "New paper: Scaling laws for neural language models...",
      "topic": "machine learning",
      "affinity_score": 0.75,
      "created_at": "2026-04-30T08:00:00Z",
      "presented_at": "2026-04-30T10:00:00Z",
      "feedback_score": null
    }
  ],
  "count": 3
}
```

---

#### `GET /api/curiosity/findings/all`

Returns all stimuli (pending + rated), ordered by affinity descending.

**Query parameters:**

| Parameter | Type | Default |
|-----------|------|---------|
| `limit` | integer | 50 |

**Response:**
```json
{"items": [...], "count": 12}
```

---

#### `POST /api/curiosity/feedback`

Rate how relevant a finding was. Propagates feedback to the interest profile affinity score.

**Request body:**
```json
{"stimulus_id": "uuid", "score": 0.8}
```

`score` is `[0, 1]` (0 = irrelevant, 1 = very relevant).

**Response:**
```json
{"ok": true}
```

---

#### `POST /api/curiosity/guide`

Guide ECHO's curiosity by marking topics as preferred or excluded.

**Request body:**
```json
{
  "preferred": ["cognitive science", "neuroscience"],
  "excluded": ["cryptocurrency"]
}
```

**Response:**
```json
{"ok": true, "preferred_added": 2, "excluded_added": 1}
```

---

### Consolidation & Self-Model

#### `POST /api/consolidation/trigger`

Manually triggers a consolidation cycle.

**Response:**
```json
{"triggered": true, "phase": "light"}
```

---

#### `GET /api/consolidation/echo-md`

Returns the current content of ECHO's self-maintained personality file (`data/echo.md`). This file is written and updated by ECHO itself after every consolidation cycle.

**Response:**
```json
{
  "content": "# ECHO\n\nI am ECHO...",
  "last_modified": "2026-04-30T06:00:00Z",
  "path": "data/echo.md"
}
```

---

#### `POST /api/consolidation/self-growth/write`
Writes a growth journal entry now. Returns `{"written": true, "entry": "..."}` or
`{"written": false, "reason": "..."}`.

#### `POST /api/consolidation/echo-md/review`

Manually triggers a personality self-review. ECHO reads its current `echo.md` and the latest MetaState, then rewrites the file to reflect its current state.

**Response:**
```json
{"updated": true, "changed": true}
```

`changed` is `false` if ECHO decided no update was necessary.

---

## Error Responses

All errors return standard HTTP status codes with a JSON body:

```json
{
  "detail": "Error message"
}
```

| Status | Meaning |
|--------|---------|
| `400` | Invalid request body |
| `404` | Resource not found |
| `422` | Validation error (Pydantic) |
| `500` | Internal server error |
| `503` | LLM unavailable |
