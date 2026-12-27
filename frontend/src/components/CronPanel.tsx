import { useEffect, useState } from 'react'
import type React from 'react'
import { CalendarClock, ChevronDown, Clock, Pause, Play, Plus, RefreshCw, Trash2 } from 'lucide-react'
import {
  type CronRun,
  type CronTask,
  type CronTaskCreate,
  type CronTaskTypeInfo,
  createCronTask,
  deleteCronTask,
  disableCronTask,
  enableCronTask,
  fetchCronRuns,
  fetchCronTaskTypes,
  fetchCronTasks,
  triggerCronTask,
} from '../api'
import { fmtMs, fmtNumber, fmtWhen } from '../lib/format'
import { Chip, EmptyState, KpiTile, Notice, PageHead } from './ui'

const TYPES: Record<string, { label: string; color: string }> = {
  reflection:          { label: 'Riflessione', color: '#9887ef' },
  consolidation_light: { label: 'Consolidamento leggero', color: '#338ced' },
  consolidation_deep:  { label: 'Consolidamento profondo', color: '#338ced' },
  curiosity_cycle:     { label: 'Ricerca autonoma', color: '#00a888' },
  llm_task:            { label: 'Compito al modello', color: '#d28e05' },
  memory_store:        { label: 'Salva un ricordo', color: '#e24d8b' },
  goal_reflect:        { label: 'Revisione degli obiettivi', color: '#e76624' },
  artwork:             { label: 'Opera per la galleria', color: '#9887ef' },
}
const typeOf = (t: string) => TYPES[t] ?? { label: t.replace(/_/g, ' '), color: '#a9a9b4' }

const RUN: Record<CronRun['status'], { label: string; tone: string }> = {
  running: { label: 'In corso', tone: 'var(--warning)' },
  success: { label: 'Riuscita', tone: '#3fc454' },
  error:   { label: 'Fallita', tone: 'var(--critical-text)' },
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** The schedule in words, for the patterns people use; the expression otherwise. */
function describeSchedule(type: CronTask['schedule_type'], schedule: string): string {
  if (type === 'interval') {
    const sec = parseInt(schedule, 10)
    if (isNaN(sec)) return schedule
    if (sec < 60) return `Ogni ${plural(sec, 'secondo', 'secondi')}`
    if (sec < 3600) return Math.round(sec / 60) === 1 ? 'Ogni minuto' : `Ogni ${Math.round(sec / 60)} minuti`
    if (sec < 86400) return Math.round(sec / 3600) === 1 ? 'Ogni ora' : `Ogni ${Math.round(sec / 3600)} ore`
    return Math.round(sec / 86400) === 1 ? 'Ogni giorno' : `Ogni ${Math.round(sec / 86400)} giorni`
  }
  const [min, hour, dom, mon, dow] = schedule.trim().split(/\s+/)
  const rest = [dom, mon, dow].every((f) => f === '*')
  if (rest && /^\d+$/.test(min) && /^\d+$/.test(hour)) return `Ogni giorno alle ${hour}:${min.padStart(2, '0')}`
  if (rest && min === '0' && /^\*\/\d+$/.test(hour ?? '')) return `Ogni ${hour.slice(2)} ore`
  if (rest && hour === '*' && /^\*\/\d+$/.test(min ?? '')) return `Ogni ${min.slice(2)} minuti`
  return schedule
}

function timeUntil(iso: string | null): string {
  if (!iso) return 'n.d.'
  const diff = new Date(iso).getTime() - Date.now()
  if (diff <= 0) return 'adesso'
  const m = Math.floor(diff / 60_000)
  if (m < 1) return 'tra meno di un minuto'
  if (m < 60) return `tra ${m} min`
  const h = Math.floor(m / 60)
  if (h < 48) return `tra ${h} h ${m % 60} min`
  return `tra ${Math.floor(h / 24)} giorni`
}

function RunHistory({ taskId }: { taskId: string }) {
  const [runs, setRuns] = useState<CronRun[] | null>(null)
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    fetchCronRuns(taskId, 15).then(setRuns).catch(() => setRuns([]))
  }, [taskId])

  if (!runs) return <p className="card-body">Caricamento…</p>
  if (!runs.length) return <p className="card-body">Non è ancora stata eseguita.</p>
  return (
    <ol className="timeline">
      {runs.map((run) => {
        const st = RUN[run.status] ?? { label: run.status, tone: 'var(--text-muted)' }
        return (
          <li key={run.id} style={{ '--tone': st.tone } as React.CSSProperties}>
            <div className="timeline-head">
              <span>{fmtWhen(run.started_at)}</span>
              <span className="text-muted">{st.label}{run.duration_ms != null && ` in ${fmtMs(run.duration_ms)}`}</span>
              {run.result != null && (
                <button className="disclosure row-meta" aria-expanded={open === run.id} onClick={() => setOpen(open === run.id ? null : run.id)}>
                  <ChevronDown size={14} aria-hidden />Risultato
                </button>
              )}
            </div>
            {open === run.id && (
              <pre className="pre">{typeof run.result === 'string' ? run.result : JSON.stringify(run.result, null, 2)}</pre>
            )}
          </li>
        )
      })}
    </ol>
  )
}

interface TaskHandlers {
  onToggle: (id: string, enabled: boolean) => Promise<void>
  onDelete: (id: string) => Promise<void>
  onTrigger: (id: string) => Promise<string>
}

function TaskCard({ task, onToggle, onDelete, onTrigger }: { task: CronTask } & TaskHandlers) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState<{ ok: boolean; text: string } | null>(null)
  const type = typeOf(task.task_type)

  const trigger = async () => {
    setBusy(true)
    setOutcome(null)
    try {
      setOutcome({ ok: true, text: `Eseguita. ${await onTrigger(task.id)}` })
    } catch (e) {
      setOutcome({ ok: false, text: `Non è andata: ${e instanceof Error ? e.message : String(e)}` })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className={`card cron-task${task.enabled ? '' : ' is-paused'}`}>
      <header className="card-head">
        <div>
          <div className="chips cron-chips">
            <Chip color={type.color}>{type.label}</Chip>
            <Chip title={task.schedule}><Clock size={12} aria-hidden />{describeSchedule(task.schedule_type, task.schedule)}</Chip>
            {!task.enabled && <Chip color="var(--warning)">Sospesa</Chip>}
          </div>
          <h3>{task.name}</h3>
          {task.description && <p className="cron-desc">{task.description}</p>}
        </div>
        <button
          className="icon-btn icon-btn--danger"
          disabled={busy}
          onClick={async () => { if (window.confirm(`Eliminare l’attività «${task.name}»?`)) await onDelete(task.id) }}
          aria-label={`Elimina ${task.name}`}
          title="Elimina"
        >
          <Trash2 size={15} />
        </button>
      </header>

      <dl className="cron-meta">
        <div><dt>Esecuzioni</dt><dd>{fmtNumber(task.run_count)}</dd></div>
        <div><dt>Ultima</dt><dd>{task.last_run_at ? fmtWhen(task.last_run_at) : 'mai'}</dd></div>
        <div>
          <dt>Prossima</dt>
          <dd title={task.next_run_at ? new Date(task.next_run_at).toLocaleString('it-IT') : undefined}>
            {task.enabled ? `${timeUntil(task.next_run_at)}${task.next_run_at ? ` · ${fmtWhen(task.next_run_at)}` : ''}` : 'sospesa'}
          </dd>
        </div>
      </dl>

      {outcome && <div className="cron-outcome"><Notice tone={outcome.ok ? 'good' : 'critical'}>{outcome.text}</Notice></div>}

      <footer className="card-foot">
        <button className="disclosure" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <ChevronDown size={15} aria-hidden />Dettagli ed esecuzioni
        </button>
        <span className="page-head-actions cron-actions">
          <button className="btn btn--sm" disabled={busy} onClick={trigger}>
            <Play size={13} aria-hidden />{busy ? 'In corso…' : 'Esegui ora'}
          </button>
          <button
            className="btn btn--sm btn--quiet"
            disabled={busy}
            onClick={async () => { setBusy(true); try { await onToggle(task.id, !task.enabled) } finally { setBusy(false) } }}
          >
            {task.enabled ? <><Pause size={13} aria-hidden />Sospendi</> : <><Play size={13} aria-hidden />Riattiva</>}
          </button>
        </span>
      </footer>

      {open && (
        <div className="cron-open">
          {Object.keys(task.task_config).length > 0 && (
            <>
              <h4 className="card-sub">Configurazione</h4>
              <pre className="pre">{JSON.stringify(task.task_config, null, 2)}</pre>
            </>
          )}
          <h4 className="card-sub">Ultime esecuzioni</h4>
          <RunHistory taskId={task.id} />
          <p className="row-meta cron-stamp">
            Creata {fmtWhen(task.created_at)} · modificata {fmtWhen(task.updated_at)} · <span title={task.id}>id {task.id.slice(0, 8)}</span>
          </p>
        </div>
      )}
    </section>
  )
}

const PRESETS = [
  { label: 'Ogni 5 minuti', value: '300', type: 'interval' as const },
  { label: 'Ogni 30 minuti', value: '1800', type: 'interval' as const },
  { label: 'Ogni ora', value: '3600', type: 'interval' as const },
  { label: 'Ogni 6 ore', value: '0 */6 * * *', type: 'cron' as const },
  { label: 'Ogni giorno alle 3', value: '0 3 * * *', type: 'cron' as const },
  { label: 'Personalizzata', value: '', type: 'interval' as const },
]
const CUSTOM = PRESETS[PRESETS.length - 1]

function NewTaskForm({ taskTypes, onSave, onCancel }: { taskTypes: CronTaskTypeInfo[]; onSave: (data: CronTaskCreate) => Promise<void>; onCancel: () => void }) {
  const firstType = taskTypes[0]
  const [name, setName] = useState('')
  const [description, setDesc] = useState('')
  const [taskType, setTaskType] = useState(firstType?.type ?? 'llm_task')
  const [preset, setPreset] = useState(PRESETS[2])
  const [custom, setCustom] = useState('')
  const [customType, setCustomType] = useState<'cron' | 'interval'>('interval')
  const [configText, setConfigText] = useState(() => JSON.stringify(firstType?.config_example ?? {}, null, 2))
  const [configError, setConfigError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const changeType = (t: string) => {
    setTaskType(t)
    const info = taskTypes.find((ti) => ti.type === t)
    if (info) { setConfigText(JSON.stringify(info.config_example, null, 2)); setConfigError(null) }
  }

  const schedule = preset === CUSTOM ? custom.trim() : preset.value
  const scheduleType = preset === CUSTOM ? customType : preset.type

  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    let config: Record<string, unknown>
    try {
      config = JSON.parse(configText)
    } catch (err) {
      setConfigError(err instanceof Error ? err.message : 'JSON non valido')
      return
    }
    setBusy(true)
    setSaveError(null)
    try {
      await onSave({ name: name.trim(), description: description.trim(), schedule_type: scheduleType, schedule, task_type: taskType, task_config: config, enabled: true })
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card">
      <header className="card-head"><div><h3>Nuova attività</h3><p>Parte da sola all’orario scelto, anche mentre non usi ECHO</p></div></header>
      <form className="form" onSubmit={save}>
        <div className="form-row">
          <label className="field"><span>Nome</span><input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus /></label>
          <label className="field"><span>Descrizione</span><input className="input" value={description} onChange={(e) => setDesc(e.target.value)} placeholder="Facoltativa" /></label>
        </div>
        <label className="field">
          <span>Che cosa fa</span>
          <select className="input" value={taskType} onChange={(e) => changeType(e.target.value)}>
            {taskTypes.map((t) => <option key={t.type} value={t.type}>{typeOf(t.type).label}</option>)}
          </select>
          <small>{taskTypes.find((t) => t.type === taskType)?.description}</small>
        </label>
        <div className="field">
          <span>Quando</span>
          <div className="chips" role="group" aria-label="Quando">
            {PRESETS.map((p) => (
              <button type="button" key={p.label} className="btn btn--sm" aria-pressed={preset === p} onClick={() => setPreset(p)}>{p.label}</button>
            ))}
          </div>
          {preset === CUSTOM && (
            <div className="input-row">
              <select className="input cron-unit" value={customType} onChange={(e) => setCustomType(e.target.value as 'cron' | 'interval')} aria-label="Tipo di orario">
                <option value="interval">Intervallo</option>
                <option value="cron">Espressione cron</option>
              </select>
              <input
                className="input input--code"
                value={custom}
                onChange={(e) => setCustom(e.target.value)}
                placeholder={customType === 'interval' ? 'Secondi, per esempio 3600' : 'Per esempio 0 */6 * * *'}
                aria-label="Orario"
              />
            </div>
          )}
          {schedule && <small>{describeSchedule(scheduleType, schedule)}</small>}
        </div>
        <label className="field">
          <span>Configurazione (JSON)</span>
          <textarea className="input input--code" rows={5} spellCheck={false} value={configText} onChange={(e) => { setConfigText(e.target.value); setConfigError(null) }} />
          {configError && <small className="text-critical">JSON non valido: {configError}</small>}
        </label>
        {saveError && <Notice tone="critical">L’attività non è stata creata. {saveError}</Notice>}
        <div className="page-head-actions">
          <button className="btn btn--primary" disabled={!name.trim() || !schedule || busy}>{busy ? 'Creazione…' : 'Crea l’attività'}</button>
          <button type="button" className="btn btn--quiet" onClick={onCancel}>Annulla</button>
        </div>
      </form>
    </section>
  )
}

const FILTERS = [['all', 'Tutte'], ['enabled', 'Attive'], ['disabled', 'Sospese']] as const

export default function CronPanel({ active }: { active: boolean }) {
  const [tasks, setTasks] = useState<CronTask[] | null>(null)
  const [taskTypes, setTaskTypes] = useState<CronTaskTypeInfo[]>([])
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [showForm, setShowForm] = useState(false)
  const [filter, setFilter] = useState<(typeof FILTERS)[number][0]>('all')

  const load = async () => {
    setLoading(true)
    try {
      const [t, tt] = await Promise.all([fetchCronTasks(), fetchCronTaskTypes()])
      setTasks(t)
      setTaskTypes(tt.task_types)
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

  const handlers: TaskHandlers = {
    onToggle: async (id, enable) => { await (enable ? enableCronTask(id) : disableCronTask(id)); await load() },
    onDelete: async (id) => { await deleteCronTask(id); await load() },
    onTrigger: async (id) => {
      const res = await triggerCronTask(id)
      await load()
      const r = res.result ?? res.status
      return typeof r === 'string' ? r : JSON.stringify(r)
    },
  }

  const all = tasks ?? []
  const enabled = all.filter((t) => t.enabled)
  const counts = { all: all.length, enabled: enabled.length, disabled: all.length - enabled.length }
  const shown = all.filter((t) => filter === 'all' || (filter === 'enabled') === t.enabled)
  const next = [...enabled].filter((t) => t.next_run_at).sort((a, b) => a.next_run_at!.localeCompare(b.next_run_at!))[0]

  return (
    <div className="page">
      <PageHead title="Attività" sub="ECHO le esegue da solo agli orari indicati">
        <button className="icon-btn" onClick={load} disabled={loading} aria-label="Aggiorna" title="Aggiorna">
          <RefreshCw size={15} className={loading ? 'spin' : undefined} />
        </button>
        <button className="btn btn--primary" onClick={() => setShowForm((f) => !f)}><Plus size={15} aria-hidden />Nuova attività</button>
      </PageHead>

      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>Le attività non si sono caricate. {error}</Notice>}

      {all.length > 0 && (
        <div className="kpi-row">
          <KpiTile label="Attività" value={fmtNumber(all.length)} note={`${counts.enabled} attive, ${counts.disabled} sospese`} />
          <KpiTile label="Esecuzioni" value={fmtNumber(all.reduce((s, t) => s + t.run_count, 0))} note="da quando esistono" />
          <KpiTile label="Prossima" value={next ? timeUntil(next.next_run_at).replace(/^tra /, '') : 'nessuna'} note={next ? next.name : 'nessuna attività attiva'} />
        </div>
      )}

      <div className="stack">
        {showForm && <NewTaskForm taskTypes={taskTypes} onSave={async (d) => { await createCronTask(d); setShowForm(false); await load() }} onCancel={() => setShowForm(false)} />}

        {all.length > 1 && (
          <div className="toolbar cron-toolbar">
            <div className="segmented" role="group" aria-label="Quali attività mostrare">
              {FILTERS.map(([k, label]) => <button key={k} aria-pressed={filter === k} onClick={() => setFilter(k)}>{label} {counts[k]}</button>)}
            </div>
          </div>
        )}

        {tasks && shown.length === 0 && !showForm && (
          <section className="card">
            {all.length === 0 ? (
              <EmptyState
                icon={<CalendarClock size={20} />}
                title="Nessuna attività pianificata"
                action={<button className="btn" onClick={() => setShowForm(true)}><Plus size={15} aria-hidden />Nuova attività</button>}
              >
                Un’attività ripete un compito da sola: una riflessione ogni notte, una ricerca ogni ora.
              </EmptyState>
            ) : <div className="card-empty">Nessuna attività con questo filtro.</div>}
          </section>
        )}

        {shown.map((t) => <TaskCard key={t.id} task={t} {...handlers} />)}
      </div>
      {!tasks && !error && <div className="loading">Caricamento…</div>}
    </div>
  )
}
