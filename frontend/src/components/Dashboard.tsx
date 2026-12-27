import type React from 'react'
import { useMemo, useState } from 'react'
import {
  Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis,
} from 'recharts'
import { MessageSquare, RefreshCw, ThumbsDown, ThumbsUp } from 'lucide-react'
import { rateInteraction, type HistoryPoint, type MetricsSummary, type StateResponse, type TurnRow } from '../api'
import { useMetrics } from '../hooks'
import { fmtCompact, fmtDay, fmtMs, fmtNumber, fmtPercent, fmtSigned, fmtWhen } from '../lib/format'
import {
  AGENT_LABELS, CHART, DRIVE_COLORS, DRIVE_HINTS, DRIVE_LABELS, SERIES, TOOLTIP_STYLE, moodOf,
} from '../lib/theme'
import SeriesChart from './SeriesChart'
import { ChartCard, EmptyState, KpiTile, Meter, Notice, Plot } from './ui'

const PERIODS = [7, 30, 90]
const CHART_TURNS = 40
const TABLE_TURNS = 12

const SOURCES: Record<string, string> = { web: 'Chat', chat: 'Chat', telegram: 'Telegram', cron: 'Pianificata', eval: 'Valutazione' }

/** Relative change, or null when there is nothing to compare with. */
function change(now: number | null, before: number | null): number | null {
  return now == null || !before ? null : (now - before) / before
}

function difference(now: number | null, before: number | null): number | null {
  return now == null || before == null ? null : now - before
}

function tokensPerDay(turns: TurnRow[], days: number) {
  const byDay = new Map<string, number>()
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date()
    d.setDate(d.getDate() - i)
    byDay.set(d.toDateString(), 0)
  }
  for (const t of turns) {
    const key = new Date(t.created_at).toDateString()
    if (byDay.has(key)) byDay.set(key, byDay.get(key)! + t.tokens)
  }
  return [...byDay].map(([day, tokens]) => ({ day: fmtDay(day), tokens }))
}

function agentUse(turns: TurnRow[]) {
  const count = new Map<string, number>()
  for (const t of turns) for (const a of t.agents) count.set(a, (count.get(a) ?? 0) + 1)
  return [...count]
    .map(([agent, n]) => ({ agent: AGENT_LABELS[agent] ?? agent, n }))
    .sort((a, b) => b.n - a.n)
}

interface Props {
  state: StateResponse | null
  history: HistoryPoint[]
  onOpenChat: () => void
}

export default function Dashboard({ state, history, onOpenChat }: Props) {
  const [days, setDays] = useState(7)
  const { metrics, error, refresh } = useMetrics(days)
  const turns = useMemo(() => metrics?.turns ?? [], [metrics])

  const timing = useMemo(
    () => turns
      .filter((t) => !t.error && t.total_ms != null)
      .slice(-CHART_TURNS)
      .map((t) => {
        const first = Math.min(t.first_token_ms ?? t.total_ms!, t.total_ms!)
        return { id: t.id, when: fmtWhen(t.created_at), wait: first / 1000, writing: (t.total_ms! - first) / 1000 }
      }),
    [turns],
  )
  const perDay = useMemo(() => tokensPerDay(turns, metrics?.days ?? days), [turns, metrics, days])
  const agents = useMemo(() => agentUse(turns), [turns])
  const drives = useMemo(
    () => history.map((h) => ({
      when: fmtWhen(h.timestamp),
      ...Object.fromEntries(Object.keys(DRIVE_COLORS).map((k) => [k, (h.drives[k] ?? 0) * 100])),
    }) as Record<string, string | number>),
    [history],
  )

  return (
    <div className="page">
      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Periodo">
          {PERIODS.map((p) => (
            <button key={p} aria-pressed={days === p} onClick={() => setDays(p)}>{p} giorni</button>
          ))}
        </div>
        <button className="btn btn--quiet" onClick={refresh}><RefreshCw size={14} aria-hidden /> Aggiorna</button>
      </div>

      {error && !metrics && (
        <Notice tone="critical" action={<button className="btn" onClick={refresh}>Riprova</button>}>
          Le metriche non sono disponibili: il backend non risponde.
        </Notice>
      )}

      {metrics && metrics.current.interactions === 0 ? (
        <EmptyState
          title={`Nessuna conversazione negli ultimi ${metrics.days} giorni`}
          action={<button className="btn btn--primary" onClick={onOpenChat}><MessageSquare size={15} aria-hidden /> Apri la chat</button>}
        >
          Tempi, consumi e qualità delle risposte compaiono qui dal primo messaggio.
        </EmptyState>
      ) : (
        <Kpis now={metrics?.current} before={metrics?.previous} />
      )}

      <div className="grid">
        <ChartCard
          title="Tempo di risposta"
          sub={`Secondi per messaggio, ultimi ${Math.min(CHART_TURNS, timing.length)} riusciti`}
          span={8}
          legend={[
            { label: 'Attesa del primo testo', color: SERIES.first },
            { label: 'Scrittura della risposta', color: SERIES.second },
          ]}
          table={{
            head: ['Quando', 'Attesa (s)', 'Scrittura (s)'],
            rows: timing.map((t) => [t.when, fmtNumber(t.wait), fmtNumber(t.writing)]).reverse(),
          }}
          empty={timing.length === 0 && 'Compare dopo il primo messaggio.'}
        >
          <Plot>
            <BarChart data={timing} margin={{ top: 8, right: 8, left: -12, bottom: 0 }} barCategoryGap="22%">
              <CartesianGrid stroke={CHART.grid} vertical={false} />
              <XAxis dataKey="id" tickFormatter={(id) => timing.find((t) => t.id === id)?.when ?? ''} tick={CHART.tick} axisLine={{ stroke: CHART.grid }} tickLine={false} minTickGap={36} />
              <YAxis tick={CHART.tick} axisLine={false} tickLine={false} unit=" s" width={56} />
              <Tooltip
                contentStyle={TOOLTIP_STYLE}
                itemStyle={{ color: '#ececf1' }}
                cursor={{ fill: 'rgba(255,255,255,0.05)' }}
                labelFormatter={(id) => timing.find((t) => t.id === id)?.when ?? ''}
                formatter={(v: number, name) => [`${fmtNumber(v)} s`, name]}
              />
              <Bar isAnimationActive={false} dataKey="wait" name="Attesa del primo testo" stackId="t" fill={SERIES.first} stroke="#1a1a1e" strokeWidth={1} maxBarSize={28} />
              <Bar isAnimationActive={false} dataKey="writing" name="Scrittura della risposta" stackId="t" fill={SERIES.second} stroke="#1a1a1e" strokeWidth={1} maxBarSize={28} radius={[4, 4, 0, 0]} />
            </BarChart>
          </Plot>
        </ChartCard>

        <StateCard state={state} background={metrics?.background} />

        <SeriesChart
          title="Pulsioni nel tempo"
          sub={`Intensità in percentuale, ultimi ${drives.length} stati`}
          span={7}
          data={drives}
          series={Object.entries(DRIVE_COLORS).map(([key, color]) => ({ key, color, label: DRIVE_LABELS[key] }))}
          unit="%"
        />

        <ChartCard
          title="Token al giorno"
          sub="Domande e risposte delle conversazioni, senza i processi in background"
          span={5}
          table={{ head: ['Giorno', 'Token'], rows: perDay.map((d) => [d.day, fmtNumber(d.tokens)]).reverse() }}
          empty={turns.length === 0 && 'Compare dopo il primo messaggio.'}
        >
          <Plot>
            <BarChart data={perDay} margin={{ top: 8, right: 8, left: -4, bottom: 0 }} barCategoryGap="22%">
              <CartesianGrid stroke={CHART.grid} vertical={false} />
              <XAxis dataKey="day" tick={CHART.tick} axisLine={{ stroke: CHART.grid }} tickLine={false} minTickGap={24} />
              <YAxis tick={CHART.tick} axisLine={false} tickLine={false} width={56} tickFormatter={(v: number) => fmtCompact(v)} />
              <Tooltip contentStyle={TOOLTIP_STYLE} itemStyle={{ color: '#ececf1' }} cursor={{ fill: 'rgba(255,255,255,0.05)' }} formatter={(v: number) => [fmtNumber(v), 'Token']} />
              <Bar isAnimationActive={false} dataKey="tokens" fill={SERIES.first} radius={[4, 4, 0, 0]} maxBarSize={28} />
            </BarChart>
          </Plot>
        </ChartCard>

        <TurnsCard turns={turns} onRated={refresh} />

        <ChartCard
          title="Agenti coinvolti"
          sub="Messaggi in cui ogni agente ha contribuito"
          span={4}
          empty={agents.length === 0 && 'Nessun agente nel periodo. Si attivano solo per le richieste complesse.'}
        >
          <ul className="bar-list">
            {agents.map((a) => (
              <li key={a.agent}>
                <Meter label={a.agent} value={a.n / agents[0].n} text={String(a.n)} color={SERIES.first} />
              </li>
            ))}
          </ul>
        </ChartCard>
      </div>
    </div>
  )
}

function Kpis({ now, before }: { now?: MetricsSummary; before?: MetricsSummary }) {
  if (!now || !before) {
    return <div className="kpi-row" aria-busy="true">{Array.from({ length: 6 }, (_, i) => <div key={i} className="kpi kpi--loading" />)}</div>
  }
  return (
    <div className="kpi-row">
      <KpiTile
        label="Messaggi" value={fmtNumber(now.interactions)} delta={change(now.interactions, before.interactions)}
        note={now.failed ? `${now.failed} non riusciti` : undefined}
      />
      <KpiTile
        label="Attesa del primo testo" value={fmtMs(now.first_token_ms_p50)} better="down"
        delta={change(now.first_token_ms_p50, before.first_token_ms_p50)}
        hint="Valore mediano: metà dei messaggi attende meno di così"
      />
      <KpiTile
        label="Risposta completa" value={fmtMs(now.total_ms_p50)} better="down"
        delta={change(now.total_ms_p50, before.total_ms_p50)}
        hint={`Valore mediano. Il 95% dei messaggi termina entro ${fmtMs(now.total_ms_p95)}`}
      />
      <KpiTile
        label="Chiamate al modello" value={fmtNumber(now.calls_per_turn)} better="down"
        delta={change(now.calls_per_turn, before.calls_per_turn)}
        hint={`Media per messaggio, con ${fmtCompact(now.tokens_per_turn)} token`}
      />
      <KpiTile
        label="Risposte con ricordi" value={fmtPercent(now.memory_hit_rate)} better="up" points
        delta={difference(now.memory_hit_rate, before.memory_hit_rate)}
        hint="Messaggi per cui la memoria ha trovato qualcosa di pertinente"
      />
      <KpiTile
        label="Giudizi positivi" value={fmtPercent(now.positive_rate)} better="up" points
        delta={difference(now.positive_rate, before.positive_rate)}
        note={now.rated ? `su ${now.rated} ${now.rated === 1 ? 'voto' : 'voti'}` : 'vota le risposte in chat'}
      />
    </div>
  )
}

function StateCard({ state, background }: {
  state: StateResponse | null
  background?: { limit_per_hour: number; spent_this_hour: number; remaining_fraction: number }
}) {
  const meta = state?.meta_state
  return (
    <section className="card" style={{ '--span': 4 } as React.CSSProperties}>
      <header className="card-head"><div><h3>Stato attuale</h3><p>Cosa muove ECHO in questo momento</p></div></header>
      {!meta ? <div className="card-empty">In attesa del backend.</div> : (
        <>
          <div className="mood">
            <strong>{moodOf(meta.emotional_valence)}</strong>
            <span>umore {fmtSigned(meta.emotional_valence)}, attivazione {fmtPercent(meta.arousal)}</span>
          </div>
          {Object.keys(DRIVE_COLORS).map((k) => (
            <Meter key={k} label={DRIVE_LABELS[k]} value={meta.drives[k as 'coherence']} color={DRIVE_COLORS[k]} hint={DRIVE_HINTS[k]} />
          ))}
          <dl className="facts">
            <div><dt>Convinzioni</dt><dd>{fmtNumber(state.identity_beliefs)}</dd></div>
            <div><dt>Ricordi</dt><dd>{fmtNumber(state.episodic_memories)}</dd></div>
            <div><dt>In attenzione</dt><dd>{fmtNumber(state.workspace_items)}</dd></div>
          </dl>
          {background && background.limit_per_hour > 0 && (
            <Meter
              label="Token in background, ultima ora"
              value={1 - background.remaining_fraction}
              text={`${fmtCompact(background.spent_this_hour)} su ${fmtCompact(background.limit_per_hour)}`}
              color="#8c8c97"
              hint="Oltre il limite i processi autonomi si fermano; la chat continua sempre"
            />
          )}
        </>
      )}
    </section>
  )
}

function TurnsCard({ turns, onRated }: { turns: TurnRow[]; onRated: () => void }) {
  const [all, setAll] = useState(false)
  const [failed, setFailed] = useState(false)
  const recent = [...turns].reverse()
  const shown = all ? recent : recent.slice(0, TABLE_TURNS)

  const rate = async (t: TurnRow, rating: 1 | -1) => {
    try {
      await rateInteraction(t.id, t.rating === rating ? null : rating)
      setFailed(false)
      onRated()
    } catch { setFailed(true) }
  }

  return (
    <section className="card" style={{ '--span': 8 } as React.CSSProperties}>
      <header className="card-head">
        <div>
          <h3>Messaggi recenti</h3>
          <p>{failed ? 'Il voto non è stato salvato: riprova.' : 'Costo, durata ed esito di ogni risposta'}</p>
        </div>
      </header>
      {turns.length === 0 ? <div className="card-empty">Compare dopo il primo messaggio.</div> : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Quando</th><th scope="col">Origine</th><th scope="col">Agenti e strumenti</th>
                  <th scope="col" className="num">Chiamate</th><th scope="col" className="num">Token</th>
                  <th scope="col" className="num">Ricordi</th><th scope="col" className="num">Durata</th><th scope="col">Voto</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((t) => (
                  <tr key={t.id}>
                    <td className="nowrap">{fmtWhen(t.created_at)}</td>
                    <td>{SOURCES[t.source] ?? t.source}</td>
                    <td className="wide">
                      {t.error
                        ? <span className="text-critical" title={t.error}>Non riuscito: {t.error}</span>
                        : [...t.agents.map((a) => AGENT_LABELS[a] ?? a), ...t.tools].join(', ') || <span className="text-muted">nessuno</span>}
                    </td>
                    <td className="num">{t.llm_calls}</td>
                    <td className="num">{fmtNumber(t.tokens)}</td>
                    <td className="num">{t.memories}</td>
                    <td className="num nowrap">{fmtMs(t.total_ms)}</td>
                    <td className="nowrap">
                      {!t.error && (
                        <>
                          <button className="icon-btn" aria-label="Risposta utile" aria-pressed={t.rating === 1} onClick={() => rate(t, 1)}><ThumbsUp size={14} /></button>
                          <button className="icon-btn" aria-label="Risposta non utile" aria-pressed={t.rating === -1} onClick={() => rate(t, -1)}><ThumbsDown size={14} /></button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {recent.length > TABLE_TURNS && (
            <button className="btn btn--quiet" onClick={() => setAll((v) => !v)}>
              {all ? 'Mostra meno' : `Mostra tutti i ${recent.length}`}
            </button>
          )}
        </>
      )}
    </section>
  )
}
