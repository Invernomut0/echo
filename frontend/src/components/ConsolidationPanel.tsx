import { useState } from 'react'
import { triggerConsolidation, triggerREM, type ConsolidationReport } from '../api'
import { useDreams, useHeartbeat } from '../hooks'

// ── Helpers ──────────────────────────────────────────────────────────────────

function fmtTime(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function fmtDate(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const today = new Date()
  if (d.toDateString() === today.toDateString()) return `Oggi, ${fmtTime(iso)}`
  return d.toLocaleDateString('it-IT', { month: 'short', day: 'numeric' }) + ' ' + fmtTime(iso)
}

function fmtInterval(secs: number): string {
  if (secs < 3600) return `${secs / 60} min`
  return `${secs / 3600} h`
}

// ── Component ─────────────────────────────────────────────────────────────────

export default function ConsolidationPanel() {
  const [running, setRunning] = useState(false)
  const [remRunning, setRemRunning] = useState(false)
  const [report, setReport] = useState<ConsolidationReport | null>(null)
  const [error, setError] = useState<string | null>(null)

  const heartbeat = useHeartbeat(true)
  const { dreams, loading: dreamsLoading, refresh: refreshDreams } = useDreams(true)

  const trigger = async () => {
    setRunning(true)
    setError(null)
    try {
      const r = await triggerConsolidation()
      setReport(r.report)
    } catch (e) {
      setError(String(e))
    } finally {
      setRunning(false)
    }
  }

  const triggerDream = async () => {
    setRemRunning(true)
    setError(null)
    try {
      await triggerREM()
      refreshDreams()
    } catch (e) {
      setError(String(e))
    } finally {
      setRemRunning(false)
    }
  }

  return (
    <div className="consolidation-panel">

      {/* ── Heartbeat Status ─────────────────────────────────────────────── */}
      <div className="report-card" style={{ marginBottom: 16 }}>
        <div style={{ fontWeight: 600, color: '#ececf1', marginBottom: 10, fontSize: 12, letterSpacing: '0.06em' }}>
          Prossimi cicli
        </div>

        {heartbeat ? (
          <>
            {/* Light */}
            <div style={{ marginBottom: 10 }}>
              <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 4 }}>
                Ciclo leggero (ogni {fmtInterval(heartbeat.light_interval_seconds)})
              </div>
              <div className="report-row">
                <span className="report-key">Ultimo</span>
                <span className="report-val" style={{ color: '#a9a9b4' }}>{fmtDate(heartbeat.last_light_at)}</span>
              </div>
              <div className="report-row">
                <span className="report-key">Prossimo</span>
                <span className="report-val" style={{ color: '#338ced' }}>{fmtDate(heartbeat.next_light_at)}</span>
              </div>
            </div>

            {/* Deep / REM */}
            <div>
              <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 4 }}>
                Ciclo profondo (ogni {fmtInterval(heartbeat.deep_interval_seconds)})
              </div>
              <div className="report-row">
                <span className="report-key">Ultimo</span>
                <span className="report-val" style={{ color: '#a9a9b4' }}>{fmtDate(heartbeat.last_deep_at)}</span>
              </div>
              <div className="report-row">
                <span className="report-key">Prossimo</span>
                <span className="report-val" style={{ color: '#9887ef' }}>{fmtDate(heartbeat.next_deep_at)}</span>
              </div>
              <div className="report-row" style={{ marginTop: 4 }}>
                <span className="report-key">Stato</span>
                <span className="report-val" style={{ color: heartbeat.running ? '#0aac23' : '#eb6263' }}>
                  {heartbeat.running ? '● attivo' : '○ fermo'}
                </span>
              </div>
            </div>
          </>
        ) : (
          <div style={{ color: '#8c8c97', fontSize: 12 }}>Caricamento…</div>
        )}
      </div>

      {/* ── Dream Log ────────────────────────────────────────────────────── */}
      <div className="report-card" style={{ marginBottom: 16 }}>
        <div style={{ fontWeight: 600, color: '#ececf1', marginBottom: 10, fontSize: 12, letterSpacing: '0.06em' }}>
          Sogni
        </div>

        {dreamsLoading ? (
          <div style={{ color: '#8c8c97', fontSize: 12 }}>Caricamento…</div>
        ) : dreams.length === 0 ? (
          <div style={{ color: '#8c8c97', fontSize: 12, fontStyle: 'italic' }}>
            Ancora nessun sogno: nascono nel ciclo profondo.
          </div>
        ) : (
          <div style={{ maxHeight: 260, overflowY: 'auto', paddingRight: 4 }}>
            {dreams.map(d => (
              <div key={d.id} style={{
                borderBottom: '1px solid #2e2e36',
                padding: '8px 0',
                display: 'flex',
                gap: 10,
                alignItems: 'flex-start',
              }}>
                {/* Badge */}
                <div style={{
                  flexShrink: 0,
                  fontSize: 11,
                  color: '#9887ef',
                  background: 'rgba(152,135,239,0.08)',
                  border: '1px solid rgba(152,135,239,0.2)',
                  borderRadius: 4,
                  padding: '2px 6px',
                  whiteSpace: 'nowrap',
                  marginTop: 2,
                }}>
                  {fmtTime(d.created_at)}
                </div>

                {/* Dream text */}
                <div style={{ fontSize: 11, color: '#ececf1', lineHeight: 1.55 }}>
                  {d.dream}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ── Controls ─────────────────────────────────────────────────────── */}
      <div style={{ color: '#a9a9b4', fontSize: 11, lineHeight: 1.6, marginBottom: 12 }}>
        Il consolidamento trasforma gli episodi importanti in conoscenze, indebolisce quelli che non servono
        e cerca schemi ricorrenti. Il ciclo profondo racconta anche un sogno a partire dai ricordi recenti.
      </div>

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
        <button className="trigger-btn" onClick={trigger} disabled={running || remRunning}>
          {running ? 'In corso…' : 'Consolida ora'}
        </button>

        <button
          className="trigger-btn"
          onClick={triggerDream}
          disabled={running || remRunning}
          style={{ background: 'rgba(152,135,239,0.12)', borderColor: 'rgba(152,135,239,0.3)', color: '#9887ef' }}
        >
          {remRunning ? 'Sto sognando…' : 'Genera un sogno'}
        </button>
      </div>

      {error && (
        <div style={{ color: '#eb6263', fontSize: 12, marginBottom: 8 }}>{error}</div>
      )}

      {report && (
        <div className="report-card">
          <div style={{ fontWeight: 600, color: '#ececf1', marginBottom: 12, fontSize: 12, letterSpacing: '0.06em' }}>
            Ultimo ciclo
            {report.finished_at && (
              <span style={{ fontWeight: 400, color: '#8c8c97', marginLeft: 8 }}>
                {fmtDate(report.finished_at)}
              </span>
            )}
          </div>

          {/* ── Memory Processing ── */}
          <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 6 }}>
            Ricordi esaminati
          </div>
          <div className="report-row">
            <span className="report-key">Episodi</span>
            <span className="report-val">{report.memories_processed}</span>
          </div>
          <div className="report-row">
            <span className="report-key">Conoscenze</span>
            <span className="report-val" style={{ color: '#9887ef' }}>{report.semantic_processed}</span>
          </div>
          <div className="report-row">
            <span className="report-key">Attivi</span>
            <span className="report-val">{report.total_active > 0 ? report.total_active : report.memories_processed}</span>
          </div>
          <div className="report-row">
            <span className="report-key">Inattivi</span>
            <span className="report-val" style={{ color: report.dormant_count > 0 ? '#a9a9b4' : '#8c8c97' }}>
              {report.dormant_count}
            </span>
          </div>
          <div className="report-row">
            <span className="report-key">Importanza media</span>
            <span className="report-val" style={{ color: '#338ced' }}>
              {report.avg_salience > 0 ? report.avg_salience.toFixed(3) : '—'}
            </span>
          </div>

          {/* ── Synaptic Pruning ── */}
          <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginTop: 12, marginBottom: 6 }}>
            Pulizia
          </div>
          <div className="report-row">
            <span className="report-key">Episodi doppi uniti</span>
            <span className="report-val" style={{ color: report.episodic_deduped > 0 ? '#d28e05' : '#8c8c97' }}>
              {report.episodic_deduped}
            </span>
          </div>
          <div className="report-row">
            <span className="report-key">Conoscenze doppie unite</span>
            <span className="report-val" style={{ color: report.semantic_deduped > 0 ? '#d28e05' : '#8c8c97' }}>
              {report.semantic_deduped}
            </span>
          </div>
          <div className="report-row">
            <span className="report-key">Reindicizzati</span>
            <span className="report-val" style={{ color: report.re_embedded > 0 ? '#9887ef' : '#8c8c97' }}>
              {report.re_embedded}
            </span>
          </div>
          <div className="report-row">
            <span className="report-key">Deboli resi inattivi</span>
            <span className="report-val" style={{ color: report.memories_pruned > 0 ? '#eb6263' : '#8c8c97' }}>
              {report.memories_pruned}
            </span>
          </div>

          {/* ── Knowledge Growth ── */}
          <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginTop: 12, marginBottom: 6 }}>
            Nuove conoscenze
          </div>
          <div className="report-row">
            <span className="report-key">Episodi diventati conoscenze</span>
            <span className="report-val" style={{ color: report.memories_promoted > 0 ? '#0aac23' : '#8c8c97' }}>
              {report.memories_promoted}
            </span>
          </div>
          <div className="report-row">
            <span className="report-key">Schemi trovati</span>
            <span className="report-val" style={{ color: report.patterns_found.length > 0 ? '#0aac23' : '#8c8c97' }}>
              {report.patterns_found.length}
            </span>
          </div>

          {report.patterns_found.length > 0 && (
            <div style={{ marginTop: 10 }}>
              <div style={{ fontSize: 11, color: '#8c8c97', marginBottom: 6, textTransform: 'uppercase', letterSpacing: '0.08em' }}>
                Schemi
              </div>
              {report.patterns_found.map((p, i) => (
                <div key={i} style={{
                  fontSize: 11,
                  color: '#a9a9b4',
                  padding: '4px 0',
                  borderBottom: '1px solid #2e2e36',
                  display: 'flex',
                  gap: 6,
                  alignItems: 'flex-start',
                }}>
                  <span style={{ color: '#0aac23', flexShrink: 0 }}>◈</span>
                  <span>{p}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

