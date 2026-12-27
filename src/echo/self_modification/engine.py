"""SelfModificationEngine — ECHO improves its own codebase autonomously.

Flow per ciclo:
1. Valuta opportunità miglioramento (da reflection insights, curiosity, goals)
2. LLM progetta la modifica (file + diff) sull'intero repository
3. Applica la modifica in un worktree temporaneo, su un branch dedicato
4. Valida la sintassi ed esegue i test unitari: se falliscono, la scarta
5. Commit sul branch, push del solo branch e pull request in bozza
6. Notifica Telegram

Vincoli di sicurezza:
- Spento di default (SELF_MODIFICATION_ENABLED=true per attivarlo)
- Non tocca mai il branch corrente né i file in uso: decide l'utente se fare merge
- NON può toccare i percorsi in _FORBIDDEN: segreti, dati, test e regole di sicurezza
- Max 1 modifica ogni 6 ore
"""

from __future__ import annotations

import json
import logging
import re
import time as _time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Lazy — imported here to avoid circular at module load, used in _forbidden check
def _repo_root() -> Path:
    from echo.self_modification.git_ops import repo_root  # noqa: PLC0415
    return repo_root()

logger = logging.getLogger(__name__)

_COOLDOWN_S: float = 21600.0   # 6 hours between modifications
# Files/dirs ECHO must never touch autonomously
_FORBIDDEN = {
    # This file — ECHO cannot modify its own modification engine
    "src/echo/self_modification/engine.py",
    # The rules that contain it
    "src/echo/self_modification/git_ops.py",
    "src/echo/api/security.py",
    "src/echo/core/subprocess_env.py",
    "scripts/mcp_echo_workspace.py",
    "scripts/mcp_bash_server.py",
    "data/mcp.json",
    ".github",
    # A change must pass these tests, so it may not edit them
    "tests",
    # Secrets and runtime data
    ".env",
    "data/sqlite",
    "data/chroma",
    # Lock files (managed by uv/npm)
    "uv.lock",
    "frontend/package-lock.json",
    "frontend/node_modules",
}

_SYSTEM_PROMPT = """\
You are ECHO's autonomous self-improvement module. You have full access to your entire \
repository and can modify any file listed in AVAILABLE FILES below.

ECHO is a cognitive AI system with: memory (episodic/semantic/wiki), 6 specialist agents, \
curiosity engine, consolidation heartbeat, self-modification, cron scheduler, Telegram \
integration, and a React frontend.

YOUR ONLY OUTPUT MUST BE A SINGLE JSON OBJECT — no narrative, no markdown, no explanation.
If you output anything other than pure JSON you will cause a parse error and the modification \
will be aborted.

Constraints:
- You can modify ANY file listed in AVAILABLE FILES (src/, frontend/src/, scripts/, docs/, \
  notes/, start.sh, etc.)
- NEVER touch: .env, data/, tests/, src/echo/self_modification/
- One file, one change, < 80 lines delta
- Python .py files must pass ast.parse; TypeScript/TSX should be valid
- Prefer fixing a real bug or a measurable problem. Do not add notes, warnings or \
  sections to documentation: if there is no real problem, answer should_modify false
- old_snippet is mandatory for code

Output format (respond ONLY with this JSON, nothing else):
{{"should_modify": true, "file_path": "relative/path/from/repo/root", "description": "short description", "rationale": "why this improves ECHO", "old_snippet": "exact string to find and replace (empty if appending)", "new_snippet": "replacement string", "slug": "kebab-slug"}}

If no worthwhile change exists:
{{"should_modify": false}}"""

_EVAL_PROMPT = """\
AVAILABLE FILES IN src/echo/:
{file_listing}

MY INTERNAL STATE:

RECENT INSIGHTS:
{reflection_insights}

ACTIVE GOALS:
{active_goals}

RECENT PATTERNS:
{patterns}

KNOWLEDGE GAPS (low-confidence beliefs):
{knowledge_gaps}

CURIOSITY TOPICS:
{curiosity_topics}

PREVIOUS SELF-MODIFICATIONS (skip these files/changes):
{previous_mods}

RESPOND WITH ONLY A JSON OBJECT. No text before or after. No markdown fences.
Pick ONE small improvement from the files listed above, or return {{"should_modify": false}}."""


class SelfModificationEngine:
    """ECHO's autonomous self-improvement module."""

    def __init__(self) -> None:
        # Seeded from the current clock, not 0.0: _time.monotonic() counts from
        # boot, so a zero sentinel means "cooldown already expired" on a host that
        # has been up longer than _COOLDOWN_S — ECHO would commit a code change
        # minutes after every restart.
        self._last_modified: float = _time.monotonic()
        self._modification_history: list[dict[str, Any]] = []

    def reset_cooldown(self) -> None:
        """Expire the cooldown so the next evaluation runs (manual cron trigger)."""
        self._last_modified = _time.monotonic() - _COOLDOWN_S

    async def evaluate_and_modify(self, pipeline: Any) -> dict[str, Any] | None:
        """Run one evaluation cycle. Returns modification result dict or None."""
        from echo.core.llm_client import llm  # noqa: PLC0415
        from echo.core.user_activity import is_active as _ua  # noqa: PLC0415
        from echo.integrations.telegram_send import broadcast  # noqa: PLC0415
        from echo.core.config import settings  # noqa: PLC0415

        if not settings.self_modification_enabled:
            return None

        # Cooldown
        if _time.monotonic() - self._last_modified < _COOLDOWN_S:
            remaining = int(_COOLDOWN_S - (_time.monotonic() - self._last_modified))
            logger.debug("SelfMod: cooldown %ds remaining", remaining)
            return None

        # Never during active user session
        if _ua():
            return None

        # Charge the cooldown against the *attempt*, not only a successful commit.
        # Every early return below (LLM says no, forbidden path, snippet not found,
        # validation or commit failure) still costs a full multi-thousand-token
        # evaluation, and leaving the clock untouched re-ran it on every 5-minute
        # heartbeat — ~288 evaluations/day instead of the documented ≤4.
        self._last_modified = _time.monotonic()

        # Build context
        try:
            context = await self._build_context(pipeline)
        except Exception as exc:  # noqa: BLE001
            logger.warning("SelfMod: context build failed: %s", exc)
            return None

        # LLM evaluation
        try:
            lang = settings.echo_language
            lang_note = f"\nIMPORTANT: Write description, rationale, and any text values in language: {lang}."
            raw = await llm.chat(
                [
                    {"role": "system", "content": _SYSTEM_PROMPT + lang_note},
                    {"role": "user", "content": _EVAL_PROMPT.format(**context)},
                ],
                temperature=0.15,   # very low — must produce JSON, not narrative
                max_tokens=900,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("SelfMod: LLM evaluation failed: %s", exc)
            return None

        # Parse
        try:
            text = raw.strip()
            if text.startswith("```"):
                lines = text.splitlines()
                ef = next((i for i, l in enumerate(lines[1:], 1) if l.strip() == "```"), None)
                text = "\n".join(lines[1:ef] if ef else lines[1:]).strip()
            s = text.find("{"); e = text.rfind("}")
            if s == -1 or e == -1:
                return None
            plan = json.loads(text[s:e+1])
        except Exception as exc:  # noqa: BLE001
            logger.warning("SelfMod: JSON parse failed: %s", exc)
            return None

        if not plan.get("should_modify"):
            logger.info("SelfMod: no modification warranted this cycle")
            return None

        file_path = (plan.get("file_path") or "").strip()
        if not file_path:
            return None

        # Security checks — block forbidden paths, allow everything else in repo.
        # Resolve FIRST, then match: comparing the raw LLM string let
        # "src/echo/self_modification/./engine.py" and "./.env" slip past the
        # forbidden set while still resolving to the real protected files. Path
        # containment is checked with relative_to rather than a string prefix,
        # which would also accept a sibling directory sharing the repo's name.
        _root = _repo_root().resolve()
        try:
            abs_path = (_root / file_path).resolve()
            rel_path = abs_path.relative_to(_root)
        except (ValueError, OSError):
            logger.warning("SelfMod: rejected path outside repo: %s", file_path)
            return None

        rel_str = rel_path.as_posix()
        for forbidden in _FORBIDDEN:
            if rel_str == forbidden or rel_str.startswith(forbidden + "/"):
                logger.warning("SelfMod: rejected forbidden path: %s (matched %s)", rel_str, forbidden)
                return None

        # is_file, not exists: a directory passes exists() and then blows up in
        # read_text() as an opaque generic failure.
        if not abs_path.is_file():
            logger.warning("SelfMod: file does not exist: %s", rel_str)
            return None

        # Use the normalised form from here on (git add, notes, history).
        file_path = rel_str

        old_snippet = plan.get("old_snippet", "")
        new_snippet = plan.get("new_snippet", "")
        description = plan.get("description", "autonomous improvement")
        rationale = plan.get("rationale", "")
        slug = plan.get("slug", "improvement")

        now = datetime.now(UTC)
        slug = re.sub(r"[^a-z0-9]+", "-", str(slug).lower()).strip("-")[:40] or "improvement"
        branch = f"echo/auto/{now.strftime('%Y%m%d-%H%M')}-{slug}"
        try:
            url = await self._propose(
                branch, file_path, old_snippet, new_snippet, description, rationale
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("SelfMod: '%s' not proposed: %s", description, exc)
            return None

        mod_record = {
            "timestamp": now.isoformat(),
            "file": file_path,
            "description": description,
            "slug": slug,
            "branch": branch,
            "url": url,
            "pushed": bool(url),
        }
        self._modification_history.append(mod_record)
        if len(self._modification_history) > 20:
            self._modification_history.pop(0)

        where = url or f"branch locale {branch}"
        try:
            await broadcast(
                f"🔧 Propongo una modifica al mio codice, da approvare.\n\n"
                f"**File:** `{file_path}`\n**Cosa:** {description}\n\n"
                f"**Perché:** {rationale}\n\n{where}"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("SelfMod: Telegram notify failed: %s", exc)

        logger.info("SelfMod: proposed '%s' on %s (%s)", description, branch, where)
        return mod_record

    async def _propose(
        self,
        branch: str,
        file_path: str,
        old_snippet: str,
        new_snippet: str,
        description: str,
        rationale: str,
    ) -> str | None:
        """Apply, test, commit and publish one change on its own branch.

        Returns the pull request URL, or None when no GitHub token is configured and the
        commit stays on a local branch. Raises when any step fails.
        """
        from echo.core.config import settings  # noqa: PLC0415
        from echo.self_modification import git_ops  # noqa: PLC0415

        async with git_ops.isolated_worktree(branch) as tree:
            target = tree / file_path
            if not target.is_file():
                raise RuntimeError(f"{file_path} is not committed on the current branch")
            original = target.read_text(encoding="utf-8")
            if old_snippet:
                if old_snippet not in original:
                    raise RuntimeError(f"old_snippet not found in {file_path}")
                modified = original.replace(old_snippet, new_snippet, 1)
            elif file_path.endswith(".md"):
                modified = original.rstrip("\n") + "\n\n" + new_snippet + "\n"
            else:
                # Blind appends are how start.sh collected code that ran after its end.
                raise RuntimeError("a code change must name the snippet it replaces")
            if modified == original:
                raise RuntimeError("the change is empty")
            target.write_text(modified, encoding="utf-8")

            validate = (
                git_ops.validate_python if file_path.endswith(".py")
                else git_ops.validate_structured
            )
            ok, err = await validate(str(target))
            if not ok:
                raise RuntimeError(f"validation failed: {err}")
            ok, output = await git_ops.run_tests(tree)
            if not ok:
                raise RuntimeError(f"tests failed: {output[-600:]}")

            await git_ops.commit(
                tree,
                [file_path],
                f"feat(autonomous): {description}\n\n{rationale}\n\n"
                f"Co-Authored-By: ECHO Autonomous Agent <echo@self>",
            )

        if not settings.github_token.strip():
            return None
        await git_ops.push_branch(branch)
        return await git_ops.open_pull_request(
            branch,
            f"[ECHO] {description}",
            f"{rationale}\n\nFile: `{file_path}`\n\nUnit tests passed. "
            "Proposed autonomously by ECHO: review before merging.",
        )

    def _list_source_files(self) -> str:
        """Return a compact listing of all editable files in the repo."""
        from echo.self_modification.git_ops import repo_root as _repo_root  # noqa: PLC0415
        root = _repo_root()
        lines = []
        # Patterns to include
        include_dirs = ["src", "frontend/src", "docs"]
        include_root_files = ["start.sh", "pyproject.toml", "README.md", "CHANGELOG.md"]
        include_ext = {".py", ".ts", ".tsx", ".md", ".sh", ".json", ".toml", ".yaml", ".yml"}
        # Forbidden subpaths
        skip = {"self_modification/engine.py", "__pycache__", "node_modules", ".venv",
                "data/sqlite", "data/chroma", "data/echo.db", "uv.lock"}

        for d in include_dirs:
            p = root / d
            if not p.exists():
                continue
            for f in sorted(p.rglob("*")):
                if not f.is_file():
                    continue
                rel = str(f.relative_to(root))
                if any(s in rel for s in skip):
                    continue
                if f.suffix in include_ext:
                    lines.append(rel)

        for name in include_root_files:
            if (root / name).exists():
                lines.append(name)

        return "\n".join(sorted(set(lines))[:120])  # cap at 120

    async def _build_context(self, pipeline: Any) -> dict[str, str]:
        """Build evaluation context from pipeline state."""
        recent = list(getattr(pipeline, "recent_insights", []))[-5:]
        insights = "\n".join(f"- {i[:200]}" for i in recent) or "(none)"

        try:
            beliefs = pipeline.identity_graph.all_beliefs()
            low_conf = [b for b in beliefs if b.confidence < 0.45]
            gaps = "\n".join(f"- {b.content[:100]} (conf={b.confidence:.2f})" for b in low_conf[:5]) or "(none)"
        except Exception:  # noqa: BLE001
            gaps = "(unavailable)"

        try:
            patterns = pipeline.consolidation.last_report
            pat_lines = "\n".join(f"- {p}" for p in (patterns.patterns_found[:5] if patterns else [])) or "(none)"
        except Exception:  # noqa: BLE001
            pat_lines = "(unavailable)"

        try:
            from echo.memory.goals import goal_store  # noqa: PLC0415
            goals = await goal_store.list_active()
            goal_lines = "\n".join(f"- {g['title']}: {(g.get('description') or '')[:80]}" for g in goals[:5]) or "(none)"
        except Exception:  # noqa: BLE001
            goal_lines = "(unavailable)"

        try:
            from echo.curiosity.engine import _activity_log  # noqa: PLC0415
            recent = [r for r in list(_activity_log)[-5:] if r.get("status") == "completed"]
            topics = "\n".join(f"- {r.get('topics_searched', [])}" for r in recent) or "(none)"
        except Exception:  # noqa: BLE001
            topics = "(unavailable)"

        prev_mods = "\n".join(
            f"- {m['timestamp'][:10]}: {m['description']} ({m['file']})"
            for m in self._modification_history[-5:]
        ) or "(none yet)"

        return {
            "file_listing": self._list_source_files(),
            "reflection_insights": insights,
            "active_goals": goal_lines,
            "patterns": pat_lines,
            "knowledge_gaps": gaps,
            "curiosity_topics": topics,
            "previous_mods": prev_mods,
        }


# Singleton
self_modification_engine = SelfModificationEngine()
