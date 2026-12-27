import { useMemo } from 'react'
import type { HistoryPoint } from '../api'
import { fmtPercent, fmtSigned, fmtWhen } from '../lib/format'
import { DRIVE_COLORS, DRIVE_LABELS, SERIES } from '../lib/theme'
import SeriesChart from './SeriesChart'
import { EmptyState, KpiTile } from './ui'

const DRIVES = Object.entries(DRIVE_COLORS).map(([key, color]) => ({ key, color, label: DRIVE_LABELS[key] }))

/** How ECHO's inner state changed: one point per saved state. */
export default function AnalyticsPanel({ history }: { history: HistoryPoint[] }) {
  const rows = useMemo(() => history.map((h) => ({
    when: fmtWhen(h.timestamp),
    ...Object.fromEntries(DRIVES.map(({ key }) => [key, (h.drives[key] ?? 0) * 100])),
    ...Object.fromEntries(DRIVES.map(({ key }) => [`w_${key}`, h.drive_weights?.[key] ?? null])),
    valence: h.emotional_valence,
    arousal: h.arousal * 100,
    motivation: h.total_motivation * 100,
  })), [history])

  const last = history[history.length - 1]
  if (!last) {
    return <EmptyState title="Ancora nessuno stato">I grafici compaiono dopo il primo messaggio.</EmptyState>
  }
  const first = history[0]

  return (
    <div className="page">
      <div className="kpi-row">
        <KpiTile label="Motivazione" value={fmtPercent(last.total_motivation)} points delta={last.total_motivation - first.total_motivation} note="dal primo stato mostrato" hint="Media delle pulsioni, pesata" />
        <KpiTile label="Umore" value={fmtSigned(last.emotional_valence)} note="da -1 a +1" />
        <KpiTile label="Attivazione" value={fmtPercent(last.arousal)} points delta={last.arousal - first.arousal} note="dal primo stato mostrato" />
        {DRIVES.slice(0, 3).map(({ key, label }) => (
          <KpiTile key={key} label={label} value={fmtPercent(last.drives[key])} points delta={last.drives[key] - first.drives[key]} note="dal primo stato mostrato" />
        ))}
      </div>
      <div className="grid">
        <SeriesChart span={12} title="Pulsioni" sub={`Intensità in percentuale, ultimi ${rows.length} stati`} data={rows} series={DRIVES} unit="%" />
        <SeriesChart title="Umore" sub="Sopra lo zero è positivo, sotto è negativo" data={rows} series={[{ key: 'valence', label: 'Umore', color: SERIES.first }]} decimals={2} reference={{ value: 0, label: 'neutro' }} />
        <SeriesChart title="Attivazione e motivazione" sub="In percentuale" data={rows} series={[{ key: 'arousal', label: 'Attivazione', color: SERIES.first }, { key: 'motivation', label: 'Motivazione', color: SERIES.second }]} unit="%" />
        <SeriesChart span={12} title="Peso delle pulsioni" sub="Quanto ognuna conta nella motivazione; la somma è 1" data={rows} series={DRIVES.map((d) => ({ ...d, key: `w_${d.key}` }))} decimals={2} reference={{ value: 0.2, label: 'peso iniziale' }} />
      </div>
    </div>
  )
}
