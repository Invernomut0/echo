import type React from 'react'
import { memo, useState } from 'react'
import { Brain, ChevronDown, ChevronRight } from 'lucide-react'
import type { TurnStep } from '../api'
import { fmtMs } from '../lib/format'
import { AGENT_COLORS, AGENT_LABELS } from '../lib/theme'

/** A step as the chat keeps it: `from` and `to` are its places in the order of events. */
export interface ChatStep extends TurnStep {
  from: number
  to?: number
}

interface Column { id: string; label: string; color?: string }

interface Row {
  key: string
  from: number
  to: number
  label: string
  reply?: boolean
  failed?: boolean
  running?: boolean
  step?: ChatStep
}

const YOU = 'you', ECHO = 'echo', MEMORY = 'memory', TOOLS = 'tools'
const OPEN_KEY = 'echo_chat_steps'
const THINKING = 'thinking'

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
const toolName = (name: string) => (name.split('__').pop() ?? name).replace(/_/g, ' ')
const agentName = (name: string) => AGENT_LABELS[name] ?? name
const columnOf = (s: ChatStep) => (s.kind === 'agent' ? s.name : s.kind === 'tool' ? TOOLS : s.kind === 'memory' ? MEMORY : ECHO)

function columnsOf(steps: ChatStep[]): Column[] {
  const agents = [...new Set(steps.filter((s) => s.kind === 'agent').map((s) => s.name))]
  return [
    { id: YOU, label: 'Tu' },
    { id: ECHO, label: 'ECHO' },
    ...(steps.some((s) => s.kind === 'memory') ? [{ id: MEMORY, label: 'Memoria' }] : []),
    ...agents.map((a) => ({ id: a, label: agentName(a), color: AGENT_COLORS[a] })),
    ...(steps.some((s) => s.kind === 'tool') ? [{ id: TOOLS, label: 'Strumenti' }] : []),
  ]
}

function callLabel(s: ChatStep, live: boolean): string {
  if (s.kind === 'thinking') return s.state === 'running' ? (live ? 'pensa…' : 'pensa, interrotto') : `pensa ${fmtMs(s.ms)}`
  if (s.kind === 'memory') return 'cerca'
  return s.kind === 'agent' ? 'chiede' : toolName(s.name)
}

function replyLabel(s: ChatStep): string {
  if (s.state === 'failed') return `errore, ${fmtMs(s.ms)}`
  if (s.kind === 'memory') return s.found ? `trovati ${s.found}` : 'niente'
  return `risponde, ${fmtMs(s.ms)}`
}

function rowsOf(steps: ChatStep[], columns: Column[], live: boolean, answered: boolean): Row[] {
  const at = (id: string) => columns.findIndex((c) => c.id === id)
  const rows = steps.flatMap((step) => {
    const to = at(columnOf(step))
    const out: Array<Row & { order: number }> = [{
      key: `${step.id}-call`, order: step.from, from: at(ECHO), to, step,
      label: callLabel(step, live), running: live && step.state === 'running',
    }]
    if (step.kind !== 'thinking' && step.to != null) {
      out.push({
        key: `${step.id}-reply`, order: step.to, from: to, to: at(ECHO), step,
        label: replyLabel(step), reply: true, failed: step.state === 'failed',
      })
    }
    return out
  }).sort((a, b) => a.order - b.order)
  return [
    { key: 'question', from: at(YOU), to: at(ECHO), label: 'domanda' },
    ...rows,
    ...(answered ? [{ key: 'answer', from: at(ECHO), to: at(YOU), label: 'risposta', reply: true }] : []),
  ]
}

interface Props {
  steps: ChatStep[]
  live: boolean
  answered: boolean
}

/** What ECHO did to answer, as a small sequence diagram; its reasoning opens on request. */
export const TurnSteps = memo(function TurnSteps({ steps, live, answered }: Props) {
  const [open, setOpen] = useState(() => localStorage.getItem(OPEN_KEY) !== 'closed')
  const [detail, setDetail] = useState<string | null>(null)

  // Recalling memories happens every time: alone, it is not worth a diagram.
  if (!steps.some((s) => s.kind !== 'memory')) return null

  const agents = steps.filter((s) => s.kind === 'agent').length
  const tools = steps.filter((s) => s.kind === 'tool').length
  const hasThinking = steps.some((s) => s.thinking)
  const summary = [
    agents ? plural(agents, 'agente', 'agenti') : '',
    tools ? plural(tools, 'uso di strumenti', 'usi di strumenti') : '',
  ].filter(Boolean).join(', ')

  const columns = columnsOf(steps)
  const rows = rowsOf(steps, columns, live, answered)
  const x = (i: number) => ((i + 0.5) / columns.length) * 100
  const toggleDetail = (id: string) => setDetail((d) => (d === id ? null : id))
  const toggleOpen = () => setOpen((v) => {
    localStorage.setItem(OPEN_KEY, v ? 'closed' : 'open')
    return !v
  })
  const selected = steps.find((s) => s.id === detail)

  return (
    <section className="steps" aria-label="Come ha lavorato ECHO">
      <div className="steps-head">
        <button className="btn btn--quiet" onClick={toggleOpen} aria-expanded={open}>
          {open ? <ChevronDown size={13} aria-hidden /> : <ChevronRight size={13} aria-hidden />}
          Passaggi{summary && <span className="text-muted">{summary}</span>}
        </button>
        {hasThinking && (
          <button className="btn btn--quiet" onClick={() => toggleDetail(THINKING)} aria-expanded={detail === THINKING}>
            <Brain size={13} aria-hidden /> {detail === THINKING ? 'Nascondi il ragionamento' : 'Mostra il ragionamento'}
          </button>
        )}
      </div>

      {open && (
        <div className="seq-scroll">
          <div className="seq" style={{ '--cols': columns.length } as React.CSSProperties}>
            <div className="seq-heads">
              {columns.map((c) => (
                <span key={c.id}>{c.color && <i style={{ background: c.color }} aria-hidden />}{c.label}</span>
              ))}
            </div>
            <div className="seq-body">
              {columns.map((c, i) => <span key={c.id} className="seq-line" style={{ left: `${x(i)}%` }} aria-hidden />)}
              {rows.map((r) => <SeqRow key={r.key} row={r} columns={columns} x={x} selected={r.step != null && (detail === r.step.id || (r.step.kind === 'thinking' && detail === THINKING))} onOpen={toggleDetail} />)}
            </div>
          </div>
        </div>
      )}

      {detail === THINKING && steps.filter((s) => s.thinking).map((s) => (
        <Detail key={s.id} title={s.kind === 'agent' ? `Ragionamento: ${agentName(s.name)}` : 'Ragionamento'} text={s.thinking} />
      ))}
      {selected && (
        <>
          {selected.request && <Detail title={`Richiesta: ${toolName(selected.name)}`} text={selected.request} code />}
          <Detail
            title={selected.kind === 'memory' ? 'Ricordi trovati' : selected.kind === 'agent' ? `Parere: ${agentName(selected.name)}` : 'Risultato'}
            text={selected.result || (selected.state === 'running' ? (live ? 'In corso…' : 'Interrotto.') : 'Nessun testo.')}
            code={selected.kind === 'tool'}
          />
          {selected.thinking && <Detail title={`Ragionamento: ${agentName(selected.name)}`} text={selected.thinking} />}
        </>
      )}
    </section>
  )
})

function Detail({ title, text, code }: { title: string; text?: string; code?: boolean }) {
  return (
    <div className="steps-detail">
      <h4>{title}</h4>
      <div className={code ? 'steps-text steps-text--code' : 'steps-text'} tabIndex={0} role="region" aria-label={title}>{text}</div>
    </div>
  )
}

interface RowProps {
  row: Row
  columns: Column[]
  x: (i: number) => number
  selected: boolean
  onOpen: (id: string) => void
}

function SeqRow({ row, columns, x, selected, onOpen }: RowProps) {
  const { from, to, step } = row
  const self = from === to
  const cls = [
    'seq-msg', self ? 'seq-msg--self' : to > from ? 'seq-msg--right' : 'seq-msg--left',
    row.reply && 'seq-msg--reply', row.failed && 'seq-msg--failed', row.running && 'seq-msg--running',
  ].filter(Boolean).join(' ')
  const style = self
    ? { left: `${x(from)}%` }
    : { left: `${x(Math.min(from, to))}%`, width: `${Math.abs(x(to) - x(from))}%` }
  const body = <span className={cls} style={style}><span className="seq-label">{row.label}</span></span>
  if (!step) return <div className="seq-row">{body}</div>
  const name = `${columns[from].label}${self ? '' : ` a ${columns[to].label}`}: ${row.label}`
  return (
    <button
      className="seq-row"
      onClick={() => onOpen(step.kind === 'thinking' ? THINKING : step.id)}
      aria-pressed={selected}
      aria-label={`${name}. Mostra i dettagli`}
      title={row.label}
    >
      {body}
    </button>
  )
}
