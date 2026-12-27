import { useEffect, useRef, useState } from 'react'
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

// ── Colour helpers ─────────────────────────────────────────────────────────────

const STATUS_COLOR: Record<string, string> = {
  active: '#338ced',
  achieved: '#00a888',
  abandoned: '#8c8c97',
}

const ACTION_COLOR: Record<string, string> = {
  done: '#00a888',
  failed: '#eb6263',
  pending: '#d28e05',
}

const STATUS_LABEL: Record<string, string> = {
  active: 'Attivo', achieved: 'Raggiunto', abandoned: 'Abbandonato',
  done: 'Riuscita', failed: 'Senza esito', pending: 'In corso',
}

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

// ── Action timeline ────────────────────────────────────────────────────────────

function ActionTimeline({
  actions,
  goalId,
  onMarkDone,
}: {
  actions: GoalAction[]
  goalId: string
  onMarkDone: (goalId: string, actionId: string) => Promise<void>
}) {
  const [busy, setBusy] = useState<string | null>(null)
  if (!actions.length) return <div style={{ color: '#8c8c97', fontSize: '12px', padding: '8px 0' }}>Ancora nessuna azione.</div>
  return (
    <div style={{ borderLeft: '2px solid #2e2e36', paddingLeft: '12px', marginTop: '8px' }}>
      {actions.map((a) => (
        <div key={a.id} style={{ marginBottom: '10px', position: 'relative' }}>
          <div style={{
            position: 'absolute', left: '-17px', top: '4px',
            width: '10px', height: '10px', borderRadius: '50%',
            background: ACTION_COLOR[a.status] ?? '#a9a9b4',
            border: '2px solid #1a1a1e',
          }} />
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', marginBottom: '2px' }}>
            <span style={{
              fontSize: '11px', fontWeight: 700, color: '#8c8c97',
              background: '#2e2e36', borderRadius: '4px', padding: '1px 5px',
            }}>#{a.step}</span>
            <span style={{
              fontSize: '11px', fontWeight: 600,
              color: ACTION_COLOR[a.status] ?? '#a9a9b4',
              textTransform: 'uppercase', letterSpacing: '.04em',
            }}>{STATUS_LABEL[a.status] ?? a.status}</span>
            <span style={{ fontSize: '11px', color: '#8c8c97', marginLeft: 'auto' }}>
              {new Date(a.created_at).toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' })}
            </span>
            {a.status === 'pending' && (
              <button
                disabled={busy === a.id}
                onClick={async () => { setBusy(a.id); await onMarkDone(goalId, a.id); setBusy(null) }}
                title="Segna come fatta"
                style={{
                  fontSize: '11px', padding: '1px 8px', borderRadius: '4px', cursor: 'pointer',
                  background: '#052e16', color: '#00a888', border: '1px solid #00a888',
                  marginLeft: '4px',
                }}
              >Fatta</button>
            )}
          </div>
          <div style={{ fontSize: '12px', color: '#ececf1' }}>{a.description}</div>
          {a.result && <div style={{ fontSize: '11px', color: '#a9a9b4', marginTop: '2px', fontStyle: 'italic' }}>{a.result}</div>}
        </div>
      ))}
    </div>
  )
}

// ── Goal card ──────────────────────────────────────────────────────────────────

function GoalCard({
  goal,
  onUpdate,
  onDelete,
  onAddAction,
  onMarkActionDone,
}: {
  goal: Goal
  onUpdate: (id: string, data: Partial<{ status: Goal['status']; description: string }>) => Promise<void>
  onDelete: (id: string) => Promise<void>
  onAddAction: (id: string, description: string, result?: string) => Promise<void>
  onMarkActionDone: (goalId: string, actionId: string) => Promise<void>
}) {
  const [expanded, setExpanded] = useState(false)
  const [addingAction, setAddingAction] = useState(false)
  const [actionDesc, setActionDesc] = useState('')
  const [actionResult, setActionResult] = useState('')
  const [busy, setBusy] = useState(false)

  const statusColor = STATUS_COLOR[goal.status] ?? '#a9a9b4'
  const isActive = goal.status === 'active'

  return (
    <div style={{
      background: '#1a1a1e',
      border: `1px solid ${statusColor}33`,
      borderLeft: `3px solid ${statusColor}`,
      borderRadius: '8px',
      padding: '14px 16px',
      marginBottom: '10px',
    }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '8px' }}>
        <div style={{ flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '4px' }}>
            <span style={{
              fontSize: '11px', fontWeight: 700, color: statusColor,
              textTransform: 'uppercase', letterSpacing: '.06em',
              background: `${statusColor}22`, borderRadius: '4px', padding: '1px 6px',
            }}>{STATUS_LABEL[goal.status] ?? goal.status}</span>
            {goal.tags.filter(t => !t.includes(':')).map(t => (
              <span key={t} style={{
                fontSize: '11px', color: '#8c8c97',
                background: '#2e2e36', borderRadius: '4px', padding: '1px 5px',
              }}>{t === 'evolution' ? 'su di sé' : t === 'curiosity' ? 'curiosità' : t}</span>
            ))}
          </div>
          <div style={{ fontSize: '14px', fontWeight: 600, color: '#ececf1', marginBottom: '4px' }}>{goal.title}</div>
          {goal.description && <div style={{ fontSize: '12px', color: '#a9a9b4', marginBottom: '8px' }}>{goal.description}</div>}
          <GoalCheck goal={goal} />
          {goal.outcome && <div style={{ fontSize: '12px', color: '#a9a9b4', marginTop: '6px' }}>Esito: {goal.outcome}</div>}
        </div>
        {/* Expand toggle */}
        <button
          onClick={() => setExpanded(e => !e)}
          style={{ background: 'none', border: 'none', color: '#8c8c97', cursor: 'pointer', padding: '4px', fontSize: '14px' }}
          title={expanded ? 'Chiudi' : 'Mostra le azioni'}
        >
          {expanded ? '▲' : '▼'} {goal.actions.length}
        </button>
      </div>

      {/* Action buttons */}
      {isActive && (
        <div style={{ display: 'flex', gap: '8px', marginTop: '10px', flexWrap: 'wrap' }}>
          <button
            disabled={busy}
            onClick={async () => { setBusy(true); await onUpdate(goal.id, { status: 'abandoned' }); setBusy(false) }}
            style={{
              fontSize: '11px', padding: '3px 10px', borderRadius: '5px', cursor: 'pointer',
              background: '#2e2e36', color: '#a9a9b4', border: '1px solid #3a3a44',
            }}
          >Abbandona</button>
          {!goal.metric.type && (
            <button
              disabled={busy}
              onClick={async () => { setBusy(true); await onUpdate(goal.id, { status: 'achieved' }); setBusy(false) }}
              style={{
                fontSize: '11px', padding: '3px 10px', borderRadius: '5px', cursor: 'pointer',
                background: '#1a1a1e', color: '#00a888', border: '1px solid #00a888',
              }}
            >Raggiunto</button>
          )}
          <button
            onClick={() => setAddingAction(a => !a)}
            style={{
              fontSize: '11px', padding: '3px 10px', borderRadius: '5px', cursor: 'pointer',
              background: '#1a1a1e', color: '#338ced', border: '1px solid #338ced',
            }}
          >Aggiungi azione</button>
        </div>
      )}

      {/* Manual action form */}
      {addingAction && (
        <div style={{ marginTop: '10px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
          <input
            value={actionDesc}
            onChange={e => setActionDesc(e.target.value)}
            placeholder="Che cosa va fatto…"
            style={{
              background: '#2e2e36', border: '1px solid #3a3a44', borderRadius: '5px',
              color: '#ececf1', padding: '5px 8px', fontSize: '12px',
            }}
          />
          <input
            value={actionResult}
            onChange={e => setActionResult(e.target.value)}
            placeholder="Risultato o note (facoltativo)…"
            style={{
              background: '#2e2e36', border: '1px solid #3a3a44', borderRadius: '5px',
              color: '#ececf1', padding: '5px 8px', fontSize: '12px',
            }}
          />
          <div style={{ display: 'flex', gap: '6px' }}>
            <button
              disabled={!actionDesc.trim() || busy}
              onClick={async () => {
                setBusy(true)
                await onAddAction(goal.id, actionDesc.trim(), actionResult.trim() || undefined)
                setActionDesc('')
                setActionResult('')
                setAddingAction(false)
                setBusy(false)
              }}
              style={{
                fontSize: '11px', padding: '3px 10px', borderRadius: '5px', cursor: 'pointer',
                background: '#06b6d422', color: '#338ced', border: '1px solid #338ced',
              }}
            >Salva</button>
            <button
              onClick={() => setAddingAction(false)}
              style={{
                fontSize: '11px', padding: '3px 10px', borderRadius: '5px', cursor: 'pointer',
                background: '#2e2e36', color: '#8c8c97', border: '1px solid #3a3a44',
              }}
            >Annulla</button>
          </div>
        </div>
      )}

      {/* Actions timeline */}
      {expanded && (
        <div style={{ marginTop: '12px' }}>
          <ActionTimeline actions={goal.actions} goalId={goal.id} onMarkDone={onMarkActionDone} />
        </div>
      )}

      {/* Footer */}
      <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: '8px', fontSize: '11px', color: '#8c8c97' }}>
        <span>Creato {new Date(goal.created_at).toLocaleDateString('it-IT')}</span>
        {goal.achieved_at && <span>Raggiunto {new Date(goal.achieved_at).toLocaleDateString('it-IT')}</span>}
        <button
          onClick={async () => { if (window.confirm('Eliminare questo obiettivo?')) await onDelete(goal.id) }}
          style={{ background: 'none', border: 'none', color: '#8c8c97', cursor: 'pointer', padding: 0, fontSize: '11px' }}
        >🗑</button>
      </div>
    </div>
  )
}

// ── New goal form ──────────────────────────────────────────────────────────────

function NewGoalForm({ onSave, onCancel }: { onSave: (d: { title: string; description: string; priority: number }) => Promise<void>; onCancel: () => void }) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [priority, setPriority] = useState(0.5)
  const [busy, setBusy] = useState(false)

  return (
    <div style={{
      background: '#1a1a1e', border: '1px solid #06b6d444', borderRadius: '8px',
      padding: '14px', marginBottom: '12px',
    }}>
      <div style={{ fontSize: '12px', fontWeight: 700, color: '#338ced', marginBottom: '10px', textTransform: 'uppercase', letterSpacing: '.06em' }}>Nuovo obiettivo</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
        <input
          value={title}
          onChange={e => setTitle(e.target.value)}
          placeholder="Titolo…"
          style={{
            background: '#2e2e36', border: '1px solid #3a3a44', borderRadius: '5px',
            color: '#ececf1', padding: '6px 10px', fontSize: '13px',
          }}
        />
        <textarea
          value={description}
          onChange={e => setDescription(e.target.value)}
          placeholder="Descrizione (facoltativa)…"
          rows={2}
          style={{
            background: '#2e2e36', border: '1px solid #3a3a44', borderRadius: '5px',
            color: '#ececf1', padding: '6px 10px', fontSize: '12px', resize: 'vertical',
          }}
        />
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', fontSize: '12px', color: '#a9a9b4' }}>
          <span>Priorità</span>
          <input
            type="range" min={0} max={1} step={0.05} value={priority}
            onChange={e => setPriority(Number(e.target.value))}
            style={{ flex: 1 }}
          />
          <span style={{ color: '#338ced', fontWeight: 600, minWidth: '32px' }}>{Math.round(priority * 100)}%</span>
        </div>
        <div style={{ display: 'flex', gap: '8px' }}>
          <button
            disabled={!title.trim() || busy}
            onClick={async () => {
              setBusy(true)
              await onSave({ title: title.trim(), description: description.trim(), priority })
              setBusy(false)
            }}
            style={{
              fontSize: '12px', padding: '5px 14px', borderRadius: '5px', cursor: 'pointer',
              background: '#06b6d422', color: '#338ced', border: '1px solid #338ced',
              opacity: !title.trim() || busy ? 0.5 : 1,
            }}
          >Crea</button>
          <button
            onClick={onCancel}
            style={{
              fontSize: '12px', padding: '5px 14px', borderRadius: '5px', cursor: 'pointer',
              background: '#2e2e36', color: '#8c8c97', border: '1px solid #3a3a44',
            }}
          >Annulla</button>
        </div>
      </div>
    </div>
  )
}

// ── Main panel ─────────────────────────────────────────────────────────────────

export default function GoalsPanel({ active }: { active: boolean }) {
  const [data, setData] = useState<GoalsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [showNewForm, setShowNewForm] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const load = async () => {
    try {
      setLoading(true)
      const d = await fetchGoals()
      setData(d)
      setError(null)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }

  // Auto-refresh every 10 s while tab is active
  useEffect(() => {
    if (!active) { intervalRef.current && clearInterval(intervalRef.current); return }
    load()
    intervalRef.current = setInterval(load, 10_000)
    return () => { intervalRef.current && clearInterval(intervalRef.current) }
  }, [active])

  const refresh = async () => { await load() }

  const handleCreate = async (d: { title: string; description: string; priority: number }) => {
    await createGoal(d)
    setShowNewForm(false)
    await refresh()
  }

  const handleUpdate = async (id: string, patch: Partial<{ status: Goal['status']; description: string }>) => {
    await updateGoalStatus(id, patch)
    await refresh()
  }

  const handleDelete = async (id: string) => {
    await deleteGoal(id)
    await refresh()
  }

  const handleAddAction = async (id: string, description: string, result?: string) => {
    await addGoalAction(id, { description, result: result ?? '' })
    await refresh()
  }

  const handleMarkActionDone = async (goalId: string, actionId: string) => {
    await updateGoalAction(goalId, actionId, { status: 'done' })
    await refresh()
  }

  const activeGoals = data?.active ?? []
  const historyGoals = data?.history ?? []
  const maxActive = data?.max_active ?? 5

  return (
    <div style={{ height: '100%', overflow: 'auto', padding: '20px', fontFamily: 'inherit' }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginBottom: '18px' }}>
        <div>
          <div style={{ fontSize: '16px', fontWeight: 700, color: '#ececf1' }}>Obiettivi attivi</div>
          <div style={{ fontSize: '11px', color: '#8c8c97' }}>ECHO li rivede a ogni ciclo di curiosità</div>
        </div>
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: '10px' }}>
          <span style={{
            fontSize: '12px', fontWeight: 700, color: '#338ced',
            background: '#06b6d422', borderRadius: '6px', padding: '3px 10px',
            border: '1px solid #06b6d444',
          }}>
            {activeGoals.length}/{maxActive} attivi
          </span>
          <button
            onClick={refresh}
            disabled={loading}
            style={{
              background: '#2e2e36', border: '1px solid #3a3a44', borderRadius: '6px',
              color: '#8c8c97', cursor: 'pointer', padding: '4px 10px', fontSize: '12px',
            }}
          >Aggiorna</button>
          {activeGoals.length < maxActive && (
            <button
              onClick={() => setShowNewForm(f => !f)}
              style={{
                background: '#06b6d422', border: '1px solid #338ced', borderRadius: '6px',
                color: '#338ced', cursor: 'pointer', padding: '4px 12px', fontSize: '12px', fontWeight: 600,
              }}
            >Nuovo obiettivo</button>
          )}
        </div>
      </div>

      {error && (
        <div style={{ background: '#450a0a', border: '1px solid #eb6263', borderRadius: '6px', padding: '10px', color: '#eb6263', marginBottom: '12px', fontSize: '12px' }}>
          {error}
        </div>
      )}

      {showNewForm && (
        <NewGoalForm
          onSave={handleCreate}
          onCancel={() => setShowNewForm(false)}
        />
      )}

      {/* Active goals */}
      {activeGoals.length === 0 && !loading ? (
        <div style={{
          textAlign: 'center', color: '#8c8c97', padding: '40px 20px',
          border: '1px dashed #2e2e36', borderRadius: '8px', marginBottom: '16px',
        }}>
          <div style={{ fontSize: '32px', marginBottom: '8px' }}>◎</div>
          <div style={{ fontSize: '13px' }}>Nessun obiettivo attivo. Usa <strong style={{ color: '#338ced' }}>Nuovo obiettivo</strong> per aggiungerne uno,<br />oppure aspetta: ECHO ne propone da solo.</div>
        </div>
      ) : (
        activeGoals.map(g => (
          <GoalCard
            key={g.id}
            goal={g}
            onUpdate={handleUpdate}
            onDelete={handleDelete}
            onAddAction={handleAddAction}
            onMarkActionDone={handleMarkActionDone}
          />
        ))
      )}

      {/* History section */}
      {historyGoals.length > 0 && (
        <div style={{ marginTop: '20px' }}>
          <button
            onClick={() => setShowHistory(h => !h)}
            style={{
              background: 'none', border: 'none', cursor: 'pointer',
              color: '#8c8c97', fontSize: '12px', fontWeight: 600,
              textTransform: 'uppercase', letterSpacing: '.06em', padding: '0 0 8px',
              display: 'flex', alignItems: 'center', gap: '6px',
            }}
          >
            {showHistory ? '▲' : '▶'} Conclusi ({historyGoals.length})
          </button>
          {showHistory && historyGoals.map(g => (
            <GoalCard
              key={g.id}
              goal={g}
              onUpdate={handleUpdate}
              onDelete={handleDelete}
              onAddAction={handleAddAction}
              onMarkActionDone={handleMarkActionDone}
            />
          ))}
        </div>
      )}
    </div>
  )
}
