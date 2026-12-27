import { useState, useEffect, useCallback, useRef } from 'react'
import {
  fetchCuriosityActivity,
  triggerCuriosityCycle,
  submitStimulusFeedback,
  guideTopics,
  triggerCuriosityCycle as _triggerForZpd,
  type CycleRecord,
  type CuriosityActivity,
  type CuriosityFinding,
  type InterestTopic,
  type StimulusItem,
} from '../api'
import { useCuriosityProfile } from '../hooks'

// ── Constants ─────────────────────────────────────────────────────────────

const SOURCE_META: Record<string, { label: string; color: string; emoji: string }> = {
  arxiv:      { label: 'arXiv',      color: '#338ced', emoji: '📄' },
  hn:         { label: 'HN',         color: '#e76624', emoji: '🟠' },
  wikipedia:  { label: 'Wikipedia',  color: '#0aac23', emoji: '📖' },
  duckduckgo: { label: 'DDG',        color: '#9887ef', emoji: '🔍' },
  brave:      { label: 'Brave',      color: '#e76624', emoji: '🦁' },
  fetch:      { label: 'Fetch',      color: '#d28e05', emoji: '🌐' },
}

const STATUS_META: Record<string, { label: string; color: string; dot: string }> = {
  running:   { label: 'In corso',   color: '#338ced', dot: '#338ced' },
  completed: { label: 'Concluso',      color: '#0aac23', dot: '#0aac23' },
  skipped:   { label: 'Saltati',   color: '#a9a9b4', dot: '#a9a9b4' },
  error:     { label: 'Errore',     color: '#eb6263', dot: '#eb6263' },
}

const POLL_INTERVAL_MS = 8_000

// ── Helpers ───────────────────────────────────────────────────────────────

function fmtTime(iso: string): string {
  return new Date(iso).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function fmtDate(iso: string): string {
  const d = new Date(iso)
  const today = new Date()
  if (d.toDateString() === today.toDateString()) return `Oggi, ${fmtTime(iso)}`
  return d.toLocaleDateString('it-IT', { month: 'short', day: 'numeric' }) + ' · ' + fmtTime(iso)
}

function fmtDuration(start: string, end: string | null): string {
  if (!end) return '…'
  const ms = new Date(end).getTime() - new Date(start).getTime()
  if (ms < 1000) return `${ms}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.round(ms / 60_000)}m`
}

function fmtIdle(secs: number | null): string {
  if (secs === null) return '—'
  if (secs < 60) return `${secs.toFixed(0)}s`
  if (secs < 3600) return `${(secs / 60).toFixed(0)}m`
  return `${(secs / 3600).toFixed(1)}h`
}

// ── Sub-components ────────────────────────────────────────────────────────

function TopicPill({ text }: { text: string }) {
  return (
    <span className="curiosity-topic-pill">{text}</span>
  )
}

function SourceBar({ bySource }: { bySource: Record<string, number> }) {
  const total = Object.values(bySource).reduce((a, b) => a + b, 0)
  if (total === 0) return null
  const sources = Object.entries(bySource).filter(([, n]) => n > 0)
  return (
    <div style={{ marginTop: 8 }}>
      <div style={{ fontSize: 11, color: '#8c8c97', letterSpacing: '0.07em', textTransform: 'uppercase', marginBottom: 5 }}>
        Sources · {total} results
      </div>
      {/* Stacked bar */}
      <div className="curiosity-source-bar">
        {sources.map(([src, n]) => {
          const meta = SOURCE_META[src] ?? { color: '#8c8c97', label: src, emoji: '•' }
          return (
            <div
              key={src}
              className="curiosity-source-segment"
              style={{ width: `${(n / total) * 100}%`, background: meta.color }}
              title={`${meta.label}: ${n}`}
            />
          )
        })}
      </div>
      {/* Legend */}
      <div className="curiosity-source-legend">
        {sources.map(([src, n]) => {
          const meta = SOURCE_META[src] ?? { color: '#8c8c97', label: src, emoji: '•' }
          return (
            <span key={src} className="curiosity-source-chip" style={{ '--chip-color': meta.color } as React.CSSProperties}>
              <span style={{ color: meta.color, fontSize: 11, marginRight: 3 }}>■</span>
              {meta.label} <span style={{ opacity: 0.6 }}>{n}</span>
            </span>
          )
        })}
      </div>
    </div>
  )
}

function FindingsAccordion({ findings }: { findings: CuriosityFinding[] }) {
  const [open, setOpen] = useState(false)
  if (findings.length === 0) return null
  return (
    <div style={{ marginTop: 8 }}>
      <button
        className="curiosity-findings-toggle"
        onClick={() => setOpen(o => !o)}
      >
        <span>{open ? '▾' : '▸'}</span>
        <span>{findings.length} finding{findings.length !== 1 ? 's' : ''} salvati</span>
      </button>
      {open && (
        <div className="curiosity-findings-list">
          {findings.map((f, i) => {
            const meta = SOURCE_META[f.source] ?? { color: '#8c8c97', label: f.source, emoji: '•' }
            return (
              <div key={i} className="curiosity-finding-row">
                <span style={{ color: meta.color, fontSize: 11, flexShrink: 0 }}>{meta.emoji}</span>
                <div style={{ minWidth: 0 }}>
                  {f.url ? (
                    <a href={f.url} target="_blank" rel="noopener noreferrer" className="curiosity-finding-title">
                      {f.title}
                    </a>
                  ) : (
                    <span className="curiosity-finding-title" style={{ cursor: 'default' }}>{f.title}</span>
                  )}
                  <div style={{ fontSize: 11, color: '#8c8c97', marginTop: 1 }}>
                    <span style={{ color: meta.color }}>{meta.label}</span>
                    {' · '}
                    <span style={{ color: '#9887ef' }}>{f.topic}</span>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

function CycleCard({ cycle }: { cycle: CycleRecord }) {
  const st = STATUS_META[cycle.status] ?? STATUS_META.error
  const isCompleted = cycle.status === 'completed'
  const isRunning = cycle.status === 'running'

  return (
    <div className={`curiosity-cycle-card ${isRunning ? 'curiosity-cycle-card--running' : ''}`}>
      {/* Header row */}
      <div className="curiosity-cycle-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <span
            className="curiosity-status-dot"
            style={{ background: st.dot, boxShadow: isRunning ? `0 0 8px ${st.dot}` : 'none' }}
          />
          <span style={{ fontSize: 12, color: '#ececf1', fontWeight: 500 }}>
            {fmtDate(cycle.started_at)}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          {cycle.idle_seconds !== null && (
            <span style={{ fontSize: 11, color: '#8c8c97' }}>
              inattività {fmtIdle(cycle.idle_seconds)}
            </span>
          )}
          <span className="curiosity-status-badge" style={{ color: st.color, borderColor: st.color + '33' }}>
            {isRunning ? '⟳ ' : ''}{st.label}
          </span>
          <span style={{ fontSize: 11, color: '#8c8c97' }}>
            {fmtDuration(cycle.started_at, cycle.finished_at)}
          </span>
        </div>
      </div>

      {/* Skip reason */}
      {cycle.skip_reason && (
        <div style={{ fontSize: 11, color: '#8c8c97', marginTop: 6, fontStyle: 'italic' }}>
          ↳ {cycle.skip_reason}
        </div>
      )}

      {/* Topics */}
      {cycle.topics_searched.length > 0 && (
        <div style={{ marginTop: 8 }}>
          <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.07em', marginBottom: 5 }}>
            Argomenti cercati
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
            {cycle.topics_searched.map((t) => <TopicPill key={t} text={t} />)}
          </div>
        </div>
      )}
      {cycle.topics_proposed.length > 0 && cycle.topics_searched.length === 0 && (
        <div style={{ marginTop: 8 }}>
          <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.07em', marginBottom: 5 }}>
            Argomenti proposti
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
            {cycle.topics_proposed.map((t) => (
              <span key={t} className="curiosity-topic-pill" style={{ opacity: 0.45 }}>{t}</span>
            ))}
          </div>
        </div>
      )}

      {/* Source bar */}
      {isCompleted && <SourceBar bySource={cycle.results_by_source} />}

      {/* Stats row */}
      {isCompleted && (
        <div className="curiosity-stats-row">
          <span className="curiosity-stat">
            <span className="curiosity-stat-n">{cycle.total_found}</span> trovati
          </span>
          <span className="curiosity-stat-sep">·</span>
          <span className="curiosity-stat">
            <span className="curiosity-stat-n" style={{ color: '#0aac23' }}>{cycle.total_stored}</span> salvati
          </span>
          <span className="curiosity-stat-sep">·</span>
          <span className="curiosity-stat">
            <span className="curiosity-stat-n" style={{ color: '#a9a9b4' }}>{cycle.total_deduped}</span> doppioni
          </span>
        </div>
      )}

      {/* Findings accordion */}
      {isCompleted && <FindingsAccordion findings={cycle.findings} />}
    </div>
  )
}

// ── Stats Header ──────────────────────────────────────────────────────────

function StatsHeader({
  data,
  onTrigger,
  triggering,
}: {
  data: CuriosityActivity
  onTrigger: () => void
  triggering: boolean
}) {
  const { stats, is_running } = data
  return (
    <div className="curiosity-stats-header">
      <div className="curiosity-stat-cards">
        <div className="curiosity-stat-card">
          <div className="curiosity-stat-card-label">Cicli</div>
          <div className="curiosity-stat-card-value">{stats.total_cycles}</div>
        </div>
        <div className="curiosity-stat-card">
          <div className="curiosity-stat-card-label">Conclusi</div>
          <div className="curiosity-stat-card-value" style={{ color: '#0aac23' }}>{stats.completed}</div>
        </div>
        <div className="curiosity-stat-card">
          <div className="curiosity-stat-card-label">Saltati</div>
          <div className="curiosity-stat-card-value" style={{ color: '#a9a9b4' }}>{stats.skipped}</div>
        </div>
        <div className="curiosity-stat-card">
          <div className="curiosity-stat-card-label">Ricordi salvati</div>
          <div className="curiosity-stat-card-value" style={{ color: '#9887ef' }}>{stats.total_stored}</div>
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        {/* Status pill */}
        <div className="curiosity-status-pill" data-running={is_running}>
          <span
            className="curiosity-status-dot"
            style={{
              background: is_running ? '#338ced' : '#8c8c97',
              boxShadow: is_running ? '0 0 8px #338ced' : 'none',
            }}
          />
          <span style={{ fontSize: 11, color: is_running ? '#338ced' : '#8c8c97' }}>
            {is_running ? 'In corso…' : 'In attesa'}
          </span>
        </div>

        {/* Trigger button */}
        <button
          className="curiosity-trigger-btn"
          onClick={onTrigger}
          disabled={triggering || is_running}
          title="Avvia subito una ricerca autonoma"
        >
          {triggering || is_running ? (
            <span className="curiosity-spinner" />
          ) : (
            '⚡'
          )}
          {triggering ? 'In corso…' : 'Avvia una ricerca'}
        </button>
      </div>
    </div>
  )
}

// ── Recently Searched ─────────────────────────────────────────────────────

function RecentlySearched({ topics }: { topics: string[] }) {
  if (topics.length === 0) return null
  return (
    <div className="curiosity-recently-searched">
      <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.07em', marginBottom: 6 }}>
        Cercati di recente
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
        {topics.map((t) => (
          <span key={t} className="curiosity-topic-pill curiosity-topic-pill--recent">{t}</span>
        ))}
      </div>
    </div>
  )
}

// ── Source Legend ─────────────────────────────────────────────────────────

function SourceLegend() {
  return (
    <div className="curiosity-legend-row">
      {Object.entries(SOURCE_META).map(([key, meta]) => (
        <span key={key} className="curiosity-legend-item">
          <span style={{ color: meta.color }}>■</span> {meta.label}
        </span>
      ))}
    </div>
  )
}

// ── Main Panel ────────────────────────────────────────────────────────────

// ── Interest Profile Section ──────────────────────────────────────────────

function InterestProfileSection({
  topics,
  onExclude,
}: {
  topics: InterestTopic[]
  onExclude: (topic: string) => void
}) {
  if (topics.length === 0) {
    return (
      <div className="coevo-section">
        <div className="coevo-section-title">Interessi</div>
        <div className="coevo-empty">Ancora nessun interesse. Il profilo si forma parlando con ECHO.</div>
      </div>
    )
  }
  return (
    <div className="coevo-section">
      <div className="coevo-section-title">Interessi
        <span className="coevo-section-subtitle">{topics.length} argomenti seguiti</span>
      </div>
      <div className="coevo-topic-list">
        {topics.map(t => (
          <div key={t.topic} className="coevo-topic-row">
            <div className="coevo-topic-meta">
              <span className="coevo-topic-label">{t.topic}</span>
              <span className="coevo-topic-count">{t.interaction_count}×</span>
            </div>
            <div className="coevo-affinity-track">
              <div
                className="coevo-affinity-bar"
                style={{ width: `${Math.round(t.affinity_score * 100)}%` }}
              />
              <span className="coevo-affinity-pct">{Math.round(t.affinity_score * 100)}%</span>
            </div>
            <button
              className="coevo-exclude-btn"
              title="Escludi questo argomento"
              onClick={() => onExclude(t.topic)}
            >✕</button>
          </div>
        ))}
      </div>
    </div>
  )
}

// ── ZPD Zone Section ──────────────────────────────────────────────────────

function ZpdZoneSection({
  topics,
  onExplore,
}: {
  topics: string[]
  onExplore: (topic: string) => void
}) {
  if (topics.length === 0) return null
  return (
    <div className="coevo-section">
      <div className="coevo-section-title">Da esplorare
        <span className="coevo-section-subtitle">argomenti vicini ai tuoi interessi</span>
      </div>
      <div className="coevo-zpd-list">
        {topics.map(t => (
          <div key={t} className="coevo-zpd-row">
            <span className="coevo-zpd-label">{t}</span>
            <button
              className="coevo-explore-btn"
              title="Chiedi a ECHO di cercare ora"
              onClick={() => onExplore(t)}
            >Esplora</button>
          </div>
        ))}
      </div>
    </div>
  )
}

// ── Pending Findings Section ──────────────────────────────────────────────

function StarRating({
  value,
  onChange,
}: {
  value: number | null
  onChange: (score: number) => void
}) {
  const [hover, setHover] = useState<number | null>(null)
  return (
    <div className="coevo-stars">
      {[1, 2, 3, 4, 5].map(n => {
        const score = n / 5
        const active = hover !== null ? n <= (hover * 5) : value !== null && n <= Math.round(value * 5)
        return (
          <span
            key={n}
            className={`coevo-star${active ? ' active' : ''}`}
            onMouseEnter={() => setHover(score)}
            onMouseLeave={() => setHover(null)}
            onClick={() => onChange(score)}
          >★</span>
        )
      })}
    </div>
  )
}

function PendingFindingsSection({
  findings,
  onFeedback,
}: {
  findings: StimulusItem[]
  onFeedback: (id: string, score: number) => void
}) {
  if (findings.length === 0) {
    return (
      <div className="coevo-section">
        <div className="coevo-section-title">Scoperte in attesa
          <span className="coevo-section-subtitle">da mostrarti alla prossima occasione</span>
        </div>
        <div className="coevo-empty">Nessuna scoperta in attesa. Compaiono quando una ricerca incontra i tuoi interessi.</div>
      </div>
    )
  }
  return (
    <div className="coevo-section">
      <div className="coevo-section-title">Scoperte in attesa
        <span className="coevo-section-subtitle">{findings.length} in coda</span>
      </div>
      <div className="coevo-findings-list">
        {findings.map(f => (
          <div key={f.id} className="coevo-finding-row">
            <div className="coevo-finding-meta">
              <span className="coevo-finding-topic">{f.topic}</span>
              <span className="coevo-finding-aff">{Math.round(f.affinity_score * 100)}% match</span>
            </div>
            <div className="coevo-finding-content">{f.content}</div>
            <StarRating value={f.feedback_score} onChange={(s) => onFeedback(f.id, s)} />
          </div>
        ))}
      </div>
    </div>
  )
}

// ── Main Panel ────────────────────────────────────────────────────────────

export default function CuriosityPanel() {
  const [data, setData] = useState<CuriosityActivity | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [triggering, setTriggering] = useState(false)
  const [triggerMsg, setTriggerMsg] = useState<string | null>(null)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const { profile, findings, loading: profileLoading, refresh: refreshProfile } = useCuriosityProfile(true)

  const load = useCallback(async () => {
    try {
      const result = await fetchCuriosityActivity(60)
      setData(result)
      setError(null)
    } catch (e) {
      setError(String(e))
    }
  }, [])

  useEffect(() => {
    load()
    intervalRef.current = setInterval(load, POLL_INTERVAL_MS)
    return () => { if (intervalRef.current) clearInterval(intervalRef.current) }
  }, [load])

  const handleTrigger = async () => {
    setTriggering(true)
    setTriggerMsg(null)
    try {
      const r = await triggerCuriosityCycle()
      setTriggerMsg(r.stored > 0 ? `Ricerca conclusa: ${r.stored} nuovi ricordi` : 'Ricerca conclusa, nulla di nuovo')
      await load()
      refreshProfile()
    } catch (e) {
      setTriggerMsg(`✗ ${e}`)
    } finally {
      setTriggering(false)
    }
  }

  const handleExclude = async (topic: string) => {
    try {
      await guideTopics([], [topic])
      refreshProfile()
    } catch { /* ignore */ }
  }

  const handleFeedback = async (id: string, score: number) => {
    try {
      await submitStimulusFeedback(id, score)
      refreshProfile()
    } catch { /* ignore */ }
  }

  const handleExploreZpd = async (topic: string) => {
    try {
      await guideTopics([topic], [])
      await triggerCuriosityCycle()
      refreshProfile()
      await load()
    } catch { /* ignore */ }
  }

  return (
    <div className="curiosity-panel">
      {/* Title bar */}
      <div className="curiosity-title-bar">
        <span className="curiosity-title">
          <span style={{ color: '#338ced' }}>◈</span> Fonti
        </span>
        <span className="curiosity-subtitle">
          ECHO cerca da solo quando non lo usi
        </span>
        <SourceLegend />
      </div>

      {error && (
        <div className="curiosity-error">{error}</div>
      )}

      {triggerMsg && (
        <div className="curiosity-trigger-msg" data-ok={!triggerMsg.startsWith('✗')}>
          {triggerMsg}
        </div>
      )}

      {/* ── Co-evolution sections ── */}
      <InterestProfileSection
        topics={profile?.primary_interests ?? []}
        onExclude={handleExclude}
      />
      <PendingFindingsSection
        findings={findings}
        onFeedback={handleFeedback}
      />
      {(profile?.zpd_topics ?? []).length > 0 && (
        <ZpdZoneSection
          topics={profile!.zpd_topics}
          onExplore={handleExploreZpd}
        />
      )}

      {data ? (
        <>
          <StatsHeader data={data} onTrigger={handleTrigger} triggering={triggering} />
          <RecentlySearched topics={data.recently_searched} />

          {/* Cycle timeline */}
          <div className="curiosity-timeline-label">
            Cronologia
            <span style={{ marginLeft: 8, color: '#8c8c97', fontWeight: 400 }}>
              ({data.cycles.length})
            </span>
          </div>

          {data.cycles.length === 0 ? (
            <div className="curiosity-empty">
              Ancora nessuna ricerca.<br />
              Partono da sole quando ECHO è inattivo, oppure avviane una qui sopra.
            </div>
          ) : (
            <div className="curiosity-feed">
              {data.cycles.map((cycle) => (
                <CycleCard key={cycle.id} cycle={cycle} />
              ))}
            </div>
          )}
        </>
      ) : (
        <div className="curiosity-loading">
          <span className="curiosity-spinner" /> Caricamento…
        </div>
      )}
    </div>
  )
}
