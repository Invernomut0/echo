import { useCallback, useEffect, useState } from 'react'
import { fetchActivity, type Activity, type ActivityState } from '../api'
import { usePoll } from '../hooks'
import { describeTool } from '../lib/tools'
import { portraitFor } from '../lib/portraits'
import EchoPortrait from './EchoPortrait'
import '../css/status.css'

export const ACTIVITY: Record<ActivityState, { label: string; idle?: string }> = {
  idle: { label: 'In attesa' },
  answering: { label: 'Sto pensando' },
  tool: { label: 'Sto facendo' },
  acting: { label: 'Agisco da solo' },
  researching: { label: 'Sto esplorando' },
  consolidating: { label: 'Riordino i ricordi' },
  dreaming: { label: 'Sto sognando' },
  drawing: { label: 'Sto disegnando' },
  evolving: { label: 'Mi sto migliorando' },
  calibrating: { label: 'Mi metto alla prova' },
}

function ago(seconds: number): string {
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} s`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`
  return `${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`
}

function detailOf(a: Activity): string {
  if (a.state === 'tool') {
    const view = describeTool(a.detail)
    return `${view.label} · ${view.source}`
  }
  if (a.state === 'answering') return a.detail ? `«${a.detail}»` : 'Alla tua domanda'
  if (a.state === 'idle') return 'Pronto a parlare'
  return a.detail
}

/** What ECHO is doing right now, with a picture of it doing it. */
export default function EchoStatus() {
  const [activity, setActivity] = useState<Activity | null>(null)
  const [failed, setFailed] = useState(false)
  const [, tick] = useState(0)

  const load = useCallback(async () => {
    try {
      setActivity(await fetchActivity())
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])
  usePoll(load, 2000)
  useEffect(() => {
    const id = setInterval(() => tick((n) => n + 1), 1000)
    return () => clearInterval(id)
  }, [])

  const state: ActivityState = activity?.state ?? 'idle'
  const now = Date.now() / 1000
  const hb = activity?.heartbeat
  let when = ''
  if (activity?.since) when = state === 'idle' ? `Ultima attività ${ago(now - activity.since)} fa` : `Da ${ago(now - activity.since)}`
  const next = state === 'idle' && hb?.enabled && hb.next_beat_at
    ? (hb.next_beat_at > now ? `Prossimo battito tra ${ago(hb.next_beat_at - now)}` : 'Battito in arrivo')
    : state === 'idle' && hb && !hb.enabled ? 'Battito interiore spento' : ''

  return (
    <section className={`echo-status echo-status--${state}`} aria-label="Che cosa sta facendo ECHO">
      <EchoPortrait
        portrait={failed ? 'sleeping' : portraitFor(state, activity?.detail)}
        label={failed ? 'ECHO non raggiungibile' : ACTIVITY[state].label}
      />
      <div className="echo-status-text">
        <strong aria-live="polite">{failed ? 'Non raggiungibile' : ACTIVITY[state].label}</strong>
        {!failed && activity && <span className="echo-status-detail" title={activity.detail}>{detailOf(activity)}</span>}
        {!failed && (when || next) && <small>{[when, next].filter(Boolean).join(' · ')}</small>}
        {!failed && activity && activity.also.length > 0 && (
          <small className="echo-status-also">Intanto: {activity.also.map((s) => ACTIVITY[s]?.label.toLowerCase() ?? s).join(', ')}</small>
        )}
      </div>
    </section>
  )
}
