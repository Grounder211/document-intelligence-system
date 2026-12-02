import { useState } from 'react'

export function Login({ onLogin }: { onLogin: (userId: string) => void }) {
  const [value, setValue] = useState('')
  const valid = /^[A-Za-z0-9_-]{1,64}$/.test(value)
  return (
    <main className="login">
      <form
        className="card"
        onSubmit={(e) => {
          e.preventDefault()
          if (valid) onLogin(value)
        }}
      >
        <h1>Document Intelligence</h1>
        <p className="muted">Upload invoices and contracts, then ask questions with cited answers.</p>
        <label htmlFor="user">Dev user id</label>
        <input id="user" value={value} onChange={(e) => setValue(e.target.value)} placeholder="e.g. alice" autoFocus />
        <p className="hint">
          Development sign-in only: documents are isolated per user id. Real authentication replaces this in a later phase.
        </p>
        <button className="primary" disabled={!valid}>Continue</button>
      </form>
    </main>
  )
}
