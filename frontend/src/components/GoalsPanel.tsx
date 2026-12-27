import { useEffect, useState } from 'react'
import type React from 'react'
import { Check, ChevronDown, Plus, RefreshCw, Target, Trash2 } from 'lucide-react'
import {
  type Goal,
  type GoalAction,
  type GoalsResponse,
  addGoalAction,
  createGoal,
  deleteGoal,
  fetchGoals,
  updateGoalAction,
  updateGoalStatus,
} from '../api'
import { fmtWhen } from '../lib/format'
import { Chip, EmptyState, Notice, PageHead } from './ui'

const STATUS: Record<Goal['status'], { label: string; color: string }> = {
  active: { label: 'Attivo', color: 'var(--accent)' },
  achieved: { label: 'Raggiunto', color: 'var(--good)' },
  abandoned: { label: 'Abbandonato', color: 'var(--text-muted)' },
}

const ACTION: Record<GoalAction['status'], { label: string; tone: string }> = {
  done: { label: 'Riuscita', tone: '#3fc454' },
  failed: { label: 'Senza esito', tone: 'var(--critical-text)' },
  pending: { label: 'In corso', tone: 'var(--warning)' },
}

const TAG_LABELS: Record<string, string> = { evolution: 'su di sé', curiosity: 'curiosità' }
const fmtDate = (iso: string) => new Date(iso).toLocaleDateString('it-IT', { day: 'numeric', month: 'short', year: 'numeric' })

/** How close the goal is, according to its own check. */
function GoalCheck({ goal }: { goal: Goal }) {
  const { questions, answers = {}, progress } = goal.metric
  if (questions) {
    return (
      <div className="goal-check">
        <progress max={questions.length} value={Object.keys(answers).length} aria-label="Domande con risposta" />
        <ol>
          {questions.map((q, i) => {
            const found = answers[String(i + 1)]
            return (
              <li key={q} className={found ? 'is-done' : ''}>
                {q}
                {found && (
                  <small title={found.quote}>
                    {found.answer} {/^https?:/.test(found.source) && <a href={found.source} target="_blank" rel="noreferrer">Fonte</a>}
                  </small>
                )}
              </li>
            )
          })}
        </ol>
      </div>
    )
  }
  if (!goal.metric.type) return goal.status === 'active' ? <div className="goal-check">Lo chiudi tu quando è raggiunto.</div> : null
  return (
    <div className="goal-check">
      {progress?.current != null && <progress max={progress.target} value={progress.current} aria-label="Avanzamento" />}
      <span>{progress?.note ?? 'In attesa della prima misura'}</span>
    </div>
  )
}

function ActionTimeline({ goal, onMarkDone }: { goal: Goal; onMarkDone: (goalId: string, actionId: string) => Promise<void> }) {
  const [busy, setBusy] = useState<string | null>(null)
  if (!goal.actions.length) return <p className="card-body">Ancora nessuna azione.</p>
  return (
    <ol className="timeline">
      {goal.actions.map((a) => (
        <li key={a.id} style={{ '--tone': ACTION[a.status]?.tone } as React.CSSProperties}>
          <div className="timeline-head">
            <strong>Passo {a.step}</strong>
            <span className="text-muted">{ACTION[a.status]?.label ?? a.status}</span>
            <time className="row-meta" dateTime={a.created_at}>{fmtWhen(a.created_at)}</time>
            {a.status === 'pending' && (
              <button
                className="btn btn--sm"
                disabled={busy === a.id}
                onClick={async () => { setBusy(a.id); await onMarkDone(goal.id, a.id); setBusy(null) }}
              >
                <Check size={13} aria-hidden />Fatta
              </button>
            )}
          </div>
          <p>{a.description}</p>
          {a.result && <p className="text-muted">{a.result}</p>}
        </li>
      ))}
    </ol>
  )
}

interface GoalHandlers {
  onUpdate: (id: string, data: Partial<{ status: Goal['status']; description: string }>) => Promise<void>
  onDelete: (id: string) => Promise<void>
  onAddAction: (id: string, description: string, result?: string) => Promise<void>
  onMarkActionDone: (goalId: string, actionId: string) => Promise<void>
}

function GoalCard({ goal, onUpdate, onDelete, onAddAction, onMarkActionDone }: { goal: Goal } & GoalHandlers) {
  const [open, setOpen] = useState(false)
  const [adding, setAdding] = useState(false)
  const [desc, setDesc] = useState('')
  const [result, setResult] = useState('')
  const [busy, setBusy] = useState(false)
  const status = STATUS[goal.status] ?? STATUS.abandoned
  const isActive = goal.status === 'active'

  const run = async (fn: () => Promise<void>) => { setBusy(true); try { await fn() } finally { setBusy(false) } }

  return (
    <section className="card goal">
      <header className="card-head">
        <div>
          <div className="chips goal-chips">
            <Chip color={status.color}>{status.label}</Chip>
            {goal.tags.filter((t) => !t.includes(':')).map((t) => <Chip key={t}>{TAG_LABELS[t] ?? t}</Chip>)}
          </div>
          <h3>{goal.title}</h3>
          {goal.description && <p className="goal-desc">{goal.description}</p>}
        </div>
        <button
          className="icon-btn icon-btn--danger"
          onClick={() => { if (window.confirm(`Eliminare l’obiettivo «${goal.title}»?`)) run(() => onDelete(goal.id)) }}
          aria-label={`Elimina ${goal.title}`}
          title="Elimina"
        >
          <Trash2 size={15} />
        </button>
      </header>

      <GoalCheck goal={goal} />
      {goal.outcome && <p className="card-body goal-outcome">Esito: {goal.outcome}</p>}

      {adding && (
        <form
          className="form goal-form"
          onSubmit={(e) => {
            e.preventDefault()
            run(async () => {
              await onAddAction(goal.id, desc.trim(), result.trim() || undefined)
              setDesc(''); setResult(''); setAdding(false); setOpen(true)
            })
          }}
        >
          <div className="form-row">
            <label className="field"><span>Che cosa va fatto</span><input className="input" value={desc} onChange={(e) => setDesc(e.target.value)} autoFocus /></label>
            <label className="field"><span>Risultato o note</span><input className="input" value={result} onChange={(e) => setResult(e.target.value)} placeholder="Facoltativo" /></label>
          </div>
          <div className="page-head-actions">
            <button className="btn btn--primary" disabled={!desc.trim() || busy}>Salva l’azione</button>
            <button type="button" className="btn btn--quiet" onClick={() => setAdding(false)}>Annulla</button>
          </div>
        </form>
      )}

      <footer className="card-foot">
        <button className="disclosure" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <ChevronDown size={15} aria-hidden />
          {goal.actions.length === 1 ? '1 azione' : `${goal.actions.length} azioni`}
        </button>
        <span className="row-meta">
          Creato il {fmtDate(goal.created_at)}{goal.achieved_at && ` · raggiunto il ${fmtDate(goal.achieved_at)}`}
        </span>
        {isActive && (
          <span className="page-head-actions goal-actions">
            {!adding && <button className="btn btn--sm" onClick={() => setAdding(true)}><Plus size={13} aria-hidden />Aggiungi azione</button>}
            {!goal.metric.type && <button className="btn btn--sm" disabled={busy} onClick={() => run(() => onUpdate(goal.id, { status: 'achieved' }))}><Check size={13} aria-hidden />Raggiunto</button>}
            <button className="btn btn--sm btn--quiet" disabled={busy} onClick={() => run(() => onUpdate(goal.id, { status: 'abandoned' }))}>Abbandona</button>
          </span>
        )}
      </footer>

      {open && <div className="goal-timeline"><ActionTimeline goal={goal} onMarkDone={onMarkActionDone} /></div>}
    </section>
  )
}

function NewGoalForm({ onSave, onCancel }: { onSave: (d: { title: string; description: string; priority: number }) => Promise<void>; onCancel: () => void }) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [priority, setPriority] = useState(0.5)
  const [busy, setBusy] = useState(false)

  return (
    <section className="card">
      <header className="card-head"><div><h3>Nuovo obiettivo</h3><p>ECHO lo affianca a quelli che si dà da solo</p></div></header>
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault()
          setBusy(true)
          try { await onSave({ title: title.trim(), description: description.trim(), priority }) } finally { setBusy(false) }
        }}
      >
        <label className="field"><span>Titolo</span><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus /></label>
        <label className="field"><span>Descrizione</span><textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Facoltativa" /></label>
        <label className="field">
          <span>Priorità: {Math.round(priority * 100)}%</span>
          <input type="range" min={0} max={1} step={0.05} value={priority} onChange={(e) => setPriority(Number(e.target.value))} />
        </label>
        <div className="page-head-actions">
          <button className="btn btn--primary" disabled={!title.trim() || busy}>Crea l’obiettivo</button>
          <button type="button" className="btn btn--quiet" onClick={onCancel}>Annulla</button>
        </div>
      </form>
    </section>
  )
}

export default function GoalsPanel({ active }: { active: boolean }) {
  const [data, setData] = useState<GoalsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [showForm, setShowForm] = useState(false)
  const [showHistory, setShowHistory] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      setData(await fetchGoals())
      setError(null)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (!active) return
    load()
    const id = setInterval(load, 10_000)
    return () => clearInterval(id)
  }, [active])

  const handlers: GoalHandlers = {
    onUpdate: async (id, patch) => { await updateGoalStatus(id, patch); await load() },
    onDelete: async (id) => { await deleteGoal(id); await load() },
    onAddAction: async (id, description, result) => { await addGoalAction(id, { description, result: result ?? '' }); await load() },
    onMarkActionDone: async (goalId, actionId) => { await updateGoalAction(goalId, actionId, { status: 'done' }); await load() },
  }

  const activeGoals = data?.active ?? []
  const history = data?.history ?? []
  const max = data?.max_active ?? 5
  const full = activeGoals.length >= max

  return (
    <div className="page">
      <PageHead title="Obiettivi attivi" sub={`${activeGoals.length} su ${max} possibili. ECHO li rivede a ogni ciclo di curiosità`}>
        <button className="icon-btn" onClick={load} disabled={loading} aria-label="Aggiorna" title="Aggiorna">
          <RefreshCw size={15} className={loading ? 'spin' : undefined} />
        </button>
        <button
          className="btn btn--primary"
          onClick={() => setShowForm((f) => !f)}
          disabled={full}
          title={full ? `Al massimo ${max} obiettivi attivi: chiudine uno prima` : undefined}
        >
          <Plus size={15} aria-hidden />Nuovo obiettivo
        </button>
      </PageHead>

      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>Gli obiettivi non si sono caricati. {error}</Notice>}

      <div className="stack">
        {showForm && <NewGoalForm onSave={async (d) => { await createGoal(d); setShowForm(false); await load() }} onCancel={() => setShowForm(false)} />}
        {data && activeGoals.length === 0 && !showForm ? (
          <section className="card">
            <EmptyState
              icon={<Target size={20} />}
              title="Nessun obiettivo attivo"
              action={<button className="btn" onClick={() => setShowForm(true)}><Plus size={15} aria-hidden />Nuovo obiettivo</button>}
            >
              Aggiungine uno tu, oppure aspetta: ECHO ne propone da solo quando trova qualcosa che vale la pena ottenere.
            </EmptyState>
          </section>
        ) : (
          activeGoals.map((g) => <GoalCard key={g.id} goal={g} {...handlers} />)
        )}
      </div>

      {history.length > 0 && (
        <>
          <button className="disclosure section-disclosure" aria-expanded={showHistory} onClick={() => setShowHistory((h) => !h)}>
            <ChevronDown size={15} aria-hidden />Conclusi ({history.length})
          </button>
          {showHistory && <div className="stack">{history.map((g) => <GoalCard key={g.id} goal={g} {...handlers} />)}</div>}
        </>
      )}
      {!data && !error && <div className="loading">Caricamento…</div>}
    </div>
  )
}
