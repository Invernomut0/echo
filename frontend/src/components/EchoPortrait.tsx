import { PORTRAITS, type Portrait } from '../lib/portraits'

/** ECHO's picture for what it is doing; the pictures cross-fade when the state changes. */
export default function EchoPortrait({ portrait, size = 72, label }: { portrait: Portrait; size?: number; label: string }) {
  return (
    <div className="echo-portrait" style={{ width: size, height: size }} role="img" aria-label={label}>
      {(Object.keys(PORTRAITS) as Portrait[]).map((key) => (
        <img
          key={key}
          src={PORTRAITS[key]}
          alt=""
          className={key === portrait ? 'is-shown' : undefined}
          loading={key === portrait ? 'eager' : 'lazy'}
          decoding="async"
        />
      ))}
    </div>
  )
}
