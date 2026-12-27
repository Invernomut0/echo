import type React from 'react'
import { useState } from 'react'
import { Download } from 'lucide-react'
import { fetchKernel, installKernel, type KernelState } from '../api'
import { usePolled } from '../hooks'
import { fmtNumber, fmtPercent } from '../lib/format'
import { SERIES } from '../lib/theme'
import { EmptyState, KpiTile, Meter, Notice } from './ui'

const FROM: Record<string, string> = { U: 'Detto da te', A: 'Detto da ECHO', T: 'Da uno strumento' }
const TIERS: Record<string, string> = { core: 'Fondamentale', durable: 'Duraturo', event: 'Episodio', buffer: 'Provvisorio' }
const FILTERS = [['', 'Tutti'], ['U', 'Detti da te'], ['A', 'Detti da ECHO'], ['T', 'Dagli strumenti']]

const gb = (bytes: number) => (bytes / 1e9).toFixed(2).replace('.', ',')

export default function Facts() {
  const [fast, setFast] = useState(true)
  const { data, error, refresh } = usePolled(fetchKernel, fast ? 2000 : 10_000)
  const settling = data?.status === 'downloading' || data?.status === 'starting'
  if (data && fast !== settling) setFast(settling)

  if (!data) {
    return <div className="page">{error
      ? <Notice tone="critical" action={<button className="btn" onClick={refresh}>Riprova</button>}>I fatti non sono disponibili: il backend non risponde.</Notice>
      : <div className="loading">Carico…</div>}</div>
  }
  return <div className="page">{data.status === 'ready' ? <Ready state={data} /> : <NotReady state={data} onChange={refresh} />}</div>
}

function NotReady({ state, onChange }: { state: KernelState; onChange: () => void }) {
  const [failed, setFailed] = useState(false)
  const install = async () => {
    try { await installKernel(); setFailed(false) } catch { setFailed(true) }
    onChange()
  }

  switch (state.status) {
    case 'missing_models':
      return (
        <>
          {(state.error || failed) && <Notice tone="critical">{state.error ?? 'Il download non è partito: riprova.'}</Notice>}
          <EmptyState
            title="Mancano i modelli di ricerca"
            action={<button className="btn btn--primary" onClick={install}><Download size={15} aria-hidden /> Scarica i modelli (1,3 GB)</button>}
          >
            MemKernel usa due piccoli modelli che girano su questo computer e occupano circa 1,7 GB di memoria.
            Si scaricano una volta sola da Hugging Face, in {state.models_dir}. Fino ad allora ECHO risponde con la sua memoria.
          </EmptyState>
        </>
      )
    case 'downloading':
      return (
        <EmptyState title="Scarico i modelli di ricerca">
          {state.download && state.download.total > 0 ? (
            <Meter
              label={state.download.file}
              value={state.download.done / state.download.total}
              text={`${gb(state.download.done)} di ${gb(state.download.total)} GB`}
              color={SERIES.first}
            />
          ) : 'Mi collego a Hugging Face…'}
        </EmptyState>
      )
    case 'starting':
      return <EmptyState title="MemKernel si sta avviando">Carico i modelli di ricerca. Intanto la chat funziona.</EmptyState>
    case 'unsupported':
      return <EmptyState title="MemKernel non è installato">Riavvia ECHO con ./start.sh, che lo installa. Serve un Mac con Apple Silicon e macOS 14 o successivo. Intanto ECHO risponde con la sua memoria.</EmptyState>
    case 'error':
      return <Notice tone="critical">MemKernel non si è avviato, quindi ECHO risponde con la sua memoria. {state.error}</Notice>
    default:
      return <EmptyState title="MemKernel è spento">Per accenderlo imposta MEMORY_BACKEND=memkernel nel file .env e riavvia ECHO.</EmptyState>
  }
}

function Ready({ state }: { state: KernelState }) {
  const [from, setFrom] = useState('')
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const shown = [...state.items].reverse()
    .filter((i) => (!from || i.src === from) && (!needle || i.text.toLowerCase().includes(needle)))

  return (
    <>
      {state.failing && (
        <Notice tone="warning">
          L’ultima lettura delle conversazioni non è riuscita, ECHO riprova da solo. {state.last_error}
        </Notice>
      )}
      <div className="kpi-row">
        <KpiTile label="Fatti in memoria" value={fmtNumber(state.items.length)} note="usati per rispondere" />
        <KpiTile label="Spazio usato" value={fmtPercent(state.pressure)} note={`di ${state.capacity_kb} KB, fissi`} hint="Quando si riempie, MemKernel fonde e scarta i fatti meno utili" />
        <KpiTile label="Scambi da leggere" value={fmtNumber(state.pending)} note={state.pending ? 'in lettura in background' : 'tutto letto'} />
        <KpiTile label="Scambi persi" value={fmtNumber(state.dropped)} note="da questo avvio" hint="Scambi che il modello non è riuscito a riassumere dopo più tentativi" />
      </div>

      <section className="card" style={{ '--span': 12 } as React.CSSProperties}>
        <header className="card-head"><div><h3>Che cosa sa ECHO</h3><p>{shown.length} di {state.items.length}, dal più recente</p></div></header>
        <div className="toolbar">
          <div className="segmented" role="group" aria-label="Origine">
            {FILTERS.map(([id, label]) => <button key={id} aria-pressed={from === id} onClick={() => setFrom(id)}>{label}</button>)}
          </div>
          <input className="search" type="search" placeholder="Cerca nei fatti" aria-label="Cerca nei fatti" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        {shown.length === 0 ? (
          <div className="card-empty">{state.items.length ? 'Nessun fatto corrisponde.' : 'I primi fatti compaiono poco dopo una conversazione.'}</div>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th scope="col">Fatto</th><th scope="col">Origine</th><th scope="col">Durata</th></tr></thead>
              <tbody>
                {shown.map((i, n) => (
                  <tr key={n}>
                    <td className="wrap">{i.text}</td>
                    <td className="nowrap">{FROM[i.src] ?? i.src}</td>
                    <td className="nowrap">{TIERS[i.tier] ?? i.tier}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}
