import type React from 'react'
import { useEffect, useRef, useState } from 'react'
import { setToken } from '../api'

/** Asks for API_TOKEN when the backend refuses the requests of this browser. */
export default function TokenDialog() {
  const ref = useRef<HTMLDialogElement>(null)
  const [value, setValue] = useState('')

  useEffect(() => { ref.current?.showModal() }, [])

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    setToken(value.trim())
    window.location.reload()
  }

  return (
    <dialog ref={ref} className="token-dialog" onCancel={(e) => e.preventDefault()}>
      <form onSubmit={save}>
        <h2>Serve il token di accesso</h2>
        <p>È il valore di <code>API_TOKEN</code> nel file <code>.env</code> del computer su cui gira ECHO. Resta salvato in questo browser.</p>
        <input type="password" autoFocus autoComplete="current-password" value={value} onChange={(e) => setValue(e.target.value)} aria-label="Token di accesso" />
        <button className="btn btn--primary" disabled={!value.trim()}>Entra</button>
      </form>
    </dialog>
  )
}
