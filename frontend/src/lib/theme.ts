import type React from 'react'

/**
 * Colours and names of the things ECHO shows. A drive or an agent keeps the
 * same colour in every chart. The order of the hues matters: neighbours were
 * checked for colour-blind separation on the card surface.
 */

export const DRIVE_COLORS: Record<string, string> = {
  coherence:   '#338ced',
  curiosity:   '#e76624',
  stability:   '#00a888',
  competence:  '#d28e05',
  compression: '#e24d8b',
}

export const DRIVE_LABELS: Record<string, string> = {
  coherence:   'Coerenza',
  curiosity:   'Curiosità',
  stability:   'Stabilità',
  competence:  'Competenza',
  compression: 'Compressione',
}

export const DRIVE_HINTS: Record<string, string> = {
  coherence:   'Quanto le convinzioni vanno d’accordo tra loro',
  curiosity:   'Spinta a esplorare argomenti nuovi',
  stability:   'Quanto l’identità resta costante nel tempo',
  competence:  'Fiducia nel saper rispondere bene',
  compression: 'Spinta a riassumere i ricordi in schemi',
}

export const AGENT_COLORS: Record<string, string> = {
  analyst:      '#338ced',
  explorer:     '#e76624',
  archivist:    '#00a888',
  social_self:  '#d28e05',
  planner:      '#e24d8b',
  orchestrator: '#0aac23',
  skeptic:      '#9887ef',
}

export const AGENT_LABELS: Record<string, string> = {
  analyst:      'Analista',
  explorer:     'Esploratore',
  archivist:    'Archivista',
  social_self:  'Sé sociale',
  planner:      'Pianificatore',
  orchestrator: 'Orchestratore',
  skeptic:      'Scettico',
}

export const SERIES = { first: '#338ced', second: '#e76624' }

export const CHART = {
  grid: '#2a2a31',
  axis: '#8c8c97',
  tick: { fill: '#8c8c97', fontSize: 11 },
}

export const TOOLTIP_STYLE: React.CSSProperties = {
  background: '#232329',
  border: '1px solid #3a3a44',
  borderRadius: 8,
  fontSize: 12,
  color: '#ececf1',
  padding: '8px 12px',
}

/** Emotional valence (-1…1) in words. */
export function moodOf(valence: number): string {
  if (valence < -0.5) return 'In difficoltà'
  if (valence < -0.2) return 'Inquieto'
  if (valence < 0.05) return 'Neutro'
  if (valence < 0.3) return 'Calmo'
  if (valence < 0.6) return 'Soddisfatto'
  return 'Entusiasta'
}
