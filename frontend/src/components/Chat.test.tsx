import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api'
import type { Api } from '../api'
import type { AskResponse } from '../types'
import { Chat } from './Chat'

const answer: AskResponse = {
  answer: 'The total is 3,312.00 EUR [1].', abstained: false, abstain_reason: null, model: 'claude-opus-5-5',
  usage: { input_tokens: 900, output_tokens: 30, estimated_cost_usd: 0.0042 }, timings_ms: {}, request_id: 'r1',
  citations: [{ ref: 1, document_id: 'd1', filename: 'INV-2026-001.pdf', page_number: 1, snippet: 'Total', similarity: 0.8 }],
}
const apiWith = (ask: unknown) => ({ ask }) as unknown as Api

describe('Chat', () => {
  it('shows a cited answer, opens the source on citation click, and sends the scope', async () => {
    const ask = vi.fn().mockResolvedValue(answer)
    const onOpen = vi.fn()
    render(<Chat api={apiWith(ask)} scope={new Set(['d1'])} hasDocs onOpenSource={onOpen} />)
    await userEvent.type(screen.getByLabelText('Question'), 'What is the total?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText(/3,312.00 EUR/)).toBeInTheDocument()
    expect(ask).toHaveBeenCalledWith('What is the total?', ['d1'])
    expect(screen.getByText(/INV-2026-001.pdf/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Open source 1: INV-2026-001.pdf, page 1/ }))
    expect(onOpen).toHaveBeenCalledWith(answer.citations[0])
    expect(screen.getByText(/claude-opus-5-5/)).toBeInTheDocument()
  })

  it('renders abstentions distinctly with no sources', async () => {
    const ask = vi.fn().mockResolvedValue({ ...answer, abstained: true, citations: [], answer: "I couldn't find enough information." })
    render(<Chat api={apiWith(ask)} scope={new Set()} hasDocs onOpenSource={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Question'), 'capital of France?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText('Not found in your documents')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Sources' })).not.toBeInTheDocument()
  })

  it('shows server errors and recovers', async () => {
    const ask = vi.fn().mockRejectedValue(new ApiError(503, 'llm_unavailable', 'The language model is currently unavailable.'))
    render(<Chat api={apiWith(ask)} scope={new Set()} hasDocs onOpenSource={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Question'), 'hello?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('currently unavailable')
    await waitFor(() => expect(screen.getByLabelText('Question')).toBeEnabled())
  })

  it('is disabled until a document is ready', () => {
    render(<Chat api={apiWith(vi.fn())} scope={new Set()} hasDocs={false} onOpenSource={vi.fn()} />)
    expect(screen.getByLabelText('Question')).toBeDisabled()
    expect(screen.getByText(/Upload a document first/)).toBeInTheDocument()
  })

  it('does not link citation markers the server did not return', async () => {
    const ask = vi.fn().mockResolvedValue({ ...answer, answer: 'Claim [1] and bogus [7].' })
    render(<Chat api={apiWith(ask)} scope={new Set()} hasDocs onOpenSource={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Question'), 'q')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await screen.findByText(/Claim/)
    expect(screen.getAllByRole('button', { name: /Open source 1/ }).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: /Open source 7/ })).not.toBeInTheDocument()
    expect(screen.getByText('[7]')).toBeInTheDocument()
  })
})
