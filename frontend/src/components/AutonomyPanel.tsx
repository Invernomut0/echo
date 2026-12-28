import { useCallback, useState } from 'react'
import { HeartPulse, Zap } from 'lucide-react'
import { beatNow, fetchAutonomy, setAutonomyEnabled, type AutonomyState, type Beat } from '../api'
import { usePoll } from '../hooks'
import { fmtWhen } from '../lib/format'
import { describeTool } from '../lib/tools'
import EchoMark from './EchoMark'
import { Card, Chip, EmptyState, Notice, PageHead } from './ui'
import '../css/status.css'

const STATUS: Record<Beat['status'], [string, string]> = {
  acted: ['Ha agito', '#00a888'],
  rested: ['Ha scelto di riposare', '#7c8db5'],
  failed: ['Non riuscito', '#e5484d'],
}

/** The checklist ECHO goes through at every beat, in its order. */
const AREAS: [string, string][] = [
  ['work', 'Lavoro da fare'],
  ['tasks', 'Task pending'],
  ['goals', 'Obiettivi'],
  ['curiosity', 'Curiosità'],
  ['drawing', 'Disegno'],
  ['journal', 'Diario di crescita'],
  ['personality', 'Personalità'],
  ['memories', 'Consolidare i ricordi'],
  ['calibration', 'Calibrazione'],
  ['wiki', 'Wiki'],
  ['tool', 'Creare un tool'],
  ['evolve', 'Evolversi'],
]
const AREA_LABELS: Record<string, string> = Object.fromEntries(AREAS)

/** Beats from before the checklist named a kind of action from a repertoire. */
const LEGACY_LABELS: Record<string, string> = {
  'CREATE A TOOL': 'Si crea un tool',
  'IMPROVE OR USE YOUR TOOLS': 'Usa o migliora i suoi tool',
  DRAW: 'Disegna',
  RESEARCH: 'Ricerca',
  GOALS: 'Obiettivi',
  PLAN: 'Pianifica',
  WRITE: 'Scrive',
  'IMPROVE YOURSELF': 'Si migliora',
  'TEST YOURSELF': 'Si mette alla prova',
  INSPECT: 'Ispeziona il suo codice',
  'REACH OUT': 'Ti scrive',
  REST: 'Riposa',
}

function kindLabels(kind: string): string[] {
  if (LEGACY_LABELS[kind]) return [LEGACY_LABELS[kind]]
  return kind.split(',').map(k => k.trim()).filter(Boolean).map(k => AREA_LABELS[k] ?? k.toLowerCase())
}

function minutesFrom(unix: number): string {
  const min = Math.round((unix - Date.now() / 1000) / 60)
  return min <= 0 ? 'a momenti' : min === 1 ? 'tra un minuto' : `tra ${min} minuti`
}

function BeatItem({ beat }: { beat: Beat }) {
  const [label, color] = STATUS[beat.status]
  return (
    <li style={{ '--tone': color } as React.CSSProperties}>
      <div className="timeline-head">
        <Chip color={color}>{label}</Chip>
        {kindLabels(beat.kind).map(k => <Chip key={k}>{k}</Chip>)}
        {beat.trigger === 'manual' && <Chip>Avviato da te</Chip>}
        <time className="row-meta" dateTime={beat.started_at}>{fmtWhen(beat.started_at)}</time>
      </div>
      {beat.question && <p className="beat-question">{beat.question}</p>}
      {beat.decision && <p><b>Decisione:</b> {beat.decision}</p>}
      {Object.keys(beat.checklist ?? {}).length > 0 && (
        <details className="beat-checklist">
          <summary>La sua checklist</summary>
          <dl>
            {AREAS.filter(([key]) => beat.checklist[key]).map(([key, label]) => (
              <div key={key}>
                <dt>{label}</dt>
                <dd>{beat.checklist[key]}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      {beat.actions.length > 0 && (
        <ul className="beat-actions" aria-label="Strumenti usati">
          {beat.actions.map((a, i) => {
            const view = describeTool(a.tool)
            return (
              <li key={i} title={a.request || a.tool} className={a.failed ? 'is-failed' : undefined}>
                <view.icon size={13} aria-hidden />{view.label}
              </li>
            )
          })}
        </ul>
      )}
      {beat.outcome && <p><b>Esito:</b> {beat.outcome}</p>}
      {beat.next_step && <p className="text-muted"><b>Prossimo passo:</b> {beat.next_step}</p>}
      {beat.message && <p className="beat-message">💡 {beat.message}</p>}
      {beat.error && <p className="text-critical">{beat.error}</p>}
    </li>
  )
}

export default function AutonomyPanel() {
  const [data, setData] = useState<AutonomyState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      setData(await fetchAutonomy())
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [])
  usePoll(load, data?.running ? 3000 : 10_000)

  const act = async (work: () => Promise<void>) => {
    setBusy(true)
    try { await work(); await load() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }

  const state = data?.running ? 'acting' : 'idle'

  return (
    <div className="page">
      <PageHead
        title="Battito interiore"
        sub="Senza che nessuno glielo chieda, ECHO si domanda che cosa fare e lo fa con i suoi strumenti: si scrive un tool, cerca, si dà un obiettivo, ti scrive. Batte solo quando non state parlando."
      />
      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>{error}</Notice>}

      {data && (
        <section className={`card echo-status echo-status--${state} autonomy-head`}>
          <div className="echo-status-mark"><EchoMark size={30} state={state} /></div>
          <div className="echo-status-text">
            <strong>{data.running ? 'Sta agendo da solo' : data.enabled ? 'Acceso' : 'Spento'}</strong>
            <span className="echo-status-detail">
              {data.running
                ? 'Si sta chiedendo che cosa fare, e lo fa'
                : data.enabled && data.next_beat_at
                  ? `Prossimo battito ${minutesFrom(data.next_beat_at)} · ogni ${data.interval_min} min, dopo ${data.idle_min} min senza messaggi`
                  : 'ECHO non agisce da solo finché non lo riaccendi'}
            </span>
            {data.last_skip && !data.running && <small>Ultimo battito saltato: {data.last_skip}</small>}
          </div>
          <div className="autonomy-actions">
            <label className="switch" title={data.enabled ? 'Spegni il battito' : 'Accendi il battito'}>
              <input type="checkbox" role="switch" checked={data.enabled} disabled={busy} aria-label="Battito interiore"
                onChange={(e) => act(() => setAutonomyEnabled(e.target.checked))} />
              <span aria-hidden />
            </label>
            <button className="btn btn--primary" disabled={busy || data.running} onClick={() => act(beatNow)}>
              <Zap size={15} aria-hidden />Batti ora
            </button>
          </div>
        </section>
      )}

      {data && data.beats.length === 0 && !data.running ? (
        <section className="card">
          <EmptyState icon={<HeartPulse size={20} />} title="Nessun battito, per ora">
            Il primo arriva da solo quando non state parlando, oppure premi «Batti ora».
          </EmptyState>
        </section>
      ) : data && (
        <Card title="Che cosa ha fatto" sub={`${data.total} ${data.total === 1 ? 'battito' : 'battiti'}, i più recenti in alto`}>
          <ol className="timeline beats">
            {data.running && (
              <li style={{ '--tone': '#00a888' } as React.CSSProperties} aria-busy>
                <div className="timeline-head"><Chip color="#00a888">In corso</Chip></div>
                <p className="beat-running">Si sta chiedendo che cosa fare, e lo sta facendo. Il resoconto arriva qui alla fine.</p>
              </li>
            )}
            {data.beats.map((b) => <BeatItem key={b.id} beat={b} />)}
          </ol>
        </Card>
      )}
      {!data && !error && <div className="loading">Caricamento…</div>}
    </div>
  )
}
