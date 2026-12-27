/** ECHO's mark: a voice and its echoes. */
export default function EchoMark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
      <circle cx="5.5" cy="12" r="2.2" fill="currentColor" stroke="none" />
      <path d="M10.5 7.6a6.3 6.3 0 0 1 0 8.8" />
      <path d="M14.4 4.6a10.6 10.6 0 0 1 0 14.8" opacity=".62" />
      <path d="M18.3 1.9a15 15 0 0 1 0 20.2" opacity=".32" />
    </svg>
  )
}
