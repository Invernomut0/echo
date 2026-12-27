const NONE = 'n.d.'
const number = new Intl.NumberFormat('it-IT', { maximumFractionDigits: 1, useGrouping: 'always' } as unknown as Intl.NumberFormatOptions)
const signed = new Intl.NumberFormat('it-IT', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' })
const compact = new Intl.NumberFormat('it-IT', { notation: 'compact', maximumFractionDigits: 1 })

export const fmtNumber = (v: number | null | undefined) => (v == null ? NONE : number.format(v))
export const fmtCompact = (v: number | null | undefined) =>
  v == null ? NONE : v < 100_000 ? number.format(v) : compact.format(v)
/** A value around zero, always with its sign: +0,12. */
export const fmtSigned = (v: number) => signed.format(v)
export const fmtPercent = (v: number | null | undefined) => (v == null ? NONE : `${Math.round(v * 100)}%`)

export function fmtMs(ms: number | null | undefined): string {
  if (ms == null) return NONE
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${number.format(ms / 1000)} s`
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`
}

export const fmtTime = (iso: string) =>
  new Date(iso).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' })

export const fmtDay = (iso: string | Date) =>
  new Date(iso).toLocaleDateString('it-IT', { day: 'numeric', month: 'short' })

/** Time for today, day and time otherwise. */
export function fmtWhen(iso: string): string {
  const d = new Date(iso)
  return d.toDateString() === new Date().toDateString() ? fmtTime(iso) : `${fmtDay(d)}, ${fmtTime(iso)}`
}
