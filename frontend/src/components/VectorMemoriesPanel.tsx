import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { useMemories, useVectorStatus, useSemanticMemories, useChunks } from '../hooks'
import { repairMemoryIndex, type ChunkItem, type MemoryItem, type MemoryWithChunks } from '../api'
import { fmtNumber, fmtPercent, fmtWhen } from '../lib/format'
import { KpiTile, Meter, Notice } from './ui'

// ── Helpers ──────────────────────────────────────────────────────────────────

function MemoryCard({ m }: { m: MemoryItem }) {
  return (
    <article className={`memory${m.is_dormant ? ' memory--dormant' : ''}`}>
      <p>{m.content}</p>
      <footer>
        <time dateTime={m.created_at}>{fmtWhen(m.created_at)}</time>
        <Meter label="Importanza" value={m.salience} color="#338ced" hint="Quanto l’episodio conta per ECHO" />
        <Meter label="Forza" value={m.current_strength} color="#9887ef" hint="Cala col tempo se il ricordo non viene usato" />
        {!m.has_vector && <span className="tag tag--warning" title="La ricerca per significato non lo trova">Non indicizzato</span>}
        {m.is_dormant && <span className="tag">Inattivo</span>}
        {m.tags.slice(0, 3).map((t) => <span key={t} className="tag">{t}</span>)}
      </footer>
    </article>
  )
}

// ── Main component ─────────────────────────────────────────────────────────────

type PanelTab = 'episodic' | 'semantic' | 'dormant' | 'chunks'

// ── Chunk viewer components ────────────────────────────────────────────────────

/** The first dimensions of the vector, as a heat strip: what ECHO compares when it searches by meaning. */
function EmbeddingPreview({ values }: { values: number[] }) {
  if (values.length === 0) return null
  const min = Math.min(...values)
  const range = Math.max(...values) - min || 1
  return (
    <div className="embedding" aria-label={`Prime ${values.length} dimensioni del vettore`}>
      {values.map((v, i) => {
        const norm = (v - min) / range
        return <i key={i} title={`dimensione ${i}: ${v.toFixed(4)}`} style={{ height: 8 + norm * 20, background: `color-mix(in srgb, #e76624 ${Math.round(norm * 100)}%, #338ced)` }} />
      })}
      <small>dimensioni 0–{values.length - 1}</small>
    </div>
  )
}

function ChunkCard({ chunk }: { chunk: ChunkItem }) {
  return (
    <li className="chunk">
      <div className="timeline-head">
        <strong>Frammento {chunk.chunk_index + 1}</strong>
        <span className="row-meta">{chunk.char_count.toLocaleString('it-IT')} caratteri · {chunk.embedding_dim} dimensioni</span>
      </div>
      <p>{chunk.text.length > 300 ? chunk.text.slice(0, 300) + '…' : chunk.text}</p>
      <EmbeddingPreview values={chunk.embedding_preview} />
    </li>
  )
}

function MemoryChunksCard({ mem }: { mem: MemoryWithChunks }) {
  const [open, setOpen] = useState(false)
  return (
    <article className="memory">
      <button className="row memory-toggle" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className="row-main">{mem.content.length > 160 ? mem.content.slice(0, 160) + '…' : mem.content}</span>
        <ChevronDown size={15} className="chev" aria-hidden />
      </button>
      <footer>
        <code title={mem.memory_id}>{mem.memory_id.slice(0, 8)}</code>
        <span>{mem.chunk_count === 1 ? '1 frammento' : `${mem.chunk_count} frammenti`}</span>
        <span>importanza {fmtPercent(mem.salience)}</span>
        {mem.tags.slice(0, 3).map((t) => <span key={t} className="tag">{t}</span>)}
      </footer>
      {open && (
        mem.chunks.length === 0
          ? <p className="card-body chunk-none">Questo ricordo non è nell’indice.</p>
          : <ol className="timeline chunks">{mem.chunks.map((c) => <ChunkCard key={c.chunk_id} chunk={c} />)}</ol>
      )}
    </article>
  )
}

export default function VectorMemoriesPanel() {
  const [tab, setTab] = useState<PanelTab>('episodic')
  const [query, setQuery] = useState('')
  const [repairing, setRepairing] = useState(false)
  const [message, setMessage] = useState('')

  const { status: index, refresh: refreshIndex } = useVectorStatus()
  const { memories: episodic, total, refresh: refreshEpisodes } = useMemories(100)
  const { data: semanticData, refresh: refreshKnowledge } = useSemanticMemories(100)
  const { data: chunksData, loading: chunksLoading } = useChunks(tab === 'chunks')

  const lists: Record<Exclude<PanelTab, 'chunks'>, { items: MemoryItem[]; empty: string }> = {
    episodic: { items: episodic.filter((m) => !m.is_dormant), empty: 'Ancora nessun episodio. Si creano parlando con ECHO.' },
    semantic: { items: semanticData?.items ?? [], empty: 'Ancora nessuna conoscenza. Nascono dal consolidamento degli episodi.' },
    dormant: { items: episodic.filter((m) => m.is_dormant), empty: 'Nessun ricordo inattivo.' },
  }
  const tabs: { id: PanelTab; label: string; count?: number }[] = [
    { id: 'episodic', label: 'Episodi', count: lists.episodic.items.length },
    { id: 'semantic', label: 'Conoscenze', count: semanticData?.total ?? 0 },
    { id: 'dormant', label: 'Inattivi', count: lists.dormant.items.length },
    { id: 'chunks', label: 'Indice' },
  ]

  const q = query.trim().toLowerCase()
  const list = tab === 'chunks' ? null : lists[tab]
  const found = list?.items.filter((m) => `${m.content} ${m.tags.join(' ')}`.toLowerCase().includes(q)) ?? []
  const episodesIndexed = index?.episodic_sqlite_count ? index.episodic_coverage_pct / 100 : null
  const knowledgeIndexed = index?.semantic_sqlite_count ? index.semantic_coverage_pct / 100 : null
  const incomplete = index && (index.episodic_vector_count < index.episodic_sqlite_count
    || index.semantic_vector_count < index.semantic_sqlite_count)

  const repairIndex = async () => {
    setRepairing(true)
    setMessage('')
    try {
      const r = await repairMemoryIndex()
      await Promise.all([refreshIndex(), refreshEpisodes(), refreshKnowledge()])
      const count = Object.values(r.embedded).reduce((sum, n) => sum + n, 0)
      setMessage(count
        ? `Ricordi aggiunti all’indice: ${count}.`
        : 'Nessun ricordo aggiunto. Se l’indice è incompleto, controlla il modello di embedding.')
    } catch {
      setMessage('Impossibile riparare l’indice. Riprova o controlla i log di ECHO.')
    } finally {
      setRepairing(false)
    }
  }

  return (
    <div className="page">
      {index && (
        <div className="kpi-row">
          <KpiTile label="Episodi" value={fmtNumber(index.episodic_sqlite_count)} note="ricordi di singole conversazioni" />
          <KpiTile label="Conoscenze" value={fmtNumber(index.semantic_sqlite_count)} note="ricavate da più episodi" />
          <KpiTile label="Episodi ricercabili" value={fmtPercent(episodesIndexed)} note="ritrovati per significato" />
          <KpiTile label="Conoscenze ricercabili" value={fmtPercent(knowledgeIndexed)} note="ritrovate per significato" />
        </div>
      )}
      {(incomplete || repairing || message) && (
        <Notice tone="warning" action={(incomplete || repairing) && <button className="btn" onClick={repairIndex} disabled={repairing}>{repairing ? 'Riparazione…' : 'Ripara l’indice'}</button>}>
          {message || 'Alcuni ricordi sono salvati ma non indicizzati. ECHO può ancora cercare per parole e riprova a indicizzarli durante il consolidamento.'}
        </Notice>
      )}

      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Tipo di ricordo">
          {tabs.map((t) => (
            <button key={t.id} aria-pressed={tab === t.id} onClick={() => setTab(t.id)}>
              {t.label}{t.count != null && <span className="text-muted"> {t.count}</span>}
            </button>
          ))}
        </div>
        {list && <input className="search" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filtra i ricordi" aria-label="Filtra i ricordi" />}
      </div>

      {list && found.map((m) => <MemoryCard key={m.id} m={m} />)}
      {list && found.length === 0 && (
        <div className="card-empty">{list.items.length ? `Nessun ricordo contiene “${query.trim()}”.` : list.empty}</div>
      )}
      {tab === 'episodic' && total > episodic.length && <p className="text-muted">Sono mostrati i {episodic.length} più recenti su {total}.</p>}

      {tab === 'chunks' && (
        !chunksData ? <div className="card-empty">{chunksLoading ? 'Caricamento…' : 'Indice non disponibile.'}</div>
          : chunksData.memories.length === 0 ? <div className="card-empty">L’indice delle conoscenze è ancora vuoto.</div>
            : chunksData.memories.map((m) => <MemoryChunksCard key={m.memory_id} mem={m} />)
      )}
    </div>
  )
}
