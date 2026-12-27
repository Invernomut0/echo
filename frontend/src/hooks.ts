import { useEffect, useRef, useState, useCallback } from 'react'
import {
  fetchState, fetchHistory, fetchGraph, fetchMemories, fetchDreams, fetchHeartbeat,
  fetchVectorStatus, fetchSemanticMemories, fetchPipelineTrace, fetchChunks, fetchMetrics, fetchLLMHealth,
  getCuriosityProfile, getCuriosityFindings,
  type StateResponse, type HistoryPoint, type GraphResponse, type MemoryItem, type MetricsResponse, type LLMHealth,
  type DreamEntry, type HeartbeatStatus, type VectorStoreStatus, type PipelineTrace,
  type ChunksResponse, type InterestProfile, type StimulusItem,
} from './api'

// Polling interval for live data
const POLL_MS = 3000

/** Run *fn* now and every *ms* while the page is visible and *enabled* is true. */
export function usePoll(fn: () => void, ms: number, enabled = true) {
  useEffect(() => {
    if (!enabled) return
    const tick = () => { if (!document.hidden) fn() }
    fn()
    const id = setInterval(tick, ms)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [fn, ms, enabled])
}

/** KPIs of the last *days*; keeps the old numbers on screen while reloading. */
export function useMetrics(days: number) {
  const [metrics, setMetrics] = useState<MetricsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const latest = useRef(days)
  latest.current = days

  const refresh = useCallback(async () => {
    try {
      const m = await fetchMetrics(days)
      if (latest.current !== days) return // the period changed meanwhile
      setMetrics(m)
      setError(null)
    } catch (e) {
      if (latest.current === days) setError(String(e))
    }
  }, [days])

  usePoll(refresh, 10_000)
  return { metrics, error, refresh }
}

/** Whether the model answers. Checked rarely: each check is a real request. */
export function useLLMHealth() {
  const [health, setHealth] = useState<LLMHealth | null>(null)
  const [checking, setChecking] = useState(false)

  const refresh = useCallback(async () => {
    setChecking(true)
    try { setHealth(await fetchLLMHealth()) } catch { setHealth(null) } finally { setChecking(false) }
  }, [])

  usePoll(refresh, 5 * 60_000)
  return { health, checking, refresh }
}

export function useEchoState() {
  const [state, setState] = useState<StateResponse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const s = await fetchState()
      setState(s)
      setError(null)
    } catch (e) {
      setError(String(e))
    }
  }, [])

  usePoll(refresh, POLL_MS)
  return { state, error, refresh }
}

export function useHistory(limit = 60) {
  const [history, setHistory] = useState<HistoryPoint[]>([])

  const load = useCallback(async () => {
    try { setHistory(await fetchHistory(limit)) } catch { /* the header already says it is offline */ }
  }, [limit])

  usePoll(load, 8000)
  return history
}

export function useGraph(active: boolean) {
  const [graph, setGraph] = useState<GraphResponse>({ nodes: [], edges: [], coherence_score: 1 })
  // Track a topology+attribute signature so we only call setGraph (and trigger
  // a downstream 3D-graph update) when the data actually changed between polls.
  const sigRef = useRef('')

  const refresh = useCallback(async () => {
    try {
      const data = await fetchGraph()
      const nodesSig = data.nodes.map(n => `${n.id}:${n.confidence.toFixed(2)}`).sort().join(',')
      const edgesSig = data.edges.map(e => `${e.source}>${e.target}:${e.relation}:${e.weight.toFixed(2)}`).sort().join(',')
      const sig = `${nodesSig}|${edgesSig}`
      if (sig !== sigRef.current) {
        sigRef.current = sig
        setGraph(data)
      }
    } catch { /* ignore */ }
  }, [])

  // Fetch immediately when tab becomes active, then poll every 5 s while visible
  useEffect(() => {
    if (!active) return
    refresh()
    const id = setInterval(refresh, 5000)
    return () => clearInterval(id)
  }, [active, refresh])

  return { graph, refresh }
}

export function useMemories(limit = 50) {
  const [memories, setMemories] = useState<MemoryItem[]>([])
  const [total, setTotal] = useState(0)

  const load = useCallback(async () => {
    try {
      const r = await fetchMemories(limit)
      setMemories(r.items)
      setTotal(r.total)
    } catch { /* ignore */ }
  }, [limit])

  usePoll(load, POLL_MS)
  return { memories, total, refresh: load }
}

export function useDreams(active: boolean) {
  const [dreams, setDreams] = useState<DreamEntry[]>([])
  const [loading, setLoading] = useState(false)
  const [tick, setTick] = useState(0)

  const refresh = useCallback(() => setTick(t => t + 1), [])

  useEffect(() => {
    if (!active) return
    let cancelled = false
    const load = () => {
      fetchDreams()
        .then(data => { if (!cancelled) setDreams(data) })
        .catch(() => {})
        .finally(() => { if (!cancelled) setLoading(false) })
    }
    setLoading(true)
    load()
    const id = setInterval(load, 8000)
    return () => { cancelled = true; clearInterval(id) }
  }, [active, tick])

  return { dreams, loading, refresh }
}

export function useHeartbeat(active: boolean) {
  const [status, setStatus] = useState<HeartbeatStatus | null>(null)

  useEffect(() => {
    if (!active) return
    fetchHeartbeat().then(setStatus)
    const id = setInterval(() => fetchHeartbeat().then(setStatus), 30_000)
    return () => clearInterval(id)
  }, [active])

  return status
}

export function useVectorStatus() {
  const [status, setStatus] = useState<VectorStoreStatus | null>(null)

  const refresh = useCallback(() => fetchVectorStatus().then(setStatus).catch(() => {}), [])
  usePoll(refresh, 5000)

  return { status, refresh }
}

export function useSemanticMemories(limit = 50) {
  const [data, setData] = useState<{ total: number; items: MemoryItem[] } | null>(null)

  const refresh = useCallback(() => fetchSemanticMemories(limit).then(setData).catch(() => {}), [limit])
  useEffect(() => {
    void refresh()
  }, [refresh])

  return { data, refresh }
}

export function useChunks(active: boolean) {
  const [data, setData] = useState<ChunksResponse | null>(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!active) return
    let cancelled = false
    setLoading(true)
    fetchChunks()
      .then(d => { if (!cancelled) { setData(d); setLoading(false) } })
      .catch(() => { if (!cancelled) setLoading(false) })
    const id = setInterval(() => {
      fetchChunks().then(d => { if (!cancelled) setData(d) }).catch(() => {})
    }, 10_000)
    return () => { cancelled = true; clearInterval(id) }
  }, [active])

  return { data, loading }
}

/** Poll /api/pipeline/trace every 1.5 s while the panel is active.
 *  Stops polling as soon as post_interact_complete becomes true,
 *  and resumes when a new interaction_id appears. */
export function usePipelineTrace(active: boolean) {
  const [trace, setTrace] = useState<PipelineTrace | null>(null)
  const lastIdRef = useRef<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const t = await fetchPipelineTrace()
      if (!t) return
      setTrace(t)
      lastIdRef.current = t.interaction_id
    } catch { /* ignore */ }
  }, [])

  useEffect(() => {
    if (!active) return
    refresh()
    const id = setInterval(refresh, 1500)
    return () => clearInterval(id)
  }, [active, refresh])

  return { trace, refresh }
}

/** Poll /api/curiosity/profile every 15 s while the panel is active. */
export function useCuriosityProfile(active: boolean) {
  const [profile, setProfile] = useState<InterestProfile | null>(null)
  const [findings, setFindings] = useState<StimulusItem[]>([])
  const [loading, setLoading] = useState(false)

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      const [p, f] = await Promise.all([
        getCuriosityProfile(),
        getCuriosityFindings(20),
      ])
      setProfile(p)
      setFindings(f.pending)
    } catch { /* ignore */ } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!active) return
    refresh()
    const id = setInterval(refresh, 15000)
    return () => clearInterval(id)
  }, [active, refresh])

  return { profile, findings, loading, refresh }
}

/** Load something now, then again every *everyMs* while the page is open. */
export function usePolled<T>(load: () => Promise<T>, everyMs: number) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState(false)

  const refresh = useCallback(async () => {
    try { setData(await load()); setError(false) } catch { setError(true) }
  }, [load])

  useEffect(() => {
    refresh()
    const id = setInterval(refresh, everyMs)
    return () => clearInterval(id)
  }, [refresh, everyMs])

  return { data, error, refresh }
}
