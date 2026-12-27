import type React from 'react'
import { memo, useState } from 'react'
import { Brain, ChevronDown, Database, PenLine, User, Users, Wrench } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { TurnStep } from '../api'
import { fmtMs } from '../lib/format'
import { AGENT_COLORS, AGENT_LABELS } from '../lib/theme'
import { describeTool, subjectOf } from '../lib/tools'
import EchoMark from './EchoMark'

/** A step as the chat keeps it: `from` and `to` are its places in the order of events. */
export interface ChatStep extends TurnStep {
  from: number
  to?: number
}

const YOU = 'you', ECHO = 'echo', MEMORY = 'memory', TOOLS = 'tools'
const OPEN_KEY = 'echo_chat_steps'

/** One colour for each way of spending time, the same in the ribbon and in the diagram. */
export const WORK: Record<string, { label: string; color: string }> = {
  memory: { label: 'Ricordi', color: '#00a888' },
  thinking: { label: 'Ragionamento', color: '#9887ef' },
  agent: { label: 'Agenti', color: '#d28e05' },
  tool: { label: 'Strumenti', color: '#338ced' },
  writing: { label: 'Attesa e scrittura', color: '#8c8c97' },
}

const agentName = (name: string) => AGENT_LABELS[name] ?? name
const colorOf = (s: ChatStep) => (s.kind === 'agent' ? AGENT_COLORS[s.name] : undefined) ?? WORK[s.kind].color
const laneOf = (s: ChatStep) => (s.kind === 'agent' ? s.name : s.kind === 'tool' ? TOOLS : s.kind === 'memory' ? MEMORY : ECHO)

/** Time spent on each kind of work. What no step accounts for went into writing. */
export function timeSpent(steps: ChatStep[], totalMs?: number | null): { kind: string; ms: number }[] {
  const sums = new Map<string, number>()
  for (const s of steps) sums.set(s.kind, (sums.get(s.kind) ?? 0) + (s.ms ?? 0))
  // Agents answer together: their times added up can exceed the whole turn.
  const known = [...sums.values()].reduce((a, b) => a + b, 0)
  if (totalMs && totalMs > known) sums.set('writing', totalMs - known)
  return Object.keys(WORK).filter((k) => sums.get(k)).map((kind) => ({ kind, ms: sums.get(kind)! }))
}

/** Where the time went, as one proportional strip. */
export function TimeRibbon({ steps, totalMs }: { steps: ChatStep[]; totalMs?: number | null }) {
  const parts = timeSpent(steps, totalMs)
  const text = parts.map((p) => `${WORK[p.kind].label} ${fmtMs(p.ms)}`).join(', ')
  return (
    <span className="ribbon" role="img" aria-label={text} title={text}>
      {parts.map((p) => <i key={p.kind} style={{ flexGrow: p.ms, background: WORK[p.kind].color }} />)}
    </span>
  )
}

interface Lane { id: string; label: string; color: string; icon: LucideIcon | null }

function lanesOf(steps: ChatStep[]): Lane[] {
  const agents = [...new Set(steps.filter((s) => s.kind === 'agent').map((s) => s.name))]
  const has = (kind: string) => steps.some((s) => s.kind === kind)
  return [
    { id: YOU, label: 'Tu', color: '#a9a9b4', icon: User },
    { id: ECHO, label: 'ECHO', color: '#7cb8f7', icon: null },
    ...(has('memory') ? [{ id: MEMORY, label: 'Memoria', color: WORK.memory.color, icon: Database }] : []),
    ...agents.map((a) => ({ id: a, label: agentName(a), color: AGENT_COLORS[a] ?? WORK.agent.color, icon: Users })),
    ...(has('tool') ? [{ id: TOOLS, label: 'Strumenti', color: WORK.tool.color, icon: Wrench }] : []),
  ]
}

interface Note { icon: LucideIcon; title: string; detail: string }

function noteOf(s: ChatStep, live: boolean): Note {
  const running = s.state === 'running'
  const pending = running ? (live ? 'in corso' : 'interrotto') : ''
  if (s.kind === 'tool') {
    const tool = describeTool(s.name)
    return { icon: tool.icon, title: tool.label, detail: subjectOf(s.request) || pending || tool.source }
  }
  if (s.kind === 'agent') return { icon: Users, title: `Chiede a: ${agentName(s.name)}`, detail: pending }
  if (s.kind === 'memory') {
    return { icon: Database, title: 'Cerca nei ricordi', detail: running ? pending : s.found ? `${s.found} trovati` : 'niente di utile' }
  }
  // The start of the thought says more than the word "reasoning".
  return { icon: Brain, title: 'Ragiona', detail: s.thinking?.trim().split('\n', 1)[0].slice(0, 160) || pending }
}

interface Props {
  steps: ChatStep[]
  live: boolean
  answered: boolean
  totalMs?: number | null
}

/** What ECHO did to answer, as a sequence diagram; each step opens to show what was said. */
export const TurnSteps = memo(function TurnSteps({ steps, live, answered, totalMs }: Props) {
  const [open, setOpen] = useState(() => localStorage.getItem(OPEN_KEY) !== 'closed')
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())

  // Recalling memories happens every time: alone, it is not worth a diagram.
  if (!steps.some((s) => s.kind !== 'memory')) return null

  const toggleOpen = () => setOpen((v) => {
    localStorage.setItem(OPEN_KEY, v ? 'closed' : 'open')
    return !v
  })
  const toggle = (id: string) => setOpened((prev) => {
    const next = new Set(prev)
    if (!next.delete(id)) next.add(id)
    return next
  })
  const thoughts = steps.filter((s) => s.thinking).map((s) => s.id)
  const allShown = thoughts.length > 0 && thoughts.every((id) => opened.has(id))
  const showThoughts = () => {
    setOpen(true)
    setOpened((prev) => new Set(allShown ? [...prev].filter((id) => !thoughts.includes(id)) : [...prev, ...thoughts]))
  }

  const lanes = lanesOf(steps)
  const longest = Math.max(1, ...steps.map((s) => s.ms ?? 0))
  const tools = steps.filter((s) => s.kind === 'tool').length

  return (
    <section className={`steps${live ? ' steps--live' : ''}`} aria-label="Come ha lavorato ECHO">
      <header className="steps-head">
        <button className="steps-toggle" onClick={toggleOpen} aria-expanded={open}>
          <ChevronDown size={14} aria-hidden />
          <span>Come ci è arrivato</span>
          <TimeRibbon steps={steps} totalMs={totalMs} />
          <span className="steps-sum">
            {[totalMs != null && fmtMs(totalMs), tools > 0 && `${tools} ${tools === 1 ? 'strumento' : 'strumenti'}`].filter(Boolean).join(' · ')}
          </span>
        </button>
        {thoughts.length > 0 && (
          <button className="btn btn--quiet" onClick={showThoughts} aria-pressed={allShown}>
            <Brain size={13} aria-hidden /> {allShown ? 'Nascondi i pensieri' : 'Leggi i pensieri'}
          </button>
        )}
      </header>

      {open && (
        <div className="seq" style={{ '--lanes': lanes.length } as React.CSSProperties}>
          <div className="seq-heads">
            {lanes.map((l) => (
              <span key={l.id} style={{ '--c': l.color } as React.CSSProperties}>
                <b>{l.icon ? <l.icon size={14} aria-hidden /> : <EchoMark size={15} />}</b>
                <small>{l.label}</small>
              </span>
            ))}
          </div>
          <div className="seq-body">
            <div className="seq-lines" aria-hidden>
              {lanes.map((l) => <i key={l.id} style={{ '--c': l.color } as React.CSSProperties} />)}
            </div>
            <div className="seq-row">
              <Way from={0} to={1} color="#a9a9b4" />
              <span className="seq-note"><span className="seq-title">La tua domanda</span></span>
            </div>
            {steps.map((s) => (
              <StepRow
                key={s.id}
                step={s}
                live={live}
                lane={lanes.findIndex((l) => l.id === laneOf(s))}
                longest={longest}
                open={opened.has(s.id)}
                onToggle={toggle}
              />
            ))}
            {answered && (
              <div className="seq-row">
                <Way from={1} to={0} color="#7cb8f7" />
                <span className="seq-note"><PenLine size={14} aria-hidden /><span className="seq-title">Risponde</span></span>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  )
})

/** An arrow in one direction between two lanes. */
function Way({ from, to, color }: { from: number; to: number; color: string }) {
  return (
    <span className="seq-lanes" aria-hidden>
      <i
        className={`seq-way seq-way--${to > from ? 'out' : 'back'}`}
        style={{ '--a': Math.min(from, to), '--w': Math.abs(to - from), '--c': color } as React.CSSProperties}
      />
    </span>
  )
}

interface RowProps {
  step: ChatStep
  live: boolean
  lane: number
  longest: number
  open: boolean
  onToggle: (id: string) => void
}

function StepRow({ step, live, lane, longest, open, onToggle }: RowProps) {
  const note = noteOf(step, live)
  const running = live && step.state === 'running'
  const failed = step.state === 'failed'
  const state = failed ? ' seq-step--failed' : running ? ' seq-step--running' : ''
  return (
    <div className={`seq-step${state}`} style={{ '--c': colorOf(step) } as React.CSSProperties}>
      <button className="seq-row" onClick={() => onToggle(step.id)} aria-expanded={open}>
        <span className="seq-lanes" aria-hidden>
          {/* A question and its answer are one round trip; a thought stays with ECHO. */}
          {lane === 1
            ? <i className="seq-thought" />
            : <i className="seq-trip" style={{ '--w': lane - 1 } as React.CSSProperties} />}
        </span>
        <span className="seq-note">
          <note.icon size={14} aria-hidden />
          <span className="seq-title">{note.title}{failed && <em>non riuscito</em>}</span>
          <span className="seq-detail">{note.detail}</span>
          {step.ms != null && (
            <span className="seq-time">
              {fmtMs(step.ms)}
              <i style={{ width: `${Math.max(4, (step.ms / longest) * 100)}%` }} aria-hidden />
            </span>
          )}
        </span>
      </button>
      {open && <StepDetail step={step} live={live} />}
    </div>
  )
}

function StepDetail({ step, live }: { step: ChatStep; live: boolean }) {
  const code = step.kind === 'tool'
  const result = step.result || (step.state === 'running' ? (live ? 'In corso…' : 'Interrotto.') : 'Nessun testo.')
  return (
    <div className="seq-open">
      {step.request && <Text title="Richiesta" text={step.request} code />}
      {step.thinking && <Text title="Pensiero" text={step.thinking} />}
      {step.kind !== 'thinking' && (
        <Text title={step.kind === 'memory' ? 'Ricordi' : step.kind === 'agent' ? 'Parere' : 'Risultato'} text={result} code={code} />
      )}
      {code && <p className="seq-raw">{step.name}</p>}
    </div>
  )
}

function Text({ title, text, code }: { title: string; text: string; code?: boolean }) {
  return (
    <>
      <h4>{title}</h4>
      <div className={code ? 'seq-text seq-text--code' : 'seq-text'} tabIndex={0} role="region" aria-label={title}>{text}</div>
    </>
  )
}
