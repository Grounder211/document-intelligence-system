import { useEffect, useState } from 'react'
import type { Api } from '../api'
import type { InvoiceInfo, InvoiceSummaryRow } from '../types'

function money(v: string | null, cur: string | null) {
  if (v === null) return '—'
  const n = Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  return `${cur ?? ''} ${n}`.trim()
}

export function InvoicesPanel({ api, refreshKey }: { api: Api; refreshKey: string }) {
  const [rows, setRows] = useState<InvoiceInfo[] | null>(null)
  const [summary, setSummary] = useState<InvoiceSummaryRow[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    Promise.all([api.listInvoices(), api.invoiceSummary()])
      .then(([r, s]) => { if (!cancelled) { setRows(r); setSummary(s); setError(null) } })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : 'Could not load invoices.') })
    return () => { cancelled = true }
  }, [api, refreshKey])

  if (error) return <div className="banner" role="alert">{error}</div>
  if (rows === null) return <p className="muted">Loading invoices…</p>
  if (rows.length === 0) return <p className="muted">No invoices detected yet. Upload an invoice PDF to see its extracted fields here.</p>

  return (
    <section aria-label="Invoices" className="invoices">
      <ul className="summary" aria-label="Totals by currency">
        {summary.map((s) => (
          <li key={s.group}>
            <strong>{money(s.total_sum, s.currency ?? 'unknown')}</strong>
            <span className="muted"> · {s.invoice_count} invoice{s.invoice_count === 1 ? '' : 's'}</span>
            {s.needs_review_count > 0 && <span className="badge warn"> {s.needs_review_count} need review</span>}
          </li>
        ))}
      </ul>
      <table>
        <thead><tr><th>Invoice</th><th>Supplier</th><th>Customer</th><th>Issued</th><th>Due</th><th>Total</th><th /></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.document_id}>
              <td>{r.invoice_number ?? r.filename}</td>
              <td>{r.supplier ?? '—'}</td>
              <td>{r.customer ?? '—'}</td>
              <td>{r.issue_date ?? '—'}</td>
              <td>{r.due_date ?? '—'}</td>
              <td>{money(r.total_amount, r.currency)}</td>
              <td>{r.needs_review && <span className="badge warn" title={r.warnings.join(', ')}>Needs review</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
