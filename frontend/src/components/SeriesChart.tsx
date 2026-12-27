import { useState } from 'react'
import { CartesianGrid, Line, LineChart, ReferenceLine, Tooltip, XAxis, YAxis } from 'recharts'
import { CHART, TOOLTIP_STYLE } from '../lib/theme'
import { ChartCard, Plot } from './ui'

export interface Series {
  key: string
  label: string
  color: string
}

interface Props {
  title: string
  sub?: string
  span?: number
  /** Rows with a `when` label and one number per series key. */
  data: Record<string, string | number | null>[]
  series: Series[]
  /** Decimals and unit of the values, on the axis and in the tooltip. */
  decimals?: number
  unit?: string
  /** A level worth comparing with, such as the neutral weight. */
  reference?: { value: number; label: string }
}

/** Round tick values that cover the data; a line chart need not start at zero. */
function niceTicks(min: number, max: number, decimals: number): number[] {
  const smallest = 10 ** -decimals
  const raw = Math.max((max - min) / 3, smallest)
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const step = Math.max([1, 2, 5, 10].map((m) => m * magnitude).find((v) => v >= raw - 1e-12)!, smallest)
  const from = Math.floor(min / step - 0.2)
  const to = Math.ceil(max / step + 0.2)
  return Array.from({ length: to - from + 1 }, (_, i) => +((from + i) * step).toFixed(decimals + 2))
}

/** Values over time, one line each. Click a name in the legend to hide its line. */
export default function SeriesChart({ title, sub, span, data, series, decimals = 0, unit = '', reference }: Props) {
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const shown = series.filter((s) => !hidden.has(s.key))

  const values = data.flatMap((d) => shown.map((s) => d[s.key])).filter((v): v is number => typeof v === 'number')
  if (reference) values.push(reference.value)
  const ticks = values.length ? niceTicks(Math.min(...values), Math.max(...values), decimals) : [0, 1]
  const format = (v: number) => v.toFixed(decimals).replace('.', ',') + unit

  const toggle = (key: string) => setHidden((prev) => {
    const next = new Set(prev)
    if (!next.delete(key)) next.add(key)
    return next.size === series.length ? prev : next
  })

  return (
    <ChartCard
      title={title}
      sub={sub}
      span={span}
      table={{
        head: ['Quando', ...series.map((s) => s.label)],
        rows: data.map((d) => [
          d.when ?? '', ...series.map((s) => (typeof d[s.key] === 'number' ? format(d[s.key] as number) : 'n.d.')),
        ]).reverse(),
      }}
      empty={data.length < 2 && 'Servono almeno due stati per vedere un andamento.'}
    >
      {series.length > 1 && (
        <div className="legend">
          {series.map((s) => (
            <button key={s.key} aria-pressed={!hidden.has(s.key)} onClick={() => toggle(s.key)} title="Mostra o nascondi">
              <i style={{ background: s.color }} />{s.label}
            </button>
          ))}
        </div>
      )}
      <Plot>
        <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
          <CartesianGrid stroke={CHART.grid} vertical={false} />
          <XAxis dataKey="when" tick={CHART.tick} axisLine={{ stroke: CHART.grid }} tickLine={false} minTickGap={48} />
          <YAxis domain={[ticks[0], ticks[ticks.length - 1]]} ticks={ticks} tick={CHART.tick} axisLine={false} tickLine={false} width={48} tickFormatter={format} />
          <Tooltip contentStyle={TOOLTIP_STYLE} itemStyle={{ color: '#ececf1' }} cursor={{ stroke: '#5a5a66' }} formatter={(v: number, name) => [format(v), name]} />
          {reference && (
            <ReferenceLine y={reference.value} stroke="#5a5a66" label={{ value: reference.label, fill: CHART.axis, fontSize: 11, position: 'insideBottomRight' }} />
          )}
          {shown.map((s) => (
            <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={s.color} strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: '#1a1a1e', strokeWidth: 2 }} isAnimationActive={false} connectNulls />
          ))}
        </LineChart>
      </Plot>
    </ChartCard>
  )
}
