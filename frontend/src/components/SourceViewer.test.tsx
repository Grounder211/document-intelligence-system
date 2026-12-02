import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api'
import type { Api } from '../api'
import { SourceViewer } from './SourceViewer'

const citation = { ref: 1, document_id: 'd1', filename: 'a.pdf', page_number: 2, snippet: 'Total Amount Due: 3,312.00', similarity: 0.81 }

describe('SourceViewer', () => {
  it('loads the cited page and highlights the snippet', async () => {
    const getPages = vi.fn().mockResolvedValue([
      { page_number: 1, text: 'other page', method: 'text_layer' },
      { page_number: 2, text: 'Header\nTotal Amount Due: 3,312.00\nFooter', method: 'text_layer' },
    ])
    render(<SourceViewer api={{ getPages } as unknown as Api} citation={citation} onClose={vi.fn()} />)
    const mark = await screen.findByText('Total Amount Due: 3,312.00')
    expect(mark.tagName).toBe('MARK')
    expect(screen.getByText(/Footer/)).toBeInTheDocument()
    expect(screen.queryByText(/other page/)).not.toBeInTheDocument()
    expect(getPages).toHaveBeenCalledWith('d1')
  })

  it('closes on Escape and shows load errors', async () => {
    const onClose = vi.fn()
    const getPages = vi.fn().mockRejectedValue(new ApiError(404, 'not_found', 'Document not found.'))
    render(<SourceViewer api={{ getPages } as unknown as Api} citation={citation} onClose={onClose} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Document not found.')
    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalled()
  })
})
