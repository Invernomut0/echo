import { useState } from 'react'
import { useMemories, useVectorStatus, useSemanticMemories, useChunks } from '../hooks'
import { repairMemoryIndex, type ChunkItem, type MemoryItem, type MemoryWithChunks } from '../api'
import { fmtNumber, fmtPercent, fmtWhen } from '../lib/format'
import { KpiTile, Meter, Notice } from './ui'

// ── Helpers ──────────────────────────────────────────────────────────────────

function MemoryCard({ m }: { m: MemoryItem }) {
  return (
    <article className="memory" style={{ opacity: m.is_dormant ? 0.7 : 1 }}>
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

/** Mini heat-map bar showing the first N embedding dimensions. */
function EmbeddingPreview({ values }: { values: number[] }) {
  if (values.length === 0) return null
  const min = Math.min(...values)
  const max = Math.max(...values)
  const range = max - min || 1
  return (
    <div style={{ display: 'flex', gap: 2, alignItems: 'flex-end', marginTop: 8 }}>
      {values.map((v, i) => {
        const norm = (v - min) / range
        // cool → warm gradient (blue-purple → orange)
        const r = Math.round(30 + norm * 200)
        const g = Math.round(80 + norm * 40)
        const b = Math.round(220 - norm * 180)
        return (
          <div
            key={i}
            title={`dim ${i}: ${v.toFixed(4)}`}
            style={{
              width: 14,
              height: Math.round(8 + norm * 20),
              borderRadius: 2,
              background: `rgb(${r},${g},${b})`,
              opacity: 0.85,
              flexShrink: 0,
            }}
          />
        )
      })}
      <span style={{ fontSize: 11, color: '#8c8c97', marginLeft: 4, alignSelf: 'center' }}>
        dimensioni 0–{values.length - 1}
      </span>
    </div>
  )
}

function ChunkCard({ chunk }: { chunk: ChunkItem }) {
  return (
    <div
      style={{
        background: '#0f0f1a',
        borderRadius: 6,
        padding: '8px 12px',
        marginBottom: 6,
        borderLeft: '3px solid #4f46e5',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <span style={{ fontSize: 11, color: '#9887ef', fontWeight: 700 }}>
          frammento {chunk.chunk_index}
        </span>
        <span style={{ fontSize: 11, color: '#8c8c97' }}>
          {chunk.char_count.toLocaleString('it-IT')} caratteri · {chunk.embedding_dim} dimensioni
        </span>
      </div>
      <p
        style={{
          fontSize: 12,
          color: '#ececf1',
          margin: 0,
          lineHeight: 1.55,
          wordBreak: 'break-word',
        }}
      >
        {chunk.text.length > 300 ? chunk.text.slice(0, 300) + '…' : chunk.text}
      </p>
      <EmbeddingPreview values={chunk.embedding_preview} />
    </div>
  )
}

function MemoryChunksCard({ mem }: { mem: MemoryWithChunks }) {
  const [expanded, setExpanded] = useState(false)
  return (
    <div
      style={{
        background: '#1a1a2e',
        borderRadius: 8,
        padding: '10px 14px',
        marginBottom: 10,
        border: '1px solid #2e2e36',
      }}
    >
      {/* Clickable header */}
      <div
        style={{ cursor: 'pointer', display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}
        onClick={() => setExpanded(e => !e)}
      >
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 5 }}>
          <code style={{ fontSize: 11, color: '#9887ef', fontFamily: 'monospace' }}>
            {mem.memory_id.slice(0, 8)}
          </code>
          <span
            style={{
              fontSize: 11,
              background: '#2e2e36',
              color: '#a9a9b4',
              borderRadius: 10,
              padding: '1px 7px',
            }}
          >
            {mem.chunk_count} chunk{mem.chunk_count !== 1 ? 's' : ''}
          </span>
          <span
            style={{
              fontSize: 11,
              background: '#312e81',
              color: '#9887ef',
              borderRadius: 10,
              padding: '1px 7px',
            }}
          >
            sal {mem.salience.toFixed(2)}
          </span>
          {mem.tags.slice(0, 3).map(t => (
            <span
              key={t}
              style={{
                fontSize: 11,
                background: '#1e1e40',
                color: '#9887ef',
                borderRadius: 10,
                padding: '1px 6px',
              }}
            >
              {t}
            </span>
          ))}
        </div>
        <span style={{ color: '#8c8c97', fontSize: 14, marginLeft: 8, flexShrink: 0 }}>
          {expanded ? '▲' : '▼'}
        </span>
      </div>

      {/* Content preview */}
      <p style={{ fontSize: 12, color: '#a9a9b4', margin: '6px 0 0', lineHeight: 1.45 }}>
        {mem.content.length > 160 ? mem.content.slice(0, 160) + '…' : mem.content}
      </p>

      {/* Expanded: individual chunks */}
      {expanded && (
        <div style={{ marginTop: 10 }}>
          {mem.chunks.length === 0 ? (
            <p style={{ color: '#8c8c97', fontSize: 12 }}>Questo ricordo non è nell’indice.</p>
          ) : (
            mem.chunks.map(c => <ChunkCard key={c.chunk_id} chunk={c} />)
          )}
        </div>
      )}
    </div>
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
