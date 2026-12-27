# Module 20: Evolution

**Source:** `src/echo/evolution/`, `src/echo/self_modification/`, `scripts/echo_guard.py`

ECHO looks for its own weak points, tries a change on a copy of itself and keeps what measurably
helps. Nobody approves the change. Whatever is kept can be undone, by ECHO or by you.

Everything is visible on the page **Evoluzione**: what it wants to improve, every trial with its
numbers and diff, the parameters it changed, its values, and a button to go back.

## Turning it on

```env
EVOLUTION_ENABLED=true            # tune its own parameters
SELF_MODIFICATION_ENABLED=true    # also change its own code
```

Start ECHO with `./start.sh`, which also starts the guard. Changes to the code need the guard, the
`dev` extra (installed by `start.sh`) and no uncommitted changes in `src/echo`: a trial starts from
the last commit.

Each step of a trial (an evaluation, a check, one model call while writing code) may take up
to `EVOLUTION_TIMEOUT_S` seconds, one hour by default. A trial is interrupted, and recorded as
such, when ECHO restarts or reloads while it runs: in development `uvicorn --reload` does it at
every saved file.

Trials start with the problems ECHO made goals of, and each one shows on its goal as an action,
*in corso* while it runs and then with its result.

A trial replays 40 messages, or up to four times as many if the first round is promising. It
starts when ECHO has been idle for 15 minutes and freezes while you are talking to it.

## One trial

```
evidence → agenda → proposal → trial on a copy → decision → promotion → watch
                                                     ↓                     ↓
                                                 discarded            rolled back
```

1. **Evidence** (`agenda.py`). Tracebacks from ECHO's own code, answers voted down, corrections
   from the user, failed evaluation cases, calibration results, ideas ECHO noted during a
   conversation (`echo__evolution_suggest`). Network and provider errors are left out: no change to
   the code fixes them.
2. **Agenda.** Severity × how much ECHO's drives care × how often trials in that area have worked.
   When nothing is wrong, a small random variation keeps evolution going.
3. **Proposal.** Parameters first; code after two attempts in vain, or at once for a traceback.
4. **Decision** (`fitness.py`), by code and never by the model that proposed the change.

### Parameters

`params.py` lists what can be tuned and within which bounds: memories recalled, history, thoughts
shown to the model, temperature, when agents are consulted, and a short piece of advice ECHO writes
to itself. The current and the changed version answer the same conversations. A change is kept if it
wins more cases than it loses in each of two separate rounds, or if it uses at least 15% fewer
tokens at the same quality.

### Code

1. The model reads the evidence, picks the files, reads them and writes exact edits plus a test.
2. The new test must fail on the current code and pass on the new one.
3. ruff, mypy, the test suite, a real server start and, for the interface, the build must pass.
   The server starts on a database made by the current version, so a missing migration shows.
   All of this runs in a temporary worktree, inside the macOS sandbox: no writing elsewhere, no
   network, no access to `.env`, `data/`, SSH keys or the running ECHO. On Linux there is no
   sandbox, only an environment without secrets.
4. The evaluation must not get worse. Here the code may reach the model, with that provider's key.
5. The guard fast-forwards the branch, waits for ECHO to answer with the new version and pushes.
   It publishes with git's own credentials for github.com — the account active in `gh`, if
   `gh auth setup-git` was run — and falls back to `GITHUB_TOKEN` in `.env`. If that account cannot
   write to the repository, the change stays active locally and the page says it was not published.

A failed check goes back to the model, which has three attempts.

## Undoing

| When | What happens |
|---|---|
| The new version does not start | The guard waits four minutes, then reverts the commit |
| ECHO stops answering within 15 minutes | The guard reverts |
| Answers fail more often, are voted down, or the changed files raise new errors | ECHO rolls back |
| You press **Torna indietro** | Parameters return at once; code is reverted and ECHO restarts |

Code is undone with a new commit: history is never rewritten and nothing is force-pushed. Your
unsaved edits stay where they are. If you are editing the very lines to undo, the guard tries again
every few seconds, and the page says the change is in force but broken.

The guard publishes only when every unpublished commit is ECHO's own (they carry an `ECHO-Trial`
line) and GitHub has nothing the local branch lacks. Otherwise the change stays active here and the
page says why it was not published. `EVOLUTION_PUSH=false` never publishes.

## What it cannot change

`self_modification/limits.py` lists it: the evaluation and its cases, existing tests, the guard, the
budget, permissions, configuration, database schema and that file itself. ECHO checks the list when
it writes a change, and the guard checks it again. An agent that can move its own yardstick improves
by moving the yardstick.

A third of the evaluation cases is held out: ECHO learns how many it passed, never which. They are
in the repository, so this is a precaution against fooling itself, not a secret.

During a conversation ECHO can write only in `notes/`.

## Goals

Each goal has a way to be checked (`memory/goal_metrics.py`), and only that check can close it as
achieved.

| Kind | Reached when |
|---|---|
| Knowledge | every question has an answer whose quote is really in the source |
| Problem | the error has not come back for 48 hours after a fix |
| Evaluation, calibration | the pass rate reaches the target |
| Yours, without a check | you say so |

Goals run out of attempts or time as *abandoned*, with the reason. ECHO chooses its own from what its
drives insist on, its values and what happened lately, and pursues them even if nobody writes to it.

## Values

`charter.py` holds a few values in ECHO's words. They are in its prompt and guide its goals. Once a
week it may change one, saying which experience justifies it; earlier versions can be restored. They
are not a safety mechanism: the limits above do not depend on them.

## Storage

`evolution_trials`, `evolution_params`, `evolution_charter`, `evolution_signals`, `evolution_evals` and
`runtime_state` (timers and counters that survive a restart) in SQLite. ECHO and the guard exchange
files in `data/evolution/`.
