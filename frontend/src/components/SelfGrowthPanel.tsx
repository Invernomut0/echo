import { useState, useEffect, useCallback } from 'react'
import { ChevronDown, RefreshCw } from 'lucide-react'
import { apiFetch } from '../api'
import { FileView, RawToggle } from './EchoMdPanel'
import MarkdownContent from './Markdown'
import { Card, Notice, PageHead } from './ui'

const API = '/api/consolidation'

async function fetchSelfGrowth(): Promise<string> {
  const res = await apiFetch(`${API}/self-growth`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const data = await res.json()
  return data.content as string
}

interface NoteItem { name: string; date: string; title: string }

async function fetchNotesList(): Promise<NoteItem[]> {
  const res = await apiFetch(`${API}/notes`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const data = await res.json()
  return data.notes as NoteItem[]
}

async function fetchNote(name: string): Promise<string> {
  const res = await apiFetch(`${API}/notes/${encodeURIComponent(name)}`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const data = await res.json()
  return data.content as string
}

export default function SelfGrowthPanel() {
  const [content, setContent] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [readAt, setReadAt] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [raw, setRaw] = useState(false)

  const [notes, setNotes] = useState<NoteItem[]>([])
  const [open, setOpen] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [noteError, setNoteError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setContent(await fetchSelfGrowth())
      setReadAt(new Date().toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' }))
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
    fetchNotesList().then(setNotes).catch(() => { /* the notes are optional */ })
  }, [])

  useEffect(() => { load() }, [load])

  const toggleNote = async (name: string) => {
    setNote(null)
    setNoteError(null)
    if (open === name) { setOpen(null); return }
    setOpen(name)
    try { setNote(await fetchNote(name)) } catch (e) { setNoteError(String(e)) }
  }

  return (
    <div className="page">
      <PageHead title="self_growth.md" sub="Il diario che ECHO aggiorna da solo">
        {readAt && <span className="text-muted">Letto alle {readAt}</span>}
        <RawToggle raw={raw} onChange={setRaw} />
        <button className="icon-btn" onClick={load} disabled={loading} aria-label="Rileggi il file" title="Rileggi">
          <RefreshCw size={15} className={loading ? 'spin' : undefined} />
        </button>
      </PageHead>
      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>Il file non si è caricato. {error}</Notice>}
      {content != null ? <FileView content={content} raw={raw} /> : !error && <div className="loading">Caricamento…</div>}

      <Card title="Note sulle modifiche" sub={notes.length ? `${notes.length} note, dalla più recente` : 'Le scrive ECHO quando cambia qualcosa in sé stesso'}>
        {notes.length === 0 ? (
          <div className="card-empty">Ancora nessuna nota.</div>
        ) : (
          <ul className="rows">
            {notes.map((n) => (
              <li key={n.name}>
                <button className="row" aria-expanded={open === n.name} onClick={() => toggleNote(n.name)}>
                  <span className="row-meta">{n.date}</span>
                  <span className="row-main">{n.title}</span>
                  <ChevronDown size={15} className="chev" aria-hidden />
                </button>
                {open === n.name && (
                  <div className="row-open">
                    {noteError ? <span className="text-critical">La nota non si è caricata. {noteError}</span>
                      : note == null ? 'Caricamento…'
                      : <div className="chat-bubble md prose"><MarkdownContent content={note} /></div>}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  )
}
