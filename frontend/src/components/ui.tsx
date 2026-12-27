import { Component, useState } from 'react'
import type React from 'react'
import type { ReactNode } from 'react'
import { ResponsiveContainer } from 'recharts'
import { AlertTriangle, ArrowDown, ArrowUp, Minus, Table2, BarChart3 } from 'lucide-react'

/** Keeps a crash inside one page from blanking the whole app. */
export class ErrorBoundary extends Component<{ children: ReactNode; label?: string }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(err: Error) { console.error(`[${this.props.label ?? 'pagina'}]`, err) }
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <EmptyState
        title="Questa sezione non si è caricata"
        action={<button className="btn" onClick={() => this.setState({ failed: false })}>Riprova</button>}
      >
        Il resto dell’app continua a funzionare. Il dettaglio dell’errore è nella console del browser.
      </EmptyState>
    )
  }
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty-state">
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </div>
  )
}

export function Notice({ tone, children, action }: { tone: 'warning' | 'critical'; children: ReactNode; action?: ReactNode }) {
  return (
    <div className={`notice notice--${tone}`} role="status">
      <AlertTriangle size={16} aria-hidden />
      <div>{children}</div>
      {action}
    </div>
  )
}

interface KpiProps {
  label: string
  value: string
  /** Relative change (or percentage points with `points`) from the previous period. */
  delta?: number | null
  points?: boolean
  /** Which direction is an improvement; omit when neither is. */
  better?: 'up' | 'down'
  note?: string
  hint?: string
}

export function KpiTile({ label, value, delta, points, better, note, hint }: KpiProps) {
  const pct = delta == null ? null : Math.round(delta * 100)
  const tone = !pct || !better ? 'flat' : (pct > 0) === (better === 'up') ? 'good' : 'bad'
  const Icon = !pct ? Minus : pct > 0 ? ArrowUp : ArrowDown
  return (
    <div className="kpi" title={hint}>
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      <div className="kpi-foot">
        {pct != null && (
          <span className={`kpi-delta kpi-delta--${tone}`}>
            <Icon size={13} aria-hidden />
            {pct === 0 ? 'stabile' : `${Math.abs(pct)}${points ? (Math.abs(pct) === 1 ? ' punto' : ' punti') : '%'}`}
          </span>
        )}
        <span>{note ?? (pct != null ? 'sul periodo prima' : 'nessun confronto')}</span>
      </div>
    </div>
  )
}

export interface TableData {
  head: string[]
  rows: (string | number)[][]
}

interface ChartCardProps {
  title: string
  sub?: string
  span?: number
  legend?: { label: string; color: string }[]
  /** The same data as numbers, shown with the toggle in the card header. */
  table?: TableData
  empty?: string | false
  children: ReactNode
}

export function ChartCard({ title, sub, span = 6, legend, table, empty, children }: ChartCardProps) {
  const [asTable, setAsTable] = useState(false)
  return (
    <section className="card" style={{ '--span': span } as React.CSSProperties}>
      <header className="card-head">
        <div>
          <h3>{title}</h3>
          {sub && <p>{sub}</p>}
        </div>
        {table && !empty && (
          <button
            className="icon-btn"
            onClick={() => setAsTable((v) => !v)}
            aria-pressed={asTable}
            aria-label={asTable ? `Mostra il grafico: ${title}` : `Mostra i numeri: ${title}`}
            title={asTable ? 'Mostra il grafico' : 'Mostra i numeri'}
          >
            {asTable ? <BarChart3 size={15} /> : <Table2 size={15} />}
          </button>
        )}
      </header>
      {empty ? (
        <div className="card-empty">{empty}</div>
      ) : asTable && table ? (
        <DataTable {...table} />
      ) : (
        <>
          {legend && (
            <ul className="legend">
              {legend.map((l) => (
                <li key={l.label}><i style={{ background: l.color }} />{l.label}</li>
              ))}
            </ul>
          )}
          {children}
        </>
      )}
    </section>
  )
}

/** Chart area: takes the height left in its card. */
export function Plot({ children }: { children: React.ReactElement }) {
  return <div className="plot"><div><ResponsiveContainer width="100%" height="100%">{children}</ResponsiveContainer></div></div>
}

function DataTable({ head, rows }: TableData) {
  return (
    <div className="table-wrap table-wrap--card">
      <table className="table">
        <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}
        </tbody>
      </table>
    </div>
  )
}

/** A labelled 0…1 value. */
export function Meter({ label, value, color, hint, text }: { label: string; value: number; color: string; hint?: string; text?: string }) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100)
  return (
    <div className="meter" title={hint}>
      <span className="meter-label">{label}</span>
      <span className="meter-value">{text ?? `${pct}%`}</span>
      <span className="meter-track" role="meter" aria-label={label} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <span style={{ width: `${pct}%`, background: color }} />
      </span>
    </div>
  )
}
