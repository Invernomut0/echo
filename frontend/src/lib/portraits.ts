import consolidating from '../assets/echo-states/consolidating.webp'
import drawing from '../assets/echo-states/drawing.webp'
import idle from '../assets/echo-states/idle.webp'
import reflecting from '../assets/echo-states/reflecting.webp'
import sleeping from '../assets/echo-states/sleeping.webp'
import thinking from '../assets/echo-states/thinking.webp'
import tool from '../assets/echo-states/tool.webp'
import wiki from '../assets/echo-states/wiki.webp'
import working from '../assets/echo-states/working.webp'
import type { ActivityState } from '../api'

export const PORTRAITS = {
  thinking, working, reflecting, sleeping, idle, tool, drawing, consolidating, wiki,
} as const
export type Portrait = keyof typeof PORTRAITS

const BY_STATE: Record<ActivityState, Portrait> = {
  idle: 'idle',
  answering: 'thinking',
  tool: 'working',
  acting: 'working',
  researching: 'thinking',
  consolidating: 'consolidating',
  dreaming: 'sleeping',
  drawing: 'drawing',
  evolving: 'working',
  calibrating: 'reflecting',
}

// What the detail says it is busy with: a tool name, or the activities chosen in a heartbeat.
const BY_DETAIL: [RegExp, Portrait][] = [
  [/pytool_(create|update)|creare un tool/i, 'tool'],
  [/wiki/i, 'wiki'],
  [/gallery|disegn/i, 'drawing'],
  [/consolid|ricordi/i, 'consolidating'],
  [/journal|diario|personalit|echo\.md|calibra|chi sono|si chiede/i, 'reflecting'],
]

/** Which picture shows ECHO doing *state*, refined by what *detail* says. */
export function portraitFor(state: ActivityState, detail = ''): Portrait {
  if (state === 'tool' || state === 'acting') {
    for (const [pattern, portrait] of BY_DETAIL) if (pattern.test(detail)) return portrait
  }
  return BY_STATE[state] ?? 'idle'
}
