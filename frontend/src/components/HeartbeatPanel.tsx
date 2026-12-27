import { useState, useEffect, useCallback } from 'react'
import { apiFetch } from '../api'

interface HeartbeatEvent {
  id: string
  type: 'light' | 'deep' | 'curiosity' | 'initiative' | 'cron' | 'proactive' | 'evolution' | 'wiki_sync'
  timestamp: string
  actions: Record<string, unknown>
}

const TYPE_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  light:      { label: 'Leggero',      color: '#338ced', bg: 'rgba(51,140,237,0.12)' },
  deep:       { label: 'Profondo',   color: '#9887ef', bg: 'rgba(152,135,239,0.12)' },
  curiosity:  { label: 'Curiosità',  color: '#d28e05', bg: 'rgba(210,142,5,0.12)' },
  initiative: { label: 'Iniziativa', color: '#0aac23', bg: 'rgba(10,172,35,0.12)' },
  cron:       { label: 'Pianificata',       color: '#338ced', bg: 'rgba(56,189,248,0.12)' },
  proactive:  { label: 'Contatto', color: '#e24d8b', bg: 'rgba(236,72,153,0.12)' },
  evolution:  { label: 'Evoluzione', color: '#7cb8f7', bg: 'rgba(124,184,247,0.12)' },
  wiki_sync:  { label: 'Wiki',    color: '#9887ef', bg: 'rgba(152,135,239,0.12)' },
}

const ACTION_LABELS: Record<string, string> = {
  promoted: 'promossi', pruned: 'resi inattivi', deduped: 'doppioni', processed: 'esaminati', stored: 'salvati',
  dreams: 'sogni', beliefs: 'convinzioni', findings: 'trovati', topics: 'argomenti', status: 'esito', skip_reason: 'motivo',
}

function relativeTime(iso: string): string {
  const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000)
  if (diff < 60)   return 'ora'
  if (diff < 3600) return `${Math.floor(diff / 60)} min fa`
  if (diff < 86400) return `${Math.floor(diff / 3600)} ore fa`
  return new Date(iso).toLocaleDateString('it-IT')
}

function ActionPills({ actions }: { actions: Record<string, unknown> }) {
  const pills: { label: string; value: string; nonzero: boolean }[] = []
  for (const [k, v] of Object.entries(actions)) {
    if (k === 'patterns' || k === 'types') continue
    if (typeof v === 'object') continue // lists are shown when the row is open
    const val = typeof v === 'number' ? v : String(v)
    const nonzero = typeof val === 'number' ? val > 0 : val !== '0'
    pills.push({ label: ACTION_LABELS[k] ?? k.replace(/_/g, ' '), value: String(val), nonzero })
  }
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
      {pills.map(p => (
        <span key={p.label} style={{
          fontSize: 11,
          padding: '2px 8px',
          borderRadius: 4,
          background: p.nonzero ? 'rgba(255,255,255,0.08)' : 'rgba(255,255,255,0.03)',
          color: p.nonzero ? '#ececf1' : '#8c8c97',
          border: '1px solid rgba(255,255,255,0.06)',
        }}>
          {p.label}: <b>{p.value}</b>
        </span>
      ))}
    </div>
  )
}

function EventRow({ ev }: { ev: HeartbeatEvent }) {
  const [expanded, setExpanded] = useState(false)
  const cfg = TYPE_CONFIG[ev.type] ?? { label: ev.type.toUpperCase(), color: '#a9a9b4', bg: 'rgba(148,163,184,0.1)' }
  const patterns = ev.actions.patterns as string[] | undefined
  const types    = ev.actions.types    as string[] | undefined

  return (
    <div style={{
      borderBottom: '1px solid rgba(255,255,255,0.05)',
      padding: '10px 0',
    }}>
      <div
        style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer' }}
        onClick={() => setExpanded(x => !x)}
      >
        {/* type badge */}
        <span style={{
          fontSize: 11,
          fontWeight: 700,
          padding: '2px 7px',
          borderRadius: 4,
          color: cfg.color,
          background: cfg.bg,
          border: `1px solid ${cfg.color}33`,
          minWidth: 80,
          textAlign: 'center',
          flexShrink: 0,
        }}>
          {cfg.label}
        </span>
        {/* time */}
        <span style={{ fontSize: 11, color: '#8c8c97', flexShrink: 0, minWidth: 70 }}>
          {relativeTime(ev.timestamp)}
        </span>
        {/* summary pills inline */}
        <div style={{ flex: 1, minWidth: 0 }}>
          {ev.type === 'evolution'
            ? <span style={{ fontSize: 13 }} title={String(ev.actions.reason ?? '')}>{String(ev.actions.title ?? '')}</span>
            : <ActionPills actions={ev.actions} />}
        </div>
        {/* expand chevron */}
        <span style={{ color: '#8c8c97', fontSize: 12, flexShrink: 0 }}>
          {expanded ? '▲' : '▼'}
        </span>
      </div>

      {expanded && (
        <div style={{
          marginTop: 10,
          paddingLeft: 90,
          fontSize: 11,
          color: '#a9a9b4',
          display: 'flex',
          flexDirection: 'column',
          gap: 4,
        }}>
          <div style={{ color: '#8c8c97', fontFamily: 'monospace' }}>
            {new Date(ev.timestamp).toLocaleString('it-IT')} · id: {ev.id}
          </div>
          {patterns && patterns.length > 0 && (
            <div>
              <span style={{ color: '#8c8c97' }}>schemi: </span>
              {patterns.map((p: string, i: number) => (
                <span key={i} style={{ marginRight: 8, color: '#9887ef' }}>"{p}"</span>
              ))}
            </div>
          )}

          {/* Promoted memories */}
          {(ev.actions.promoted_snippets as string[] | undefined)?.length! > 0 && (
            <div>
              <div style={{ color: '#0aac23', marginBottom: 2 }}>diventati conoscenze:</div>
              {(ev.actions.promoted_snippets as string[]).map((s: string, i: number) => (
                <div key={i} style={{ paddingLeft: 12, color: '#0aac23', fontStyle: 'italic' }}>· {s}…</div>
              ))}
            </div>
          )}

          {/* Pruned / dormant memories */}
          {(ev.actions.pruned_snippets as string[] | undefined)?.length! > 0 && (
            <div>
              <div style={{ color: '#eb6263', marginBottom: 2 }}>resi inattivi:</div>
              {(ev.actions.pruned_snippets as string[]).map((s: string, i: number) => (
                <div key={i} style={{ paddingLeft: 12, color: '#eb6263', fontStyle: 'italic' }}>· {s}…</div>
              ))}
            </div>
          )}

          {/* Deduped pairs */}
          {(ev.actions.deduped_pairs as Array<{winner:string,loser:string}> | undefined)?.length! > 0 && (
            <div>
              <div style={{ color: '#e76624', marginBottom: 2 }}>doppioni uniti:</div>
              {(ev.actions.deduped_pairs as Array<{winner:string,loser:string}>).map((p, i) => (
                <div key={i} style={{ paddingLeft: 12, fontSize: 11 }}>
                  <span style={{ color: '#0aac23' }}>✓ {p.winner}…</span>
                  {' → '}
                  <span style={{ color: '#eb6263', textDecoration: 'line-through' }}>{p.loser}…</span>
                </div>
              ))}
            </div>
          )}

          {/* Curiosity skip reason */}
          {(ev.actions.skip_reason as string | undefined) && (
            <div style={{ color: '#8c8c97', fontStyle: 'italic' }}>
              saltato: {ev.actions.skip_reason as string}
            </div>
          )}

          {/* Curiosity topics searched */}
          {(ev.actions.topics as string[] | undefined)?.length! > 0 && (
            <div>
              <span style={{ color: '#8c8c97' }}>cercati: </span>
              {(ev.actions.topics as string[]).map((t: string, i: number) => (
                <span key={i} style={{ marginRight: 8, color: '#d28e05' }}>"{t}"</span>
              ))}
            </div>
          )}

          {types && types.length > 0 && (
            <div>
              <span style={{ color: '#8c8c97' }}>tipi di iniziativa: </span>
              {types.join(', ')}
            </div>
          )}
        </div>
      )}
    </div>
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
    <div style={{
      flex: 1,
      overflow: 'hidden',
      display: 'flex',
      flexDirection: 'column',
      padding: '20px 24px',
      gap: 16,
    }}>
      {/* header */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div>
          <div style={{ fontSize: 15, fontWeight: 600, color: '#ececf1' }}>Eventi</div>
          <div style={{ fontSize: 12, color: '#8c8c97', marginTop: 2 }}>
            Consolidamento, curiosità, iniziative e messaggi spontanei
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          {lastRefresh && (
            <span style={{ fontSize: 11, color: '#8c8c97' }}>
              aggiornato {relativeTime(lastRefresh.toISOString())}
            </span>
          )}
          <button
            onClick={fetch_}
            disabled={loading}
            style={{
              padding: '5px 12px',
              borderRadius: 6,
              border: '1px solid rgba(255,255,255,0.1)',
              background: 'rgba(255,255,255,0.05)',
              color: '#a9a9b4',
              cursor: loading ? 'default' : 'pointer',
              fontSize: 12,
            }}
          >
            {loading ? '…' : 'Aggiorna'}
          </button>
        </div>
      </div>

      {/* legend */}
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
        {Object.entries(TYPE_CONFIG).map(([k, cfg]) => (
          <span key={k} style={{ fontSize: 11, color: cfg.color, display: 'flex', alignItems: 'center', gap: 4 }}>
            <span style={{ width: 8, height: 8, borderRadius: '50%', background: cfg.color, display: 'inline-block' }} />
            {cfg.label}
          </span>
        ))}
      </div>

      {/* content */}
      <div style={{
        flex: 1,
        overflowY: 'auto',
        background: 'rgba(255,255,255,0.02)',
        borderRadius: 8,
        border: '1px solid rgba(255,255,255,0.06)',
        padding: '8px 16px',
      }}>
        {error && (
          <div style={{ color: '#eb6263', fontSize: 12, padding: '20px 0' }}>Eventi non disponibili ({error})</div>
        )}
        {!error && events.length === 0 && !loading && (
          <div style={{ color: '#8c8c97', fontSize: 13, padding: '40px 0', textAlign: 'center' }}>
            Ancora nessun evento. Il primo ciclo parte dopo 5 minuti di inattività.
          </div>
        )}
        {events.map(ev => <EventRow key={ev.id + ev.timestamp} ev={ev} />)}
      </div>
    </div>
  )
}
