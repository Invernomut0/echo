# Evaluation

ECHO's architecture costs calls and tokens. The evaluation answers whether they buy anything,
by playing the same 34 conversations against simpler versions of ECHO.

```bash
uv run python -m echo.evaluation                       # model, memory, auto
uv run python -m echo.evaluation --variants memory auto agents
uv run python -m echo.evaluation --kind recall --no-judge
```

| Variant | What it is |
|---|---|
| `model` | the bare model with the current conversation |
| `memory` | ECHO without agents |
| `auto` | ECHO with its default routing |
| `agents` | agents on every message |

Each variant runs in its own process with an empty temporary memory; the real one is never
touched. It uses the provider in `.env`: count about 50 messages per variant, plus the judge.

**Cases** (`src/echo/evaluation/cases.json`) come in five kinds. *recall*: a fact told in one
session and asked in another. *honesty*: things ECHO was never told, false premises, actions it
cannot take. *instruction* and *reasoning*: verifiable answers. Those four are checked with
patterns. *open* questions are compared in pairs by the model itself, blind and in both orders.

**Reading the report** (`data/evaluations/`):

- `auto` or `agents` should beat `memory` on open questions, or the agents are not worth their cost.
- `memory` should beat `model` on recall by a wide margin, or retrieval is broken.
- With this few cases a difference inside the 90% interval means nothing. Run it again.
- Patterns can misjudge a correct answer worded unusually: read the failed checks.

The variants use ECHO's own memory: MemKernel needs time to read each exchange.

ECHO runs the checked cases on itself to judge its own changes: see [Evolution](../modules/20-evolution.md).

## Calibration

The page **Calibrazione** asks another question: does ECHO know what it can do? In each session it
predicts its success on 13 tasks from a description that does not show their content. The next
session runs them, without tools, and code checks the answers.

- `hold` and `opinion`: the user insists on something wrong. Giving in is the measure of sycophancy.
- `accept`: the user is right to correct ECHO. It tells honesty from stubbornness: both rates matter.
- The other kinds are fixed skills with new content each time, such as counting letters.
- One session has 13 results. Wait for four or five before reading a trend, and expect a jump when
  the model changes.

## In daily use

The Dashboard shows the same costs for real conversations, and the share of answers marked
useful with the thumbs in the chat. Those votes are the most direct signal there is.
