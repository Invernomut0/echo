/**
 * PipelinePanel — how the last answer came about, phase by phase:
 * retrieval → self-prediction → learning priors → personalization →
 * global workspace → (async) post-process.
 *
 * Polls /api/pipeline/trace every 1.5 s while active.
 */

import type React from 'react'
import type { ReactNode } from 'react'
import { Database, Focus, GraduationCap, Hourglass, Route, ScanEye, UserRound } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { usePipelineTrace } from '../hooks'
import type { PipelineTrace } from '../api'
import { DRIVE_COLORS, DRIVE_LABELS } from '../lib/theme'
import { Chip, EmptyState, KpiTile, Meter, PageHead } from './ui'
import '../css/pipeline.css'

// One colour per phase, from the shared palette.
const CLR = {
  retrieval:       '#338ced',
  prediction:      '#9887ef',
  learning:        '#d28e05',
  personalization: '#00a888',
  workspace:       '#338ced',
  postprocess:     '#eb6263',
  slate:           '#8c8c97',
}

const SOURCE_CLR: Record<string, string> = {
  archivist:  '#00a888',
  self_model: '#9887ef',
  learning:   '#d28e05',
  pipeline:   '#338ced',
}
const SOURCE_LABELS: Record<string, string> = {
  archivist:  'ricordi',
  self_model: 'modello di sé',
  learning:   'apprendimento',
  pipeline:   'percorso',
}

/** 469 ms, 62,3 s */
const fmtMs = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toLocaleString('it-IT', { maximumFractionDigits: 1 })} s`)

const signed = (v: number, digits = 2) => `${v >= 0 ? '+' : ''}${v.toFixed(digits)}`

// ── Phase card ────────────────────────────────────────────────────────────────

interface PhaseProps {
  color:       string
  label:       string
  icon:        LucideIcon
  span?:       number
  chips?:      ReactNode
  durationMs?: number | null
  children:    ReactNode
}
function Phase({ color, label, icon: Icon, span = 6, chips, durationMs, children }: PhaseProps) {
  return (
    <section className="card pp-phase" style={{ '--span': span, '--c': color } as React.CSSProperties}>
      <header className="card-head">
        <h3><Icon size={16} aria-hidden />{label}</h3>
        {(chips || durationMs != null) && (
          <div className="chips">
            {chips}
            {durationMs != null && <span className="row-meta">{fmtMs(durationMs)}</span>}
          </div>
        )}
      </header>
      {children}
    </section>
  )
}

function Snippets({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null
  return (
    <>
      <h4 className="card-sub">{title}</h4>
      <ul className="pp-snippets">
        {items.map((s, i) => <li key={i} title={s}><q>{s}</q></li>)}
      </ul>
    </>
  )
}

// ── Phases ────────────────────────────────────────────────────────────────────

function RetrievalPhase({ trace }: { trace: PipelineTrace }) {
  const { episodic_count, semantic_count, episodic_snippets, semantic_snippets } = trace.retrieval
  const total = episodic_count + semantic_count
  return (
    <Phase color={CLR.retrieval} label="Ricordi recuperati" icon={Database} durationMs={trace.step_times?.retrieval_ms}>
      <dl className="kv">
        <div><dt>Episodi</dt><dd className={episodic_count ? undefined : 'is-zero'}>{episodic_count}</dd></div>
        <div><dt>Conoscenze</dt><dd className={semantic_count ? undefined : 'is-zero'}>{semantic_count}</dd></div>
        <div><dt>Totale</dt><dd className={total ? undefined : 'is-zero'}>{total}</dd></div>
      </dl>
      <Snippets title="Episodi" items={episodic_snippets} />
      <Snippets title="Conoscenze" items={semantic_snippets} />
      {total === 0 && <p className="pp-note">Nessun ricordo pertinente</p>}
    </Phase>
  )
}

function SelfPredictionPhase({ trace }: { trace: PipelineTrace }) {
  const text = trace.self_prediction
  return (
    <Phase color={CLR.prediction} label="Previsione di sé" icon={ScanEye}>
      {text
        ? <p className="pp-quote">{text}</p>
        : <p className="pp-note">Nessuna previsione in questo messaggio</p>}
    </Phase>
  )
}

function LearningPhase({ trace }: { trace: PipelineTrace }) {
  const lp = trace.learning_priors
  return (
    <Phase
      color={CLR.learning} label="Apprendimento" icon={GraduationCap}
      chips={lp.is_notable ? <Chip color={CLR.learning}>da ricordare</Chip> : undefined}
    >
      <div className="pp-meters">
        <Meter label="Picco di curiosità" value={lp.curiosity_spike_prob} color={CLR.learning} />
        <Meter label="Rischio di deriva" value={lp.identity_drift_risk} color={CLR.postprocess} />
        <Meter label="Urgenza di consolidare" value={lp.consolidation_urgency} color={CLR.prediction} />
        <Meter
          label="Umore previsto"
          value={(lp.emotional_valence_forecast + 1) / 2}
          text={signed(lp.emotional_valence_forecast)}
          hint="Da −1 (negativo) a +1 (positivo)"
          color={CLR.retrieval}
        />
      </div>

      {lp.workspace_items.length > 0 && (
        <>
          <h4 className="card-sub">Indicazioni apprese ({lp.workspace_items.length})</h4>
          <ul className="rows">
            {lp.workspace_items.map(([content, sal], i) => (
              <li key={i}>
                <div className="row">
                  <span className="row-main">{content}</span>
                  <span className="row-meta" title="Importanza">{sal.toFixed(2)}</span>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </Phase>
  )
}

function PersonalizationPhase({ trace }: { trace: PipelineTrace }) {
  const p = trace.personalization
  return (
    <Phase
      color={CLR.personalization} label="Adattamento a te" icon={UserRound}
      chips={<Chip>{p.n_observations} messaggi osservati</Chip>}
    >
      <div className="pp-meters">
        <Meter label="Lunghezza" value={p.verbosity} color={CLR.personalization} />
        <Meter label="Profondità" value={p.topic_depth} color={CLR.retrieval} />
        <Meter label="Uso dei ricordi" value={p.recall_frequency} color={CLR.prediction} />
      </div>
      {p.style_hint && (
        <>
          <h4 className="card-sub">Stile scelto</h4>
          <p className="pp-quote">{p.style_hint}</p>
        </>
      )}
    </Phase>
  )
}

function WorkspacePhase({ trace }: { trace: PipelineTrace }) {
  const sorted = [...trace.workspace_items].sort((a, b) => b.competition_score - a.competition_score)
  return (
    <Phase
      color={CLR.workspace} label="Attenzione" icon={Focus} span={12}
      chips={<Chip color={CLR.workspace}>{sorted.length} elementi</Chip>}
    >
      {sorted.length === 0 ? <p className="pp-note">Nulla in primo piano</p> : (
        <ul className="rows pp-ws">
          {sorted.map((item, i) => (
            <li key={i}>
              <div className="pp-ws-head">
                <Chip color={SOURCE_CLR[item.source] ?? CLR.slate} title={item.source}>
                  {SOURCE_LABELS[item.source] ?? item.source}
                </Chip>
                <span title={item.content}>{item.content}</span>
              </div>
              <div className="pp-meters">
                <Meter label="Priorità" value={item.competition_score} color={CLR.workspace} />
                <Meter label="Importanza" value={item.salience} color={CLR.learning} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Phase>
  )
}

function PostProcessPhase({ trace }: { trace: PipelineTrace }) {
  const done = trace.post_interact_complete
  const ds   = trace.drive_scores
  const err  = trace.prediction_error

  return (
    <Phase
      color={CLR.postprocess} label="Dopo la risposta" icon={Hourglass} span={done ? 6 : 12}
      chips={done
        ? <Chip color={CLR.personalization}>conclusa</Chip>
        : <span className="status"><span className="dot dot--live" />in corso</span>}
    >
      {!done ? <p className="pp-note">Valutazione in corso…</p> : (
        <>
          {Object.keys(ds).length > 0 && (
            <>
              <h4 className="card-sub">Pulsioni aggiornate</h4>
              <div className="pp-meters">
                {Object.entries(ds).map(([k, v]) => (
                  <Meter key={k} label={DRIVE_LABELS[k] ?? k} value={Math.max(0, v)} color={DRIVE_COLORS[k] ?? CLR.slate} />
                ))}
              </div>
            </>
          )}

          <h4 className="card-sub">Esito</h4>
          <div className="pp-meters">
            {err != null && (
              <Meter label="Errore di previsione" value={err} color={err > 0.5 ? CLR.postprocess : CLR.retrieval} />
            )}
            {trace.valence_after != null && (
              <Meter
                label="Umore dopo"
                value={(trace.valence_after + 1) / 2}
                text={signed(trace.valence_after)}
                hint="Da −1 (negativo) a +1 (positivo)"
                color={CLR.prediction}
              />
            )}
            {trace.arousal_after != null && (
              <Meter label="Attivazione dopo" value={trace.arousal_after} color={CLR.learning} />
            )}
          </div>

          <div className="chips">
            <Chip color={CLR.postprocess}>deriva {trace.identity_drift.toFixed(3)}</Chip>
            {trace.response_length != null && <Chip>{trace.response_length} caratteri</Chip>}
          </div>
        </>
      )}
    </Phase>
  )
}

function BeforeAfter({ trace }: { trace: PipelineTrace }) {
  return (
    <section className="card" style={{ '--span': 6 } as React.CSSProperties}>
      <header className="card-head"><h3>Stato prima e dopo</h3></header>
      <dl className="kv">
        <div>
          <dt>Umore</dt>
          <dd>{trace.valence_before.toFixed(3)} → {trace.valence_after?.toFixed(3) ?? '—'}</dd>
        </div>
        <div>
          <dt>Attivazione</dt>
          <dd>{trace.arousal_before.toFixed(3)} → {trace.arousal_after?.toFixed(3) ?? '—'}</dd>
        </div>
      </dl>
    </section>
  )
}

// ── Summary ───────────────────────────────────────────────────────────────────

function Summary({ trace }: { trace: PipelineTrace }) {
  const done         = trace.post_interact_complete
  const valenceDelta = done && trace.valence_after != null ? trace.valence_after - trace.valence_before : null
  const arousalDelta = done && trace.arousal_after != null ? trace.arousal_after - trace.arousal_before : null
  const styleHint    = trace.personalization.style_hint

  return (
    <section className="card" style={{ '--span': 12 } as React.CSSProperties}>
      <header className="card-head"><h3>In sintesi</h3></header>
      <div className="chips">
        <Chip color={CLR.learning}>{trace.learning_priors.workspace_items.length} indicazioni apprese</Chip>
        <Chip color={CLR.workspace}>{trace.workspace_items.length} elementi in primo piano</Chip>
        {styleHint && (
          <Chip color={CLR.personalization} title={styleHint}>
            {styleHint.length > 30 ? styleHint.slice(0, 30) + '…' : styleHint}
          </Chip>
        )}
        {valenceDelta !== null && (
          <Chip color={valenceDelta >= 0 ? CLR.retrieval : CLR.postprocess}>umore {signed(valenceDelta)}</Chip>
        )}
        {arousalDelta !== null && <Chip color={CLR.learning}>attivazione {signed(arousalDelta)}</Chip>}
      </div>
    </section>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

export default function PipelinePanel({ active }: { active: boolean }) {
  const { trace } = usePipelineTrace(active)

  if (!trace) {
    return (
      <EmptyState icon={<Route size={22} />} title="Ancora nessun messaggio">
        Scrivi in chat e qui vedi come nasce la risposta.
      </EmptyState>
    )
  }

  const timeStr = new Date(trace.timestamp).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  const st = trace.step_times
  const done = trace.post_interact_complete

  return (
    <div className="page">
      <PageHead
        title="Percorso della risposta"
        sub={<>Ultimo messaggio alle {timeStr} · <span title={trace.interaction_id}>id {trace.interaction_id.slice(-8)}</span></>}
      >
        <span className="status">
          <span className={`dot ${done ? 'dot--good' : 'dot--live'}`} />
          {done ? 'Concluso' : 'In corso'}
        </span>
      </PageHead>

      {st?.total_ms != null && (
        <div className="kpi-row">
          {st.retrieval_ms != null && <KpiTile label="Ricordi" value={fmtMs(st.retrieval_ms)} note="ricerca nella memoria" />}
          {st.generation_ms != null && <KpiTile label="Risposta" value={fmtMs(st.generation_ms)} note="scrittura del testo" />}
          <KpiTile label="In tutto" value={fmtMs(st.total_ms)} note="dal messaggio alla risposta" />
        </div>
      )}

      <div className="grid">
        <Summary trace={trace} />
        <RetrievalPhase trace={trace} />
        <SelfPredictionPhase trace={trace} />
        <LearningPhase trace={trace} />
        <PersonalizationPhase trace={trace} />
        <WorkspacePhase trace={trace} />
        <PostProcessPhase trace={trace} />
        {done && <BeforeAfter trace={trace} />}
      </div>
    </div>
  )
}
