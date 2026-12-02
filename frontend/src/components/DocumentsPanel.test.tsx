import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Api } from '../api'
import type { DocumentInfo } from '../types'
import { DocumentsPanel } from './DocumentsPanel'

const doc = (over: Partial<DocumentInfo>): DocumentInfo => ({
  id: 'd1', filename: 'a.pdf', kind: 'pdf', size_bytes: 2048, status: 'embedded', detected_type: 'invoice',
  page_count: 1, error_code: null, error_message: null, warnings: [], created_at: '', duplicate: false, ...over,
})

function setup(docs: DocumentInfo[], api: Partial<Api> = {}, scope = new Set<string>()) {
  const onScope = vi.fn(), onChanged = vi.fn()
  render(<DocumentsPanel api={api as Api} docs={docs} loading={false} scope={scope} onScopeChange={onScope} onChanged={onChanged} />)
  return { onScope, onChanged }
}

describe('DocumentsPanel', () => {
  it('shows status, type and error details; only ready docs can be selected', () => {
    setup([
      doc({}),
      doc({ id: 'd2', filename: 'scan.pdf', status: 'failed', error_message: 'No extractable text (likely a scanned PDF).', detected_type: null }),
      doc({ id: 'd3', filename: 'new.pdf', status: 'processing', warnings: ['Pages with little text: [2]'] }),
    ])
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('scanned PDF')
    expect(screen.getByText('Processing…')).toBeInTheDocument()
    expect(screen.getByText(/little text/)).toBeInTheDocument()
    expect(screen.getByLabelText('Limit questions to a.pdf')).toBeEnabled()
    expect(screen.getByLabelText('Limit questions to scan.pdf')).toBeDisabled()
  })

  it('toggles scope selection', async () => {
    const { onScope } = setup([doc({})])
    await userEvent.click(screen.getByLabelText('Limit questions to a.pdf'))
    expect([...onScope.mock.calls[0][0]]).toEqual(['d1'])
  })

  it('rejects bad files client-side without calling the server', async () => {
    const upload = vi.fn()
    setup([], { uploadDocument: upload })
    await userEvent.upload(screen.getByLabelText('Upload documents'), new File(['x'], 'virus.exe'), { applyAccept: false })
    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported type')
    expect(upload).not.toHaveBeenCalled()
  })

  it('uploads, reports progress outcome and refreshes; flags duplicates', async () => {
    const upload = vi.fn().mockImplementation(async (_f: File, p: (n: number) => void) => { p(0.5); return doc({ duplicate: true }) })
    const { onChanged } = setup([], { uploadDocument: upload })
    await userEvent.upload(screen.getByLabelText('Upload documents'), new File(['hello'], 'a.txt'))
    expect(await screen.findByText(/Already uploaded/)).toBeInTheDocument()
    expect(onChanged).toHaveBeenCalled()
  })

  it('confirms before deleting and deletes only on yes', async () => {
    const del = vi.fn().mockResolvedValue(undefined)
    const { onChanged } = setup([doc({})], { deleteDocument: del })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    await userEvent.click(screen.getByLabelText('Delete a.pdf'))
    expect(del).not.toHaveBeenCalled()
    await userEvent.click(screen.getByLabelText('Delete a.pdf'))
    await waitFor(() => expect(del).toHaveBeenCalledWith('d1'))
    expect(onChanged).toHaveBeenCalled()
    confirm.mockRestore()
  })
})
