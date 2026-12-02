import { useCallback, useEffect, useState } from 'react'
import type { Api } from '../api'
import type { Alias } from '../types'

/** Map a brand/trading name to the canonical (legal) name, so totals and questions group correctly. */
export function AliasesPanel({ api, onChanged }: { api: Api; onChanged?: () => void }) {
  const [aliases, setAliases] = useState<Alias[]>([])
  const [alias, setAlias] = useState('')
  const [canonical, setCanonical] = useState('')
  const [msg, setMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => api.listAliases().then(setAliases).catch((e) =>
    setError(e instanceof Error ? e.message : 'Could not load names.')), [api])
  useEffect(() => { void load() }, [load])

  async function add(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true); setError(null); setMsg(null)
    try {
      const r = await api.setAlias(alias.trim(), canonical.trim())
      setMsg(`Saved. ${r.invoices_updated} existing invoice${r.invoices_updated === 1 ? '' : 's'} updated.`)
      setAlias(''); setCanonical('')
      await load(); onChanged?.()
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not save.') } finally { setBusy(false) }
  }

  async function remove(a: string) {
    setError(null); setMsg(null)
    try { await api.deleteAlias(a); await load() } catch (err) { setError(err instanceof Error ? err.message : 'Could not delete.') }
  }

  return (
    <section className="aliases" aria-label="Name aliases">
      <strong>Name aliases</strong>
      <span className="muted"> · brand name → legal name. Deleting an alias does not revert invoices already renamed.</span>
      <form onSubmit={add}>
        <input aria-label="Alias" placeholder="Brand name" value={alias} maxLength={120} onChange={(e) => setAlias(e.target.value)} />
        <input aria-label="Canonical name" placeholder="Legal name" value={canonical} maxLength={120} onChange={(e) => setCanonical(e.target.value)} />
        <button type="submit" className="primary" disabled={busy || alias.trim().length < 2 || canonical.trim().length < 2}>Add</button>
      </form>
      {msg && <p className="muted" role="status">{msg}</p>}
      {error && <div className="banner" role="alert">{error}</div>}
      <ul>
        {aliases.map((a) => (
          <li key={a.alias}>
            <span>{a.alias} → {a.canonical}</span>
            <button type="button" className="icon" aria-label={`Delete alias ${a.alias}`} onClick={() => void remove(a.alias)}>✕</button>
          </li>
        ))}
      </ul>
    </section>
  )
}
