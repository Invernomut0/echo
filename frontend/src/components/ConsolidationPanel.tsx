import { useState } from 'react'
import { LoaderCircle, Moon, Sparkles, Waypoints } from 'lucide-react'
import { triggerConsolidation, triggerREM, type ConsolidationReport } from '../api'
import { useDreams, useHeartbeat } from '../hooks'
import { Card, Chip, Notice, PageHead } from './ui'
import '../css/consolidation.css'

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
  if (d.toDateString() === today.toDateString()) return `oggi, ${fmtTime(iso)}`
  return d.toLocaleDateString('it-IT', { month: 'short', day: 'numeric' }) + ' ' + fmtTime(iso)
}

function fmtInterval(secs: number): string {
  if (secs < 3600) return `${Math.round(secs / 60)} min`
  const h = secs / 3600
  return `${Number.isInteger(h) ? h : h.toFixed(1)} h`
}

/** A label and a count; zeros are greyed. */
function Count({ label, value, text }: { label: string; value: number; text?: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd className={value > 0 ? undefined : 'is-zero'}>{text ?? value}</dd>
    </div>
  )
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

  const busy = running || remRunning

  return (
    <div className="page">
      <PageHead
        title="Cicli di consolidamento"
        sub="Gli episodi importanti diventano conoscenze, quelli inutili si indeboliscono. Il ciclo profondo racconta anche un sogno."
      >
        <button className="btn" onClick={triggerDream} disabled={busy}>
          {remRunning ? <LoaderCircle size={14} className="spin" aria-hidden /> : <Moon size={14} aria-hidden />}
          {remRunning ? 'Sto sognando…' : 'Genera un sogno'}
        </button>
        <button className="btn btn--primary" onClick={trigger} disabled={busy}>
          {running ? <LoaderCircle size={14} className="spin" aria-hidden /> : <Waypoints size={14} aria-hidden />}
          {running ? 'In corso…' : 'Consolida ora'}
        </button>
      </PageHead>

      {error && <Notice tone="critical">{error}</Notice>}

      <div className="grid">
        <Card
          title="Prossimi cicli"
          action={heartbeat && (
            <span className="status">
              <span className={`dot ${heartbeat.running ? 'dot--good' : 'dot--bad'}`} />
              {heartbeat.running ? 'Attivo' : 'Fermo'}
            </span>
          )}
        >
          {heartbeat ? (
            <>
              <h4 className="card-sub">Ciclo leggero, ogni {fmtInterval(heartbeat.light_interval_seconds)}</h4>
              <dl className="kv">
                <div><dt>Ultimo</dt><dd>{fmtDate(heartbeat.last_light_at)}</dd></div>
                <div><dt>Prossimo</dt><dd>{fmtDate(heartbeat.next_light_at)}</dd></div>
              </dl>
              <h4 className="card-sub">Ciclo profondo, ogni {fmtInterval(heartbeat.deep_interval_seconds)}</h4>
              <dl className="kv">
                <div><dt>Ultimo</dt><dd>{fmtDate(heartbeat.last_deep_at)}</dd></div>
                <div><dt>Prossimo</dt><dd>{fmtDate(heartbeat.next_deep_at)}</dd></div>
              </dl>
            </>
          ) : (
            <p className="card-empty">Caricamento…</p>
          )}
        </Card>

        <Card title="Sogni" sub={dreams.length > 0 ? `${dreams.length} più recenti` : undefined}>
          {dreams.length === 0 ? (
            <p className="card-empty">
              {dreamsLoading ? 'Caricamento…' : 'Ancora nessun sogno: nascono nel ciclo profondo.'}
            </p>
          ) : (
            <div className="cons-dreams">
              <ol className="timeline">
                {dreams.map((d) => (
                  <li key={d.id}>
                    <div className="timeline-head">
                      {d.cycle_type === 'rem' ? <Chip color="#9887ef">ciclo profondo</Chip> : <Chip color="#338ced">ciclo leggero</Chip>}
                      {d.source_memory_count > 0 && <span className="text-muted">da {d.source_memory_count} ricordi</span>}
                      <time className="row-meta" dateTime={d.created_at}>{fmtDate(d.created_at)}</time>
                    </div>
                    <p>{d.dream}</p>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </Card>

        {report && (
          <Card
            className="cons-wide"
            title="Ultimo ciclo"
            sub={report.finished_at ? `Concluso ${fmtDate(report.finished_at)}` : undefined}
          >
            <div className="cons-groups">
              <div>
                <h4 className="card-sub">Ricordi esaminati</h4>
                <dl className="kv">
                  <Count label="Episodi" value={report.memories_processed} />
                  <Count label="Conoscenze" value={report.semantic_processed} />
                  <Count label="Attivi" value={report.total_active > 0 ? report.total_active : report.memories_processed} />
                  <Count label="Inattivi" value={report.dormant_count} />
                  <Count
                    label="Importanza media"
                    value={report.avg_salience}
                    text={report.avg_salience > 0 ? report.avg_salience.toFixed(3) : '—'}
                  />
                </dl>
              </div>
              <div>
                <h4 className="card-sub">Pulizia</h4>
                <dl className="kv">
                  <Count label="Episodi doppi uniti" value={report.episodic_deduped} />
                  <Count label="Conoscenze doppie unite" value={report.semantic_deduped} />
                  <Count label="Reindicizzati" value={report.re_embedded} />
                  <Count label="Deboli resi inattivi" value={report.memories_pruned} />
                </dl>
              </div>
              <div>
                <h4 className="card-sub">Nuove conoscenze</h4>
                <dl className="kv">
                  <Count label="Episodi diventati conoscenze" value={report.memories_promoted} />
                  <Count label="Convinzioni aggiornate" value={report.beliefs_updated} />
                  <Count label="Schemi trovati" value={report.patterns_found.length} />
                </dl>
              </div>
            </div>

            {report.patterns_found.length > 0 && (
              <div className="cons-patterns">
                <h4 className="card-sub">Schemi</h4>
                <ul className="rows">
                  {report.patterns_found.map((p, i) => (
                    <li key={i}>
                      <div className="row"><Sparkles size={14} aria-hidden /><span className="row-main">{p}</span></div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>
        )}
      </div>
    </div>
  )
}
