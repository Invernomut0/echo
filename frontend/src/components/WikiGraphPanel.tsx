import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type React from 'react'
import ForceGraph3DLib from '3d-force-graph'
import type { ForceGraph3DInstance } from '3d-force-graph'
import {
  AlertCircle,
  ArrowUp,
  BookOpen,
  Check,
  FileText,
  FlaskConical,
  Lightbulb,
  MessageCircleQuestion,
  Paperclip,
  PenLine,
  Plus,
  RefreshCw,
  ScrollText,
  Upload,
  User,
  X,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import {
  fetchWikiGraph,
  fetchWikiPage,
  fetchWikiLog,
  ingestWikiSource,
  ingestWikiFiles,
  queryWiki,
} from '../api'
import type { WikiNode, WikiLink, WikiGraphData } from '../api'
import MarkdownContent from './Markdown'
import { Chip, EmptyState, Notice, PageHead } from './ui'
import '../css/graphs.css'

// ── Category colours ────────────────────────────────────────────────────────
const CAT_COLOR: Record<string, string> = {
  entities:   '#338ced',   // cyan
  concepts:   '#9887ef',   // purple
  sources:    '#d28e05',   // amber
  syntheses:  '#00a888',   // green
}
const CAT_LABEL: Record<string, string> = {
  entities:   'Entità',
  concepts:   'Concetti',
  sources:    'Fonti',
  syntheses:  'Sintesi',
}
const CAT_ICON: Record<string, LucideIcon> = {
  entities:   User,
  concepts:   Lightbulb,
  sources:    FileText,
  syntheses:  FlaskConical,
}
const CATS = ['entities', 'concepts', 'sources', 'syntheses']

const tint = (color: string) => ({ '--c': color }) as React.CSSProperties

function nodeColor(n: WikiNode, selected: WikiNode | null): string {
  if (selected?.id === n.id) return '#ffffff'
  const base = CAT_COLOR[n.category] ?? '#8c8c97'
  const alpha = Math.round((0.45 + Math.min(n.degree / 10, 1) * 0.55) * 255)
    .toString(16).padStart(2, '0')
  return `${base}${alpha}`
}

function isWebGLAvailable(): boolean {
  try {
    const c = document.createElement('canvas')
    return !!(c.getContext('webgl2') || c.getContext('webgl'))
  } catch { return false }
}

// ── Sub-panel components ─────────────────────────────────────────────────────

function CategoryChip({ category }: { category: string }) {
  const Icon = CAT_ICON[category]
  return (
    <Chip color={CAT_COLOR[category] ?? '#8c8c97'}>
      {Icon && <Icon size={12} aria-hidden />}
      {CAT_LABEL[category] ?? category}
    </Chip>
  )
}

/** The page's YAML header is metadata (already shown above), not text to read. */
const stripFrontmatter = (md: string) => md.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, '')

function NodeDetail({ node }: { node: WikiNode }) {
  const [body, setBody] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    // Ignore a page that arrives after another node was opened.
    let current = true
    setLoading(true)
    fetchWikiPage(node.path)
      .then(b => { if (current) setBody(b) })
      .catch(() => { if (current) setBody('*Impossibile caricare la pagina.*') })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [node.path])

  return (
    <>
      <div className="chips">
        <CategoryChip category={node.category} />
        {node.tags.map(t => <Chip key={t}>{t}</Chip>)}
      </div>
      <p className="graph-meta">
        {node.degree === 1 ? '1 collegamento' : `${node.degree} collegamenti`} · {node.path}
      </p>
      {loading ? (
        <p className="graph-md text-muted">Caricamento…</p>
      ) : (
        <div className="chat-bubble md prose graph-md">
          <MarkdownContent content={stripFrontmatter(body ?? '')} />
        </div>
      )}
    </>
  )
}

const SOURCE_TYPES: [string, string][] = [
  ['document', 'Documento'],
  ['article', 'Articolo'],
  ['paper', 'Paper'],
  ['book', 'Libro'],
  ['note', 'Nota'],
  ['text', 'Testo generico'],
]

interface IngestResult { ok: boolean; text: string }

function IngestPanel({ onDone }: { onDone: () => void }) {
  const [tab, setTab] = useState<'file' | 'text'>('file')
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [type, setType] = useState('document')
  const [loading, setLoading] = useState(false)
  const [results, setResults] = useState<IngestResult[]>([])
  const [dragOver, setDragOver] = useState(false)
  const [pendingFiles, setPendingFiles] = useState<File[]>([])
  const fileInputRef = useRef<HTMLInputElement>(null)
  const doneTimer = useRef<number>()

  useEffect(() => () => window.clearTimeout(doneTimer.current), [])

  const ACCEPTED = '.txt,.md,.pdf'

  function addFiles(newFiles: FileList | File[]) {
    const arr = Array.from(newFiles).filter(f => /\.(txt|md|pdf)$/i.test(f.name))
    if (!arr.length) return
    setPendingFiles(prev => {
      const names = new Set(prev.map(f => f.name))
      return [...prev, ...arr.filter(f => !names.has(f.name))]
    })
  }

  function removeFile(name: string) {
    setPendingFiles(prev => prev.filter(f => f.name !== name))
  }

  async function handleFileIngest() {
    if (!pendingFiles.length) return
    setLoading(true)
    setResults([])
    try {
      const res = await ingestWikiFiles(pendingFiles, type)
      setResults(res.map(r => ({ ok: true, text: `${r.title}: ${r.entities} entità, ${r.concepts} concetti, ${r.pages_written.length} pagine` })))
      setPendingFiles([])
      doneTimer.current = window.setTimeout(onDone, 1600)
    } catch (e) {
      setResults([{ ok: false, text: `Errore: ${String(e)}` }])
    } finally {
      setLoading(false)
    }
  }

  async function handleTextIngest() {
    if (!title.trim() || !text.trim()) return
    setLoading(true)
    setResults([])
    try {
      const r = await ingestWikiSource(title.trim(), text.trim(), type)
      setResults([{ ok: true, text: `${r.title}: ${r.entities} entità, ${r.concepts} concetti, ${r.pages_written.length} pagine` }])
      doneTimer.current = window.setTimeout(onDone, 1200)
    } catch (e) {
      setResults([{ ok: false, text: `Errore: ${String(e)}` }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="graph-form">
      <label className="field">
        <span>Tipo di fonte</span>
        <select className="input" value={type} onChange={e => setType(e.target.value)}>
          {SOURCE_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>

      <div className="segmented" role="group" aria-label="Cosa aggiungere">
        <button aria-pressed={tab === 'file'} onClick={() => setTab('file')}>File</button>
        <button aria-pressed={tab === 'text'} onClick={() => setTab('text')}>Testo</button>
      </div>

      {tab === 'file' ? (
        <>
          <button
            type="button"
            className={`graph-drop${dragOver ? ' graph-drop--over' : ''}`}
            onDragOver={e => { e.preventDefault(); setDragOver(true) }}
            onDragLeave={() => setDragOver(false)}
            onDrop={e => { e.preventDefault(); setDragOver(false); addFiles(e.dataTransfer.files) }}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={18} aria-hidden />
            Trascina qui i file o fai clic per sceglierli
            <small>.txt, .md o .pdf, anche più di uno</small>
          </button>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept={ACCEPTED}
            hidden
            onChange={e => { if (e.target.files) addFiles(e.target.files); e.target.value = '' }}
          />

          {pendingFiles.length > 0 && (
            <ul className="graph-files">
              {pendingFiles.map(f => (
                <li key={f.name}>
                  <Paperclip size={12} aria-hidden />
                  <span>{f.name} <small>{(f.size / 1024).toFixed(0)} KB</small></span>
                  <button className="icon-btn icon-btn--danger" onClick={() => removeFile(f.name)} aria-label={`Togli ${f.name}`} title="Togli">
                    <X size={13} />
                  </button>
                </li>
              ))}
            </ul>
          )}

          <button className="btn btn--primary" onClick={handleFileIngest} disabled={loading || !pendingFiles.length}>
            {loading
              ? `Elaborazione di ${pendingFiles.length} file…`
              : pendingFiles.length ? `Aggiungi ${pendingFiles.length} file` : 'Aggiungi i file'}
          </button>
        </>
      ) : (
        <>
          <label className="field">
            <span>Titolo</span>
            <input className="input" value={title} onChange={e => setTitle(e.target.value)} placeholder="Titolo della fonte" />
          </label>
          <label className="field">
            <span>Contenuto</span>
            <textarea className="input" value={text} onChange={e => setText(e.target.value)} placeholder="Incolla qui il testo…" rows={6} />
          </label>
          <button className="btn btn--primary" onClick={handleTextIngest} disabled={loading || !title.trim() || !text.trim()}>
            <PenLine size={14} aria-hidden />
            {loading ? 'Elaborazione…' : 'Aggiungi il testo'}
          </button>
        </>
      )}

      {results.length > 0 && (
        <ul className="graph-results" role="status">
          {results.map((r, i) => (
            <li key={i} className={r.ok ? 'is-ok' : 'is-err'}>
              {r.ok ? <Check size={13} aria-hidden /> : <AlertCircle size={13} aria-hidden />}
              {r.text}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function QueryPanel() {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [answer, setAnswer] = useState<{ answer: string; pages: string[]; synthesis: string | null } | null>(null)

  async function handleQuery() {
    if (!question.trim() || loading) return
    setLoading(true)
    setAnswer(null)
    try {
      const r = await queryWiki(question.trim())
      setAnswer({ answer: r.answer, pages: r.pages_consulted, synthesis: r.synthesis_page })
    } catch (e) {
      setAnswer({ answer: `Errore: ${String(e)}`, pages: [], synthesis: null })
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="graph-form">
      <form className="input-row" onSubmit={e => { e.preventDefault(); handleQuery() }}>
        <input
          className="input"
          value={question}
          onChange={e => setQuestion(e.target.value)}
          placeholder="Fai una domanda…"
          aria-label="Domanda"
        />
        <button type="submit" className="btn btn--primary" disabled={loading || !question.trim()} aria-label="Chiedi" title="Chiedi">
          {loading ? <RefreshCw size={14} className="spin" aria-hidden /> : <ArrowUp size={14} aria-hidden />}
        </button>
      </form>
      {answer && (
        <div>
          <p className="graph-meta">
            Pagine consultate: {answer.pages.join(', ') || 'nessuna'}
            {answer.synthesis && ' · archiviata come sintesi'}
          </p>
          <div className="chat-bubble md prose graph-answer">
            <MarkdownContent content={answer.answer} />
          </div>
        </div>
      )}
    </div>
  )
}

function LogPanel() {
  const [log, setLog] = useState<string | null>(null)

  useEffect(() => {
    fetchWikiLog(30).then(setLog).catch(() => setLog('*Registro non disponibile*'))
  }, [])

  if (log == null) return <p className="text-muted">Caricamento…</p>
  return (
    <div className="chat-bubble md graph-log">
      <MarkdownContent content={log} />
    </div>
  )
}

// ── Main panel ────────────────────────────────────────────────────────────────

interface Props {
  active: boolean
}

type SideMode = 'detail' | 'ingest' | 'query' | 'log' | null

const SIDE_TITLE: Record<Exclude<SideMode, 'detail' | null>, string> = {
  ingest: 'Aggiungi alla wiki',
  query: 'Chiedi alla wiki',
  log: 'Registro della wiki',
}

export default function WikiGraphPanel({ active }: Props) {
  const mountRef = useRef<HTMLDivElement>(null)
  const graphRef = useRef<ForceGraph3DInstance | null>(null)
  const selectedNodeRef = useRef<WikiNode | null>(null)

  const [data, setData] = useState<WikiGraphData>({ nodes: [], links: [], stats: { total_pages: 0, total_links: 0, by_category: {} } })
  const [loading, setLoading] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [selectedNode, setSelectedNode] = useState<WikiNode | null>(null)
  const [hiddenCats, setHiddenCats] = useState<Set<string>>(new Set())
  const [search, setSearch] = useState('')
  const [sideMode, setSideMode] = useState<SideMode>(null)
  const [webgl] = useState(isWebGLAvailable)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const g = await fetchWikiGraph()
      setData(g)
    } catch {
      // silently ignore — wiki may be empty
    } finally {
      setLoading(false)
      setLoaded(true)
    }
  }, [])

  useEffect(() => {
    if (active) load()
  }, [active, load])

  const toggleCat = useCallback((cat: string) => {
    setHiddenCats(prev => {
      const next = new Set(prev)
      next.has(cat) ? next.delete(cat) : next.add(cat)
      return next
    })
  }, [])

  // Search-highlighted node IDs
  const highlighted = useMemo<Set<string>>(() => {
    if (!search.trim()) return new Set()
    const q = search.toLowerCase()
    return new Set(
      data.nodes
        .filter(n => n.title.toLowerCase().includes(q) || n.tags.some(t => t.toLowerCase().includes(q)) || n.summary.toLowerCase().includes(q))
        .map(n => n.id)
    )
  }, [search, data.nodes])

  const graphData = useMemo(() => ({
    nodes: data.nodes
      .filter(n => !hiddenCats.has(n.category))
      .map(n => ({ ...n })),
    links: data.links
      .filter(l => {
        const srcNode = data.nodes.find(n => n.id === l.source)
        const tgtNode = data.nodes.find(n => n.id === l.target)
        return srcNode && !hiddenCats.has(srcNode.category)
          && tgtNode && !hiddenCats.has(tgtNode.category)
      })
      .map(l => ({ ...l })),
  }), [data, hiddenCats])

  // ── Init 3D graph ──────────────────────────────────────────────────────────
  useEffect(() => {
    if (!mountRef.current || !webgl) return
    const el = mountRef.current
    const { clientWidth: w, clientHeight: h } = el

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const graph = (ForceGraph3DLib as any)({ controlType: 'orbit' })(el)
      .backgroundColor('#121215')
      .showNavInfo(false)
      .width(w || 900)
      .height(h || 600)
      .nodeLabel((n: object) => {
        const node = n as WikiNode
        const cat = CAT_LABEL[node.category] ?? node.category
        return `<span style="font-size:11px;color:#ececf1"><b>${node.title}</b><br/><small style="color:${CAT_COLOR[node.category] ?? '#8c8c97'}">${cat}</small><br/><small style="color:#8c8c97">${node.summary.slice(0, 80)}${node.summary.length > 80 ? '…' : ''}</small></span>`
      })
      .nodeVal((n: object) => {
        const node = n as WikiNode
        // Size = base + degree (connected = bigger sphere)
        return 3 + Math.min(node.degree * 1.5, 12)
      })
      .nodeColor((n: object) => {
        const node = n as WikiNode
        if (highlighted.size > 0 && !highlighted.has(node.id)) {
          return '#1e293b44'
        }
        return nodeColor(node, selectedNodeRef.current)
      })
      .nodeOpacity(0.9)
      .linkColor(() => '#8c8c97')
      .linkWidth(1.2)
      .linkLabel((l: object) => {
        const link = l as WikiLink
        return `${link.label}`
      })
      .linkOpacity(0.5)
      .linkDirectionalArrowLength(4)
      .linkDirectionalArrowRelPos(1)
      .linkDirectionalParticles(1)
      .linkDirectionalParticleWidth(1.5)
      .enableNodeDrag(true)
      .onNodeClick((node: object) => {
        const n = node as WikiNode
        setSelectedNode(prev => {
          const next = prev?.id === n.id ? null : ({ ...n } as WikiNode)
          selectedNodeRef.current = next
          setSideMode(next ? 'detail' : null)
          return next
        })
      })

    graphRef.current = graph

    const ro = new ResizeObserver(entries => {
      for (const e of entries) {
        const { width, height } = e.contentRect
        if (width > 0 && height > 0 && graphRef.current) {
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          ;(graphRef.current as any).width(width).height(height)
        }
      }
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const g = graphRef.current as any
      if (g) {
        g.pauseAnimation?.()
        const renderer = g.renderer?.()
        try { renderer?.renderLists?.dispose?.() } catch (_) { /* ignore */ }
        try { renderer?.forceContextLoss?.() } catch (_) { /* ignore */ }
        try { renderer?.dispose?.() } catch (_) { /* ignore */ }
        g._destructor?.()
        el.innerHTML = ''
      }
      graphRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [webgl])

  // Keep a single graph instance and pause/resume rendering when switching tabs.
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const g = graphRef.current as any
    if (!g) return
    if (active) {
      g.resumeAnimation?.()
      const el = mountRef.current
      if (el) {
        const { clientWidth, clientHeight } = el
        if (clientWidth > 0 && clientHeight > 0) {
          g.width?.(clientWidth).height?.(clientHeight)
        }
      }
      return
    }
    g.pauseAnimation?.()
  }, [active])

  // Update data preserving positions
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const g = graphRef.current as any
    if (!g) return
    const current = g.graphData() as { nodes: Array<{ id: string; x?: number; y?: number; z?: number }> }
    const posMap = new Map(current.nodes.map(n => [n.id, { x: n.x, y: n.y, z: n.z }]))
    const stableNodes = graphData.nodes.map(n => {
      const p = posMap.get(n.id)
      return p?.x !== undefined ? { ...n, ...p } : n
    })
    g.graphData({ nodes: stableNodes, links: graphData.links })
  }, [graphData])

  // Recolour on search/selection change
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    ;(graphRef.current as any)?.nodeColor((n: object) => {
      const node = n as WikiNode
      if (highlighted.size > 0 && !highlighted.has(node.id)) return '#1e293b44'
      return nodeColor(node, selectedNode)
    })
  }, [highlighted, selectedNode])

  const selectNode = (n: WikiNode) => {
    const next = selectedNode?.id === n.id ? null : n
    selectedNodeRef.current = next
    setSelectedNode(next)
    setSideMode(next ? 'detail' : null)
  }
  const closeSide = () => {
    if (sideMode === 'detail') {
      selectedNodeRef.current = null
      setSelectedNode(null)
    }
    setSideMode(null)
  }
  const toggleSide = (mode: Exclude<SideMode, 'detail' | null>) => setSideMode(m => (m === mode ? null : mode))

  const sideTitle = sideMode === 'detail' ? selectedNode?.title : sideMode ? SIDE_TITLE[sideMode] : null
  const sideBody = sideMode === 'detail' ? selectedNode && <NodeDetail node={selectedNode} />
    : sideMode === 'ingest' ? <IngestPanel onDone={() => { setSideMode(null); load() }} />
    : sideMode === 'query' ? <QueryPanel />
    : sideMode === 'log' ? <LogPanel />
    : null
  const closeButton = (
    <button className="icon-btn" onClick={closeSide} aria-label="Chiudi il pannello" title="Chiudi">
      <X size={15} />
    </button>
  )

  const isEmpty = loaded && !loading && data.nodes.length === 0

  const categoryFilters = (
    <div className="chips" role="group" aria-label="Categorie da mostrare">
      {CATS.map(cat => {
        const Icon = CAT_ICON[cat]
        const on = !hiddenCats.has(cat)
        return (
          <button
            key={cat}
            className="chip chip--tone"
            style={tint(CAT_COLOR[cat])}
            aria-pressed={on}
            onClick={() => toggleCat(cat)}
            title={on ? `Nascondi: ${CAT_LABEL[cat]}` : `Mostra: ${CAT_LABEL[cat]}`}
          >
            <Icon size={12} aria-hidden />
            <span>{CAT_LABEL[cat]}</span>
            <b>{data.stats.by_category[cat] ?? 0}</b>
          </button>
        )
      })}
    </div>
  )

  const actions = (
    <>
      <button className="btn btn--sm" onClick={load} disabled={loading} aria-label="Ricarica" title="Ricarica">
        <RefreshCw size={14} className={loading ? 'spin' : undefined} aria-hidden />
      </button>
      <button className="btn btn--sm" aria-pressed={sideMode === 'ingest'} onClick={() => toggleSide('ingest')}>
        <Plus size={14} aria-hidden />Aggiungi
      </button>
      <button className="btn btn--sm" aria-pressed={sideMode === 'query'} onClick={() => toggleSide('query')}>
        <MessageCircleQuestion size={14} aria-hidden />Chiedi
      </button>
      <button className="btn btn--sm" aria-pressed={sideMode === 'log'} onClick={() => toggleSide('log')}>
        <ScrollText size={14} aria-hidden />Registro
      </button>
    </>
  )

  const searchBox = (
    <input
      className="search"
      type="search"
      value={search}
      onChange={e => setSearch(e.target.value)}
      placeholder="Cerca una pagina…"
      aria-label="Cerca una pagina"
    />
  )

  const emptyState = (
    <EmptyState icon={<BookOpen size={20} />} title="La wiki è vuota">
      Aggiungi un documento con il pulsante Aggiungi.
    </EmptyState>
  )

  // ── Without WebGL: the same pages as a list ────────────────────────────────
  if (!webgl) {
    const listed = data.nodes.filter(n => !hiddenCats.has(n.category) && (!search.trim() || highlighted.has(n.id)))
    return (
      <div className="page">
        <PageHead title="Pagine e collegamenti" sub={`${data.stats.total_pages} pagine · ${data.stats.total_links} link`}>
          {actions}
        </PageHead>
        <Notice tone="warning">
          Il grafo 3D non è disponibile: WebGL è disattivato in questo browser. Qui sotto trovi le stesse pagine in elenco.
        </Notice>
        <div className="toolbar">
          {categoryFilters}
          {searchBox}
        </div>
        <div className="grid graph-page-grid">
          <section className="card" style={{ '--span': sideMode ? 7 : 12 } as React.CSSProperties}>
            <header className="card-head">
              <div>
                <h3>Pagine</h3>
                <p>{search.trim() ? `${listed.length} trovate` : 'Apri una pagina per leggerla'}</p>
              </div>
            </header>
            {isEmpty ? emptyState : !loaded ? (
              <div className="card-empty">Caricamento…</div>
            ) : listed.length === 0 ? (
              <div className="card-empty">Nessuna pagina corrisponde.</div>
            ) : (
              <ul className="rows graph-rows">
                {listed.map(n => {
                  const Icon = CAT_ICON[n.category] ?? FileText
                  return (
                    <li key={n.id}>
                      <button
                        className="row"
                        style={tint(CAT_COLOR[n.category] ?? '#8c8c97')}
                        aria-current={selectedNode?.id === n.id}
                        onClick={() => selectNode(n)}
                      >
                        <Icon size={14} aria-hidden />
                        <span className="row-main">
                          {n.title}
                          {n.summary && <small>{n.summary}</small>}
                        </span>
                        <span className="row-meta">{n.degree === 1 ? '1 collegamento' : `${n.degree} collegamenti`}</span>
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </section>
          {sideMode && (
            <section className="card" style={{ '--span': 5 } as React.CSSProperties}>
              <header className="card-head">
                <div><h3>{sideTitle}</h3></div>
                {closeButton}
              </header>
              {sideBody}
            </section>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className={`graph${sideMode ? ' graph--side' : ''}`}>

      {/* 3D Canvas */}
      <div ref={mountRef} className="graph-canvas" />

      {/* Filters, search and actions */}
      <div className="graph-overlay graph-overlay--top">
        {categoryFilters}
        <div className="graph-tools">
          {searchBox}
          {actions}
        </div>
      </div>

      {/* Numbers */}
      <ul className="graph-overlay graph-overlay--bottom graph-stats graph-glass">
        <li><b>{data.stats.total_pages}</b> pagine</li>
        <li><b>{data.stats.total_links}</b> link</li>
        {search.trim() && <li><b>{highlighted.size}</b> trovate</li>}
      </ul>

      {/* Side panel */}
      {sideMode && (
        <aside className="graph-side" aria-label={sideTitle ?? undefined}>
          <div className="graph-side-head">
            <h3 className="graph-side-title">{sideTitle}</h3>
            {closeButton}
          </div>
          {sideBody}
        </aside>
      )}

      {isEmpty && <div className="graph-empty">{emptyState}</div>}
    </div>
  )
}
