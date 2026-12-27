# Development Setup

---

## Prerequisites

| Tool | Version | Purpose |
|------|---------|---------|
| Python | ≥ 3.12 | Backend runtime |
| [uv](https://docs.astral.sh/uv/) | latest | Python package manager |
| Node.js | ≥ 20 | Frontend runtime |
| npm | ≥ 10 | Frontend package manager |
| [LM Studio](https://lmstudio.ai/) | ≥ 0.3 | Local LLM inference |
| Git | any | Version control |

---

## Clone and configure

```bash
git clone https://github.com/Invernomut0/echo.git
cd echo

# Copy the example environment file
cp .env.example .env
```

Edit `.env` to match your setup. At minimum, verify the LM Studio URL:

```env
ECHO_LM_STUDIO_URL=http://localhost:1234/v1
```

All other defaults work out of the box. See [Configuration](./configuration.md) for the full list.

---

## Backend

### Install dependencies

```bash
uv sync --extra dev --extra memkernel
```

This creates a virtual environment at `.venv/` and installs all runtime + dev dependencies.

### Start in development mode (hot reload)

```bash
uv run uvicorn echo.api.server:app --reload
```

Server listens on `http://localhost:8000`. Code changes restart the server automatically.

### Start in production mode

```bash
uv run uvicorn echo.api.server:app --port 8000
```

Only this computer is served. To use ECHO from another device set `API_TOKEN` in `.env` and
run `ECHO_LAN=1 ./start.sh`; the web interface asks for the token once.

---

## Frontend

### Install dependencies

```bash
cd frontend
npm install
```

### Start development server (HMR)

```bash
npm run dev
```

Frontend listens on `http://localhost:5173` with Hot Module Replacement. API requests are proxied to `http://localhost:8000`.

### Build for production

```bash
npm run build
```

Output is placed in `frontend/dist/`. The FastAPI server can serve this directory as static files.

### Interface conventions

Every page is built from the same parts as the chat and the overview, so a new page should not
bring its own colours, sizes or buttons.

| Where | What |
|---|---|
| `src/index.css` | tokens: surfaces, text, accent, data colours, radii |
| `src/shell.css` | shell, overview, chat and the shared page parts: `.page`, `.page-head`, `.card`, `.kpi`, `.meter`, `.table`, `.chip`, `.kv`, `.rows`, `.timeline`, `.field`/`.input`, `.btn`, `.segmented`, `.notice` |
| `src/components/ui.tsx` | `PageHead`, `Card`, `Chip`, `KpiTile`, `Meter`, `ChartCard`, `Notice`, `EmptyState` |
| `src/components/Markdown.tsx` | markdown as ECHO writes it in chat, also used for `echo.md`, `self_growth.md` and the wiki |
| `src/styles.css` | the markdown styles only |
| `src/css/<page>.css` | layout that belongs to one page alone (settings, graphs, pipeline, consolidation) |

Labels are in sentence case, icons come from `lucide-react`, and inline styles carry only
dynamic values (a width, a `--c` colour, a `--span`).

---

## LM Studio Setup

ECHO requires two models loaded simultaneously in LM Studio:

| Model | Purpose | Endpoint |
|-------|---------|---------|
| `Qwen2.5-7B-Instruct-Q4_K_M` | Chat completions | `/v1/chat/completions` |
| `nomic-embed-text-v1.5` | Embeddings | `/v1/embeddings` |

1. Download both models from the LM Studio model catalogue
2. Load the completion model on port `1234`
3. Load the embedding model on the same server

Verify the server is running:

```bash
curl http://localhost:1234/v1/models
```

### Alternative: Copilot provider

If LM Studio is not available, set `ECHO_LLM_PROVIDER=copilot` in `.env` to use GitHub Copilot (gpt-4o) for completions. Embeddings will fall back to HuggingFace (`paraphrase-multilingual-mpnet-base-v2`, 768-dim).

---

## Data directories

ECHO creates these automatically on first run:

```
data/
├── sqlite/
│   └── echo.db        # SQLite relational store
└── chroma/            # ChromaDB vector store
```

To reset ECHO's memory entirely:

```bash
rm -rf data/
```

---

## Verify the installation

1. Start LM Studio with both models loaded
2. Start the backend: `uv run uvicorn echo.api.server:app --reload`
3. Check health: `curl http://localhost:8000/health`, then the model: `curl http://localhost:8000/health/llm`
4. Start the frontend: `cd frontend && npm run dev`
5. Open `http://localhost:5173`

Expected health response:

```json
{
  "status": "ok",
  "version": "0.5.16"
}
```

---

## Project layout

```
echo/
├── src/echo/                  # Python package
│   ├── api/                   # FastAPI routers and server
│   │   └── routers/
│   ├── core/                  # Pipeline, config, shared types
│   ├── memory/                # Episodic, semantic, autobiographical stores
│   ├── identity/              # Belief graph (NetworkX)
│   ├── agents/                # Multi-agent orchestra
│   ├── workspace/             # GlobalWorkspace (WTA)
│   ├── reflection/            # ReflectionEngine
│   ├── consolidation/         # Consolidation + dream schedulers
│   ├── plasticity/            # PlasticityAdapter
│   ├── learning/              # LearningEngine + PersonalizationState
│   └── curiosity/             # CuriosityEngine
├── frontend/                  # React + TypeScript + Vite
│   ├── src/
│   │   ├── components/        # one file per page, plus ui.tsx and Markdown.tsx
│   │   ├── css/               # page-specific layout
│   │   ├── lib/               # formatting, colours, tool names
│   │   └── shell.css          # shell and shared page parts
│   └── dist/                  # Built output
├── tests/
│   ├── unit/                  # 26 tests, no LM Studio required
│   ├── integration/           # requires LM Studio
│   └── e2e/                   # requires full stack
├── data/                      # runtime data (git-ignored)
├── docs/                      # this documentation
├── pyproject.toml
├── .env.example
└── PROJECT_ECHO.md            # project vision document
```
