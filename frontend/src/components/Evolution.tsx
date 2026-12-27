import type React from 'react'
import { useState } from 'react'
import {
  Check, ChevronDown, CircleSlash, Code2, Hourglass, Pause, Play, RotateCcw, SlidersHorizontal, Square, TriangleAlert, Undo2,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import {
  cancelTrial, fetchEvolution, pauseEvolution, restoreCharter, rollbackTrial, runTrial,
  type EvolutionStatus, type Trial, type TrialStatus,
} from '../api'
import { usePolled } from '../hooks'
import { fmtNumber, fmtWhen } from '../lib/format'
import { DRIVE_COLORS, DRIVE_LABELS, SERIES } from '../lib/theme'
import SeriesChart from './SeriesChart'
import { KpiTile, Notice } from './ui'

const STATUS: Record<TrialStatus, { label: string; icon: LucideIcon; tone: string }> = {
  running: { label: 'In prova', icon: Hourglass, tone: 'live' },
  promoting: { label: 'In applicazione', icon: Hourglass, tone: 'live' },
  reverting: { label: 'In ripristino', icon: Hourglass, tone: 'live' },
  promoted: { label: 'Attiva', icon: Check, tone: 'good' },
  rejected: { label: 'Scartata', icon: CircleSlash, tone: 'quiet' },
  failed: { label: 'Interrotta', icon: TriangleAlert, tone: 'quiet' },
  rolled_back: { label: 'Annullata', icon: Undo2, tone: 'warn' },
}

const signed = (n: number) => (n > 0 ? `+${n}` : String(n))
const show = (v: unknown) => (v === '' ? 'vuoto' : typeof v === 'number' ? fmtNumber(v) : String(v))

export default function Evolution() {
  const [fast, setFast] = useState(false)
  const { data, error, refresh } = usePolled(fetchEvolution, fast ? 2000 : 15_000)
  const [problem, setProblem] = useState<string | null>(null)
  const busy = Boolean(data && (data.running || data.trials.some((t) => ['promoting', 'reverting'].includes(t.status))))
  if (data && fast !== busy) setFast(busy)

  const act = async (work: Promise<void>) => {
    try { await work; setProblem(null) } catch (e) { setProblem(e instanceof Error ? e.message : String(e)) }
    refresh()
  }

  if (!data) {
    return <div className="page">{error
      ? <Notice tone="critical" action={<button className="btn" onClick={refresh}>Riprova</button>}>L’evoluzione non è disponibile: il backend non risponde.</Notice>
      : <div className="loading">Carico…</div>}</div>
  }

  const kept = data.trials.filter((t) => t.status === 'promoted').length
  const judged = data.trials.filter((t) => ['promoted', 'rejected', 'rolled_back'].includes(t.status)).length
  const f = data.fitness

  return (
    <div className="page evo">
      <Hero data={data} act={act} />
      {problem && <Notice tone="critical">{problem}</Notice>}
      {data.last_error && !data.running && <Notice tone="warning">L’ultima prova si è interrotta. {data.last_error}</Notice>}
      {data.enabled && data.code_enabled && data.code_problem && (
        <Notice tone="warning">Per ora ECHO può cambiare solo le regolazioni, non il codice: {data.code_problem}.</Notice>
      )}

      <div className="kpi-row">
        <KpiTile label="Prove superate" value={f ? `${f.passed}/${f.total}` : 'n.d.'} note={data.fitness_at ? `misurate ${fmtWhen(data.fitness_at)}` : 'mai misurate'} hint="Domande con una risposta che il codice può controllare" />
        <KpiTile label="Di cui nascoste a ECHO" value={f ? `${f.held_out.passed}/${f.held_out.total}` : 'n.d.'} note="non sa quali sono" hint="Servono ad accorgersi se si adatta alle domande invece di migliorare" />
        <KpiTile label="Modifiche tenute" value={String(kept)} note={judged ? `su ${judged} giudicate` : 'nessuna prova finita'} />
        <KpiTile label="Prove di oggi" value={`${data.trials_today}/${data.max_trials_per_day}`} note="limite giornaliero" />
      </div>

      <div className="evo-cols">
        <section>
          <h2 className="section-title">Storia delle modifiche</h2>
          {data.trials.length === 0
            ? <p className="text-muted">Ancora nessuna. La prima arriva quando ECHO avrà misurato la versione attuale.</p>
            : <ol className="evo-spine">{data.trials.map((t) => <TrialItem key={t.id} trial={t} params={data.params} act={act} />)}</ol>}
        </section>
        <aside>
          <h2 className="section-title">Che cosa vuole migliorare</h2>
          <Agenda data={data} />
          <h2 className="section-title">Regolazioni</h2>
          <Params data={data} />
          <h2 className="section-title">Carta dei valori</h2>
          <Charter data={data} act={act} />
        </aside>
      </div>

      {data.history.length > 1 && (
        <SeriesChart
          title="Prove superate nel tempo"
          sub="Una misura per ogni versione di ECHO"
          span={12}
          data={data.history.map((h) => ({ when: fmtWhen(h.created_at), passed: h.passed }))}
          series={[{ key: 'passed', label: 'Prove superate', color: SERIES.first }]}
        />
      )}
    </div>
  )
}

type Act = (work: Promise<void>) => Promise<void>

function Hero({ data, act }: { data: EvolutionStatus; act: Act }) {
  const p = data.progress
  const title = !data.enabled ? 'Evoluzione spenta'
    : data.running ? p?.phase ?? 'Prova in corso'
    : data.paused ? 'In pausa'
    : data.blocked ? 'A riposo' : 'Sta per cominciare'
  const text = !data.enabled ? 'Per attivarla imposta EVOLUTION_ENABLED=true nel file .env e riavvia.'
    : data.running ? (p && p.total > 0 ? `${p.done} risposte su ${p.total}` : 'Può richiedere alcuni minuti.')
    : data.paused ? 'Le modifiche già attive restano. Riprendi quando vuoi.'
    : data.blocked ? `Motivo: ${data.blocked}.` : 'Prova una modifica su una copia di sé e la tiene solo se migliora.'
  return (
    <header className={`evo-hero${data.running ? ' evo-hero--live' : ''}`}>
      <Helix />
      <div className="evo-hero-text">
        <h2>{title}</h2>
        <p>{text}</p>
        {data.running && p && p.total > 0 && <progress max={p.total} value={p.done} aria-label={p.phase} />}
      </div>
      {data.enabled && (
        <div className="evo-actions">
          {data.running
            ? <button className="btn" onClick={() => act(cancelTrial())}><Square size={13} aria-hidden /> Interrompi</button>
            : <button className="btn btn--primary" onClick={() => act(runTrial())} disabled={data.paused}><Play size={14} aria-hidden /> Prova ora</button>}
          <button className="btn" onClick={() => act(pauseEvolution(!data.paused))}>
            {data.paused ? <><Play size={14} aria-hidden /> Riprendi</> : <><Pause size={14} aria-hidden /> Metti in pausa</>}
          </button>
        </div>
      )}
    </header>
  )
}

/** Two strands that cross: what ECHO is and what it is trying to be. */
function Helix() {
  const n = 13
  return (
    <svg className="evo-helix" viewBox="0 0 132 60" aria-hidden>
      {Array.from({ length: n }, (_, i) => {
        const x = 6 + i * 10
        const a = Math.sin(i * 0.72) * 20
        const depth = (Math.cos(i * 0.72) + 1) / 2
        return (
          <g key={i} style={{ '--i': i } as React.CSSProperties}>
            <line x1={x} x2={x} y1={30 - a} y2={30 + a} />
            <circle cx={x} cy={30 - a} r={2 + depth * 1.8} fill="#7cb8f7" />
            <circle cx={x} cy={30 + a} r={3.8 - depth * 1.8} fill="#9887ef" />
          </g>
        )
      })}
    </svg>
  )
}

function TrialItem({ trial: t, params, act }: { trial: Trial; params: EvolutionStatus['params']; act: Act }) {
  const [open, setOpen] = useState(false)
  const [sure, setSure] = useState(false)
  const s = STATUS[t.status]
  const r = t.result
  const label = (name: string) => params.find((p) => p.name === name)?.label ?? name
  return (
    <li className={`evo-trial evo-trial--${s.tone}`}>
      <b className="evo-node"><s.icon size={13} aria-hidden /></b>
      <button className="evo-trial-head" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <span>
          <strong>{t.title}</strong>
          <small>
            {t.kind === 'code' ? <Code2 size={12} aria-hidden /> : <SlidersHorizontal size={12} aria-hidden />}
            {t.kind === 'code' ? 'Codice' : 'Regolazione'} · {fmtWhen(t.created_at)}
            {t.status === 'promoted' && !t.watched && ' · sotto osservazione'}
            {t.pushed && ' · su GitHub'}
          </small>
        </span>
        <span className="evo-state">{s.label}</span>
        <ChevronDown size={15} aria-hidden />
      </button>
      {t.kind === 'params' && t.change.after && (
        <ul className="evo-changes">
          {Object.entries(t.change.after).map(([name, value]) => (
            <li key={name}>
              <span>{label(name)}</span> <s>{show(t.change.before?.[name])}</s> <strong>{show(value)}</strong>
            </li>
          ))}
        </ul>
      )}
      {open && (
        <div className="evo-body">
          {t.hypothesis && <p>{t.hypothesis}</p>}
          {t.reason && <p className="text-secondary evo-reason">{t.reason}</p>}
          {r.won != null && (
            <dl className="evo-numbers">
              <div><dt>Guadagnate</dt><dd>{r.won}</dd></div>
              <div><dt>Perse</dt><dd>{r.lost}</dd></div>
              <div><dt>Prove nascoste</dt><dd>{signed((r.held_won ?? 0) - (r.held_lost ?? 0))}</dd></div>
              <div><dt>Token</dt><dd>{signed(Math.round(((r.tokens ?? 1) - 1) * 100))}%</dd></div>
              <div><dt>Tempo</dt><dd>{signed(Math.round(((r.time ?? 1) - 1) * 100))}%</dd></div>
            </dl>
          )}
          {t.change.diff && <Diff text={t.change.diff} />}
        </div>
      )}
      {t.status === 'promoted' && (
        <div className="evo-undo">
          {sure ? (
            <>
              <span>{t.kind === 'code' ? 'ECHO si riavvia con il codice di prima.' : 'Tornano i valori di prima, subito.'}</span>
              <button className="btn" onClick={() => { setSure(false); act(rollbackTrial(t.id)) }}><RotateCcw size={13} aria-hidden /> Annulla la modifica</button>
              <button className="btn btn--quiet" onClick={() => setSure(false)}>Lascia così</button>
            </>
          ) : <button className="btn btn--quiet" onClick={() => setSure(true)}><RotateCcw size={13} aria-hidden /> Torna indietro</button>}
        </div>
      )}
    </li>
  )
}

function Diff({ text }: { text: string }) {
  const lines = text.split('\n').filter((l) => !/^(index |diff --git|new file|--- )/.test(l))
  return (
    <pre className="diff" tabIndex={0} aria-label="Differenze nel codice">
      {lines.map((l, i) => {
        const kind = l.startsWith('+++') ? 'file' : l.startsWith('@@') ? 'at' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : ''
        return <span key={i} className={kind && `diff-${kind}`}>{kind === 'file' ? l.replace(/^\+\+\+ (b\/)?/, '') : l || ' '}</span>
      })}
    </pre>
  )
}

function Agenda({ data }: { data: EvolutionStatus }) {
  if (data.agenda.length === 0) return <p className="text-muted">Lo decide all’inizio di ogni prova, da errori, voti, correzioni e prove fallite.</p>
  const top = Math.max(...data.agenda.map((o) => o.score))
  return (
    <ol className="evo-agenda">
      {data.agenda.slice(0, 6).map((o) => (
        <li key={o.area}>
          <details>
            <summary>
              <span>{o.title}</span>
              <i style={{ width: `${Math.max(6, (o.score / top) * 100)}%`, background: DRIVE_COLORS[o.drive] }} />
            </summary>
            <p>Spinta: {DRIVE_LABELS[o.drive] ?? o.drive}. Può agire su {o.levers.map((l) => (l === 'code' ? 'codice' : 'regolazioni')).join(' e ')}.</p>
            <pre>{o.evidence}</pre>
          </details>
        </li>
      ))}
    </ol>
  )
}

function Params({ data }: { data: EvolutionStatus }) {
  return (
    <ul className="evo-params">
      {data.params.map((p) => {
        const changed = p.value !== p.configured
        const at = p.text ? 0 : ((Number(p.value) - p.low) / (p.high - p.low)) * 100
        return (
          <li key={p.name} className={changed ? 'is-changed' : ''} title={changed ? `In configurazione: ${show(p.configured)}` : 'Come in configurazione'}>
            <span>{p.label}</span>
            {p.text ? (p.value === '' ? <strong>nessuno</strong> : <q>{String(p.value)}</q>) : (
              <><i><em style={{ left: `${at}%` }} /></i><strong>{show(p.value)}</strong></>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function Charter({ data, act }: { data: EvolutionStatus; act: Act }) {
  const [current, ...older] = data.charter
  if (!current) return <p className="text-muted">Ancora da scrivere.</p>
  return (
    <div className="evo-charter">
      <dl>{current.values.map((v) => <div key={v.name}><dt>{v.name}</dt><dd>{v.text}</dd></div>)}</dl>
      <p className="text-muted">Versione {current.version}, {current.author === 'user' ? 'ripristinata da te' : 'scritta da ECHO'}, {fmtWhen(current.created_at)}. {current.reason}</p>
      {older.length > 0 && (
        <details>
          <summary>Versioni precedenti ({older.length})</summary>
          <ul>
            {older.map((c) => (
              <li key={c.version}>
                <span>Versione {c.version}, {fmtWhen(c.created_at)}. {c.reason}</span>
                <button className="btn btn--quiet" onClick={() => act(restoreCharter(c.version))}>Ripristina</button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
