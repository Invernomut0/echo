import { useCallback, useEffect, useRef, useState } from 'react'
import { Download, Palette, Sparkles, Trash2, X } from 'lucide-react'
import { createArtwork, deleteArtwork, fetchGallery, type Artwork, type ArtworkKind, type GalleryState } from '../api'
import { fmtWhen } from '../lib/format'
import MarkdownContent from './Markdown'
import { Chip, EmptyState, Notice, PageHead } from './ui'
import '../css/gallery.css'

const KINDS: Record<ArtworkKind, { label: string; plural: string; color: string; placeholder: string }> = {
  self_portrait: { label: 'Autoritratto', plural: 'Autoritratti', color: '#9887ef', placeholder: 'Facoltativo: per esempio «come ti senti dopo oggi»' },
  idea: { label: 'Idea', plural: 'Idee', color: '#00a888', placeholder: 'L’idea da rendere visibile: «la memoria», «il dubbio»…' },
  painting: { label: 'Dipinto', plural: 'Dipinti', color: '#e76624', placeholder: 'Facoltativo: un soggetto o uno stile, oppure lascia scegliere a ECHO' },
}
const ORIGIN: Record<Artwork['origin'], string> = { chat: 'Disegnata in chat', studio: 'Chiesta dallo studio', cron: 'Da un’attività pianificata', heartbeat: 'Scelta da ECHO nel battito interiore' }

const src = (svg: string) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`

function download(a: Artwork) {
  const link = document.createElement('a')
  link.href = src(a.svg)
  link.download = `${a.title.replace(/[^\p{L}\p{N} _-]+/gu, '').trim() || 'opera'}.svg`
  link.click()
}

function Studio({ running, onStart }: { running: GalleryState['running']; onStart: (kind: ArtworkKind, theme: string) => Promise<void> }) {
  const [kind, setKind] = useState<ArtworkKind>('self_portrait')
  const [theme, setTheme] = useState('')
  const [busy, setBusy] = useState(false)

  return (
    <section className="card studio">
      <header className="card-head">
        <div>
          <h3>Studio</h3>
          <p>ECHO disegna con il modello che usa in chat, scrivendo l’immagine in SVG</p>
        </div>
        {running && <span className="status"><span className="dot dot--live" aria-hidden />Sta disegnando {KINDS[running.kind].label.toLowerCase()}…</span>}
      </header>
      <form
        className="studio-form"
        onSubmit={async (e) => {
          e.preventDefault()
          setBusy(true)
          try { await onStart(kind, theme.trim()); setTheme('') } finally { setBusy(false) }
        }}
      >
        <div className="segmented" role="group" aria-label="Che cosa disegnare">
          {(Object.keys(KINDS) as ArtworkKind[]).map((k) => (
            <button type="button" key={k} aria-pressed={kind === k} onClick={() => setKind(k)}>{KINDS[k].label}</button>
          ))}
        </div>
        <input className="input" value={theme} onChange={(e) => setTheme(e.target.value)} placeholder={KINDS[kind].placeholder} aria-label="Tema" maxLength={500} />
        <button className="btn btn--primary" disabled={busy || Boolean(running) || (kind === 'idea' && !theme.trim())}>
          <Sparkles size={15} aria-hidden />Chiedi a ECHO di disegnare
        </button>
      </form>
    </section>
  )
}

function Detail({ artwork, onClose, onDelete }: { artwork: Artwork; onClose: () => void; onDelete: (a: Artwork) => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  const kind = KINDS[artwork.kind] ?? KINDS.painting

  return (
    <dialog ref={ref} className="artwork-dialog" onClose={onClose} onClick={(e) => { if (e.target === ref.current) onClose() }} aria-label={artwork.title}>
      <div className="artwork-canvas"><img src={src(artwork.svg)} alt={artwork.title} /></div>
      <aside className="artwork-side">
        <header>
          <Chip color={kind.color}>{kind.label}</Chip>
          <button className="icon-btn" onClick={onClose} aria-label="Chiudi"><X size={16} /></button>
        </header>
        <h2>{artwork.title}</h2>
        <p className="artwork-when">{fmtWhen(artwork.created_at)} · {ORIGIN[artwork.origin] ?? artwork.origin}</p>
        <div className="artwork-text chat-bubble md"><MarkdownContent content={artwork.explanation} /></div>
        <dl className="kv">
          {artwork.theme && <div><dt>Tema</dt><dd>{artwork.theme}</dd></div>}
          {artwork.mood && <div><dt>Stato mentre disegnava</dt><dd>{artwork.mood}</dd></div>}
          {artwork.model && <div><dt>Modello</dt><dd>{artwork.model}</dd></div>}
        </dl>
        <footer className="card-foot">
          <button className="btn" onClick={() => download(artwork)}><Download size={15} aria-hidden />Scarica SVG</button>
          <button className="btn btn--quiet btn--danger" onClick={() => onDelete(artwork)}><Trash2 size={15} aria-hidden />Elimina</button>
        </footer>
      </aside>
    </dialog>
  )
}

const FILTERS: [ArtworkKind | '', string][] = [['', 'Tutte'], ['self_portrait', 'Autoritratti'], ['idea', 'Idee'], ['painting', 'Dipinti']]

export default function GalleryPanel() {
  const [filter, setFilter] = useState<ArtworkKind | ''>('')
  const [data, setData] = useState<GalleryState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [open, setOpen] = useState<Artwork | null>(null)
  const wasRunning = useRef(false)

  const load = useCallback(async () => {
    try {
      const d = await fetchGallery(filter || undefined)
      setData(d)
      setError(null)
      if (wasRunning.current && !d.running && !d.error && d.items[0]) setNotice(`ECHO ha finito «${d.items[0].title}».`)
      wasRunning.current = Boolean(d.running)
    } catch (e) {
      setError(String(e))
    }
  }, [filter])

  useEffect(() => {
    load()
    const id = setInterval(load, data?.running ? 3000 : 15_000)
    return () => clearInterval(id)
  }, [load, data?.running])

  const start = async (kind: ArtworkKind, theme: string) => {
    setNotice(null)
    try {
      await createArtwork(kind, theme)
      wasRunning.current = true
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const remove = async (a: Artwork) => {
    if (!window.confirm(`Eliminare «${a.title}» dalla galleria?`)) return
    await deleteArtwork(a.id)
    setOpen(null)
    await load()
  }

  const items = data?.items ?? []

  return (
    <div className="page">
      <PageHead title="Le opere di ECHO" sub="Autoritratti, idee e dipinti, ognuno con il titolo e la spiegazione che gli ha dato ECHO" />
      {notice && <Notice tone="good">{notice}</Notice>}
      {data?.error && <Notice tone="critical">L’ultima opera non è riuscita: {data.error}</Notice>}
      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>La galleria non si è caricata. {error}</Notice>}

      <Studio running={data?.running ?? null} onStart={start} />

      <div className="toolbar gallery-toolbar">
        <div className="segmented" role="group" aria-label="Quali opere mostrare">
          {FILTERS.map(([k, label]) => <button key={k} aria-pressed={filter === k} onClick={() => setFilter(k)}>{label}</button>)}
        </div>
        {data && <span className="text-muted">{data.total === 1 ? 'Un’opera' : `${data.total} opere`}</span>}
      </div>

      {data && items.length === 0 && !data.running ? (
        <section className="card">
          <EmptyState icon={<Palette size={20} />} title={filter ? 'Nessuna opera di questo tipo' : 'La galleria è vuota'}>
            Chiedi a ECHO un autoritratto dallo studio qui sopra, oppure chiedigli in chat di disegnarti qualcosa: le opere finiscono qui.
          </EmptyState>
        </section>
      ) : (
        <ul className="gallery">
          {data?.running && (!filter || filter === data.running.kind) && (
            <li className="artwork artwork--wip" aria-busy>
              <div className="artwork-frame"><Palette size={28} aria-hidden /></div>
              <div className="artwork-caption"><strong>In lavorazione</strong><small>{data.running.theme || KINDS[data.running.kind].label}</small></div>
            </li>
          )}
          {items.map((a) => (
            <li key={a.id} className="artwork">
              <button onClick={() => setOpen(a)} aria-label={`Apri «${a.title}»`}>
                <div className="artwork-frame"><img src={src(a.svg)} alt="" loading="lazy" /></div>
                <div className="artwork-caption">
                  <strong>{a.title}</strong>
                  <small><i style={{ background: (KINDS[a.kind] ?? KINDS.painting).color }} />{(KINDS[a.kind] ?? KINDS.painting).label} · {fmtWhen(a.created_at)}</small>
                </div>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!data && !error && <div className="loading">Caricamento…</div>}
      {open && <Detail artwork={open} onClose={() => setOpen(null)} onDelete={remove} />}
    </div>
  )
}
