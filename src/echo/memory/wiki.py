"""LLM Wiki — persistent, compounding knowledge base maintained by the LLM.

Architecture (Karpathy pattern — https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f):

  data/wiki/
    index.md        – catalog: every page listed with title, path, summary, tags
    log.md          – append-only record of all operations
    pages/
      entities/     – people, places, organisations, products, concepts
      concepts/     – abstract topics and ideas
      sources/      – summaries of ingested external documents
      syntheses/    – query answers filed back as permanent pages

Key operations:
  ingest(text, title)         – read source, update wiki, file summary page
  query(question)             – read relevant pages, synthesize answer
  update_from_interaction()   – post-chat lightweight wiki update
  lint()                      – health-check: orphans, contradictions, stale
  search(query)               – keyword scan over index + pages
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import textwrap
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from echo.core.config import settings
from echo.core.llm_client import llm

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

WIKI_ROOT: Path = Path("data/wiki")
INDEX_PATH: Path = WIKI_ROOT / "index.md"
LOG_PATH: Path = WIKI_ROOT / "log.md"
PAGES_ROOT: Path = WIKI_ROOT / "pages"

PageCategory = Literal["entities", "concepts", "sources", "syntheses"]

_CATEGORIES: tuple[PageCategory, ...] = ("entities", "concepts", "sources", "syntheses")

# How much of the tail of log.md to read when serving recent entries.
_LOG_TAIL_BYTES = 64 * 1024

# Upper bound on exchanges buffered between two consolidation cycles.
# Beyond this the oldest are dropped: a batch that large would overflow the
# extraction prompt anyway.
_MAX_PENDING_INTERACTIONS = 20

# ---------------------------------------------------------------------------
# LLM system prompt — the wiki "schema"
# ---------------------------------------------------------------------------

_WIKI_SCHEMA = textwrap.dedent("""
    You are the LLM writer of PROJECT ECHO's personal knowledge wiki.

    The wiki is a directory of interlinked markdown files. Rules:
    - Write in Markdown; use ### headers and bullet lists for facts.
    - Add YAML frontmatter to every page:
        ---
        title: <title>
        category: entities|concepts|sources|syntheses
        tags: [tag1, tag2]
        updated: YYYY-MM-DD
        ---
    - Use [[PageName]] wikilinks to cross-reference other pages.
    - Be factual and concise. Never invent facts not present in the source.
    - When citing a source, note it as "(from: <source_title>)".
""").strip()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(text: str) -> str:
    """Convert a title to a filesystem-safe slug.

    Never returns an empty string: a symbol-only title ("C++", "!!!") would
    otherwise collapse to "" and make every such page write to `<category>/.md`,
    overwriting the previous one.
    """
    slug = re.sub(r"[^\w\s-]", "", text.lower())
    slug = re.sub(r"[\s_]+", "-", slug)
    slug = slug[:80].strip("-")
    if not slug:
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
        slug = f"page-{digest}"
    return slug


def _cell(text: str, limit: int) -> str:
    """Make `text` safe to embed in a single markdown table cell."""
    cleaned = text.replace("|", "–").replace("\r", " ").replace("\n", " ").strip()
    return cleaned[:limit]


def _truncate(text: str, max_chars: int = 1800) -> str:
    """Truncate to stay within Ollama's context limit."""
    return text[:max_chars]


# ---------------------------------------------------------------------------
# WikiStore
# ---------------------------------------------------------------------------

class WikiStore:
    """Manages the on-disk wiki and exposes LLM-driven operations.

    All write operations are sync-safe (atomic file writes) and all LLM calls
    are async.  Use ``wiki`` singleton from this module.
    """

    def __init__(self, root: Path | None = None) -> None:
        self._root = root or WIKI_ROOT
        self._index = self._root / "index.md"
        self._log = self._root / "log.md"
        self._pages = self._root / "pages"
        # Exchanges buffered by queue_interaction(), drained by drain_pending()
        self._pending_interactions: deque[str] = deque(maxlen=_MAX_PENDING_INTERACTIONS)
        self._body_cache: dict[str, tuple[int, str]] = {}  # path → (mtime, lowercased text)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def startup(self) -> None:
        """Create directory structure and seed empty index/log if needed."""
        self._root.mkdir(parents=True, exist_ok=True)
        for cat in _CATEGORIES:
            (self._pages / cat).mkdir(parents=True, exist_ok=True)

        if not self._index.exists():
            self._index.write_text(
                "# Wiki Index\n\n"
                "| Page | Category | Tags | Summary |\n"
                "|------|----------|------|---------|\n",
                encoding="utf-8",
            )
            logger.info("Wiki: created index.md")

        if not self._log.exists():
            self._log.write_text(
                "# Wiki Log\n\nAppend-only record of all wiki operations.\n\n",
                encoding="utf-8",
            )
            logger.info("Wiki: created log.md")

    # ------------------------------------------------------------------
    # Index management
    # ------------------------------------------------------------------

    def _index_has_page(self, slug: str, category: PageCategory) -> bool:
        if not self._index.exists():
            return False
        return f"(pages/{category}/{slug}.md)" in self._index.read_text(encoding="utf-8")

    def _update_index(
        self,
        slug: str,
        title: str,
        category: PageCategory,
        tags: list[str],
        summary: str,
    ) -> None:
        content = self._index.read_text(encoding="utf-8")
        rel_path = f"pages/{category}/{slug}.md"
        tag_str = ", ".join(tags)
        # Sanitize for table cell: an unescaped "|" or newline in either field
        # splits the row and makes list_pages() drop the page entirely.
        summary_short = _cell(summary, 120)
        title_cell = _cell(title, 120) or slug
        new_row = f"| [[{title_cell}]]({rel_path}) | {category} | {_cell(tag_str, 80)} | {summary_short} |\n"

        # Match on the unique relative path, not the slug: a substring match
        # lets a short slug ("echo") replace a longer page's row
        # ("echo-architecture"), silently evicting it from the index.
        pattern = re.compile(rf"^\|[^\n]*\({re.escape(rel_path)}\)[^\n]*$\n?", re.MULTILINE)
        if pattern.search(content):
            content = pattern.sub(new_row, content, count=1)
        else:
            content += new_row
        self._index.write_text(content, encoding="utf-8")

    # ------------------------------------------------------------------
    # Log management
    # ------------------------------------------------------------------

    def _append_log(
        self,
        op: str,
        title: str,
        details: str = "",
    ) -> None:
        """Append one entry to log.md.

        Opened in append mode: reading the whole file back just to rewrite it
        made every wiki operation cost O(size of log), which grows without
        bound. Appending is O(entry) and leaves the file untouched on disk.
        """
        entry = f"## [{_now_ts()}] {op} | {title}\n"
        if details:
            entry += f"{details.strip()}\n"
        entry += "\n"
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as fh:
            fh.write(entry)

    # ------------------------------------------------------------------
    # Page I/O
    # ------------------------------------------------------------------

    def _page_path(self, category: PageCategory, slug: str) -> Path:
        return self._pages / category / f"{slug}.md"

    def _write_page(self, category: PageCategory, slug: str, content: str) -> Path:
        path = self._page_path(category, slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _read_page(self, category: PageCategory, slug: str) -> str | None:
        path = self._page_path(category, slug)
        if path.exists():
            return path.read_text(encoding="utf-8")
        return None

    def read_page_by_path(self, rel_path: str) -> str | None:
        """Read a page given its path relative to wiki root.

        The path is caller-supplied (it reaches here from `GET /api/wiki/page`
        and from index rows), so containment inside the wiki root is enforced
        here rather than at the call site: `..` segments and absolute paths
        would otherwise escape and read arbitrary files such as `.env`.
        """
        root = self._root.resolve()
        try:
            path = (root / rel_path).resolve()
        except OSError:
            return None
        if not path.is_relative_to(root) or path.suffix != ".md":
            logger.warning("Wiki: rejected out-of-root page read: %r", rel_path)
            return None
        if path.is_file():
            return path.read_text(encoding="utf-8")
        return None

    def list_pages(self) -> list[dict[str, str]]:
        """Return all pages parsed from index.md."""
        pages: list[dict[str, str]] = []
        if not self._index.exists():
            return pages
        content = self._index.read_text(encoding="utf-8")
        for line in content.splitlines():
            if not line.startswith("| [["):
                continue
            # By position, keeping empty cells: a page without tags has one.
            parts = [p.strip() for p in line.strip().strip("|").split("|")]
            if len(parts) >= 4:
                # Extract title from [[Title]](path)
                m = re.match(r"\[\[(.+?)\]\]\((.+?)\)", parts[0])
                if m:
                    pages.append(
                        {
                            "title": m.group(1),
                            "path": m.group(2),
                            "category": parts[1],
                            "tags": parts[2],
                            "summary": parts[3],
                        }
                    )
        return pages

    def get_index(self) -> str:
        if self._index.exists():
            return self._index.read_text(encoding="utf-8")
        return ""

    def get_log(self, last_n: int = 20) -> str:
        """Return the last ``last_n`` log entries.

        Only the tail of the file is read: log.md is append-only and unbounded,
        so loading all of it to show 20 entries gets slower for the lifetime of
        the instance.
        """
        if not self._log.exists():
            return ""
        with self._log.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - _LOG_TAIL_BYTES))
            raw = fh.read()
        text = raw.decode("utf-8", errors="ignore")
        if size > _LOG_TAIL_BYTES:
            # Drop the first, possibly truncated, line.
            text = text.split("\n", 1)[-1]
        lines = text.splitlines()
        section_starts = [i for i, l in enumerate(lines) if l.startswith("## [")]
        if not section_starts:
            return "\n".join(lines)
        start_idx = section_starts[-last_n] if len(section_starts) >= last_n else section_starts[0]
        return "\n".join(lines[start_idx:])

    # ------------------------------------------------------------------
    # Graph export
    # ------------------------------------------------------------------

    def graph(self) -> dict[str, Any]:
        """Return a graph data structure for 3D visualisation.

        Nodes = wiki pages (one per index row).
        Links = wikilinks (``[[PageName]]`` or ``[[PageName]](path)``) parsed
                from every page's body content.

        Returns:
            {
              "nodes": [{id, title, category, tags, summary, path, degree}],
              "links": [{source, target, label}],
              "stats": {total_pages, total_links, by_category}
            }
        """
        pages = self.list_pages()
        if not pages:
            return {"nodes": [], "links": [], "stats": {"total_pages": 0, "total_links": 0, "by_category": {}}}

        # Build slug → page mapping for quick lookup
        slug_map: dict[str, dict[str, str]] = {}
        for pg in pages:
            # derive slug from path: pages/entities/my-slug.md → my-slug
            path_slug = pg["path"].rsplit("/", 1)[-1].replace(".md", "")
            slug_map[path_slug] = pg
            # also index by lower title slug for wikilink matching
            title_slug = _slugify(pg["title"])
            slug_map[title_slug] = pg

        # Build nodes with id = path_slug
        node_ids: dict[str, dict[str, Any]] = {}
        for pg in pages:
            nid = pg["path"].rsplit("/", 1)[-1].replace(".md", "")
            node_ids[nid] = {
                "id": nid,
                "title": pg["title"],
                "category": pg["category"],
                "tags": [t.strip() for t in pg["tags"].split(",") if t.strip()],
                "summary": pg["summary"],
                "path": pg["path"],
                "degree": 0,
            }

        # Parse wikilinks from every page body to build edges
        wikilink_pattern = re.compile(r"\[\[([^\]]+)\]\]")
        links: list[dict[str, str]] = []
        seen_links: set[tuple[str, str]] = set()

        for nid, node in node_ids.items():
            body = self.read_page_by_path(node["path"]) or ""
            for m in wikilink_pattern.finditer(body):
                raw = m.group(1)
                # Strip optional (path) suffix: "Title](path)" → "Title"
                raw = raw.split("](")[0]
                target_slug = _slugify(raw)
                if target_slug in node_ids and target_slug != nid:
                    pair = (nid, target_slug)
                    if pair not in seen_links:
                        seen_links.add(pair)
                        links.append({
                            "source": nid,
                            "target": target_slug,
                            "label": "wikilink",
                        })
                        node_ids[nid]["degree"] += 1
                        node_ids[target_slug]["degree"] += 1

        # By-category stats
        by_category: dict[str, int] = {}
        for nd in node_ids.values():
            cat = nd["category"]
            by_category[cat] = by_category.get(cat, 0) + 1

        return {
            "nodes": list(node_ids.values()),
            "links": links,
            "stats": {
                "total_pages": len(node_ids),
                "total_links": len(links),
                "by_category": by_category,
            },
        }

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self, query: str, max_results: int = 10) -> list[dict[str, Any]]:
        """Keyword search over index.md + page contents.

        Each word counts for how rare it is across the pages. Without that, "di" and
        "che" matched every page and the results were noise.
        """
        keywords = set(re.findall(r"[\w']{2,}", query.lower()))
        results: list[dict[str, Any]] = []

        # Parse index.md once: this runs on every user turn, and each
        # list_pages() call re-reads and re-parses the whole index.
        pages = self.list_pages()

        bodies = [self._body_lower(page["path"]) for page in pages]
        haystacks = [
            f"{page['title']} {page.get('summary', '')} {page.get('tags', '')} {body}".lower()
            for page, body in zip(pages, bodies, strict=True)
        ]
        rarity = {}
        for kw in keywords:
            found = sum(1 for text in haystacks if kw in text)
            # A word in more than half the pages says nothing (unless there are just a few).
            if found and (found <= len(pages) / 2 or len(pages) < 6):
                rarity[kw] = math.log(1 + len(pages) / found)

        for page, body in zip(pages, bodies, strict=True):
            title = page["title"].lower()
            summary, tags = page.get("summary", "").lower(), page.get("tags", "").lower()
            score = sum(
                weight * (
                    1.0 * (kw in title) + 0.5 * (kw in summary)
                    + 0.3 * (kw in tags) + 0.2 * (kw in body)
                )
                for kw, weight in rarity.items()
            )
            if score > 0:
                results.append({**page, "score": round(score, 3)})

        results.sort(key=lambda r: r["score"], reverse=True)
        return results[:max_results]

    # ------------------------------------------------------------------
    # Context for the chat prompt
    # ------------------------------------------------------------------

    def _body_lower(self, rel_path: str) -> str:
        """Lowercased page text, re-read only when the file changes (one search per turn)."""
        try:
            stamp = (self._root / rel_path).stat().st_mtime_ns
        except OSError:
            return ""
        cached = self._body_cache.get(rel_path)
        if cached is None or cached[0] != stamp:
            cached = (stamp, (self.read_page_by_path(rel_path) or "").lower())
            self._body_cache[rel_path] = cached
        return cached[1]

    def prompt_context(self, query: str, max_pages: int = 3) -> tuple[list[str], int]:
        """Blocks to put in the prompt for *query*, and how many pages they include.

        Only what is relevant: listing every page cost ~10,000 tokens per message once
        the wiki had grown to a few hundred.
        """
        total = len(self.list_pages())
        if not total:
            return [], 0
        hits = self.search(query, max_results=max_pages)
        if not hits:
            return [f"The wiki has {total} pages; none matches this message."], 0
        blocks = [f"The wiki has {total} pages. Closest to this message:"]
        for hit in hits:
            body = (self.read_page_by_path(hit["path"]) or "").strip()
            blocks.append(f"[Wiki page: {hit['title']}]\n{body[:800] or hit.get('summary', '')}")
        return blocks, len(hits)

    # ------------------------------------------------------------------
    # _find_relevant_pages (for query)
    # ------------------------------------------------------------------

    def _find_relevant_pages(self, query: str, max_pages: int = 8) -> list[dict[str, Any]]:
        """Return the most relevant page dicts for a query."""
        return self.search(query, max_results=max_pages)

    # ------------------------------------------------------------------
    # LLM operations
    # ------------------------------------------------------------------

    async def ingest(
        self,
        source_text: str,
        title: str,
        source_type: str = "text",
        file_back_synthesis: bool = True,
    ) -> dict[str, Any]:
        """Process a source, create/update wiki pages, return summary.

        1. Ask LLM to extract entities and concepts from the source.
        2. Write/update individual entity and concept pages.
        3. Write a source summary page.
        4. Update index.md and log.md.
        """
        if not source_text.strip():
            return {"error": "Empty source text"}

        slug = _slugify(title)
        truncated = _truncate(source_text, 6000)  # generous cap for ingest

        # ── Step 1: Extract entities & concepts ──────────────────────────────
        extract_resp = await llm.chat(
            messages=[
                {"role": "system", "content": _WIKI_SCHEMA},
                {
                    "role": "user",
                    "content": (
                        f"Read this source titled '{title}' and return JSON with:\n"
                        "- entities: [{name, slug, description}] — people, places, things\n"
                        "- concepts: [{name, slug, description}] — ideas, topics, themes\n"
                        "- summary: one paragraph summary of the source\n\n"
                        "Respond with ONLY valid JSON, no markdown.\n\n"
                        f"SOURCE:\n{truncated}"
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=settings.llm_max_tokens_wiki_ingest,
        )

        entities: list[dict] = []
        concepts: list[dict] = []
        source_summary = ""

        try:
            import json as _json
            # Strip possible markdown code fence
            clean = re.sub(r"^```(?:json)?\n?", "", extract_resp.strip())
            clean = re.sub(r"\n?```$", "", clean)
            data = _json.loads(clean)
            entities = data.get("entities", [])
            concepts = data.get("concepts", [])
            source_summary = data.get("summary", "")
        except Exception as exc:
            logger.warning("Wiki ingest: JSON parse error — %s", exc)
            source_summary = extract_resp[:300]

        pages_written: list[str] = []

        # ── Step 2: Write/update entity pages ───────────────────────────────
        for ent in entities[:10]:  # cap to avoid runaway
            ent_slug = _slugify(ent.get("slug") or ent.get("name", "unknown"))
            ent_title = ent.get("name", ent_slug)
            existing = self._read_page("entities", ent_slug)

            if existing:
                # Update existing page
                update_resp = await llm.chat(
                    messages=[
                        {"role": "system", "content": _WIKI_SCHEMA},
                        {
                            "role": "user",
                            "content": (
                                f"Update this wiki page for '{ent_title}' "
                                f"with new information from source '{title}'.\n\n"
                                f"CURRENT PAGE:\n{existing}\n\n"
                                f"NEW INFO:\n{ent.get('description', '')}\n\n"
                                "Return the full updated markdown page."
                            ),
                        },
                    ],
                    temperature=0.2,
                    max_tokens=settings.llm_max_tokens_wiki_page,
                )
                self._write_page("entities", ent_slug, update_resp)
            else:
                # Create new page
                page_content = (
                    f"---\n"
                    f"title: {ent_title}\n"
                    f"category: entities\n"
                    f"tags: [entity]\n"
                    f"updated: {_now_iso()}\n"
                    f"---\n\n"
                    f"# {ent_title}\n\n"
                    f"{ent.get('description', '')}\n\n"
                    f"*(from: [[{title}]])*\n"
                )
                self._write_page("entities", ent_slug, page_content)
                self._update_index(
                    ent_slug, ent_title, "entities",
                    ["entity"], ent.get("description", "")[:80],
                )
            pages_written.append(f"entities/{ent_slug}")

        # ── Step 3: Write/update concept pages ──────────────────────────────
        for con in concepts[:10]:
            con_slug = _slugify(con.get("slug") or con.get("name", "unknown"))
            con_title = con.get("name", con_slug)
            existing = self._read_page("concepts", con_slug)

            if existing:
                update_resp = await llm.chat(
                    messages=[
                        {"role": "system", "content": _WIKI_SCHEMA},
                        {
                            "role": "user",
                            "content": (
                                f"Update this wiki page for concept '{con_title}' "
                                f"with new info from source '{title}'.\n\n"
                                f"CURRENT PAGE:\n{existing}\n\n"
                                f"NEW INFO:\n{con.get('description', '')}\n\n"
                                "Return the full updated markdown page."
                            ),
                        },
                    ],
                    temperature=0.2,
                    max_tokens=settings.llm_max_tokens_wiki_page,
                )
                self._write_page("concepts", con_slug, update_resp)
            else:
                page_content = (
                    f"---\n"
                    f"title: {con_title}\n"
                    f"category: concepts\n"
                    f"tags: [concept]\n"
                    f"updated: {_now_iso()}\n"
                    f"---\n\n"
                    f"# {con_title}\n\n"
                    f"{con.get('description', '')}\n\n"
                    f"*(from: [[{title}]])*\n"
                )
                self._write_page("concepts", con_slug, page_content)
                self._update_index(
                    con_slug, con_title, "concepts",
                    ["concept"], con.get("description", "")[:80],
                )
            pages_written.append(f"concepts/{con_slug}")

        # ── Step 4: Write source summary page ───────────────────────────────
        src_content = (
            f"---\n"
            f"title: {title}\n"
            f"category: sources\n"
            f"tags: [{source_type}]\n"
            f"updated: {_now_iso()}\n"
            f"---\n\n"
            f"# {title}\n\n"
            f"**Type:** {source_type}  \n"
            f"**Ingested:** {_now_iso()}\n\n"
            f"## Summary\n\n{source_summary}\n\n"
            f"## Related Pages\n\n"
        )
        for pg in pages_written:
            src_content += f"- [[{pg}]]\n"
        self._write_page("sources", slug, src_content)
        self._update_index(slug, title, "sources", [source_type], source_summary[:80])
        pages_written.append(f"sources/{slug}")

        # ── Step 5: Update log ───────────────────────────────────────────────
        self._append_log(
            "ingest",
            title,
            f"Type: {source_type}. Pages touched: {len(pages_written)}.\n"
            f"Entities: {len(entities)}, concepts: {len(concepts)}.",
        )

        return {
            "title": title,
            "slug": slug,
            "pages_written": pages_written,
            "entities": len(entities),
            "concepts": len(concepts),
            "summary": source_summary,
        }

    async def query(
        self,
        question: str,
        file_back: bool = True,
    ) -> dict[str, Any]:
        """Search wiki pages and synthesize an answer.

        1. Read index.md to find relevant pages.
        2. Load those pages.
        3. LLM synthesizes answer with citations.
        4. Optionally file the answer back as a synthesis page.
        """
        # ── Step 1: find relevant pages ──────────────────────────────────────
        relevant = self._find_relevant_pages(question, max_pages=6)

        # Load page bodies
        context_parts: list[str] = []
        for pg in relevant:
            body = self.read_page_by_path(pg["path"])
            if body:
                context_parts.append(
                    f"=== Page: {pg['title']} ({pg['path']}) ===\n{body[:1200]}"
                )

        context = "\n\n".join(context_parts) if context_parts else "No relevant pages found."

        # ── Step 2: synthesize answer ─────────────────────────────────────────
        answer = await llm.chat(
            messages=[
                {"role": "system", "content": _WIKI_SCHEMA},
                {
                    "role": "user",
                    "content": (
                        "Answer the following question using the wiki pages provided.\n"
                        "Cite pages as [[PageName]]. If info is missing, say so.\n\n"
                        f"QUESTION: {question}\n\n"
                        f"WIKI CONTEXT:\n{context}"
                    ),
                },
            ],
            temperature=0.3,
            max_tokens=settings.llm_max_tokens_wiki_update,
        )

        # ── Step 3: file back as synthesis page ──────────────────────────────
        synthesis_slug: str | None = None
        if file_back and answer.strip():
            synthesis_slug = _slugify(question[:60])
            synthesis_content = (
                f"---\n"
                f"title: {question[:80]}\n"
                f"category: syntheses\n"
                f"tags: [query]\n"
                f"updated: {_now_iso()}\n"
                f"---\n\n"
                f"# Q: {question}\n\n"
                f"{answer}\n\n"
                f"## Sources consulted\n\n"
            )
            for pg in relevant:
                synthesis_content += f"- [[{pg['title']}]]({pg['path']})\n"
            self._write_page("syntheses", synthesis_slug, synthesis_content)
            self._update_index(
                synthesis_slug, f"Q: {question[:60]}", "syntheses",
                ["query"], answer[:80],
            )

        self._append_log("query", question[:80], f"Pages consulted: {len(relevant)}.")

        return {
            "question": question,
            "answer": answer,
            "pages_consulted": [pg["title"] for pg in relevant],
            "synthesis_page": f"pages/syntheses/{synthesis_slug}.md" if synthesis_slug else None,
        }

    def queue_interaction(self, user_msg: str, assistant_msg: str) -> None:
        """Queue an exchange for the next batched wiki update.

        Extracting facts costs a full LLM call. Doing it once per interaction
        was the single largest consumer of background inference capacity, and
        it competed with the user's next message. Instead we buffer exchanges
        here and let the consolidation heartbeat drain them in one call — the
        LLM sees more context at once, which also improves fact quality.

        The queue is bounded: under a burst of messages the oldest exchanges
        are dropped rather than growing memory without limit.
        """
        combined = f"User: {user_msg}\nAssistant: {assistant_msg}"
        if len(combined) < 40:
            return
        self._pending_interactions.append(combined)

    def pending_interaction_count(self) -> int:
        """Number of exchanges waiting to be folded into the wiki."""
        return len(self._pending_interactions)

    async def drain_pending(self) -> dict[str, Any]:
        """Fold every queued exchange into the wiki with a single LLM call.

        Called by the light consolidation cycle. Returns the same shape as
        :meth:`update_from_interaction`.
        """
        if not self._pending_interactions:
            return {"pages_updated": 0, "interactions_processed": 0}

        batch = list(self._pending_interactions)
        self._pending_interactions.clear()

        transcript = "\n\n---\n\n".join(
            f"[Exchange {i + 1}]\n{c}" for i, c in enumerate(batch)
        )
        try:
            result = await self._ingest_transcript(transcript)
        except Exception:
            # Put the batch back so nothing is lost on a transient failure.
            self._pending_interactions.extendleft(reversed(batch))
            raise
        result["interactions_processed"] = len(batch)
        return result

    async def update_from_interaction(
        self,
        user_msg: str,
        assistant_msg: str,
    ) -> dict[str, Any]:
        """Immediately fold a single exchange into the wiki.

        Prefer :meth:`queue_interaction` on the interaction hot path; this
        method is kept for explicit/manual ingestion where the caller wants
        the result synchronously.
        """
        combined = f"User: {user_msg}\nAssistant: {assistant_msg}"
        if len(combined) < 40:
            return {"pages_updated": 0}
        return await self._ingest_transcript(combined)

    async def _ingest_transcript(self, combined: str) -> dict[str, Any]:
        """Extract durable facts from a transcript and write them to pages.

        Args:
            combined: one or more exchanges, already formatted for the prompt.
        """
        extract_resp = await llm.chat(
            messages=[
                {"role": "system", "content": _WIKI_SCHEMA},
                {
                    "role": "user",
                    "content": (
                        "Given this conversation, identify any NEW facts "
                        "worth adding to a personal knowledge wiki.\n\n"
                        "Return JSON: {\"updates\": [{\"category\": \"entities|concepts\", "
                        "\"name\": \"...\", \"slug\": \"...\", \"fact\": \"...\"}]}\n"
                        "Only include genuinely new, durable facts (not greetings, "
                        "chat niceties, etc.). Return [] if nothing notable.\n\n"
                        f"CONVERSATION:\n{combined[:8000]}"
                    ),
                },
            ],
            temperature=0.1,
            max_tokens=settings.llm_max_tokens_wiki_interaction,
        )

        updates: list[dict] = []
        try:
            import json as _json
            clean = re.sub(r"^```(?:json)?\n?", "", extract_resp.strip())
            clean = re.sub(r"\n?```$", "", clean)
            data = _json.loads(clean)
            updates = data.get("updates", [])
        except Exception:
            return {"pages_updated": 0}

        pages_updated = 0
        for upd in updates[:12]:  # cap — batches carry more facts than one exchange
            cat: PageCategory = upd.get("category", "entities")
            if cat not in _CATEGORIES:
                cat = "entities"
            slug = _slugify(upd.get("slug") or upd.get("name", "unknown"))
            name = upd.get("name", slug)
            fact = upd.get("fact", "")
            if not fact:
                continue

            existing = self._read_page(cat, slug)
            if existing:
                # Append fact to existing page
                appended = existing + f"\n- {fact} *(from: conversation {_now_iso()})*\n"
                self._write_page(cat, slug, appended)
            else:
                page_content = (
                    f"---\n"
                    f"title: {name}\n"
                    f"category: {cat}\n"
                    f"tags: [{cat[:-1]}]\n"
                    f"updated: {_now_iso()}\n"
                    f"---\n\n"
                    f"# {name}\n\n"
                    f"- {fact} *(from: conversation {_now_iso()})*\n"
                )
                self._write_page(cat, slug, page_content)
                self._update_index(slug, name, cat, [cat[:-1]], fact[:80])
            pages_updated += 1

        if pages_updated:
            self._append_log(
                "interaction-update",
                f"chat {_now_iso()}",
                f"Updated {pages_updated} page(s) from conversation.",
            )

        return {"pages_updated": pages_updated}

    async def lint(self) -> dict[str, Any]:
        """Health-check the wiki: orphans, contradictions, missing pages."""
        pages = self.list_pages()
        if not pages:
            return {"issues": [], "total_pages": 0}

        index_content = self.get_index()
        # Sample up to 20 pages for lint context
        sample_pages = pages[:20]
        sample_bodies: list[str] = []
        for pg in sample_pages:
            body = self.read_page_by_path(pg["path"])
            if body:
                sample_bodies.append(f"### {pg['title']}\n{body[:600]}")

        context = "\n\n".join(sample_bodies[:15])

        lint_resp = await llm.chat(
            messages=[
                {"role": "system", "content": _WIKI_SCHEMA},
                {
                    "role": "user",
                    "content": (
                        "Perform a health-check on this wiki. "
                        "Look for: contradictions, stale claims, orphan concepts "
                        "(mentioned but no dedicated page), missing cross-references.\n\n"
                        "Return JSON: {\"issues\": [{\"severity\": \"high|medium|low\", "
                        "\"page\": \"...\", \"description\": \"...\"}]}\n\n"
                        f"INDEX:\n{index_content[:2000]}\n\n"
                        f"SAMPLE PAGES:\n{context}"
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=settings.llm_max_tokens_wiki_search,
        )

        issues: list[dict] = []
        try:
            import json as _json
            clean = re.sub(r"^```(?:json)?\n?", "", lint_resp.strip())
            clean = re.sub(r"\n?```$", "", clean)
            data = _json.loads(clean)
            issues = data.get("issues", [])
        except Exception:
            issues = [{"severity": "low", "page": "—", "description": lint_resp[:200]}]

        self._append_log("lint", "wiki-health-check", f"Found {len(issues)} issue(s).")

        return {
            "total_pages": len(pages),
            "issues": issues,
            "checked_pages": len(sample_pages),
        }

    async def consolidate_connections(self, max_isolated: int = 5) -> dict[str, Any]:
        """Find solitary wiki entities (degree 0) and connect them via [[wikilinks]].

        For each isolated page, ask the LLM which of the OTHER pages it is
        genuinely related to, then append a "## Related" section with
        ``[[wikilink]]`` references. This grows the wiki graph over time —
        run during the REM/deep consolidation cycle.

        Returns a summary dict: {isolated_found, connected, links_added, details}.
        """
        g = self.graph()
        nodes = g.get("nodes", [])
        if len(nodes) < 2:
            return {"isolated_found": 0, "connected": 0, "links_added": 0, "details": []}

        # Solitary nodes: degree 0
        isolated = [n for n in nodes if n.get("degree", 0) == 0]
        if not isolated:
            return {"isolated_found": 0, "connected": 0, "links_added": 0, "details": []}

        # Candidate pool: all other pages (title + summary), title→id map for wikilink
        title_to_id = {n["title"]: n["id"] for n in nodes}
        catalogue = "\n".join(
            f"- {n['title']} [{n['category']}]: {(n.get('summary') or '')[:100]}"
            for n in nodes
        )

        connected = 0
        links_added = 0
        details: list[dict[str, Any]] = []

        for node in isolated[:max_isolated]:
            body = self.read_page_by_path(node["path"]) or ""
            prompt = (
                f"This wiki page is isolated (no links to other pages):\n"
                f"TITLE: {node['title']}\n"
                f"CATEGORY: {node['category']}\n"
                f"CONTENT:\n{body[:800]}\n\n"
                f"OTHER WIKI PAGES:\n{catalogue[:2500]}\n\n"
                "Which OTHER pages is this page genuinely related to? "
                "Return ONLY a JSON array of exact page titles (max 4), "
                'e.g. ["Page A", "Page B"]. Return [] if none are truly related.'
            )
            try:
                resp = await llm.chat(
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2,
                    max_tokens=settings.llm_max_tokens_wiki_search,
                )
                import json as _json
                txt = resp.strip()
                s, e = txt.find("["), txt.rfind("]")
                related_titles = _json.loads(txt[s:e + 1]) if s != -1 and e != -1 else []
            except Exception as exc:  # noqa: BLE001
                logger.warning("Wiki consolidate: parse failed for %s: %s", node["title"], exc)
                continue

            # Keep only titles that exist and aren't self
            valid = [t for t in related_titles if t in title_to_id and t != node["title"]][:4]
            if not valid:
                continue

            # Append a Related section with wikilinks
            related_block = "\n\n## Related\n" + "\n".join(f"- [[{t}]]" for t in valid) + "\n"
            new_body = body.rstrip("\n") + related_block
            # node id = slug of path; category from node
            slug = node["path"].rsplit("/", 1)[-1].replace(".md", "")
            self._write_page(node["category"], slug, new_body)
            connected += 1
            links_added += len(valid)
            details.append({"page": node["title"], "linked_to": valid})
            logger.info("Wiki consolidate: linked '%s' → %s", node["title"], valid)

        if connected:
            self._append_log(
                "consolidate", "connect-isolated",
                f"Connected {connected} isolated page(s), added {links_added} link(s).",
            )

        return {
            "isolated_found": len(isolated),
            "connected": connected,
            "links_added": links_added,
            "details": details,
        }


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

wiki = WikiStore()
