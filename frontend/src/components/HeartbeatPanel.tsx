import { useState, useEffect, useCallback } from 'react'
import type { ReactNode } from 'react'
import { ChevronDown, RefreshCw } from 'lucide-react'
import { apiFetch } from '../api'
import { Card, Chip, Notice, PageHead } from './ui'

interface HeartbeatEvent {
  id: string
  type: 'light' | 'deep' | 'curiosity' | 'initiative' | 'cron' | 'proactive' | 'evolution' | 'wiki_sync'
  timestamp: string
  actions: Record<string, unknown>
}

const TYPE_CONFIG: Record<string, { label: string; color: string }> = {
  light:      { label: 'Ciclo leggero',  color: '#338ced' },
  deep:       { label: 'Ciclo profondo', color: '#9887ef' },
  curiosity:  { label: 'Curiosità',      color: '#d28e05' },
  initiative: { label: 'Iniziativa',     color: '#0aac23' },
  cron:       { label: 'Pianificata',    color: '#00a888' },
  proactive:  { label: 'Contatto',       color: '#e24d8b' },
  evolution:  { label: 'Evoluzione',     color: '#7cb8f7' },
  wiki_sync:  { label: 'Wiki',           color: '#e76624' },
}

/** Counters shown on the row, by the key the backend logs them under. */
const COUNTER_LABELS: Record<string, string> = {
  memories_processed: 'esaminati', memories_promoted: 'diventati conoscenze', memories_pruned: 'resi inattivi',
  episodic_deduped: 'episodi doppi', semantic_deduped: 'conoscenze doppie', patterns_found: 'schemi',
  memories_stored: 'salvati', messages_generated: 'messaggi',
  isolated_found: 'pagine isolate', consolidated_isolated: 'pagine collegate', links_added: 'collegamenti',
  synced: 'sincronizzati', errors: 'errori', total_md: 'file', changed: 'cambiati',
  // older names
  promoted: 'promossi', pruned: 'resi inattivi', deduped: 'doppioni', processed: 'esaminati', stored: 'salvati',
  dreams: 'sogni', beliefs: 'convinzioni', findings: 'trovati',
}

/** Shown when the row is open, or not at all. */
const DETAIL_KEYS = new Set([
  'patterns', 'types', 'topics', 'promoted_snippets', 'pruned_snippets', 'deduped_pairs', 'details',
  'title', 'reason', 'status', 'message', 'skip_reason', 'skipped', 'error', 'sha', 'repo',
])

const SKIP_REASONS: [string, string][] = [
  ['disabled', 'disattivata'],
  ['user_active', 'stavi scrivendo'],
  ['user_session_active', 'stavi scrivendo'],
  ['not_idle', 'non ancora inattivo'],
  ['previous_cycle_running', 'il ciclo prima era ancora in corso'],
  ['min_interval', 'troppo presto dal ciclo prima'],
  ['cooldown', 'in pausa tra due sincronizzazioni'],
  ['no_new_commits', 'nessuna novità nel repository'],
  ['background_budget_exhausted', 'budget esaurito'],
  ['no_episodic_memories', 'nessun ricordo'],
  ['no_new_memories', 'nessun ricordo nuovo'],
  ['no_topics_extracted', 'nessun argomento trovato'],
  ['all_topics_recently_searched', 'argomenti già cercati di recente'],
]
function skipReason(raw: string): string {
  const hit = SKIP_REASONS.find(([k]) => raw === k || raw.startsWith(`${k} `))
  return hit ? hit[1] : raw.replace(/_/g, ' ')
}

const EVOLUTION_STATUS: Record<string, string> = {
  running: 'in prova', promoting: 'in applicazione', reverting: 'in ripristino', promoted: 'attiva',
  rejected: 'scartata', failed: 'interrotta', rolled_back: 'annullata',
}

const INITIATIVE_TYPES: Record<string, string> = {
  insight: 'intuizione', question: 'domanda', milestone: 'traguardo', reflection: 'riflessione',
}

function typeConfig(type: string) {
  const label = type.replace(/_/g, ' ')
  return TYPE_CONFIG[type] ?? { label: label.charAt(0).toUpperCase() + label.slice(1), color: '#a9a9b4' }
}

function relativeTime(iso: string): string {
  const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000)
  if (diff < 60)   return 'ora'
  if (diff < 3600) return `${Math.floor(diff / 60)} min fa`
  if (diff < 86400) return `${Math.floor(diff / 3600)} ore fa`
  return new Date(iso).toLocaleDateString('it-IT')
}

const list = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x) => typeof x === 'string') : [])

/** What the row says without opening it. */
function Summary({ ev }: { ev: HeartbeatEvent }) {
  const a = ev.actions
  if (ev.type === 'evolution') {
    return (
      <span className="row-main" title={String(a.reason ?? '')}>
        {String(a.title ?? '')}
        {typeof a.status === 'string' && <small>{EVOLUTION_STATUS[a.status] ?? a.status.replace(/_/g, ' ')}</small>}
      </span>
    )
  }
  if (ev.type === 'proactive' && typeof a.message === 'string') {
    return <span className="row-main">{a.message}</span>
  }

  const chips: ReactNode[] = []
  for (const [k, v] of Object.entries(a)) {
    if (DETAIL_KEYS.has(k)) continue
    if (typeof v === 'number') {
      if (v > 0) chips.push(<Chip key={k}>{COUNTER_LABELS[k] ?? k.replace(/_/g, ' ')} {v}</Chip>)
    } else if (typeof v === 'boolean') {
      if (k === 'delivered') chips.push(<Chip key={k}>{v ? 'inviato' : 'non inviato'}</Chip>)
    } else if (typeof v === 'string' && v) {
      chips.push(<Chip key={k}>{k.replace(/_/g, ' ')}: {v}</Chip>)
    }
  }
  if (typeof a.skip_reason === 'string' && a.skip_reason) chips.push(<Chip key="skip">saltato</Chip>)
  if (typeof a.skipped === 'string') chips.push(<Chip key="skipped" title={a.skipped}>saltato: {skipReason(a.skipped)}</Chip>)
  if (typeof a.error === 'string') chips.push(<Chip key="error" color="#eb6263">errore</Chip>)

  return (
    <span className="row-main">
      {chips.length > 0 ? <span className="chips">{chips}</span> : <small>Nessun cambiamento</small>}
    </span>
  )
}

function Details({ ev }: { ev: HeartbeatEvent }) {
  const a = ev.actions
  const patterns = list(a.patterns)
  const promoted = list(a.promoted_snippets)
  const pruned   = list(a.pruned_snippets)
  const topics   = list(a.topics)
  const types    = list(a.types)
  const pairs    = Array.isArray(a.deduped_pairs) ? (a.deduped_pairs as { winner: string; loser: string }[]) : []
  const links    = Array.isArray(a.details) ? (a.details as { page?: string; linked_to?: string[] }[]) : []

  return (
    <div className="row-open">
      <p className="text-muted">
        {new Date(ev.timestamp).toLocaleString('it-IT')} · id {ev.id}
        {typeof a.repo === 'string' && <> · {a.repo}{typeof a.sha === 'string' && `@${a.sha}`}</>}
      </p>

      {ev.type === 'evolution' && typeof a.reason === 'string' && a.reason && <p>{a.reason}</p>}
      {typeof a.skip_reason === 'string' && a.skip_reason && <p>Saltato: {skipReason(a.skip_reason)}</p>}
      {typeof a.error === 'string' && <p className="text-critical">Errore: {a.error}</p>}

      {patterns.length > 0 && (
        <><h4 className="card-sub">Schemi</h4><ul>{patterns.map((p, i) => <li key={i}>{p}</li>)}</ul></>
      )}
      {promoted.length > 0 && (
        <><h4 className="card-sub">Diventati conoscenze</h4><ul>{promoted.map((s, i) => <li key={i}>{s}…</li>)}</ul></>
      )}
      {pruned.length > 0 && (
        <><h4 className="card-sub">Resi inattivi</h4><ul>{pruned.map((s, i) => <li key={i}>{s}…</li>)}</ul></>
      )}
      {pairs.length > 0 && (
        <>
          <h4 className="card-sub">Doppioni uniti</h4>
          <ul>
            {pairs.map((p, i) => (
              <li key={i}>{p.winner}… <span className="text-muted">ha assorbito</span> <s className="text-muted">{p.loser}…</s></li>
            ))}
          </ul>
        </>
      )}
      {topics.length > 0 && (
        <><h4 className="card-sub">Argomenti cercati</h4><ul>{topics.map((t, i) => <li key={i}>{t}</li>)}</ul></>
      )}
      {types.length > 0 && (
        <p>Tipi di iniziativa: {types.map((t) => INITIATIVE_TYPES[t] ?? t).join(', ')}</p>
      )}
      {links.length > 0 && (
        <>
          <h4 className="card-sub">Pagine collegate</h4>
          <ul>{links.map((d, i) => <li key={i}>{d.page} → {(d.linked_to ?? []).join(', ')}</li>)}</ul>
        </>
      )}
    </div>
  )
}

function EventRow({ ev }: { ev: HeartbeatEvent }) {
  const [expanded, setExpanded] = useState(false)
  const cfg = typeConfig(ev.type)
  return (
    <li>
      <button className="row" aria-expanded={expanded} onClick={() => setExpanded((x) => !x)}>
        <Chip color={cfg.color}>{cfg.label}</Chip>
        <Summary ev={ev} />
        <time className="row-meta" dateTime={ev.timestamp} title={new Date(ev.timestamp).toLocaleString('it-IT')}>
          {relativeTime(ev.timestamp)}
        </time>
        <ChevronDown className="chev" size={16} aria-hidden />
      </button>
      {expanded && <Details ev={ev} />}
    </li>
  )
}

export default function HeartbeatPanel({ active }: { active: boolean }) {
  const [events, setEvents]     = useState<HeartbeatEvent[]>([])
  const [loading, setLoading]   = useState(false)
  const [error, setError]       = useState<string | null>(null)
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null)

  const fetch_ = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const r = await apiFetch('/api/consolidation/heartbeat-log?limit=30')
      if (!r.ok) throw new Error(`${r.status}`)
      const data: HeartbeatEvent[] = await r.json()
      setEvents(data)
      setLastRefresh(new Date())
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!active) return
    fetch_()
    const id = setInterval(fetch_, 30_000)
    return () => clearInterval(id)
  }, [active, fetch_])

  return (
    <div className="page">
      <PageHead title="Eventi" sub="Consolidamento, curiosità, iniziative e messaggi spontanei">
        {lastRefresh && <span className="text-muted">aggiornato {relativeTime(lastRefresh.toISOString())}</span>}
        <button className="btn" onClick={fetch_} disabled={loading}>
          <RefreshCw size={14} className={loading ? 'spin' : undefined} aria-hidden />
          Aggiorna
        </button>
      </PageHead>

      {error && <Notice tone="critical">Eventi non disponibili ({error})</Notice>}

      <Card>
        <ul className="legend">
          {Object.values(TYPE_CONFIG).map((cfg) => (
            <li key={cfg.label}><i style={{ background: cfg.color }} />{cfg.label}</li>
          ))}
        </ul>
        {events.length === 0 ? (
          <p className="card-empty">
            {loading ? 'Caricamento…' : error ? 'Nessun evento da mostrare.' : 'Ancora nessun evento. Il primo ciclo parte dopo 5 minuti di inattività.'}
          </p>
        ) : (
          <ul className="rows">
            {events.map((ev) => <EventRow key={ev.id + ev.timestamp} ev={ev} />)}
          </ul>
        )}
      </Card>
    </div>
  )
}
