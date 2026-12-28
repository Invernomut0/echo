import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchNews } from '../api'
import { usePoll } from '../hooks'

/** Sections whose news the backend counts. The chat counts its own replies. */
const SECTIONS = [
  'autonomy', 'evolution', 'goals', 'curiosity', 'tools', 'cron', 'gallery',
  'consolidation', 'calibration', 'growth', 'personality', 'wiki',
] as const
const KEY = 'echo.seen.v1'

type Seen = Record<string, string>

function stored(): Seen {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
      return Object.fromEntries(Object.entries(saved).filter(([, v]) => typeof v === 'string')) as Seen
    }
  } catch { /* corrupt: start over */ }
  return {}
}

function loadSeen(now: string): Seen {
  const saved = stored()
  // A section never opened starts from now, so the first visit is not a wall of badges.
  return Object.fromEntries(SECTIONS.map((s) => [s, saved[s] ?? now]))
}

/** Each section's later time, so another tab's more recent visits are kept. */
function merge(mine: Seen, theirs: Seen): Seen {
  const out = { ...mine }
  for (const [k, v] of Object.entries(theirs)) {
    if (k in out && Date.parse(v) > Date.parse(out[k])) out[k] = v
  }
  return out
}

/**
 * How many new things each sidebar section has since it was last opened.
 * The open page counts as seen, while it stays open and when it is left. Times are the server's,
 * like those of the rows they are compared with: the browser clock only measures the offset.
 */
export function useNews(page: string) {
  const [initial] = useState(() => loadSeen(new Date().toISOString()))
  const seen = useRef<Seen>(initial)
  const offset = useRef(0)
  const [counts, setCounts] = useState<Record<string, number>>({})
  const [chat, setChat] = useState(0)
  const pageRef = useRef(page)
  pageRef.current = page

  const markSeen = useCallback((section: string) => {
    if (!(section in seen.current)) return
    seen.current = merge({ ...seen.current, [section]: new Date(Date.now() + offset.current).toISOString() }, stored())
    try { localStorage.setItem(KEY, JSON.stringify(seen.current)) } catch { /* storage full */ }
    setCounts((c) => (c[section] ? { ...c, [section]: 0 } : c))
  }, [])

  const load = useCallback(async () => {
    seen.current = merge(seen.current, stored())
    markSeen(pageRef.current)
    try {
      const { now, counts: fresh } = await fetchNews(seen.current)
      const server = Date.parse(now)
      if (!Number.isNaN(server)) offset.current = server - Date.now()
      setCounts({ ...fresh, [pageRef.current]: 0 })
    } catch { /* keep the badges we have */ }
  }, [markSeen])
  usePoll(load, 20_000)

  useEffect(() => {
    markSeen(page)
    if (page === 'chat') setChat(0)
    return () => markSeen(page)
  }, [page, markSeen])

  /** A reply of ECHO's arrived: it is news only if the chat is not open. */
  const replied = useCallback(() => {
    if (pageRef.current !== 'chat') setChat((n) => n + 1)
  }, [])

  const all: Record<string, number> = { ...counts, chat }
  return { counts: all, replied }
}
