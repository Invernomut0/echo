import type React from 'react'
import { useMemo, useState } from 'react'
import type { HistoryPoint } from '../api'
import { useHistory } from '../hooks'
import { fmtWhen } from '../lib/format'
import { AGENT_COLORS, AGENT_LABELS } from '../lib/theme'
import SeriesChart from './SeriesChart'
import { EmptyState, KpiTile } from './ui'

const AGENT_DESC: Record<string, string> = {
  analyst:      'Logica e analisi dei dati',
  explorer:     'Idee nuove e collegamenti inattesi',
  skeptic:      'Dubbi, errori e contraddizioni',
  archivist:    'Ricordi e conoscenze già raccolte',
  social_self:  'Tono e attenzione alla persona',
  planner:      'Obiettivi e passi da fare',
  orchestrator: 'Coordina gli altri agenti',
}

const WEIGHT_MAX = 2
const decimals = (n: number) => (v: number) => v.toFixed(n).replace('.', ',')
const weight = decimals(2)
const POINTS = [20, 60, 200]

const THERMO = [
  { key: 'free_energy', label: 'Energia libera', color: '#338ced', hint: 'F = U − T·S. ECHO cambia i pesi per abbassarla' },
  { key: 'internal_energy', label: 'Energia interna', color: '#e76624', hint: 'U: distanza delle pulsioni dal loro equilibrio' },
  { key: 'temperature', label: 'Temperatura', color: '#00a888', hint: 'T: attivazione per instabilità. Alta, ECHO accetta più cambiamenti' },
  { key: 'entropy', label: 'Entropia', color: '#d28e05', hint: 'S: quanto i pesi sono distribuiti tra gli agenti' },
] as const

type ThermoPoint = HistoryPoint & Partial<Record<(typeof THERMO)[number]['key'], number>>

/** How the influence of each agent moves away from the neutral weight. */
export default function PlasticityPanel() {
  const [points, setPoints] = useState(60)
  const history = useHistory(points) as ThermoPoint[]

  const rows = useMemo(() => history.map((h) => ({
    when: fmtWhen(h.timestamp),
    ...h.agent_weights,
    ...Object.fromEntries(THERMO.map(({ key }) => [key, h[key] ?? null])),
  })), [history])

  const last = history[history.length - 1]
  if (!last) {
    return <EmptyState title="Ancora nessun peso registrato">I pesi si muovono dopo le prime conversazioni.</EmptyState>
  }
  const agents = Object.entries(last.agent_weights).sort((a, b) => b[1] - a[1])
  const series = Object.keys(AGENT_COLORS)
    .filter((k) => k in last.agent_weights)
    .map((key) => ({ key, label: AGENT_LABELS[key], color: AGENT_COLORS[key] }))

  return (
    <div className="page">
      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Quanti stati mostrare">
          {POINTS.map((p) => <button key={p} aria-pressed={points === p} onClick={() => setPoints(p)}>{p} stati</button>)}
        </div>
      </div>
      <div className="grid">
        <section className="card" style={{ '--span': 5 } as React.CSSProperties}>
          <header className="card-head"><div><h3>Pesi attuali</h3><p>La tacca segna il peso neutro, 1. Il massimo è {WEIGHT_MAX}</p></div></header>
          <ul className="weights">
            {agents.map(([agent, w]) => (
              <li key={agent}>
                <div><strong>{AGENT_LABELS[agent] ?? agent}</strong><small>{AGENT_DESC[agent]}</small></div>
                <span>{weight(w)}</span>
                <span className="weights-track"><i style={{ width: `${Math.min(100, (w / WEIGHT_MAX) * 100)}%`, background: AGENT_COLORS[agent] ?? '#8c8c97' }} /></span>
              </li>
            ))}
          </ul>
        </section>
        <SeriesChart span={7} title="Pesi nel tempo" sub={`Ultimi ${rows.length} stati`} data={rows} series={series} decimals={2} reference={{ value: 1, label: 'neutro' }} />
      </div>

      {last.free_energy != null && (
        <>
          <h2 className="section-title">Equilibrio interno</h2>
          <div className="kpi-row">
            {THERMO.map(({ key, label, hint }) => (
              <KpiTile key={key} label={label} value={decimals(3)(last[key] ?? 0)} note={hint} />
            ))}
          </div>
          <div className="grid">
            {THERMO.map(({ key, label, color }) => (
              <SeriesChart key={key} title={label} data={rows} series={[{ key, label, color }]} decimals={3} />
            ))}
          </div>
        </>
      )}

      <details className="explainer">
        <summary>Come funziona la plasticità</summary>
        <p>ECHO non riaddestra il modello: cambia quanto ascolta ciascun agente. Ogni modifica viene valutata con un criterio preso dalla termodinamica.</p>
        <ul>
          <li>Se una modifica abbassa l’energia libera, viene accettata. Se la alza, viene accettata solo a volte, più spesso quando la temperatura è alta.</li>
          <li>Con temperatura alta ECHO prova combinazioni diverse. Con temperatura bassa si assesta su quelle che funzionano.</li>
          <li>Durante il consolidamento lo stesso criterio decide quali ricordi rinforzare.</li>
        </ul>
      </details>
    </div>
  )
}
