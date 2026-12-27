import type React from 'react'
import { memo, useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import type { Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { PrismAsyncLight as SyntaxHighlighter } from 'react-syntax-highlighter'
import { oneDark } from 'react-syntax-highlighter/dist/esm/styles/prism'
import { ArrowDown, ArrowUp, Check, Copy, PanelRight, RotateCcw, Square, ThumbsDown, ThumbsUp, Trash2 } from 'lucide-react'
import { rateInteraction, streamInteract, type MemorySources, type StateResponse } from '../api'
import { fmtMs, fmtWhen } from '../lib/format'
import { describeTool } from '../lib/tools'
import { AGENT_LABELS, DRIVE_COLORS, DRIVE_HINTS, DRIVE_LABELS, moodOf } from '../lib/theme'
import { Meter } from './ui'
import EchoMark from './EchoMark'
import { TimeRibbon, TurnSteps, WORK, timeSpent, type ChatStep } from './TurnSteps'

/** crypto.randomUUID() needs a secure context; this also works over plain HTTP on the LAN. */
const genId = (): string =>
  typeof crypto?.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`

const markdownComponents: Components = {
  code({ children, className, node: _node, ...rest }) {
    const match = /language-(\w+)/.exec(className ?? '')
    const text = String(children)
    const isBlock = Boolean(match) || text.endsWith('\n')
    if (isBlock) {
      return (
        <SyntaxHighlighter
          style={oneDark}
          language={match?.[1] ?? 'text'}
          PreTag="div"
          customStyle={{ borderRadius: 8, fontSize: 13, margin: '8px 0', padding: '12px 16px' }}
        >
          {text.replace(/\n$/, '')}
        </SyntaxHighlighter>
      )
    }
    return (
      <code className={className} {...rest}>
        {children}
      </code>
    )
  },
}

const MarkdownContent = memo(function MarkdownContent({ content }: { content: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
      {content}
    </ReactMarkdown>
  )
})


const STORAGE_KEY = 'echo_chat_messages'
const SIDE_KEY = 'echo_chat_side'

const SUGGESTIONS = [
  'Cosa ricordi di me?',
  'Che cosa stai imparando in questo periodo?',
  'Aiutami a pianificare la settimana',
  'Quali strumenti puoi usare?',
]

interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  at?: string
  streaming?: boolean
  /** The turn failed: kept on screen, not sent back as history. */
  error?: string
  /** Stopped by the user: ECHO has not stored it. */
  stopped?: boolean
  interactionId?: string
  rating?: 1 | -1 | null
  memorySources?: MemorySources
  toolsUsed?: string[]
  agents?: string[]
  totalMs?: number | null
  steps?: ChatStep[]
}

function loadMessages(): Message[] {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]') as Message[]
    // A page closed mid-answer leaves an empty reply behind.
    return saved.map((m) => ({ ...m, streaming: false })).filter((m) => m.content || m.error)
  } catch {
    return []
  }
}

const KEEP_DETAILS = 20 // answers whose step details survive a reload
const KEEP_CHARS = 20_000

/** Reasoning and tool results are long: only recent ones fit in the browser storage. */
function forStorage(messages: Message[]): Message[] {
  const cut = messages.length - KEEP_DETAILS * 2
  return messages.map((m, i) => m.steps ? {
    ...m,
    steps: m.steps.map(({ request, result, thinking, ...s }) =>
      i < cut ? s : { ...s, request, result, thinking: thinking?.slice(0, KEEP_CHARS) }),
  } : m)
}

/** The exchanges ECHO really had: without failed or stopped answers and their questions. */
function toHistory(messages: Message[]) {
  const out: Array<{ role: string; content: string }> = []
  for (let i = 0; i < messages.length; i++) {
    const m = messages[i]
    const reply = messages[i + 1]
    if (m.role === 'user' && reply?.role === 'assistant' && (reply.error || reply.stopped)) { i++; continue }
    out.push({ role: m.role, content: m.content })
  }
  return out
}

interface Props {
  state: StateResponse | null
  /** False while another page is on screen. */
  active: boolean
  onTurnDone?: () => void
}

export default function ChatPanel({ state, active, onTurnDone }: Props) {
  const [messages, setMessages] = useState<Message[]>(loadMessages)
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [status, setStatus] = useState('')
  const [atBottom, setAtBottom] = useState(true)
  const [confirmClear, setConfirmClear] = useState(false)
  const [side, setSide] = useState(() => localStorage.getItem(SIDE_KEY) !== 'closed')
  const listRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const stopRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    if (streaming) return
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(forStorage(messages))) } catch { /* storage full */ }
  }, [streaming, messages])

  useEffect(() => () => stopRef.current?.(), [])
  useEffect(() => { if (active) inputRef.current?.focus() }, [active])

  // Follow the answer only if the reader has not scrolled up.
  useEffect(() => {
    const el = listRef.current
    if (el && atBottom && active) el.scrollTop = el.scrollHeight
  }, [messages, status, atBottom, active])

  useEffect(() => {
    const el = inputRef.current
    if (!el || !active) return // hidden, it would measure 0
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`
  }, [input, active])

  useEffect(() => {
    if (!confirmClear) return
    const id = setTimeout(() => setConfirmClear(false), 4000)
    return () => clearTimeout(id)
  }, [confirmClear])

  const ask = useCallback((text: string, previous: Message[]) => {
    const now = new Date().toISOString()
    const id = genId()
    setMessages([
      ...previous,
      { id: genId(), role: 'user', content: text, at: now },
      { id, role: 'assistant', content: '', at: now, streaming: true },
    ])
    setStreaming(true)
    setStatus('')
    setAtBottom(true)

    // Text is flushed every 40 ms: one render per token would be far too many.
    let buffer = ''
    const thoughts = new Map<string, string>()
    let order = 0
    let timer: ReturnType<typeof setTimeout> | null = null
    const patch = (fn: (m: Message) => Message) =>
      setMessages((prev) => prev.map((m) => (m.id === id ? fn(m) : m)))
    const flush = () => {
      if (timer) clearTimeout(timer)
      timer = null
      if (!buffer && !thoughts.size) return
      const text = buffer
      const thought = new Map(thoughts)
      buffer = ''
      thoughts.clear()
      patch((m) => ({
        ...m,
        content: m.content + text,
        steps: thought.size
          ? m.steps?.map((s) => (thought.has(s.id) ? { ...s, thinking: (s.thinking ?? '') + thought.get(s.id) } : s))
          : m.steps,
      }))
    }
    const finish = (extra: Partial<Message>) => {
      flush()
      patch((m) => ({ ...m, ...extra, streaming: false }))
      setStreaming(false)
      setStatus('')
      stopRef.current = null
      onTurnDone?.()
    }

    const abort = streamInteract(text, toHistory(previous), {
      onDelta: (delta) => {
        setStatus('')
        buffer += delta
        timer ??= setTimeout(flush, 40)
      },
      onStatus: setStatus,
      onStep: (step) => {
        flush()
        if (step.kind === 'thinking') setStatus('') // the last tool is done
        const at = order++
        patch((m) => {
          const steps = m.steps ?? []
          return {
            ...m,
            steps: step.state === 'running'
              ? [...steps, { ...step, from: at }]
              : steps.map((s) => (s.id === step.id ? { ...s, ...step, to: at } : s)),
          }
        })
      },
      onThinking: (stepId, text) => {
        thoughts.set(stepId, (thoughts.get(stepId) ?? '') + text)
        timer ??= setTimeout(flush, 40)
      },
      onDone: (r) => finish({
        interactionId: r.interactionId, memorySources: r.memorySources,
        toolsUsed: r.tools, agents: r.agents, totalMs: r.totalMs,
      }),
      onError: (error) => finish({ error }),
    })
    stopRef.current = () => { abort(); finish({ stopped: true }) }
  }, [onTurnDone])

  const send = useCallback((text = input) => {
    const clean = text.trim()
    if (!clean || streaming) return
    setInput('')
    ask(clean, messages)
  }, [input, streaming, messages, ask])

  const retry = useCallback(() => {
    const question = messages[messages.length - 2]
    if (streaming || question?.role !== 'user') return
    ask(question.content, messages.slice(0, -2))
  }, [messages, streaming, ask])

  const rate = useCallback(async (msg: Message, rating: 1 | -1) => {
    if (!msg.interactionId) return
    const next = msg.rating === rating ? null : rating
    const show = (value: 1 | -1 | null) =>
      setMessages((prev) => prev.map((m) => (m.id === msg.id ? { ...m, rating: value } : m)))
    show(next)
    try { await rateInteraction(msg.interactionId, next); onTurnDone?.() } catch { show(msg.rating ?? null) }
  }, [onTurnDone])

  const clear = () => {
    if (!confirmClear) { setConfirmClear(true); return }
    setConfirmClear(false)
    setMessages([])
  }

  const toggleSide = () => setSide((v) => {
    localStorage.setItem(SIDE_KEY, v ? 'closed' : 'open')
    return !v
  })

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() }
    if (e.key === 'Escape' && streaming) stopRef.current?.()
  }

  const lastDone = [...messages].reverse().find((m) => m.role === 'assistant' && m.interactionId)

  return (
    <div className="chat">
      <div className="chat-main">
        <div
          className="chat-list"
          ref={listRef}
          onScroll={(e) => {
            const el = e.currentTarget
            setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 60)
          }}
        >
          {messages.length === 0 ? (
            <div className="chat-welcome">
              <h2>Di cosa parliamo?</h2>
              <p>ECHO ricorda le conversazioni e le usa per le risposte successive.</p>
              <div className="chat-suggestions">
                {SUGGESTIONS.map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}
              </div>
            </div>
          ) : messages.map((msg, i) => (
            <ChatMessage
              key={msg.id}
              msg={msg}
              status={msg.streaming ? status : ''}
              onRate={rate}
              onRetry={i === messages.length - 1 && !streaming ? retry : undefined}
            />
          ))}
        </div>

        {!atBottom && (
          <button className="chat-jump" onClick={() => setAtBottom(true)} aria-label="Vai all’ultimo messaggio">
            <ArrowDown size={16} />
          </button>
        )}

        <div className="composer">
          <div className="composer-box">
            <textarea
              ref={inputRef}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Scrivi a ECHO"
              aria-label="Messaggio"
              rows={1}
            />
            {streaming ? (
              <button className="composer-send" onClick={() => stopRef.current?.()} aria-label="Ferma la risposta" title="Ferma (Esc)">
                <Square size={14} fill="currentColor" />
              </button>
            ) : (
              <button className="composer-send" onClick={() => send()} disabled={!input.trim()} aria-label="Invia" title="Invia (Invio)">
                <ArrowUp size={17} />
              </button>
            )}
          </div>
          <div className="composer-foot">
            <span className="composer-keys">Invio per spedire, Maiusc+Invio per andare a capo</span>
            {messages.length > 0 && !streaming && (
              <button className="btn btn--quiet" onClick={clear} title="Toglie i messaggi da questa pagina. I ricordi di ECHO restano.">
                <Trash2 size={13} aria-hidden /> {confirmClear ? 'Conferma: svuota' : 'Svuota la chat'}
              </button>
            )}
            <button className="btn btn--quiet chat-side-toggle" onClick={toggleSide} aria-pressed={side}>
              <PanelRight size={13} aria-hidden /> {side ? 'Nascondi dettagli' : 'Mostra dettagli'}
            </button>
          </div>
        </div>
      </div>

      {side && <ChatSide state={state} last={lastDone} />}
    </div>
  )
}

interface MessageProps {
  msg: Message
  status: string
  onRate: (msg: Message, rating: 1 | -1) => void
  onRetry?: () => void
}

const ChatMessage = memo(function ChatMessage({ msg, status, onRate, onRetry }: MessageProps) {
  const [copied, setCopied] = useState(false)

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(msg.content)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch { /* clipboard blocked by the browser */ }
  }

  if (msg.role === 'user') {
    return <div className="msg msg--user"><div className="msg-body">{msg.content}</div></div>
  }

  return (
    <article className="msg msg--echo" aria-busy={msg.streaming}>
      <div className="msg-by"><EchoMark size={16} />ECHO{msg.at && <time dateTime={msg.at}>{fmtWhen(msg.at)}</time>}</div>
      {msg.steps && <TurnSteps steps={msg.steps} live={Boolean(msg.streaming)} answered={!msg.streaming && Boolean(msg.content)} totalMs={msg.totalMs} />}
      {msg.content && (
        <div className={`msg-body chat-bubble md${msg.streaming ? ' streaming-cursor' : ''}`}>
          <MarkdownContent content={msg.content} />
        </div>
      )}
      {msg.streaming && (status || !msg.content) && (
        <div className="msg-status" role="status">{status || 'Sto pensando…'}</div>
      )}
      {msg.error && <div className="msg-error" role="alert">Risposta non riuscita. {msg.error}</div>}
      {msg.stopped && <div className="msg-note">Risposta fermata. ECHO non la conserva in memoria.</div>}
      {!msg.streaming && (
        <div className="msg-actions">
          {msg.content && (
            <button className="icon-btn" onClick={copy} aria-label="Copia la risposta" title="Copia">
              {copied ? <Check size={14} /> : <Copy size={14} />}
            </button>
          )}
          {msg.interactionId && (
            <>
              <button className="icon-btn" onClick={() => onRate(msg, 1)} aria-pressed={msg.rating === 1} aria-label="Risposta utile" title="Utile"><ThumbsUp size={14} /></button>
              <button className="icon-btn" onClick={() => onRate(msg, -1)} aria-pressed={msg.rating === -1} aria-label="Risposta non utile" title="Non utile"><ThumbsDown size={14} /></button>
            </>
          )}
          {onRetry && (
            <button className="icon-btn" onClick={onRetry} aria-label="Rifai la domanda" title="Rifai la domanda"><RotateCcw size={14} /></button>
          )}
          <span className="msg-meta">
            {[msg.totalMs != null && fmtMs(msg.totalMs), ...sourcesOf(msg)].filter(Boolean).join(' · ')}
          </span>
        </div>
      )}
    </article>
  )
})

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

function sourcesOf(msg: Message): string[] {
  const s = msg.memorySources
  const memories = s ? s.episodic + s.semantic + (s.associative ?? 0) : 0
  return [
    s?.memkernel ? plural(s.memkernel, 'fatto ricordato', 'fatti ricordati') : '',
    memories ? plural(memories, 'ricordo', 'ricordi') : '',
    s?.wiki ? plural(s.wiki, 'pagina wiki', 'pagine wiki') : '',
    msg.toolsUsed?.length ? plural(msg.toolsUsed.length, 'strumento', 'strumenti') : '',
  ]
}

/** The tools of an answer, each once, with how many times and for how long. */
function toolsOf(msg: Message): { name: string; times: number; ms: number }[] {
  const used = new Map<string, { times: number; ms: number }>()
  for (const s of msg.steps ?? []) {
    if (s.kind !== 'tool') continue
    const seen = used.get(s.name) ?? { times: 0, ms: 0 }
    used.set(s.name, { times: seen.times + 1, ms: seen.ms + (s.ms ?? 0) })
  }
  for (const name of msg.toolsUsed ?? []) if (!used.has(name)) used.set(name, { times: 1, ms: 0 })
  return [...used].map(([name, v]) => ({ name, ...v }))
}

function ChatSide({ state, last }: { state: StateResponse | null; last?: Message }) {
  const meta = state?.meta_state
  const s = last?.memorySources
  const tools = last ? toolsOf(last) : []
  const recalled = [
    ['Fatti', s?.memkernel], ['Episodi', s?.episodic], ['Conoscenze', s?.semantic],
    ['Collegamenti', s?.associative], ['Pagine wiki', s?.wiki],
  ].filter(([, n]) => n) as [string, number][]
  return (
    <aside className="chat-side" aria-label="Dettagli">
      <h3>Ultima risposta</h3>
      {!last ? <p className="text-muted">Qui vedi tempi, ricordi, agenti e strumenti usati per rispondere.</p> : (
        <>
          <div className="big-time">{fmtMs(last.totalMs)}</div>
          {last.steps && (
            <>
              <div style={{ display: 'flex', marginTop: 8 }}><TimeRibbon steps={last.steps} totalMs={last.totalMs} /></div>
              <ul className="time-split">
                {timeSpent(last.steps, last.totalMs).map((p) => (
                  <li key={p.kind}><i style={{ background: WORK[p.kind].color }} /><span>{WORK[p.kind].label}</span><span>{fmtMs(p.ms)}</span></li>
                ))}
              </ul>
            </>
          )}

          <h3>Dalla memoria</h3>
          {recalled.length === 0 ? <p className="text-muted">Nessun ricordo utile per questa domanda.</p> : (
            <dl className="facts facts--list">
              {recalled.map(([label, n]) => <div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}
            </dl>
          )}

          {last.agents && last.agents.length > 0 && (
            <>
              <h3>Agenti consultati</h3>
              <p className="text-secondary">{last.agents.map((a) => AGENT_LABELS[a] ?? a).join(', ')}</p>
            </>
          )}

          {tools.length > 0 && (
            <>
              <h3>Strumenti</h3>
              <ul className="tool-list">
                {tools.map((t) => {
                  const view = describeTool(t.name)
                  return (
                    <li key={t.name} title={t.name}>
                      <b><view.icon size={15} aria-hidden /></b>
                      <div>{view.label}{t.times > 1 && ` ×${t.times}`}<small>{view.source}</small></div>
                      {t.ms > 0 && <span>{fmtMs(t.ms)}</span>}
                    </li>
                  )
                })}
              </ul>
            </>
          )}
        </>
      )}
      <h3>Stato di ECHO</h3>
      {!meta ? <p className="text-muted">In attesa del backend.</p> : (
        <>
          <div className="mood"><strong>{moodOf(meta.emotional_valence)}</strong></div>
          {Object.keys(DRIVE_COLORS).map((k) => (
            <Meter key={k} label={DRIVE_LABELS[k]} value={meta.drives[k as 'coherence']} color={DRIVE_COLORS[k]} hint={DRIVE_HINTS[k]} />
          ))}
        </>
      )}
    </aside>
  )
}
