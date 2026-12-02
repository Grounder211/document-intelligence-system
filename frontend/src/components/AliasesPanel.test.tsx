import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AliasesPanel } from './AliasesPanel'
import type { Api } from '../api'

describe('AliasesPanel', () => {
  it('lists, adds and deletes aliases', async () => {
    let list = [{ alias: 'cherry', canonical: 'Xsquare UK Limited' }]
    const api = {
      listAliases: vi.fn(async () => list),
      setAlias: vi.fn(async (a: string, c: string) => { list = [...list, { alias: a.toLowerCase(), canonical: c }]; return { alias: a, canonical: c, invoices_updated: 2 } }),
      deleteAlias: vi.fn(async (a: string) => { list = list.filter((x) => x.alias !== a) }),
    } as unknown as Api
    const onChanged = vi.fn()
    render(<AliasesPanel api={api} onChanged={onChanged} />)
    expect(await screen.findByText(/cherry → Xsquare UK Limited/)).toBeInTheDocument()
    const add = screen.getByRole('button', { name: 'Add' })
    expect(add).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Alias'), 'VCW')
    await userEvent.type(screen.getByLabelText('Canonical name'), 'Very Cosmetics Wholesale')
    await userEvent.click(add)
    expect(await screen.findByText(/2 existing invoices updated/)).toBeInTheDocument()
    expect(api.setAlias).toHaveBeenCalledWith('VCW', 'Very Cosmetics Wholesale')
    expect(onChanged).toHaveBeenCalled()
    await userEvent.click(screen.getByLabelText('Delete alias cherry'))
    await waitFor(() => expect(screen.queryByText(/cherry →/)).not.toBeInTheDocument())
  })
  it('shows server errors', async () => {
    const api = { listAliases: vi.fn().mockResolvedValue([]), setAlias: vi.fn().mockRejectedValue(new Error('Alias and canonical name are the same.')) } as unknown as Api
    render(<AliasesPanel api={api} />)
    await userEvent.type(screen.getByLabelText('Alias'), 'Acme')
    await userEvent.type(screen.getByLabelText('Canonical name'), 'acme')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('same')
  })
})
