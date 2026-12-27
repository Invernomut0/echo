import { useState, useEffect, useCallback } from 'react'
import { RefreshCw, Sparkles } from 'lucide-react'
import { apiFetch } from '../api'
import MarkdownContent from './Markdown'
import { Notice, PageHead } from './ui'

const API = '/api/consolidation'

async function fetchEchoMd(): Promise<string> {
  const res = await apiFetch(`${API}/echo-md`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const data = await res.json()
  return data.content as string
}

async function triggerEchoMdReview(): Promise<{ updated: boolean; content: string }> {
  const res = await apiFetch(`${API}/echo-md/review`, { method: 'POST' })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.json()
}

// ── Component ─────────────────────────────────────────────────────────────────

/** Formatted or raw, the way a diary file is read. */
export function FileView({ content, raw }: { content: string; raw: boolean }) {
  return (
    <section className="card">
      {raw
        ? <pre className="pre pre--file">{content}</pre>
        : <div className="chat-bubble md prose"><MarkdownContent content={content} /></div>}
    </section>
  )
}

export function RawToggle({ raw, onChange }: { raw: boolean; onChange: (raw: boolean) => void }) {
  return (
    <div className="segmented" role="group" aria-label="Come mostrare il file">
      <button aria-pressed={!raw} onClick={() => onChange(false)}>Formattato</button>
      <button aria-pressed={raw} onClick={() => onChange(true)}>Testo</button>
    </div>
  )
}

export default function EchoMdPanel() {
  const [content, setContent] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [reviewing, setReviewing] = useState(false)
  const [readAt, setReadAt] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [raw, setRaw] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setContent(await fetchEchoMd())
      setReadAt(new Date().toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' }))
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const review = async () => {
    setReviewing(true)
    setError(null)
    setFlash(null)
    try {
      const result = await triggerEchoMdReview()
      setContent(result.content)
      setReadAt(new Date().toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' }))
      setFlash(result.updated ? 'ECHO ha aggiornato il file.' : 'Nessuna modifica: ECHO si riconosce nel testo attuale.')
    } catch (e) {
      setError(String(e))
    } finally {
      setReviewing(false)
    }
  }

  return (
    <div className="page">
      <PageHead title="echo.md" sub="ECHO lo rivede a ogni ciclo profondo">
        {readAt && <span className="text-muted">Letto alle {readAt}</span>}
        <RawToggle raw={raw} onChange={setRaw} />
        <button className="icon-btn" onClick={load} disabled={loading} aria-label="Rileggi il file" title="Rileggi">
          <RefreshCw size={15} className={loading ? 'spin' : undefined} />
        </button>
        <button className="btn btn--primary" onClick={review} disabled={reviewing || loading} title="Chiedi a ECHO di rivederlo adesso">
          <Sparkles size={15} aria-hidden />{reviewing ? 'ECHO ci sta riflettendo…' : 'Rivedi ora'}
        </button>
      </PageHead>
      {flash && <Notice tone="good">{flash}</Notice>}
      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>Il file non si è caricato. {error}</Notice>}
      {content != null ? <FileView content={content} raw={raw} /> : !error && <div className="loading">Caricamento…</div>}
    </div>
  )
}
