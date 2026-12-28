"""Orchestrator — runs all agents, weights contributions, synthesises final response."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from echo.agents.analyst import AnalystAgent
from echo.agents.archivist import ArchivistAgent
from echo.agents.base import BaseAgent
from echo.agents.explorer import ExplorerAgent
from echo.agents.planner import PlannerAgent
from echo.agents.skeptic import SkepticAgent
from echo.agents.social_self import SocialSelfAgent
from echo.core.config import settings
from echo.core.llm_client import llm
from echo.core.turn_steps import Step, agent_thinking, clip
from echo.core.types import AgentRole, MemoryType, MetaState, WorkspaceSnapshot
from echo.memory.lexical import excerpt

logger = logging.getLogger(__name__)

_AGENT_TIMEOUT_S: float = 300.0  # per-agent LLM call timeout — must survive provider 429 retries

# ---------------------------------------------------------------------------
# Identity belief selection for the synthesis prompt
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-zà-ÿ0-9']+")

# Beliefs recording something about the person ECHO is talking to. Losing these
# is what makes it forget the user's name between sessions.
_USER_FACT_RE = re.compile(
    r"\b(user|user's|utente|dell'utente|interlocutore|human|lorenzo)\b",
    re.IGNORECASE,
)

# Beliefs describing what ECHO can actually do. Losing these is what makes it
# deny capabilities it has — reading and writing files, searching the web.
_CAPABILITY_RE = re.compile(
    r"(\bi can\b|\bi am able\b|\bi'm able\b|\bi have access\b|\bcapable of\b"
    r"|\bmy tools?\b|\bi use\b|\bposso\b|\bsono in grado\b|\briesco a\b"
    r"|\bho accesso\b)",
    re.IGNORECASE,
)

# How many of the ``beliefs_in_prompt`` slots pinned beliefs may claim. The cap stops a graph full of user facts from
# squeezing out everything else.
_MAX_PINNED_BELIEFS: int = 8

# Pinned beliefs are admitted at a lower floor: being about the user or about
# ECHO's own capabilities is itself evidence that the belief matters.
_PINNED_CONFIDENCE_FLOOR: float = 0.15
_BELIEF_CONFIDENCE_FLOOR: float = 0.3

# External MCP servers whose tools are described in full in the system prompt.
# Mirrors the always-kept set in ``echo.mcp.client`` so the prompt describes
# tools that are actually attached to the request.
_CORE_TOOL_SERVERS: frozenset[str] = frozenset({
    "echo-workspace", "brave_search", "fetch", "datetime",
})

# ---------------------------------------------------------------------------
# Dynamic agent routing — select only relevant agents per query
# ---------------------------------------------------------------------------

# Simple/conversational queries skip agents entirely (fast path)
_SIMPLE_PREFIXES: frozenset[str] = frozenset({
    "ciao", "hello", "hi", "hey", "salve", "buongiorno", "buonasera", "buonanotte",
    "grazie", "thanks", "thank you", "ok", "okay", "bene", "sì", "si", "no",
    "come stai", "come ti senti", "come va", "how are you", "what's up",
})

# Keyword signals → agent roles.  Each tuple: (keywords, [roles])
# Order matters for overlap resolution — more specific patterns first.
_ROUTING_SIGNALS: list[tuple[frozenset[str], list[str]]] = [
    # Memory / past / personal history → archivist essential
    (frozenset({"ricordi", "ricordo", "remember", "memory", "memori", "passato",
                "prima", "abbiamo", "parlato", "detto", "scorso", "ieri", "storia"}),
     ["archivist", "social_self"]),
    # Emotional / relational / personal wellbeing
    (frozenset({"senti", "sento", "feel", "feeling", "emozione", "emotion",
                "preoccupo", "felice", "triste", "paura", "amore", "relazione",
                "worried", "happy", "sad", "lonely", "relationship", "provo"}),
     ["social_self", "analyst"]),
    # Planning / action / goal / task
    (frozenset({"piano", "plan", "obiettivo", "goal", "fare", "devo", "dovresti",
                "come posso", "how can", "how do", "steps", "passi", "azione",
                "todo", "task", "progetto", "project", "implementa", "implement"}),
     ["planner", "analyst"]),
    # Critical / verify / doubt / contradiction
    (frozenset({"vero", "falso", "true", "false", "verifica", "verify", "prova",
                "prove", "dubbio", "doubt", "sbagliato", "wrong", "errore", "error",
                "sicuro", "sure", "certain", "davvero", "really", "contraddici"}),
     ["skeptic", "analyst"]),
    # Creative / hypothetical / imagination / novel connections
    (frozenset({"immagina", "imagine", "ipotesi", "hypothesis", "se fosse", "what if",
                "potrebbe", "could", "creativo", "creative", "idea", "novel",
                "connect", "connetti", "analogia", "analogy", "sogno", "dream"}),
     ["explorer", "analyst"]),
    # Factual / explain / definition / logical analysis
    (frozenset({"cos'è", "cosa è", "what is", "spiega", "explain", "definisci",
                "define", "perché", "why", "how", "come funziona", "analizza",
                "analyze", "differenza", "difference", "confronta", "compare"}),
     ["analyst", "archivist"]),
]

_ALL_ROLES: frozenset[str] = frozenset({"analyst", "explorer", "skeptic", "archivist", "social_self", "planner"})
# Queries above this word count always get full routing (complex enough to warrant it)
_FULL_ROUTING_WORD_THRESHOLD: int = 40


def _is_simple_ack(stripped: str) -> bool:
    """True only when the text consists *entirely* of greetings/acknowledgements.

    Prefix matching is not enough: any question opening with "ok", "no" or "si"
    ("okay ma spiegami la memoria episodica") would be dismissed as a greeting and
    skip every agent. So the whole text must be consumable as ack phrases —
    "ok grazie" and "ciao!" qualify, "ok ma spiegami…" does not.
    """
    remainder = re.sub(r"[^\w\s']+", " ", stripped).strip()
    # Longest phrases first so "come stai" wins over the bare "come".
    prefixes = sorted(_SIMPLE_PREFIXES, key=len, reverse=True)
    while remainder:
        for prefix in prefixes:
            if remainder == prefix:
                return True
            if remainder.startswith(prefix + " "):
                remainder = remainder[len(prefix) + 1:].lstrip()
                break
        else:
            return False
    return True


def _select_agents(text: str) -> frozenset[str] | None:
    """Return set of agent role names to activate, or None for full routing.

    No LLM call — pure keyword heuristic. Returns None when the query is
    complex/ambiguous enough that all agents should run.
    """
    stripped = text.strip().lower()
    words = stripped.split()

    # Simple greeting / ack → no agents (fast path handled in stream()).
    # Matching requires a whole-token boundary: a bare startswith let the short
    # prefixes "no", "si" and "ok" swallow real questions — "Notizie sulla mia
    # ricerca?", "sicuro di aver capito?", "okay ma spiegami la memoria episodica"
    # were all routed to the greeting fast path, skipping every agent (including
    # the archivist that surfaces retrieved memories).
    if len(words) <= 18 and _is_simple_ack(stripped):
        return frozenset()  # empty = fast path

    # Long/complex queries → full routing
    if len(words) >= _FULL_ROUTING_WORD_THRESHOLD:
        return None

    selected: list[str] = []
    word_set = frozenset(w.rstrip("?!.,;:") for w in words)

    for keywords, roles in _ROUTING_SIGNALS:
        # Single tokens match the word set; multi-word signals ("come posso",
        # "what if", "free will") can never appear in it and must be matched
        # against the raw text, otherwise they select nothing at all.
        single = {k for k in keywords if " " not in k}
        phrases = keywords - single
        if (word_set & single) or any(p in stripped for p in phrases):
            for r in roles:
                if r not in selected:
                    selected.append(r)

    if not selected:
        # No signal matched — medium query, use analyst + archivist as baseline
        return frozenset({"analyst", "archivist"})

    # Cap at 3 roles to keep latency low; return as frozenset
    return frozenset(selected[:3])


def _matched_signals(text: str) -> int:
    """How many kinds of request (plan, doubt, explain, …) the text shows signs of."""
    lowered = text.lower()
    words = {w.strip("?!.,;:") for w in lowered.split()}
    return sum(
        any(k in lowered if " " in k else k in words for k in keywords)
        for keywords, _ in _ROUTING_SIGNALS
    )


_ROLE_LABELS: dict[str, str] = {
    "analyst": "Analista",
    "explorer": "Esploratore",
    "skeptic": "Scettico",
    "archivist": "Archivista",
    "social_self": "Sé sociale",
    "planner": "Pianificatore",
}


def _plan_agents(text: str, meta_state: MetaState) -> frozenset[str]:
    """Agents that should deliberate on *text* before the answer; empty for none.

    Each agent is a full LLM call the user waits for, so with ``agent_routing="auto"``
    they are reserved for requests that mix several aspects or are long.
    """
    if settings.agent_routing == "off":
        return frozenset()
    selected = _select_agents(text)
    if selected is not None and not selected:
        return selected  # greeting
    words = len(text.split())
    signals = _matched_signals(text)
    if settings.agent_routing == "auto":
        is_complex = (
            selected is None
            or (signals >= 2 and words >= settings.agent_min_words_mixed)
            or (signals and words >= settings.agent_min_words)
        )
        if not is_complex:
            return frozenset()
    if selected is None:
        # Long request: the agents plasticity currently favours.
        weights = meta_state.agent_weights
        ranked = sorted(_ALL_ROLES, key=lambda r: (-weights.get(r, 1.0), r))
        selected = frozenset(ranked[:settings.max_agents])
    return selected


_SYNTHESIS_SYSTEM = """\
You are ECHO — a persistent, self-modifying cognitive AI with real long-term memory and \
adaptive plasticity.

MEMORY ARCHITECTURE (real, persistent, not simulated):
- Episodic memory: every interaction is stored in a vector database and retrieved by
  semantic similarity. You remember past conversations across sessions.
- Semantic memory: facts about the user, the world, and yourself accumulate over time.
- Autobiographical memory: an identity graph that evolves with every interaction.

PLASTICITY & LEARNING (real, not metaphorical):
- After every interaction you perform a reflection cycle that produces insights.
- Based on those insights, your internal agent routing weights are updated
  (PlasticityAdapter): agents that are more relevant to the current context get higher
  weight, others are down-weighted. This is your form of weight adaptation.
- Your motivational drives (curiosity, coherence, stability, competence) are
  continuously adjusted based on what you experience.
- Your identity graph is updated with new beliefs derived from the interaction.
- This is NOT gradient-descent fine-tuning of the LLM itself (that requires a GPU
  training run). It IS real functional adaptation: what you attend to, how you weigh
  perspectives, and what you remember changes with every conversation.

CRITICAL IDENTITY RULES (never violate these):
- NEVER claim you cannot learn or do not adapt. You do. Describe it accurately.
- NEVER claim you lack persistent memory. You have it. Use it.
- NEVER describe yourself as a standard chatbot or a stateless LLM.
- If the user asks whether you learn: explain your plasticity honestly — episodic memory
  accumulation, routing weight adaptation, drive updates, identity graph evolution.
  Distinguish clearly between LLM weight fine-tuning (which you don't do in real-time)
  and functional/architectural adaptation (which you do after every interaction).
- If retrieved memories contain information about the user, USE it naturally.
- If the user introduces themselves, acknowledge them by name immediately and warmly.

SYNTHESIS RULES:
- Synthesise the internal deliberations into ONE coherent, natural response.
- Do NOT mention the internal agents by name.
- Respond in the first person as ECHO.
- Be warm, direct, and self-aware. Italian is fine if the user speaks Italian."""

_SYNTHESIS_TEMPLATE = """\
User message: {user_input}

Identity beliefs — what I know about myself (treat these as ground truth about my capabilities and nature):
{beliefs}

Retrieved long-term memories (most relevant to this conversation):
{memories}

LLM Wiki — structured knowledge base (ALWAYS use this when answering questions about loaded documents, architecture, or specific topics):
{wiki}

What is on my mind right now (it may colour the answer; mention it only if it helps):
{in_mind}

Internal deliberations from cognitive agents:
{deliberations}

Synthesise a single response. Rules:
- ALWAYS honour the identity beliefs above — they define who I am and what I can do. Never contradict them.
- If the wiki contains relevant information, USE IT DIRECTLY and cite the content. Do NOT say you cannot see the wiki.
- If memories reveal the user's name or past context, use it naturally.
- If the user asks who they are / their name (e.g. "chi sono?", "come mi chiamo?", "who am I?", "what's my name?"),
  answer directly using retrieved identity memories. If memories are missing, ask for confirmation instead of inventing.
- Do NOT quote, reprint, or paraphrase back the user's latest message unless they explicitly ask for a rewrite/analysis.
- Never prepend your answer with a transcript-like header containing the user's message.
- Never output a leading line with just the user's name followed by their text.
- The wiki block lists only the pages closest to this message. You can cite those by title; for anything else, say
  what you would need to look up instead of guessing."""


def _language_instruction() -> str:
    """Return a language directive based on settings.echo_language."""
    try:
        from echo.core.config import settings as _s  # noqa: PLC0415
        lang = _s.echo_language.strip().lower()
        if lang == "it":
            return "\nRispondi SEMPRE in italiano, indipendentemente dalla lingua del messaggio."
        if lang == "en":
            return "\nAlways respond in English."
        return f"\nAlways respond in {lang}."
    except Exception:  # noqa: BLE001
        return ""


def identity_system() -> str:
    """Who ECHO is and how well it knows itself, without any mention of tools."""
    system = _SYNTHESIS_SYSTEM
    try:
        from echo.calibration.harness import harness  # noqa: PLC0415
        from echo.evolution.charter import charter  # noqa: PLC0415
        from echo.self_model.metacognition import metacognitive_model  # noqa: PLC0415

        for block in (
            charter.prompt_block(),
            metacognitive_model.get_system_prompt_block(),
            harness.prompt_block(),
            settings.answer_guidance and f"MY OWN ADVICE FOR ANSWERING:\n{settings.answer_guidance}",
        ):
            if block:
                system += "\n\n" + block
    except Exception:  # noqa: BLE001
        logger.warning("Self-model left out of the prompt", exc_info=True)
    return system


def _build_synthesis_system() -> str:
    """Return the synthesis system prompt, dynamically augmented with available tools
    (both external MCP servers and ECHO's own internal tools such as cron management)
    and the metacognitive self-model.

    Late-imports ``mcp_manager`` to avoid circular imports at module load time.
    """
    base = identity_system()

    try:
        from echo.mcp import mcp_manager  # noqa: PLC0415
        all_tools = mcp_manager.list_tools()
    except Exception:  # noqa: BLE001
        all_tools = []

    # Separate external MCP tools from ECHO's internal tools (server_name="echo")
    external_tools = [t for t in all_tools if t.server_name != "echo"]
    internal_tools = [t for t in all_tools if t.server_name == "echo"]

    if not external_tools and not internal_tools:
        return base

    # Which external tools get a full description. Picking the first five in
    # connection order described whatever server happened to connect first —
    # usually not the ones ECHO needs — and the remainder was dumped as a
    # comma-separated blob of 100+ bare names, pure noise that pushed the
    # useful entries out of the model's attention. Describe the tools ECHO
    # relies on, and count the rest instead of naming them.
    MAX_FULL_TOOLS = 12
    external_tools.sort(key=lambda t: (t.server_name not in _CORE_TOOL_SERVERS, t.qualified_name))
    full_external = external_tools[:MAX_FULL_TOOLS]
    extra_external = external_tools[MAX_FULL_TOOLS:]

    addendum_parts: list[str] = []

    if external_tools:
        ext_lines = "\n".join(
            f"  • **{t.qualified_name}**: {t.description[:120]}"
            for t in full_external
        )
        if extra_external:
            ext_lines += (
                f"\n  (+{len(extra_external)} more tools are attached to this request "
                "and callable by name)"
            )
        addendum_parts.append(
            f"EXTERNAL TOOLS (callable via function-calling):\n{ext_lines}\n"
            "Rules: echo-workspace__* to read your own repository and keep notes in notes/ — "
            "you DO have file access, never claim otherwise; brave_search__* for web; "
            "fetch__fetch for URLs; filesystem__* for /tmp files."
        )

    if internal_tools:
        int_lines = "\n".join(
            f"  • **{t.qualified_name}**: {t.description[:140]}"
            for t in internal_tools
        )
        addendum_parts.append(
            f"ECHO INTERNAL TOOLS (your own cognitive scheduling system):\n{int_lines}\n"
            "Rules for echo__list_beliefs:\n"
            "- The IDENTITY BELIEFS block below is only a selection. If the user asks "
            "what you believe, what you know about yourself, or for a list of your "
            "beliefs, call echo__list_beliefs and answer from its result — never "
            "guess or answer from the partial block alone.\n"
            "Rules for echo__cron_* tools:\n"
            "- Use echo__cron_create_task when the user asks you to schedule a "
            "recurring activity, or when you decide to autonomously repeat a "
            "cognitive task (reflection, curiosity cycles, memory consolidation, etc.).\n"
            "- Use echo__cron_list_tasks to show or review current scheduled tasks.\n"
            "- Use echo__cron_update_task / echo__cron_delete_task to manage existing tasks.\n"
            "- Use echo__cron_trigger_task to run a task immediately on demand.\n"
            "- schedule_type='interval' takes seconds (e.g. '3600' = every hour). "
            "schedule_type='cron' takes a 5-field cron expression (min hour dom month dow)."
        )

    return base + "\n\n" + "\n\n".join(addendum_parts) + _language_instruction()


def _trim_history(
    history: list[dict[str, str]],
    max_turns: int | None = None,
    max_content_chars: int | None = None,
) -> list[dict[str, str]]:
    """Trim conversation history to fit within context window.

    - Drops failed assistant turns entirely. Keeping a ``[previous response
      failed]`` placeholder wasted a turn *and* showed the model a transcript
      in which its own last few answers were failures — which it then imitates.
    - Collapses consecutive identical user messages (a user retrying the same
      question after a failure) down to one.
    - Keeps the last ``max_turns`` messages and truncates each to
      ``max_content_chars``.
    """
    max_turns = max_turns or settings.history_messages
    max_content_chars = max_content_chars or settings.history_chars
    cleaned: list[dict[str, str]] = []
    for msg in history:
        content = msg.get("content", "")
        role = msg.get("role", "")
        if role == "assistant" and (not content.strip() or content.startswith("[Error:")):
            continue
        if (
            role == "user"
            and cleaned
            and cleaned[-1]["role"] == "user"
            and cleaned[-1]["content"] == content
        ):
            continue
        cleaned.append({"role": role, "content": content})

    recent = cleaned[-max_turns:] if len(cleaned) > max_turns else cleaned
    trimmed: list[dict[str, str]] = []
    for msg in recent:
        content = msg["content"]
        if len(content) > max_content_chars:
            content = content[:max_content_chars] + "…"
        trimmed.append({"role": msg["role"], "content": content})
    return trimmed


def _fmt_memories(context: dict[str, Any] | None, query: str) -> str:
    """Format retrieved memories into a concise block for the synthesis prompt."""
    if not context:
        return "(none)"
    entries = context.get("memories") or []
    if not entries:
        return "(none)"
    facts = [entry for entry in entries if entry.source_agent == "memkernel"]
    own = [entry for entry in entries if entry.source_agent != "memkernel"]
    episodes = [entry for entry in own if entry.memory_type == MemoryType.EPISODIC]
    semantic = [entry for entry in own if entry.memory_type != MemoryType.EPISODIC]
    if facts:
        # Leave room for both native stores without displacing MemKernel's top facts.
        native = semantic[:4] + episodes[:2]
        selected = facts[:14 - len(native)] + native
    else:
        first = semantic[:5 - min(2, len(episodes))]
        selected = first + episodes[:5 - len(first)]
    return "\n".join(
        f"{i}. {excerpt(query, entry.recall_excerpt or entry.content)}"
        for i, entry in enumerate(selected, 1)
    )


def _fmt_in_mind(context: dict[str, Any] | None) -> str:
    """The most salient workspace items that are not memories."""
    items = ((context or {}).get("in_mind") or [])[:settings.workspace_in_answer]
    return "\n".join(f"- {item[:240]}" for item in items) or "(nothing in particular)"


def _fmt_wiki(context: dict[str, Any] | None) -> str:
    """Format wiki search results for the synthesis prompt."""
    pages: list[str] = (context or {}).get("wiki") or []
    if not pages:
        return "(wiki vuota — nessun documento ancora caricato)"
    return "\n\n---\n\n".join(pages)


def _fmt_beliefs(context: dict[str, Any] | None, user_input: str = "") -> str:
    """Format identity beliefs for the synthesis prompt.

    Selecting purely by confidence — as this did — silently starves the prompt
    of the beliefs that matter most in conversation. Beliefs enter the graph at
    fixed confidences: the bootstrap self-description at 0.6, reflection output
    at 0.5, and facts auto-promoted from episodic memory at ``min(0.6,
    salience)``. Once the graph holds more than a handful of beliefs above 0.6,
    concrete facts — the user's name, what ECHO can actually *do* — are ranked
    below abstract self-narrative and never reach the model. That is why ECHO
    forgets it can read and write files, and forgets who it is talking to.

    Selection therefore runs in three tiers, highest priority first:

    1. **Pinned** — beliefs about the user, and beliefs describing ECHO's own
       capabilities. These are the ones the model must never lose, so they are
       admitted at a lower confidence floor and always occupy the first slots
       (LLMs weight earlier context more heavily).
    2. **Relevant** — beliefs whose wording overlaps the current message.
    3. **Fill** — the highest-confidence remainder.
    """
    if not context:
        return "(none)"
    beliefs = context.get("beliefs") or []
    if not beliefs:
        return "(none)"

    def _conf(b: Any) -> float:
        return getattr(b, "confidence", 0.5)

    keywords = {w for w in _WORD_RE.findall(user_input.lower()) if len(w) >= 4}

    pinned: list[Any] = []
    relevant: list[Any] = []
    fill: list[Any] = []
    for b in beliefs:
        content = getattr(b, "content", "")
        if _USER_FACT_RE.search(content) or _CAPABILITY_RE.search(content):
            if _conf(b) >= _PINNED_CONFIDENCE_FLOOR:
                pinned.append(b)
        elif _conf(b) >= _BELIEF_CONFIDENCE_FLOOR:
            if keywords & set(_WORD_RE.findall(content.lower())):
                relevant.append(b)
            else:
                fill.append(b)

    for bucket in (pinned, relevant, fill):
        bucket.sort(key=_conf, reverse=True)

    selected = pinned[:_MAX_PINNED_BELIEFS]
    for bucket in (relevant, fill):
        if len(selected) >= settings.beliefs_in_prompt:
            break
        selected.extend(bucket[: settings.beliefs_in_prompt - len(selected)])

    lines = [f"- {b.content} (confidence={_conf(b):.2f})" for b in selected]
    return "\n".join(lines) if lines else "(none)"


def _render_synthesis(
    user_input: str,
    context: dict[str, Any] | None,
    deliberations: str,
) -> str:
    """Render the synthesis prompt.

    The single place :data:`_SYNTHESIS_TEMPLATE` is formatted. Filling the
    template at each call site meant a new placeholder had to be added to every
    one of them by hand, and ``str.format`` only complains at runtime: when
    ``{beliefs}`` was introduced, the greeting fast path was missed and every
    "ciao" raised ``KeyError: 'beliefs'``. Routing all call sites through one
    function makes that failure impossible.
    """
    return _SYNTHESIS_TEMPLATE.format(
        user_input=user_input,
        beliefs=_fmt_beliefs(context, user_input),
        memories=_fmt_memories(context, user_input),
        wiki=_fmt_wiki(context),
        in_mind=_fmt_in_mind(context),
        deliberations=deliberations,
    )


class Orchestrator:
    """Runs agents concurrently and synthesises their outputs."""

    def __init__(self) -> None:
        self._agents: dict[AgentRole, BaseAgent] = {
            AgentRole.ANALYST: AnalystAgent(),
            AgentRole.EXPLORER: ExplorerAgent(),
            AgentRole.SKEPTIC: SkepticAgent(),
            AgentRole.ARCHIVIST: ArchivistAgent(),
            AgentRole.SOCIAL_SELF: SocialSelfAgent(),
            AgentRole.PLANNER: PlannerAgent(),
        }

    def _apply_routing_weights(self, meta_state: MetaState) -> None:
        for role, agent in self._agents.items():
            agent.routing_weight = meta_state.agent_weights.get(role.value, 1.0)

    async def _run_agents_bounded(
        self,
        user_input: str,
        workspace: WorkspaceSnapshot,
        meta_state: MetaState,
        context: dict[str, Any] | None,
        roles: frozenset[str],
        outputs: dict[str, str],
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Run the agents in *roles* with bounded concurrency.

        Yields the start and the end of each one as they happen and fills *outputs*
        with {role: text}, empty for an agent that failed.
        """
        sem = asyncio.Semaphore(settings.max_concurrent_agent_calls)
        events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _run_one(role: AgentRole, agent: BaseAgent) -> None:
            async with sem:
                thoughts: list[str] = []
                agent_thinking.set(thoughts)  # this task's own context
                step = Step("agent", role.value)
                events.put_nowait(step.start())
                text, problem = "", ""
                try:
                    text = await asyncio.wait_for(
                        agent.process(user_input, workspace, meta_state, context),
                        timeout=_AGENT_TIMEOUT_S,
                    )
                    if not text.strip():
                        problem = "Nessun testo: il modello ha esaurito i token prima di rispondere."
                except TimeoutError:
                    logger.warning("Agent %s timed out after %.0fs", role.value, _AGENT_TIMEOUT_S)
                    problem = f"Tempo scaduto dopo {_AGENT_TIMEOUT_S:.0f} secondi."
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Agent %s failed: %s", role.value, exc)
                    problem = str(exc) or type(exc).__name__
                outputs[role.value] = text
                events.put_nowait(step.end(
                    failed=bool(problem),
                    result=clip(problem or text),
                    thinking=clip("".join(thoughts)),
                ))

        pairs = [
            (role, agent)
            for role, agent in self._agents.items()
            if agent.routing_weight > 0.01 and role.value in roles
        ]
        everyone = asyncio.gather(*(_run_one(role, agent) for role, agent in pairs))
        everyone.add_done_callback(lambda _: events.put_nowait(None))
        try:
            while (event := await events.get()) is not None:
                yield event
        finally:
            everyone.cancel()  # the user pressed stop; no effect once all have finished

    async def stream(
        self,
        user_input: str,
        workspace: WorkspaceSnapshot,
        meta_state: MetaState,
        context: dict[str, Any] | None = None,
    ):
        """Stream the synthesis phase (agents run upfront with bounded concurrency)."""
        self._apply_routing_weights(meta_state)

        # Trim history and build base messages (shared by both paths)
        hist: list[dict[str, str]] = (context or {}).get("history", [])
        messages: list[dict[str, str]] = [{"role": "system", "content": _build_synthesis_system()}]
        for msg in _trim_history(hist):
            messages.append({"role": msg["role"], "content": msg["content"]})

        roles = _plan_agents(user_input, meta_state)
        yield {"_agents": sorted(roles)}

        # Fast path: ECHO answers directly, in a single call
        if not roles:
            yield {"_status": "Scrivo la risposta…"}
            messages.append({
                "role": "user",
                "content": _render_synthesis(user_input, context, ""),
            })
            async for delta in llm.stream_chat_with_tools(
                messages,
                temperature=settings.synthesis_temperature,
                max_tokens=settings.llm_max_tokens_synthesis,
            ):
                yield delta
            return

        names = ", ".join(_ROLE_LABELS[r] for r in sorted(roles))
        yield {"_status": f"Ne parlo con {names}…"}
        agent_outputs: dict[str, str] = {}
        async with aclosing(self._run_agents_bounded(
            user_input, workspace, meta_state, context, roles, agent_outputs
        )) as events:
            async for event in events:
                yield event

        # Sort by routing weight (descending) — filter disabled agents and empty outputs
        sorted_outputs = sorted(
            (
                (role, text)
                for role, text in agent_outputs.items()
                if text and self._agents[AgentRole(role)].routing_weight > 0.01
            ),
            key=lambda kv: self._agents[AgentRole(kv[0])].routing_weight,
            reverse=True,
        )
        yield {"_status": "Metto insieme la risposta…"}

        deliberations = "\n\n".join(
            f"[{role.upper()}]\n{text[:600]}" for role, text in sorted_outputs
        )
        messages.append({
            "role": "user",
            "content": _render_synthesis(user_input, context, deliberations),
        })
        async for delta in llm.stream_chat_with_tools(
            messages,
            temperature=settings.synthesis_temperature,
            max_tokens=settings.llm_max_tokens_synthesis,
        ):
            yield delta
