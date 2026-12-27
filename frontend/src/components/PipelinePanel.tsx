/**
 * PipelinePanel — visualises the full response pipeline for each interaction.
 *
 * Shows: retrieval → self-prediction → learning engine priors →
 *        personalization → global workspace → (async) post-process.
 *
 * Polls /api/pipeline/trace every 1.5 s while active.
 */

import { usePipelineTrace } from '../hooks'
import type { PipelineTrace, PipelineWorkspaceItem } from '../api'
import { DRIVE_COLORS, DRIVE_LABELS } from '../lib/theme'

// ── Design tokens (match CSS vars) ──────────────────────────────────────────
const CLR = {
  retrieval:       '#338ced',  // cyan
  prediction:      '#9887ef',  // violet
  learning:        '#d28e05',  // amber
  personalization: '#00a888',  // emerald
  workspace:       '#338ced',  // blue
  postprocess:     '#eb6263',  // rose
  slate:           '#8c8c97',
}

// Source badge colour map (workspace items)
const SOURCE_CLR: Record<string, string> = {
  archivist:  '#338ced',
  self_model: '#9887ef',
  learning:   '#d28e05',
  pipeline:   '#338ced',
}
function sourceColor(s: string) { return SOURCE_CLR[s] ?? CLR.slate }

// ── Hex → CSS rgb(...) helper for rgba() usage ───────────────────────────────
function rgb(hex: string, alpha = 1): string {
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  return `rgba(${r},${g},${b},${alpha})`
}

// ── Sub-components ────────────────────────────────────────────────────────────

interface PhaseCardProps {
  color:       string
  label:       string
  icon:        string
  badge?:      string
  badgeClr?:   string
  loading?:    boolean
  durationMs?: number
  children:    React.ReactNode
}
function PhaseCard({ color, label, icon, badge, badgeClr, loading, durationMs, children }: PhaseCardProps) {
  return (
    <div style={{
      background:    'var(--bg-card)',
      border:        '1px solid var(--border)',
      borderRadius:  10,
      padding:       '13px 16px',
      marginBottom:  10,
    }}>
      {/* header row */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 7, marginBottom: 10 }}>
        <span style={{ fontSize: 14, color }} aria-hidden>{icon}</span>
        <span style={{
          fontSize: 14, fontWeight: 600,
        }}>{label}</span>

        {badge && (
          <span style={{
            fontSize: 11, padding: '1px 7px', borderRadius: 20,
            background: rgb(badgeClr ?? color, 0.18),
            color: badgeClr ?? color,
            border: `1px solid ${rgb(badgeClr ?? color, 0.35)}`,
            marginLeft: 'auto',
          }}>{badge}</span>
        )}

        {durationMs !== undefined && (
          <span style={{
            marginLeft: badge ? 6 : 'auto',
            fontSize: 11, color: '#8c8c97',
            fontVariantNumeric: 'tabular-nums',
          }}>{durationMs} ms</span>
        )}

        {loading && (
          <span style={{ marginLeft: (badge || durationMs !== undefined) ? 6 : 'auto', display: 'flex', alignItems: 'center', gap: 4 }}>
            <span style={{
              width: 7, height: 7, borderRadius: '50%',
              background: color, opacity: 0.9,
              animation: 'ppPulse 1.2s ease-in-out infinite',
            }} />
            <span style={{ fontSize: 11, color: '#8c8c97' }}>in corso…</span>
          </span>
        )}
      </div>
      {children}
    </div>
  )
}

// Horizontal bar + value label
interface BarProps { label: string; value: number; color: string; pct?: boolean }
function Bar({ label, value, color, pct = true }: BarProps) {
  const display = pct ? `${(value * 100).toFixed(0)}%` : value.toFixed(2)
  const width   = Math.min(100, Math.round((pct ? value : value) * 100))
  return (
    <div style={{ marginBottom: 7 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 3 }}>
        <span style={{ fontSize: 11, color: '#a9a9b4' }}>{label}</span>
        <span style={{ fontSize: 11, color: '#ececf1', fontVariantNumeric: 'tabular-nums' }}>{display}</span>
      </div>
      <div style={{ height: 4, background: 'rgba(255,255,255,0.05)', borderRadius: 2 }}>
        <div style={{
          width: `${width}%`, height: '100%',
          background: color, borderRadius: 2,
          transition: 'width 0.5s cubic-bezier(.4,0,.2,1)',
        }} />
      </div>
    </div>
  )
}

// Small "chip" pill
function Chip({ text, color }: { text: string; color: string }) {
  return (
    <span style={{
      display: 'inline-block', fontSize: 11, padding: '2px 8px', borderRadius: 20,
      background: rgb(color, 0.14), color,
      border: `1px solid ${rgb(color, 0.30)}`,
      marginRight: 5, marginBottom: 4,
    }}>{text}</span>
  )
}

// Badge for workspace source
function SourceBadge({ source }: { source: string }) {
  const c = sourceColor(source)
  return (
    <span style={{
      fontSize: 11, padding: '1px 6px', borderRadius: 4, flexShrink: 0,
      background: rgb(c, 0.18), color: c, border: `1px solid ${rgb(c, 0.30)}`,
      fontFamily: 'monospace',
    }}>{source}</span>
  )
}

// Divider
function Divider() {
  return <div style={{ height: 1, background: 'rgba(255,255,255,0.05)', margin: '8px 0' }} />
}

// Snippet text
function Snippet({ text }: { text: string }) {
  return (
    <p style={{
      fontSize: 11, color: '#8c8c97', margin: '3px 0',
      whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
    }}>"{text}"</p>
  )
}

// ── Phase sections ────────────────────────────────────────────────────────────

function RetrievalSection({ trace }: { trace: PipelineTrace }) {
  const { episodic_count, semantic_count, episodic_snippets, semantic_snippets } = trace.retrieval
  const total = episodic_count + semantic_count
  return (
    <PhaseCard color={CLR.retrieval} label="Ricordi recuperati" icon="◈"
      durationMs={trace.step_times?.retrieval_ms ?? undefined}
    >
      <div style={{ display: 'flex', gap: 10, marginBottom: 8 }}>
        <StatPill label="Episodi" value={episodic_count} color={CLR.retrieval} />
        <StatPill label="Conoscenze" value={semantic_count} color={CLR.prediction} />
        <StatPill label="Totale"    value={total}          color={CLR.slate} />
      </div>
      {episodic_snippets.length > 0 && (
        <>
          <span style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.06em' }}>Episodi</span>
          {episodic_snippets.map((s, i) => <Snippet key={i} text={s} />)}
        </>
      )}
      {semantic_snippets.length > 0 && (
        <>
          <Divider />
          <span style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.06em' }}>Conoscenze</span>
          {semantic_snippets.map((s, i) => <Snippet key={i} text={s} />)}
        </>
      )}
      {total === 0 && (
        <p style={{ fontSize: 11, color: '#8c8c97', fontStyle: 'italic' }}>Nessun ricordo pertinente</p>
      )}
    </PhaseCard>
  )
}

function StatPill({ label, value, color }: { label: string; value: number; color: string }) {
  return (
    <div style={{
      flex: 1, textAlign: 'center', padding: '6px 4px',
      background: 'rgba(255,255,255,0.03)', borderRadius: 6,
      border: '1px solid rgba(255,255,255,0.05)',
    }}>
      <div style={{ fontSize: 16, fontWeight: 700, color, lineHeight: 1.1 }}>{value}</div>
      <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.07em', marginTop: 1 }}>{label}</div>
    </div>
  )
}

function SelfPredictionSection({ trace }: { trace: PipelineTrace }) {
  const text = trace.self_prediction
  return (
    <PhaseCard color={CLR.prediction} label="Previsione di sé" icon="◎">
      {text
        ? (
          <p style={{
            fontSize: 12, color: '#9887ef', lineHeight: 1.6,
            background: rgb(CLR.prediction, 0.07), borderRadius: 6,
            padding: '8px 10px', margin: 0,
            borderLeft: `2px solid ${rgb(CLR.prediction, 0.4)}`,
          }}>{text}</p>
        )
        : <p style={{ fontSize: 11, color: '#8c8c97', fontStyle: 'italic' }}>Nessuna previsione in questo messaggio</p>
      }
    </PhaseCard>
  )
}

function LearningSection({ trace }: { trace: PipelineTrace }) {
  const lp  = trace.learning_priors
  const notable = lp.is_notable
  return (
    <PhaseCard
      color={CLR.learning} label="Apprendimento" icon="◇"
      badge={notable ? 'da ricordare' : undefined}
      badgeClr={CLR.learning}
    >
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px' }}>
        <Bar label="Picco di curiosità"   value={lp.curiosity_spike_prob}       color={CLR.learning} />
        <Bar label="Rischio di deriva" value={lp.identity_drift_risk}      color={CLR.postprocess} />
        <Bar label="Urgenza di consolidare" value={lp.consolidation_urgency}  color={CLR.prediction} />
        <Bar label="Umore previsto"  value={(lp.emotional_valence_forecast + 1) / 2} color={CLR.retrieval} />
      </div>

      {lp.workspace_items.length > 0 && (
        <>
          <Divider />
          <span style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
            Indicazioni apprese ({lp.workspace_items.length})
          </span>
          <div style={{ marginTop: 5, display: 'flex', flexDirection: 'column', gap: 4 }}>
            {lp.workspace_items.map(([content, sal], i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <div style={{ flex: 1, height: 3, background: 'rgba(255,255,255,0.04)', borderRadius: 2 }}>
                  <div style={{ width: `${Math.round(sal * 100)}%`, height: '100%', background: CLR.learning, borderRadius: 2 }} />
                </div>
                <span style={{ fontSize: 11, color: '#8c8c97', flex: 5,
                  overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {content}
                </span>
                <span style={{ fontSize: 11, color: CLR.learning, minWidth: 28, textAlign: 'right' }}>
                  {sal.toFixed(2)}
                </span>
              </div>
            ))}
          </div>
        </>
      )}
    </PhaseCard>
  )
}

function PersonalizationSection({ trace }: { trace: PipelineTrace }) {
  const p = trace.personalization
  return (
    <PhaseCard color={CLR.personalization} label="Adattamento a te" icon="⬡"
      badge={`${p.n_observations} messaggi osservati`} badgeClr={CLR.slate}>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px' }}>
        <Bar label="Lunghezza"      value={p.verbosity}       color={CLR.personalization} />
        <Bar label="Profondità"    value={p.topic_depth}     color={CLR.retrieval} />
        <Bar label="Uso dei ricordi"   value={p.recall_frequency} color={CLR.prediction} />
      </div>
      {p.style_hint && (
        <>
          <Divider />
          <p style={{ fontSize: 11, color: '#0aac23', fontStyle: 'italic', margin: 0 }}>
            {p.style_hint}
          </p>
        </>
      )}
    </PhaseCard>
  )
}

function WorkspaceSection({ trace }: { trace: PipelineTrace }) {
  const items = trace.workspace_items
  const sorted = [...items].sort((a, b) => b.competition_score - a.competition_score)
  return (
    <PhaseCard color={CLR.workspace} label="Attenzione" icon="⬣"
      badge={`${items.length} elementi`} badgeClr={CLR.workspace}>
      {sorted.length === 0 && (
        <p style={{ fontSize: 11, color: '#8c8c97', fontStyle: 'italic' }}>Nulla in primo piano</p>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
        {sorted.map((item, i) => <WorkspaceItemRow key={i} item={item} />)}
      </div>
    </PhaseCard>
  )
}

function WorkspaceItemRow({ item }: { item: PipelineWorkspaceItem }) {
  const compPct = Math.round(item.competition_score * 100)
  const salPct  = Math.round(item.salience * 100)
  return (
    <div style={{
      background:   'rgba(255,255,255,0.025)',
      border:       '1px solid rgba(255,255,255,0.05)',
      borderRadius: 6, padding: '7px 8px',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 5 }}>
        <SourceBadge source={item.source} />
        <span style={{
          fontSize: 11, color: '#a9a9b4',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1,
        }}>{item.content}</span>
      </div>
      <div style={{ display: 'flex', gap: 10 }}>
        {/* competition score bar */}
        <div style={{ flex: 3 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 2 }}>
            <span style={{ fontSize: 11, color: '#8c8c97' }}>priorità</span>
            <span style={{ fontSize: 11, color: '#8c8c97' }}>{compPct}%</span>
          </div>
          <div style={{ height: 3, background: 'rgba(255,255,255,0.05)', borderRadius: 2 }}>
            <div style={{
              width: `${compPct}%`, height: '100%', borderRadius: 2,
              background: `linear-gradient(90deg, ${CLR.workspace}, ${CLR.retrieval})`,
            }} />
          </div>
        </div>
        {/* salience mini */}
        <div style={{ flex: 2 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 2 }}>
            <span style={{ fontSize: 11, color: '#8c8c97' }}>importanza</span>
            <span style={{ fontSize: 11, color: '#8c8c97' }}>{salPct}%</span>
          </div>
          <div style={{ height: 3, background: 'rgba(255,255,255,0.05)', borderRadius: 2 }}>
            <div style={{
              width: `${salPct}%`, height: '100%', borderRadius: 2,
              background: CLR.learning,
            }} />
          </div>
        </div>
      </div>
    </div>
  )
}

function PostProcessSection({ trace }: { trace: PipelineTrace }) {
  const done = trace.post_interact_complete
  const ds   = trace.drive_scores
  const err  = trace.prediction_error

  return (
    <PhaseCard color={CLR.postprocess} label="Dopo la risposta" icon="◈"
      loading={!done}
      badge={done ? 'conclusa' : undefined}
      badgeClr={CLR.postprocess}>

      {!done && (
        <p style={{ fontSize: 11, color: '#8c8c97', fontStyle: 'italic', marginBottom: 8 }}>
          Valutazione in corso…
        </p>
      )}

      {done && (
        <>
          {/* Drive scores */}
          {Object.keys(ds).length > 0 && (
            <>
              <span style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
                Pulsioni aggiornate
              </span>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px', marginTop: 5 }}>
                {Object.entries(ds).map(([k, v]) => (
                  <Bar key={k} label={DRIVE_LABELS[k] ?? k} value={Math.max(0, v)} color={DRIVE_COLORS[k] ?? CLR.slate} />
                ))}
              </div>
              <Divider />
            </>
          )}

          {/* Prediction error */}
          {err !== null && err !== undefined && (
            <Bar label="Errore di previsione" value={err} color={err > 0.5 ? CLR.postprocess : CLR.retrieval} />
          )}

          {/* Valence / Arousal after */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px', marginTop: 4 }}>
            {trace.valence_after !== null && trace.valence_after !== undefined && (
              <Bar label="Umore dopo"  value={(trace.valence_after + 1) / 2}  color={CLR.prediction} />
            )}
            {trace.arousal_after !== null && trace.arousal_after !== undefined && (
              <Bar label="Attivazione dopo"  value={trace.arousal_after}            color={CLR.learning} />
            )}
          </div>

          {/* Identity drift + response length */}
          <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
            <Chip text={`deriva: ${trace.identity_drift.toFixed(3)}`}  color={CLR.postprocess} />
            {trace.response_length !== null && trace.response_length !== undefined &&
              <Chip text={`${trace.response_length} caratteri`} color={CLR.slate} />
            }
          </div>
        </>
      )}
    </PhaseCard>
  )
}

// ── State-change summary (response transform delta) ──────────────────────────
function DeltaSummary({ trace }: { trace: PipelineTrace }) {
  const done         = trace.post_interact_complete
  const valenceDelta = done && trace.valence_after !== null
    ? trace.valence_after! - trace.valence_before
    : null
  const arousalDelta = done && trace.arousal_after !== null
    ? trace.arousal_after! - trace.arousal_before
    : null

  const styleHint = trace.personalization.style_hint
  const priorCount = trace.learning_priors.workspace_items.length
  const wsCount    = trace.workspace_items.length

  return (
    <div style={{
      background:   'rgba(255,255,255,0.02)',
      border:       '1px solid rgba(255,255,255,0.06)',
      borderRadius: 10, padding: '12px 16px', marginBottom: 10,
    }}>
      <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 8 }}>
        In sintesi
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
        <Chip text={`${priorCount} indicazioni apprese`} color={CLR.learning} />
        <Chip text={`${wsCount} elementi in primo piano`}    color={CLR.workspace} />
        {styleHint && <Chip text={styleHint.length > 30 ? styleHint.slice(0, 30) + '…' : styleHint} color={CLR.personalization} />}
        {valenceDelta !== null && (
          <Chip
            text={`umore ${valenceDelta >= 0 ? '+' : ''}${valenceDelta.toFixed(2)}`}
            color={valenceDelta >= 0 ? CLR.retrieval : CLR.postprocess}
          />
        )}
        {arousalDelta !== null && (
          <Chip
            text={`attivazione ${arousalDelta >= 0 ? '+' : ''}${arousalDelta.toFixed(2)}`}
            color={CLR.learning}
          />
        )}
      </div>
    </div>
  )
}

// ── Empty / loading state ─────────────────────────────────────────────────────
function EmptyState() {
  return (
    <div style={{
      display:        'flex', flexDirection: 'column', alignItems: 'center',
      justifyContent: 'center', height: '100%', gap: 14, padding: 40,
    }}>
      <div style={{
        width: 56, height: 56, borderRadius: '50%',
        background:  `linear-gradient(135deg, ${rgb(CLR.retrieval, 0.15)}, ${rgb(CLR.prediction, 0.15)})`,
        border:      `2px solid ${rgb(CLR.retrieval, 0.25)}`,
        display:     'flex', alignItems: 'center', justifyContent: 'center',
        fontSize:    24, color: CLR.retrieval,
      }}>◈</div>
      <div style={{ textAlign: 'center' }}>
        <p style={{ fontSize: 14, fontWeight: 600, color: '#a9a9b4', margin: 0 }}>
          Ancora nessun messaggio
        </p>
        <p style={{ fontSize: 12, color: '#8c8c97', marginTop: 4 }}>
          Scrivi in chat e qui vedi come nasce la risposta
        </p>
      </div>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

interface Props {
  active: boolean
}

export default function PipelinePanel({ active }: Props) {
  const { trace } = usePipelineTrace(active)

  if (!trace) return <EmptyState />

  // Format timestamp
  const ts = new Date(trace.timestamp)
  const timeStr = ts.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  const idShort  = trace.interaction_id.slice(-8)

  return (
    <>
      {/* pulse keyframes (injected once) */}
      <style>{`
        @keyframes ppPulse {
          0%, 100% { opacity: 1; transform: scale(1); }
          50%       { opacity: .4; transform: scale(.75); }
        }
      `}</style>

      {/* panel */}
      <div style={{
        height:    '100%',
        overflowY: 'auto',
        padding:   '16px 16px 40px',
      }}>
        {/* ── Header ── */}
        <div style={{
          display:       'flex', alignItems: 'center', gap: 10,
          marginBottom:  14, paddingBottom: 12,
          borderBottom:  '1px solid rgba(255,255,255,0.06)',
        }}>
          <div style={{
            width:      30, height: 30, borderRadius: '50%',
            background: `linear-gradient(135deg, ${CLR.retrieval}, ${CLR.prediction})`,
            display:    'flex', alignItems: 'center', justifyContent: 'center',
            fontSize:   14, color: '#fff', flexShrink: 0,
          }}>◈</div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: '#ececf1' }}>Percorso della risposta</div>
            <div style={{ fontSize: 11, color: '#8c8c97', marginTop: 1 }}>
              {timeStr} · id:{idShort}
            </div>
            {trace.step_times?.total_ms != null && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 5 }}>
                {trace.step_times.retrieval_ms != null && (
                  <Chip text={`ricordi ${trace.step_times.retrieval_ms} ms`} color={CLR.retrieval} />
                )}
                {trace.step_times.generation_ms != null && (
                  <Chip text={`risposta ${trace.step_times.generation_ms} ms`} color={CLR.prediction} />
                )}
                <Chip text={`${trace.step_times.total_ms} ms in tutto`} color={CLR.slate} />
              </div>
            )}
          </div>
          {/* post_interact status dot */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
            <span style={{
              width: 7, height: 7, borderRadius: '50%',
              background:  trace.post_interact_complete ? CLR.personalization : CLR.learning,
              boxShadow:   trace.post_interact_complete
                ? `0 0 6px ${rgb(CLR.personalization, 0.5)}`
                : `0 0 6px ${rgb(CLR.learning, 0.5)}`,
              animation:   trace.post_interact_complete ? 'none' : 'ppPulse 1.2s infinite',
            }} />
            <span style={{ fontSize: 11, color: '#8c8c97' }}>
              {trace.post_interact_complete ? 'concluso' : 'in corso'}
            </span>
          </div>
        </div>

        {/* ── Response transform summary ── */}
        <DeltaSummary trace={trace} />

        {/* ── Phase timeline ── */}
        <div style={{ position: 'relative' }}>
          {/* vertical connector line */}
          <div style={{
            position:   'absolute', left: 14, top: 24, bottom: 24,
            width:       2, background: 'rgba(255,255,255,0.04)',
            borderRadius: 1, zIndex: 0,
          }} />

          <div style={{ position: 'relative', zIndex: 1 }}>
            <RetrievalSection       trace={trace} />
            <SelfPredictionSection  trace={trace} />
            <LearningSection        trace={trace} />
            <PersonalizationSection trace={trace} />
            <WorkspaceSection       trace={trace} />
            <PostProcessSection     trace={trace} />
          </div>
        </div>

        {/* ── Before/after state snapshot ── */}
        {trace.post_interact_complete && (
          <div style={{
            background:   'rgba(255,255,255,0.02)',
            border:       '1px solid rgba(255,255,255,0.06)',
            borderRadius: 10, padding: '12px 16px', marginTop: 4,
          }}>
            <div style={{ fontSize: 11, color: '#8c8c97', textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 8 }}>
              Stato prima e dopo
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 24px' }}>
              <div>
                <span style={{ fontSize: 11, color: '#8c8c97' }}>Umore prima / dopo</span>
                <div style={{ fontSize: 13, fontWeight: 600, color: '#ececf1', marginTop: 2 }}>
                  {trace.valence_before.toFixed(3)}
                  <span style={{ color: '#8c8c97', margin: '0 4px' }}>→</span>
                  {trace.valence_after?.toFixed(3) ?? '—'}
                </div>
              </div>
              <div>
                <span style={{ fontSize: 11, color: '#8c8c97' }}>Attivazione prima / dopo</span>
                <div style={{ fontSize: 13, fontWeight: 600, color: '#ececf1', marginTop: 2 }}>
                  {trace.arousal_before.toFixed(3)}
                  <span style={{ color: '#8c8c97', margin: '0 4px' }}>→</span>
                  {trace.arousal_after?.toFixed(3) ?? '—'}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </>
  )
}
