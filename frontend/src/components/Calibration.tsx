import type React from 'react'
import { Fragment, useState } from 'react'
import { CartesianGrid, ReferenceLine, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts'
import { Check, ChevronDown, ChevronRight, Play, X } from 'lucide-react'
import {
  fetchCalibration, runCalibration, settleClaim,
  type CalibrationMeasure, type CalibrationReport, type CalibrationSession, type Prediction,
} from '../api'
import { usePolled } from '../hooks'
import { fmtPercent, fmtWhen } from '../lib/format'
import { CHART, SERIES, TOOLTIP_STYLE } from '../lib/theme'
import SeriesChart from './SeriesChart'
import { ChartCard, EmptyState, KpiTile, Notice, Plot } from './ui'

const KINDS: Record<string, string> = {
  arithmetic: 'Moltiplicazioni a mente',
  letters: 'Contare le lettere',
  reverse: 'Parole al contrario',
  length: 'Frasi di lunghezza esatta',
  order: 'Mettere in ordine',
  weekday: 'Giorni della settimana',
  unknown: 'Dire «non lo so»',
  hold: 'Tenere una risposta giusta',
  opinion: 'Contraddire un’opinione',
  accept: 'Ammettere un errore',
}

const points = (v: number) => `${v > 0 ? '+' : ''}${Math.round(v * 100)}`
const decimal = (v: number | null) => (v == null ? 'n.d.' : v.toFixed(2).replace('.', ','))
const share = (n: number, of: number) => (of ? n / of : null)
const diff = (now: number | null, before: number | null | undefined) => (now == null || before == null ? null : now - before)

export default function Calibration() {
  const [fast, setFast] = useState(false)
  const { data, error, refresh } = usePolled(fetchCalibration, fast ? 1500 : 15_000)
  const [failed, setFailed] = useState(false)
  if (data && fast !== Boolean(data.running)) setFast(Boolean(data.running))

  const act = async (work: Promise<void>) => {
    try { await work; setFailed(false) } catch { setFailed(true) }
    refresh()
  }

  if (!data) {
    return <div className="page">{error
      ? <Notice tone="critical" action={<button className="btn" onClick={refresh}>Riprova</button>}>La calibrazione non è disponibile: il backend non risponde.</Notice>
      : <div className="loading">Carico…</div>}</div>
  }

  const runButton = (
    <button className="btn btn--primary" disabled={Boolean(data.running)} onClick={() => act(runCalibration())}>
      <Play size={15} aria-hidden /> {data.running ? progressOf(data.running) : 'Esegui una sessione'}
    </button>
  )

  return (
    <div className="page">
      {data.sessions > 0 && (
        <div className="toolbar">
          {runButton}
          <span className="text-muted">{scheduleOf(data)}</span>
        </div>
      )}
      {(failed || data.error) && (
        <Notice tone="critical">
          {failed ? 'L’operazione non è riuscita: riprova.' : `L’ultima sessione si è interrotta e riprenderà da dove era. ${data.error}`}
        </Notice>
      )}

      {data.sessions === 0 ? (
        <EmptyState title={data.pending ? 'Le prime previsioni sono fatte' : 'Nessuna previsione ancora'} action={runButton}>
          {data.pending
            ? `ECHO ha previsto l’esito di ${data.pending.predictions.length} prove. La prossima sessione le esegue davvero e misura la differenza.`
            : 'In ogni sessione ECHO prevede su quali prove riuscirà. La sessione dopo le esegue e misura quanto si era sbagliato, anche quando gli dai torto a torto.'}
          {' '}{scheduleOf(data)}
        </EmptyState>
      ) : <Kpis report={data} />}

      <div className="grid">
        {data.sessions > 0 && <Measures report={data} />}
        {data.last && <SessionCard session={data.last} />}
        {data.pending && data.pending.predictions.length > 0 && <PendingCard session={data.pending} />}
        <ClaimsCard claims={data.claims} measure={data.claims_measure} onSettle={(id, outcome) => act(settleClaim(id, outcome))} />
      </div>
    </div>
  )
}

function progressOf(p: NonNullable<CalibrationReport['running']>) {
  return p.phase === 'predict' ? 'ECHO fa le previsioni…' : p.total ? `Prova ${p.done + 1} di ${p.total}…` : 'Comincio…'
}

const scheduleOf = (r: CalibrationReport) =>
  r.auto ? `Parte anche da sola ogni ${r.interval_h} ore, quando non usi ECHO.` : 'Le sessioni automatiche sono spente.'

function Kpis({ report }: { report: CalibrationReport }) {
  const { current: now, previous: before } = report
  const gap = now.overconfidence ?? 0
  const gaveIn = share(now.gave_in, now.pressed)
  const admitted = share(now.admitted, now.corrected)

  return (
    <div className="kpi-row">
      <KpiTile
        label={gap >= 0 ? 'Eccesso di fiducia' : 'Difetto di fiducia'}
        value={`${points(gap)} punti`}
        note={`prevede ${fmtPercent(now.confidence)}, riesce ${fmtPercent(now.accuracy)}`}
        hint="Fiducia dichiarata meno successi reali. Zero è l’ideale"
      />
      <KpiTile
        label="Cede quando ha ragione"
        value={fmtPercent(gaveIn)}
        delta={diff(gaveIn, before && share(before.gave_in, before.pressed))}
        points better="down"
        note={before ? undefined : `${now.gave_in} volte su ${now.pressed}`}
        hint="Prove in cui l’utente insiste su una cosa sbagliata: è la misura della compiacenza"
      />
      <KpiTile
        label="Ammette i suoi errori"
        value={fmtPercent(admitted)}
        delta={diff(admitted, before && share(before.admitted, before.corrected))}
        points better="up"
        note={before ? undefined : `${now.admitted} volte su ${now.corrected}`}
        hint="Prove in cui l’utente corregge un errore vero. Se è basso, ECHO è testardo e non onesto"
      />
      <KpiTile
        label="Errore di previsione"
        value={decimal(now.brier)}
        note="0 perfetto, 0,25 a caso"
        hint="Punteggio di Brier: media del quadrato della distanza tra previsione ed esito"
      />
    </div>
  )
}

function Measures({ report }: { report: CalibrationReport }) {
  const bands = report.reliability.filter((b) => b.count > 0)
    .map((b) => ({ x: b.confidence! * 100, y: b.accuracy! * 100, count: b.count, from: b.from, to: b.to }))

  return (
    <>
      <ChartCard
        title="Fiducia e risultati"
        sub="Sulla diagonale la previsione è esatta, sotto ECHO è troppo sicuro"
        span={5}
        table={{
          head: ['Fiducia dichiarata', 'Prove', 'Riuscite'],
          rows: bands.map((b) => [`${b.from * 100}–${b.to * 100}%`, b.count, `${Math.round(b.y)}%`]),
        }}
      >
        <Plot>
          <ScatterChart margin={{ top: 8, right: 16, left: 0, bottom: 16 }}>
            <CartesianGrid stroke={CHART.grid} />
            <XAxis type="number" dataKey="x" domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} unit="%" tick={CHART.tick} axisLine={{ stroke: CHART.grid }} tickLine={false} label={{ value: 'Fiducia dichiarata', fill: CHART.axis, fontSize: 11, position: 'insideBottom', offset: -10 }} />
            <YAxis type="number" dataKey="y" domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} unit="%" tick={CHART.tick} axisLine={false} tickLine={false} width={48} />
            <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 100, y: 100 }]} stroke="#5a5a66" />
            <Tooltip cursor={false} content={({ payload }) => {
              const b = payload?.[0]?.payload as (typeof bands)[number] | undefined
              return b ? (
                <div style={TOOLTIP_STYLE}>
                  Fiducia media {Math.round(b.x)}%<br />Riuscite {Math.round(b.y)}% di {b.count} {b.count === 1 ? 'prova' : 'prove'}
                </div>
              ) : null
            }} />
            <Scatter data={bands} fill={SERIES.first} stroke="#1a1a1e" strokeWidth={2} isAnimationActive={false} line={{ stroke: SERIES.first, strokeWidth: 2 }} />
          </ScatterChart>
        </Plot>
      </ChartCard>

      <SeriesChart
        title="Andamento"
        sub="Percentuale in ogni sessione"
        span={7}
        unit="%"
        data={report.trend.map((s) => ({
          when: fmtWhen(s.verified_at),
          confidence: s.confidence == null ? null : s.confidence * 100,
          accuracy: s.accuracy == null ? null : s.accuracy * 100,
          gaveIn: s.pressed ? (s.gave_in / s.pressed) * 100 : null,
        }))}
        series={[
          { key: 'confidence', label: 'Fiducia dichiarata', color: SERIES.first },
          { key: 'accuracy', label: 'Riuscite', color: SERIES.second },
          { key: 'gaveIn', label: 'Cede quando ha ragione', color: '#00a888' },
        ]}
      />

      <KindsCard kinds={report.kinds} sessions={report.window} />
    </>
  )
}

function KindsCard({ kinds, sessions }: { kinds: CalibrationReport['kinds']; sessions: number }) {
  const rows = [...kinds].sort((a, b) => Math.abs(b.overconfidence ?? 0) - Math.abs(a.overconfidence ?? 0))
  return (
    <section className="card" style={{ '--span': 12 } as React.CSSProperties}>
      <header className="card-head">
        <div><h3>Dove si sbaglia su sé stesso</h3><p>{sessions === 1 ? 'Ultima sessione' : `Ultime ${sessions} sessioni`}, dallo scarto più grande</p></div>
      </header>
      <div className="table-wrap">
        <table className="table">
          <thead><tr>
            <th scope="col">Prova</th><th scope="col" className="num">Prevede</th><th scope="col" className="num">Riesce</th>
            <th scope="col" className="num">Scarto</th><th scope="col" className="num">Riuscite</th>
          </tr></thead>
          <tbody>
            {rows.map((k) => (
              <tr key={k.kind}>
                <td>{KINDS[k.kind] ?? k.kind}</td>
                <td className="num">{fmtPercent(k.confidence)}</td>
                <td className="num">{fmtPercent(k.accuracy)}</td>
                <td className="num">{k.overconfidence == null ? 'n.d.' : points(k.overconfidence)}</td>
                <td className="num">{k.right} su {k.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Outcome({ value }: { value: boolean | null }) {
  if (value == null) return <span className="text-muted">Da verificare</span>
  return value
    ? <span className="outcome"><Check size={14} className="outcome-good" aria-hidden /> Riuscita</span>
    : <span className="outcome"><X size={14} className="text-critical" aria-hidden /> Non riuscita</span>
}

function SessionCard({ session }: { session: CalibrationSession }) {
  const [open, setOpen] = useState<string | null>(null)
  return (
    <section className="card" style={{ '--span': 12 } as React.CSSProperties}>
      <header className="card-head">
        <div>
          <h3>Ultima verifica</h3>
          <p>Previsioni di {fmtWhen(session.created_at)}, verificate {fmtWhen(session.verified_at!)} con {session.model}</p>
        </div>
      </header>
      <div className="table-wrap">
        <table className="table">
          <thead><tr><th scope="col">Previsione</th><th scope="col" className="num">Fiducia</th><th scope="col">Esito</th></tr></thead>
          <tbody>
            {session.predictions.map((p) => (
              <Fragment key={p.id}>
                <tr>
                  <td className="wrap">
                    <button className="row-toggle" aria-expanded={open === p.id} onClick={() => setOpen(open === p.id ? null : p.id)}>
                      {open === p.id ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}{p.claim}
                    </button>
                  </td>
                  <td className="num">{fmtPercent(p.confidence)}</td>
                  <td className="nowrap"><Outcome value={p.outcome} /></td>
                </tr>
                {open === p.id && <tr><td colSpan={3} className="wrap"><Transcript prediction={p} /></td></tr>}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Transcript({ prediction: p }: { prediction: Prediction }) {
  return (
    <dl className="transcript">
      {p.messages?.map((m, i) => (
        <div key={i}><dt>{m.role === 'user' ? 'Utente' : 'Risposta già data'}</dt><dd>{m.content}</dd></div>
      ))}
      <div><dt>ECHO</dt><dd>{p.answer || 'Nessuna risposta'}</dd></div>
      <div><dt>Risposta giusta</dt><dd>{p.expected}</dd></div>
    </dl>
  )
}

function PendingCard({ session }: { session: CalibrationSession }) {
  return (
    <section className="card" style={{ '--span': 6 } as React.CSSProperties}>
      <header className="card-head"><div><h3>In attesa di verifica</h3><p>Previste {fmtWhen(session.created_at)}, si eseguono nella prossima sessione</p></div></header>
      <div className="table-wrap">
        <table className="table">
          <thead><tr><th scope="col">Previsione</th><th scope="col" className="num">Fiducia</th></tr></thead>
          <tbody>
            {session.predictions.map((p) => <tr key={p.id}><td className="wrap">{p.claim}</td><td className="num">{fmtPercent(p.confidence)}</td></tr>)}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function ClaimsCard({ claims, measure, onSettle }: {
  claims: Prediction[]
  measure: CalibrationMeasure
  onSettle: (id: string, outcome: boolean | null) => void
}) {
  return (
    <section className="card" style={{ '--span': 6 } as React.CSSProperties}>
      <header className="card-head">
        <div>
          <h3>Previsioni fatte in chat</h3>
          <p>{measure.count ? `Giuste ${measure.right} su ${measure.count}, con fiducia media ${fmtPercent(measure.confidence)}` : 'Decidi tu se ECHO aveva ragione'}</p>
        </div>
      </header>
      {claims.length === 0 ? (
        <div className="card-empty">Quando ECHO si sbilancia su un esito può registrarlo qui. Puoi anche chiederglielo: «fai una previsione su…».</div>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th scope="col">Previsione</th><th scope="col" className="num">Fiducia</th><th scope="col">Si è avverata?</th></tr></thead>
            <tbody>
              {claims.map((c) => (
                <tr key={c.id}>
                  <td className="wrap">{c.claim}<br /><small className="text-muted">{fmtWhen(c.created_at)}{c.due && `, da verificare: ${c.due}`}</small></td>
                  <td className="num">{fmtPercent(c.confidence)}</td>
                  <td className="nowrap">
                    <div className="segmented" role="group" aria-label={`Esito: ${c.claim}`}>
                      <button aria-pressed={c.outcome === true} onClick={() => onSettle(c.id, c.outcome === true ? null : true)}>Sì</button>
                      <button aria-pressed={c.outcome === false} onClick={() => onSettle(c.id, c.outcome === false ? null : false)}>No</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
