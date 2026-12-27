import { useCallback, useEffect, useState } from 'react'
import type React from 'react'
import { ChevronDown, Compass, ExternalLink, Search, Star, X } from 'lucide-react'
import {
  fetchCuriosityActivity,
  guideTopics,
  requestResearch,
  submitStimulusFeedback,
  triggerCuriosityCycle,
  type CuriosityActivity,
  type CycleRecord,
  type InterestTopic,
  type StimulusItem,
} from '../api'
import { useCuriosityProfile } from '../hooks'
import { fmtMs, fmtNumber, fmtWhen } from '../lib/format'
import { Card, Chip, KpiTile, Notice, PageHead } from './ui'

const SOURCES: Record<string, { label: string; color: string }> = {
  arxiv:      { label: 'arXiv', color: '#338ced' },
  hn:         { label: 'Hacker News', color: '#e76624' },
  wikipedia:  { label: 'Wikipedia', color: '#00a888' },
  duckduckgo: { label: 'DuckDuckGo', color: '#9887ef' },
  brave:      { label: 'Brave', color: '#e24d8b' },
  fetch:      { label: 'Pagine web', color: '#d28e05' },
}
const sourceOf = (s: string) => SOURCES[s] ?? { label: s, color: '#a9a9b4' }

const STATUS: Record<CycleRecord['status'], { label: string; dot: string }> = {
  running:   { label: 'In corso', dot: 'dot--live' },
  completed: { label: 'Conclusa', dot: 'dot--good' },
  skipped:   { label: 'Saltata', dot: '' },
  error:     { label: 'Errore', dot: 'dot--bad' },
}

const POLL_MS = 8_000

const SKIPS: [RegExp, string][] = [
  [/^background_budget_exhausted/, 'budget di token in background esaurito'],
  [/^no_new_memories/, 'nessun messaggio nuovo dall’ultima ricerca'],
  [/^no_episodic_memories/, 'ancora nessuna conversazione'],
  [/^not_idle/, 'conversazione troppo recente'],
  [/^user_session_active/, 'stavi usando ECHO'],
  [/^no_topics_extracted/, 'nessun argomento trovato'],
  [/^all_topics_recently_searched/, 'argomenti già cercati nell’ultima ora'],
  [/^previous_cycle_running/, 'un’altra ricerca era in corso'],
  [/^min_interval/, 'troppo presto dopo l’ultima'],
  [/^disabled/, 'curiosità disattivata'],
]
const skipText = (reason: string) => SKIPS.find(([re]) => re.test(reason))?.[1] ?? reason

function duration(start: string, end: string | null): string {
  return end ? fmtMs(new Date(end).getTime() - new Date(start).getTime()) : 'in corso'
}

function idle(secs: number): string {
  if (secs < 60) return `${Math.round(secs)} s`
  if (secs < 3600) return `${Math.round(secs / 60)} min`
  return `${fmtNumber(secs / 3600)} h`
}

function Interests({ topics, onExclude }: { topics: InterestTopic[]; onExclude: (topic: string) => void }) {
  return (
    <Card title="Interessi" sub={topics.length ? `${topics.length} argomenti seguiti, il più vicino in alto` : 'Il profilo si forma parlando con ECHO'}>
      {topics.length === 0 ? <div className="card-empty">Ancora nessun interesse.</div> : (
        <ul className="rows">
          {topics.map((t) => {
            const pct = Math.round(t.affinity_score * 100)
            return (
              <li key={t.topic} className="interest">
                <span className="row-main">{t.topic}<small>{t.interaction_count === 1 ? 'una conversazione' : `${t.interaction_count} conversazioni`}</small></span>
                <span className="meter-track interest-bar" role="meter" aria-label={`Affinità con ${t.topic}`} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                  <span style={{ width: `${pct}%`, background: 'var(--accent)' }} />
                </span>
                <span className="row-meta interest-pct">{pct}%</span>
                <button className="icon-btn icon-btn--danger" onClick={() => onExclude(t.topic)} aria-label={`Non seguire più ${t.topic}`} title="Non seguire più">
                  <X size={14} />
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </Card>
  )
}

function Stars({ value, onChange }: { value: number | null; onChange: (score: number) => void }) {
  const [hover, setHover] = useState<number | null>(null)
  const shown = hover ?? (value == null ? 0 : Math.round(value * 5))
  return (
    <div className="stars" role="group" aria-label="Quanto ti interessa" onMouseLeave={() => setHover(null)}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button key={n} aria-label={n === 1 ? 'Una stella' : `${n} stelle`} aria-pressed={value != null && n === Math.round(value * 5)} onMouseEnter={() => setHover(n)} onClick={() => onChange(n / 5)}>
          <Star size={15} fill={n <= shown ? 'currentColor' : 'none'} className={n <= shown ? 'is-on' : undefined} />
        </button>
      ))}
    </div>
  )
}

function Pending({ findings, onFeedback }: { findings: StimulusItem[]; onFeedback: (id: string, score: number) => void }) {
  return (
    <Card title="Scoperte in attesa" sub={findings.length ? `${findings.length} da mostrarti alla prossima occasione` : 'Da mostrarti alla prossima occasione'}>
      {findings.length === 0 ? (
        <div className="card-empty">Nessuna scoperta in attesa. Compaiono quando una ricerca incontra i tuoi interessi.</div>
      ) : (
        <ul className="rows">
          {findings.map((f) => (
            <li key={f.id} className="finding">
              <div className="finding-head">
                <Chip color="var(--accent-violet)">{f.topic}</Chip>
                <span className="row-meta">affinità {Math.round(f.affinity_score * 100)}%</span>
              </div>
              <p>{f.content}</p>
              <Stars value={f.feedback_score} onChange={(s) => onFeedback(f.id, s)} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function CycleRow({ cycle }: { cycle: CycleRecord }) {
  const [open, setOpen] = useState(false)
  const st = STATUS[cycle.status] ?? STATUS.error
  const topics = cycle.topics_searched.length ? cycle.topics_searched : cycle.topics_proposed
  const sources = Object.entries(cycle.results_by_source).filter(([, n]) => n > 0)
  const total = sources.reduce((s, [, n]) => s + n, 0)
  const done = cycle.status === 'completed'

  return (
    <li>
      <button className="row" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className={`dot ${st.dot}`} aria-hidden />
        <span className="row-main">
          {topics.length ? topics.join(' · ') : 'Nessun argomento'}
          <small>{st.label}{cycle.skip_reason ? `: ${skipText(cycle.skip_reason)}` : done ? `, ${cycle.total_stored} salvati su ${cycle.total_found} trovati` : ''}</small>
        </span>
        <span className="row-meta">{fmtWhen(cycle.started_at)} · {duration(cycle.started_at, cycle.finished_at)}</span>
        <ChevronDown size={15} className="chev" aria-hidden />
      </button>
      {open && (
        <div className="row-open cycle-open">
          <dl className="cron-meta">
            {cycle.idle_seconds != null && <div><dt>ECHO era inattivo da</dt><dd>{idle(cycle.idle_seconds)}</dd></div>}
            <div><dt>Trovati</dt><dd>{cycle.total_found}</dd></div>
            <div><dt>Salvati</dt><dd>{cycle.total_stored}</dd></div>
            <div><dt>Già noti</dt><dd>{cycle.total_deduped}</dd></div>
          </dl>
          {!cycle.topics_searched.length && cycle.topics_proposed.length > 0 && (
            <p>Argomenti proposti ma non cercati: {cycle.topics_proposed.join(', ')}.</p>
          )}
          {total > 0 && (
            <>
              <h4 className="card-sub">Fonti</h4>
              <div className="ribbon source-ribbon" aria-hidden>
                {sources.map(([src, n]) => <i key={src} style={{ flexGrow: n, background: sourceOf(src).color }} />)}
              </div>
              <ul className="legend">
                {sources.map(([src, n]) => <li key={src}><i style={{ background: sourceOf(src).color }} />{sourceOf(src).label} {n}</li>)}
              </ul>
            </>
          )}
          {cycle.findings.length > 0 && (
            <>
              <h4 className="card-sub">Salvati in memoria</h4>
              <ul className="cycle-findings">
                {cycle.findings.map((f, i) => (
                  <li key={i}>
                    {f.url
                      ? <a href={f.url} target="_blank" rel="noopener noreferrer">{f.title}<ExternalLink size={12} aria-hidden /></a>
                      : <span>{f.title}</span>}
                    <small>{sourceOf(f.source).label} · {f.topic}</small>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </li>
  )
}

export default function CuriosityPanel() {
  const [data, setData] = useState<CuriosityActivity | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [triggering, setTriggering] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const { profile, findings, refresh: refreshProfile } = useCuriosityProfile(true)

  const load = useCallback(async () => {
    try {
      setData(await fetchCuriosityActivity(60))
      setError(null)
    } catch (e) {
      setError(String(e))
    }
  }, [])

  useEffect(() => {
    load()
    const id = setInterval(load, POLL_MS)
    return () => clearInterval(id)
  }, [load])

  const run = async (before?: () => Promise<unknown>) => {
    setTriggering(true)
    setMessage(null)
    try {
      await before?.()
      const r = await triggerCuriosityCycle()
      setMessage({ ok: true, text: r.stored > 0 ? `Ricerca conclusa: ${r.stored === 1 ? 'un nuovo ricordo' : `${r.stored} nuovi ricordi`}.` : 'Ricerca conclusa, niente di nuovo.' })
    } catch (e) {
      setMessage({ ok: false, text: `La ricerca non è partita. ${e}` })
    } finally {
      setTriggering(false)
      refreshProfile()
      load()
    }
  }

  const exclude = async (topic: string) => {
    try { await guideTopics([], [topic]); refreshProfile() } catch { /* the list refreshes anyway */ }
  }
  const rate = async (id: string, score: number) => {
    try { await submitStimulusFeedback(id, score); refreshProfile() } catch { /* idem */ }
  }

  const [topic, setTopic] = useState('')
  const queue = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await requestResearch(topic.trim(), 'chiesto dalla pagina Curiosità')
      setTopic('')
      setMessage({ ok: true, text: 'In coda: ECHO lo cerca alla prossima ricerca, quando non lo stai usando.' })
      load()
    } catch (err) {
      setMessage({ ok: false, text: `Non è stato messo in coda. ${err}` })
    }
  }

  const running = triggering || Boolean(data?.is_running)
  const zpd = profile?.zpd_topics ?? []

  return (
    <div className="page">
      <PageHead title="Ricerche autonome" sub="Quando non lo usi, ECHO cerca da solo su arXiv, Hacker News, Wikipedia e il web">
        <span className="status"><span className={`dot ${running ? 'dot--live' : ''}`} aria-hidden />{running ? 'Ricerca in corso' : 'In attesa'}</span>
        <button className="btn btn--primary" onClick={() => run()} disabled={running}>
          <Search size={15} aria-hidden />{triggering ? 'Ricerca in corso…' : 'Avvia una ricerca'}
        </button>
      </PageHead>

      {message && <Notice tone={message.ok ? 'good' : 'critical'}>{message.text}</Notice>}
      {error && <Notice tone="critical" action={<button className="btn" onClick={load}>Riprova</button>}>Le ricerche non si sono caricate. {error}</Notice>}

      {data && (
        <div className="kpi-row">
          <KpiTile label="Ricerche" value={fmtNumber(data.stats.total_cycles)} note="avviate da ECHO o da te" />
          <KpiTile label="Concluse" value={fmtNumber(data.stats.completed)} note="con risultati esaminati" />
          <KpiTile label="Saltate" value={fmtNumber(data.stats.skipped)} note="ECHO era occupato o senza argomenti" />
          <KpiTile label="Ricordi salvati" value={fmtNumber(data.stats.total_stored)} note="scoperte nuove, senza doppioni" />
        </div>
      )}

      <div className="grid curiosity-grid">
        <div className="stack" style={{ '--span': 7 } as React.CSSProperties}>
          <Interests topics={profile?.primary_interests ?? []} onExclude={exclude} />
        </div>
        <div className="stack" style={{ '--span': 5 } as React.CSSProperties}>
          <Card title="Da cercare" sub="Argomenti in coda: la prossima ricerca li cerca anche senza messaggi nuovi">
            <form className="input-row" onSubmit={queue}>
              <input className="input" value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="Un argomento, per esempio «spiking neural networks»" aria-label="Argomento da cercare" />
              <button className="btn" disabled={!topic.trim()}><Search size={15} aria-hidden />In coda</button>
            </form>
            {(data?.requested ?? []).length > 0 && (
              <ul className="rows queue">
                {data!.requested!.map((q) => (
                  <li key={q.topic} className="row"><span className="row-main">{q.topic}{q.why && <small>{q.why}</small>}</span><span className="row-meta">{fmtWhen(q.at)}</span></li>
                ))}
              </ul>
            )}
          </Card>
          <Pending findings={findings} onFeedback={rate} />
          {zpd.length > 0 && (
            <Card title="Da esplorare" sub="Argomenti vicini ai tuoi interessi">
              <ul className="rows">
                {zpd.map((t) => (
                  <li key={t} className="row">
                    <span className="row-main">{t}</span>
                    <button className="btn btn--sm" disabled={running} onClick={() => run(() => guideTopics([t], []))} title="Chiedi a ECHO di cercarlo ora">
                      <Compass size={13} aria-hidden />Esplora
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>
      </div>

      <h2 className="section-title">Cronologia</h2>
      {data && data.recently_searched.length > 0 && (
        <div className="chips recent">
          <span className="text-muted">Cercati di recente:</span>
          {data.recently_searched.map((t) => <Chip key={t}>{t}</Chip>)}
        </div>
      )}
      <section className="card">
        {!data ? <div className="card-empty">Caricamento…</div>
          : data.cycles.length === 0 ? <div className="card-empty">Ancora nessuna ricerca. Partono da sole quando ECHO è inattivo, oppure avviane una qui sopra.</div>
          : <ul className="rows">{data.cycles.map((c) => <CycleRow key={c.id} cycle={c} />)}</ul>}
      </section>
    </div>
  )
}
