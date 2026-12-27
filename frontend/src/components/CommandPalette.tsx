import type React from 'react'
import { useEffect, useRef, useState } from 'react'
import type { Page } from '../pages'

interface Props {
  pages: Page[]
  onPick: (id: string) => void
  onClose: () => void
}

/** Jump to any page by name (Ctrl/Cmd+K). */
export default function CommandPalette({ pages, onPick, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const q = query.trim().toLowerCase()
  const found = pages.filter((p) => `${p.label} ${p.about}`.toLowerCase().includes(q))

  useEffect(() => { ref.current?.showModal() }, [])

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setIndex((i) => Math.min(i + 1, found.length - 1)) }
    if (e.key === 'ArrowUp') { e.preventDefault(); setIndex((i) => Math.max(i - 1, 0)) }
    if (e.key === 'Enter' && found[index]) { e.preventDefault(); onPick(found[index].id) }
  }

  return (
    <dialog ref={ref} className="palette" onClose={onClose} onClick={(e) => { if (e.target === ref.current) onClose() }} aria-label="Vai a una pagina">
      <input
        autoFocus
        value={query}
        onChange={(e) => { setQuery(e.target.value); setIndex(0) }}
        onKeyDown={onKeyDown}
        placeholder="Vai a…"
        aria-label="Cerca una pagina"
      />
      <ul role="listbox">
        {found.map((p, i) => (
          <li key={p.id} role="option" aria-selected={i === index} onMouseEnter={() => setIndex(i)} onClick={() => onPick(p.id)}>
            <p.icon size={16} aria-hidden /><span>{p.label}</span><small>{p.about}</small>
          </li>
        ))}
        {found.length === 0 && <li className="palette-none">Nessuna pagina con questo nome</li>}
      </ul>
    </dialog>
  )
}
