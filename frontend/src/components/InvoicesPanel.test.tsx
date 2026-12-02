import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { InvoicesPanel } from './InvoicesPanel'
import type { Api } from '../api'

const inv = { document_id: 'd1', filename: 'a.pdf', invoice_number: 'INV-1', customer: 'Acme', supplier: 'Globex Ltd', issue_date: '2026-01-01',
  due_date: '2026-02-01', currency: 'EUR', subtotal: '100.00', vat_rate: '20.00', vat_amount: '20.00', total_amount: '120.00',
  warnings: ['arithmetic_mismatch'], needs_review: true, source: 'auto' }

describe('InvoicesPanel', () => {
  it('shows rows, per-currency totals and review badge', async () => {
    const api = { listInvoices: vi.fn().mockResolvedValue([inv]),
      invoiceSummary: vi.fn().mockResolvedValue([{ group: 'EUR', label: 'EUR', currency: 'EUR', invoice_count: 1, missing_total: 0, needs_review_count: 1, total_sum: '120.00' }]) } as unknown as Api
    render(<InvoicesPanel api={api} refreshKey="" />)
    expect(await screen.findByText('INV-1')).toBeInTheDocument()
    expect(screen.getByText('Globex Ltd')).toBeInTheDocument()
    expect(screen.getAllByText(/EUR 120\.00/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/review/i).length).toBeGreaterThan(0)
  })
  it('shows an empty state', async () => {
    const api = { listInvoices: vi.fn().mockResolvedValue([]), invoiceSummary: vi.fn().mockResolvedValue([]) } as unknown as Api
    render(<InvoicesPanel api={api} refreshKey="" />)
    expect(await screen.findByText(/No invoices detected/)).toBeInTheDocument()
  })
})
