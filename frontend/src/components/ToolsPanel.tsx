import { useCallback, useEffect, useState } from 'react'
import { ChevronDown, Pencil, Play, Plus, Trash2, Wrench } from 'lucide-react'
import {
  createPythonTool, deletePythonTool, fetchPythonTools, runPythonTool, updatePythonTool,
  type PythonTool, type PythonToolRun, type PythonToolsState,
} from '../api'
import { fmtWhen } from '../lib/format'
import { Card, Chip, EmptyState, Notice, PageHead } from './ui'
import '../css/tools.css'

const TEMPLATE = `def run(text: str) -> dict:
    """Conta parole e caratteri di un testo."""
    return {"words": len(text.split()), "chars": len(text)}
`
const TEMPLATE_PARAMS = JSON.stringify(
  { type: 'object', properties: { text: { type: 'string', description: 'Il testo da analizzare' } }, required: ['text'] },
  null, 2,
)

const EXAMPLE: Record<string, unknown> = { string: '', number: 0, integer: 0, boolean: false, array: [], object: {} }

/** Arguments to start from, one per parameter: its default, or an empty value of its type. */
function exampleArgs(tool: PythonTool): string {
  const args = Object.fromEntries(
    Object.entries(tool.parameters.properties ?? {}).map(([k, p]) => [k, p?.default ?? EXAMPLE[p?.type ?? 'string'] ?? null]),
  )
  return JSON.stringify(args, null, 2)
}

function parseJson(text: string, what: string): Record<string, unknown> {
  let value: unknown
  try { value = JSON.parse(text || '{}') } catch { throw new Error(`${what}: JSON non valido`) }
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error(`${what}: deve essere un oggetto JSON`)
  return value as Record<string, unknown>
}

function Switch({ checked, label, disabled, onChange }: { checked: boolean; label: string; disabled?: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="switch" title={checked ? 'Attivo: ECHO può usarlo' : 'Disattivato: ECHO non può usarlo'}>
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} aria-label={label} onChange={(e) => onChange(e.target.checked)} />
      <span aria-hidden />
    </label>
  )
}

function Editor({ tool, onSave, onCancel }: { tool: PythonTool | null; onSave: (t: PythonTool) => void; onCancel: () => void }) {
  const [name, setName] = useState(tool?.name ?? '')
  const [description, setDescription] = useState(tool?.description ?? '')
  const [params, setParams] = useState(tool ? JSON.stringify(tool.parameters, null, 2) : TEMPLATE_PARAMS)
  const [code, setCode] = useState(tool?.code ?? TEMPLATE)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  return (
    <Card title={tool ? `Modifica ${tool.name}` : 'Nuovo tool'} sub="Il codice deve definire una funzione run(**argomenti) che restituisce un valore JSON" className="tools-editor">
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault()
          setBusy(true)
          setError(null)
          try {
            const draft = { description, code, parameters: parseJson(params, 'Parametri') }
            onSave(tool ? await updatePythonTool(tool.name, draft) : await createPythonTool({ ...draft, name: name.trim() }))
          } catch (err) {
            setError(err instanceof Error ? err.message : String(err))
          } finally {
            setBusy(false)
          }
        }}
      >
        <div className="form-row">
          <label className="field">
            <span>Nome</span>
            <input className="input input--code" value={name} onChange={(e) => setName(e.target.value)} disabled={Boolean(tool)} required pattern="[a-z][a-z0-9_]{1,47}" placeholder="conta_parole" />
            <small>Minuscole, cifre e _ : ECHO lo chiama pytool__{name || 'nome'}</small>
          </label>
          <label className="field">
            <span>Descrizione</span>
            <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} required maxLength={2000} placeholder="Che cosa fa e quando usarlo" />
          </label>
        </div>
        <label className="field">
          <span>Parametri (JSON Schema)</span>
          <textarea className="input input--code" rows={6} value={params} onChange={(e) => setParams(e.target.value)} spellCheck={false} />
        </label>
        <label className="field">
          <span>Codice Python</span>
          <textarea className="input input--code tools-code" rows={14} value={code} onChange={(e) => setCode(e.target.value)} spellCheck={false} required />
        </label>
        {error && <Notice tone="critical">{error}</Notice>}
        <footer className="card-foot">
          <button type="button" className="btn btn--quiet" onClick={onCancel}>Annulla</button>
          <button className="btn btn--primary" disabled={busy}>{tool ? 'Salva' : 'Crea tool'}</button>
        </footer>
      </form>
    </Card>
  )
}

function RunBox({ tool, onDone }: { tool: PythonTool; onDone: () => void }) {
  const [args, setArgs] = useState(() => exampleArgs(tool))
  const [out, setOut] = useState<PythonToolRun | null>(null)
  const [busy, setBusy] = useState(false)

  const run = async () => {
    setBusy(true)
    try {
      setOut(await runPythonTool(tool.name, parseJson(args, 'Argomenti')))
      onDone()
    } catch (err) {
      setOut({ ok: false, error: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="tools-run">
      <label className="field">
        <span>Prova con questi argomenti</span>
        <textarea className="input input--code" rows={3} value={args} onChange={(e) => setArgs(e.target.value)} spellCheck={false} />
      </label>
      <div>
        <button className="btn" onClick={run} disabled={busy || !tool.enabled} title={tool.enabled ? undefined : 'Attivalo per provarlo'}>
          <Play size={14} aria-hidden />{busy ? 'In esecuzione…' : 'Esegui'}
        </button>
      </div>
      {out && (
        <div className="tools-out">
          <p className={out.ok ? 'text-good' : 'text-critical'}>
            {out.ok ? 'Riuscito' : `Errore: ${out.error}`}{out.duration_ms != null && ` · ${out.duration_ms} ms`}
          </p>
          {out.ok && <pre className="pre">{JSON.stringify(out.result, null, 2)}</pre>}
          {out.traceback && <pre className="pre">{out.traceback}</pre>}
          {out.stdout && <><small>Output</small><pre className="pre">{out.stdout}</pre></>}
          {out.stderr && <><small>Errori</small><pre className="pre">{out.stderr}</pre></>}
        </div>
      )}
    </div>
  )
}

function ToolRow({ tool, open, editing, onOpen, onToggle, onEdit, onDelete, onRan }: {
  tool: PythonTool
  open: boolean
  /** An editor is open: another one would throw its changes away. */
  editing: boolean
  onOpen: () => void
  onToggle: (v: boolean) => Promise<void>
  onEdit: () => void
  onDelete: () => void
  onRan: () => void
}) {
  const [toggling, setToggling] = useState(false)
  const params = Object.entries(tool.parameters.properties ?? {})

  return (
    <li className={tool.enabled ? undefined : 'tools-off'}>
      <div className="row">
        <button className="row-toggle row-main" aria-expanded={open} onClick={onOpen}>
          <ChevronDown size={14} aria-hidden className="tools-chev" />
          <span>
            <code>{tool.name}</code>
            <small>{tool.description}</small>
          </span>
        </button>
        <span className="row-meta tools-meta">
          <Chip color={tool.origin === 'chat' ? '#9887ef' : '#00a888'}>{tool.origin === 'chat' ? 'Scritto da ECHO' : 'Scritto da te'}</Chip>
          {tool.last_ok != null && (
            <Chip color={tool.last_ok ? '#0aac23' : '#e5484d'} title={tool.last_error || undefined}>
              {tool.last_ok ? 'Ultima esecuzione riuscita' : 'Ultima esecuzione fallita'}
            </Chip>
          )}
          <span>{tool.run_count === 1 ? '1 esecuzione' : `${tool.run_count} esecuzioni`}</span>
        </span>
        <Switch
          checked={tool.enabled}
          disabled={toggling}
          label={`${tool.enabled ? 'Disattiva' : 'Attiva'} ${tool.name}`}
          onChange={async (v) => { setToggling(true); try { await onToggle(v) } finally { setToggling(false) } }}
        />
      </div>
      {open && (
        <div className="row-open tools-detail">
          <dl className="kv">
            <div><dt>Nome per il modello</dt><dd><code>{tool.call_as}</code></dd></div>
            <div><dt>Creato</dt><dd>{fmtWhen(tool.created_at)}</dd></div>
            <div><dt>Modificato</dt><dd>{fmtWhen(tool.updated_at)}</dd></div>
            {tool.last_run_at && <div><dt>Ultima esecuzione</dt><dd>{fmtWhen(tool.last_run_at)} · {tool.last_duration_ms} ms</dd></div>}
            {tool.last_error && <div><dt>Ultimo errore</dt><dd>{tool.last_error}</dd></div>}
            <div>
              <dt>Parametri</dt>
              <dd>{params.length ? params.map(([k, p]) => `${k}: ${p?.type ?? 'any'}`).join(', ') : 'nessuno'}</dd>
            </div>
          </dl>
          <pre className="pre tools-code">{tool.code}</pre>
          <RunBox tool={tool} onDone={onRan} />
          <footer className="card-foot">
            <button className="btn" onClick={onEdit} disabled={editing}><Pencil size={14} aria-hidden />Modifica</button>
            <button className="btn btn--quiet btn--danger" onClick={onDelete}><Trash2 size={14} aria-hidden />Elimina</button>
          </footer>
        </div>
      )}
    </li>
  )
}

export default function ToolsPanel() {
  const [data, setData] = useState<PythonToolsState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  // undefined: no editor; null: a new tool
  const [editing, setEditing] = useState<PythonTool | null | undefined>(undefined)

  const load = useCallback(async () => {
    try {
      setData(await fetchPythonTools())
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    load()
    const id = setInterval(load, 15_000)
    return () => clearInterval(id)
  }, [load])

  const toggle = async (tool: PythonTool, enabled: boolean) => {
    try {
      await updatePythonTool(tool.name, { enabled })
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
    await load()
  }

  const remove = async (tool: PythonTool) => {
    if (!window.confirm(`Eliminare il tool «${tool.name}»? ECHO non potrà più usarlo.`)) return
    try {
      await deletePythonTool(tool.name)
      setOpen(null)
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const items = data?.items ?? []

  return (
    <div className="page">
      <PageHead
        title="Tool Python"
        sub="Strumenti che ECHO si scrive da solo, o che scrivi tu. Girano in un processo separato, senza le chiavi di ECHO e con un tempo massimo. Solo quelli attivi sono disponibili a ECHO."
      >
        <button className="btn btn--primary" onClick={() => setEditing(null)} disabled={editing !== undefined}>
          <Plus size={15} aria-hidden />Nuovo tool
        </button>
      </PageHead>
      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>{error}</Notice>}
      {data && !data.auto_enable && (
        <Notice tone="info">I tool che ECHO si scrive partono disattivati: attivali tu dopo aver letto il codice (PYTOOLS_AUTO_ENABLE=false).</Notice>
      )}

      {editing !== undefined && (
        <Editor
          key={editing?.name ?? 'new'}
          tool={editing}
          onCancel={() => setEditing(undefined)}
          onSave={async (t) => { setEditing(undefined); setOpen(t.name); await load() }}
        />
      )}

      {data && items.length === 0 ? (
        <section className="card">
          <EmptyState icon={<Wrench size={20} />} title="Nessun tool, per ora">
            Chiedi a ECHO in chat di scriversi uno strumento («scriviti un tool che converte le valute»), oppure creane uno tu con «Nuovo tool».
          </EmptyState>
        </section>
      ) : data && (
        <Card title={`${data.enabled} attivi su ${data.total}`} sub="Apri un tool per vederne il codice e provarlo">
          <ul className="rows">
            {items.map((t) => (
              <ToolRow
                key={t.name}
                tool={t}
                open={open === t.name}
                editing={editing !== undefined}
                onOpen={() => setOpen(open === t.name ? null : t.name)}
                onToggle={(v) => toggle(t, v)}
                onEdit={() => setEditing(t)}
                onDelete={() => remove(t)}
                onRan={load}
              />
            ))}
          </ul>
        </Card>
      )}
      {!data && !error && <div className="loading">Caricamento…</div>}
    </div>
  )
}
