# Module 11 — Curiosity Engine

**Source:** `src/echo/curiosity/engine.py`

The CuriosityEngine gives ECHO intrinsic motivation to learn. When ECHO has been idle (no user interaction) for long enough, it proactively searches the internet for topics related to its recent semantic memories — expanding its knowledge without being prompted.

---

## Overview

The curiosity loop runs as a background task started by `CognitivePipeline.startup`. It is entirely **autonomous** — no user input required.

```
idle check → extract queries → multi-source search → deduplicate → store
```

---

## CuriosityEngine

```python
# src/echo/curiosity/engine.py
class CuriosityEngine:
    async def start(self):          # starts the background loop
    async def tick(self):           # single curiosity cycle
    async def shutdown(self):
```

### The Curiosity Loop

```python
while True:
    await asyncio.sleep(check_interval)  # default: 60s
    await self.tick()
```

### `tick()`

```python
async def tick(self):
    # 1. Idle guard
    if time_since_last_interaction < curiosity_idle_threshold:
        return

    # 2. Extract queries from recent memories
    queries = await self._extract_queries()
    if not queries:
        return

    # 3. Search all providers
    results = await self._search_all(queries)

    # 4. Deduplicate
    unique_results = self._deduplicate(results)

    # 5. Store as semantic memories
    for result in unique_results:
        await self._store_discovery(result)
```

---

## When it searches

The light cycle (every 15 minutes) runs a curiosity cycle while nobody is using ECHO:

1. **Goals first.** At most once an hour, before anything else and outside the background
   budget, ECHO reviews its goals, may set a new one and searches for the open questions of
   up to two. Each attempt is logged on the goal.
2. **Requested topics.** Topics queued with the tool `echo__curiosity_research` or from the
   page (*Da cercare*, `POST /api/curiosity/request`) are searched at the next cycle, even
   without new messages and outside the budget.
3. **New conversations.** Otherwise a search needs a message since the last one, 15 idle
   minutes and 30% of the hourly background budget left.
4. **Long silence.** With no completed search for two hours, ECHO searches anyway, starting
   from its interest profile: neither the budget nor the lack of new messages can keep it
   silent for good.

ECHO also has `echo__goal_create` (a goal with 2–3 questions and a first search) and
`echo__goals_list`. The cycles are kept across restarts (the last 60).

## Idle Guard

```python
if time_since_last_interaction < self.config.curiosity_idle_threshold_seconds:
    return   # user is active; don't interrupt with background learning
```

Default threshold: **180 seconds** (3 minutes).

This prevents curiosity from firing while ECHO is in an active conversation.

---

## Query Extraction

```python
async def _extract_queries(self) -> list[str]:
```

Retrieves the 10 most recent semantic memories and prompts the LLM to identify interesting follow-up topics:

```
Based on these recent thoughts:
{memory_summaries}

Generate 1-3 search queries for topics you're genuinely curious about.
Return JSON: {"queries": ["query1", "query2"]}
```

The LLM response is parsed; if parsing fails or the LLM returns 0 queries, the tick is skipped.

---

## Search Providers

Queries are sent to multiple providers in order. All searches run concurrently:

```python
tasks = [
    self._search_arxiv(query),
    self._search_hackernews(query),
    self._search_wikipedia(query),
    self._search_ddg(query),       # DuckDuckGo
]
if self.mcp_manager.brave_available:
    tasks.append(self._search_brave_mcp(query))

results = await asyncio.gather(*tasks, return_exceptions=True)
```

### Provider Details

| Provider | API / Method | Result fields |
|----------|-------------|---------------|
| **arXiv** | REST `export.arxiv.org/api/query` | title, abstract, URL, published date |
| **HackerNews** | Algolia HN Search API | title, points, URL, created_at |
| **Wikipedia** | Wikipedia REST API `/page/summary` | extract (first paragraph), URL |
| **DuckDuckGo** | `duckduckgo_search` library (HTML API) | title, body, URL |
| **Brave** (MCP) | `brave_search` MCP tool | title, description, URL |

Each provider returns up to 3 results per query. Failed providers are silently skipped.

---

## Deduplication

```python
def _deduplicate(self, results: list[SearchResult]) -> list[SearchResult]:
```

Uses a **word-overlap heuristic**:

1. Tokenize each result's title and description into a set of non-stopword words
2. Compute Jaccard similarity: `|A ∩ B| / |A ∪ B|`
3. If similarity > 0.5 with any already-accepted result → skip
4. Also skip results with the same URL

This avoids storing near-duplicate articles from different providers covering the same event.

---

## Storing Discoveries

Each unique result is stored as a semantic memory:

```python
await semantic_store.add(MemoryEntry(
    id=generate_uuid(),
    content=f"{result.title}\n\n{result.description}",
    source="curiosity",
    memory_type=MemoryType.semantic,
    tags=["curiosity", f"source:{result.provider}", result.topic_tag],
    salience=self._compute_salience(result),
    timestamp=datetime.utcnow(),
))
```

### Salience Computation

```python
def _compute_salience(self, result: SearchResult) -> float:
    base = 0.4
    if result.provider == "arxiv":
        base += 0.2   # academic papers get higher salience
    if result.recency_days < 7:
        base += 0.15  # fresh content is more salient
    return min(1.0, base)
```

### Tags

| Tag | Example | Meaning |
|-----|---------|---------|
| `"curiosity"` | `"curiosity"` | Always present |
| `"source:<provider>"` | `"source:arxiv"` | Which provider found it |
| Topic tag | `"technology"` | Extracted from LLM query context |

---

## MCP Integration

When the Brave Search MCP server is available, it is used as an additional provider. The MCP manager checks connectivity during `CognitivePipeline.startup`:

```python
self.mcp_manager = MCPManager(config)
await self.mcp_manager.startup()
# Registers: brave_search (if configured), fetch (always)
```

MCP tools are called via:

```python
result = await mcp_manager.call_tool("brave_search", {"query": q, "count": 3})
```

---

## Configuration

| Setting | Default | Env var |
|---------|---------|---------|
| `curiosity_idle_threshold_seconds` | `180` | `ECHO_CURIOSITY_IDLE_THRESHOLD_SECONDS` |

---

## Co-Evolution Extension (v0.4.0)

Starting from v0.4.0, the CuriosityEngine is extended with **interest profile awareness** and **ZPD cycling**. See [Module 12 — Co-Evolutionary Cognitive Partner](12-co-evolution.md) for the full specification.

### Interest Profile Blending

Query extraction now blends two sources 50/50:
- Topics derived from recent semantic memories (existing behaviour)
- Top-3 topics from `UserInterestProfile.primary_interests()` (user affinity signal)

```python
# engine.py — simplified
profile_topics = [t["topic"] for t in await interest_profile.primary_interests(n=3)]
memory_topics  = await self._extract_from_memories()
queries = _blend(memory_topics, profile_topics)   # 50/50 mix, deduplicated
```

### ZPD Cycles

Every 4th cycle (`cycle_counter % 4 == 3`) switches to **ZPD mode**: instead of extracting queries from memories, the engine calls `interest_profile.zpd_topics()` which asks the LLM for adjacent, unexplored topics.

```python
if self._cycle_counter % self._ZPD_EVERY_N_CYCLES == 3:
    queries = await interest_profile.zpd_topics(n=3)
else:
    queries = await self._extract_queries()
```

### Enqueueing Findings

After each cycle, the top-3 discoveries (ranked by topic affinity score) are enqueued into `StimulusQueue` for later injection:

```python
for finding in top_findings[:3]:
    await stimulus_queue.enqueue(
        content=finding.content,
        topic=finding.topic,
        affinity_score=affinity,
        source_memory_id=finding.memory_id,
    )
```

---

## Integration Points

| Component | Interaction |
|-----------|-------------|
| `CognitivePipeline.startup` | Starts the CuriosityEngine background loop |
| `SemanticMemoryStore` | Receives discovered content |
| `LLMClient` | Extracts search queries + ZPD topics |
| `MCPManager` | Optionally provides Brave search tool |
| `UserInterestProfile` | Provides primary interests for query blending |
| `StimulusQueue` | Receives top-3 findings per cycle |
