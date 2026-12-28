import type { ActivityState } from '../api'

/** ECHO's mark: a voice and its echoes. With a *state*, it moves the way ECHO is busy. */
export default function EchoMark({ size = 20, state }: { size?: number; state?: ActivityState }) {
  return (
    <svg
      width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden
      className={state ? `echo-mark echo-mark--${state}` : undefined}
    >
      <circle className="echo-mark-dot" cx="5.5" cy="12" r="2.2" fill="currentColor" stroke="none" />
      <path className="echo-mark-r1" d="M10.5 7.6a6.3 6.3 0 0 1 0 8.8" />
      <path className="echo-mark-r2" d="M14.4 4.6a10.6 10.6 0 0 1 0 14.8" opacity=".62" />
      <path className="echo-mark-r3" d="M18.3 1.9a15 15 0 0 1 0 20.2" opacity=".32" />
    </svg>
  )
}
