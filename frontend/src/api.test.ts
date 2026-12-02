import { describe, expect, it, vi } from 'vitest'
import { ApiError, createApi, precheckFile } from './api'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })

describe('api client', () => {
  it('sends the user header and parses JSON', async () => {
    const f = vi.fn().mockResolvedValue(json(200, [{ id: 'd1' }]))
    const docs = await createApi('alice', f as unknown as typeof fetch).listDocuments()
    expect(docs).toEqual([{ id: 'd1' }])
    const [url, init] = f.mock.calls[0]
    expect(url).toBe('/api/v1/documents')
    expect(init.headers['X-User-Id']).toBe('alice')
  })

  it('maps structured server errors to ApiError', async () => {
    const f = vi.fn().mockResolvedValue(json(503, { detail: { code: 'llm_unavailable', message: 'Model is down.' } }))
    await expect(createApi('a', f as unknown as typeof fetch).ask('hi')).rejects.toMatchObject({
      status: 503, code: 'llm_unavailable', message: 'Model is down.',
    })
  })

  it('handles validation arrays and non-JSON failures', async () => {
    const v = vi.fn().mockResolvedValue(json(422, { detail: [{ msg: 'x' }] }))
    await expect(createApi('a', v as unknown as typeof fetch).ask('hi')).rejects.toMatchObject({ code: 'validation_error' })
    const h = vi.fn().mockResolvedValue(new Response('<html>bad gateway</html>', { status: 502 }))
    await expect(createApi('a', h as unknown as typeof fetch).listDocuments()).rejects.toMatchObject({ status: 502 })
  })

  it('reports an unreachable backend clearly', async () => {
    const f = vi.fn().mockRejectedValue(new TypeError('fetch failed'))
    const err = await createApi('a', f as unknown as typeof fetch).listDocuments().catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.code).toBe('network_error')
  })

  it('posts questions with optional document scope and handles 204 delete', async () => {
    const f = vi.fn().mockResolvedValueOnce(json(200, { answer: 'x' })).mockResolvedValueOnce(json(200, { answer: 'y' }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    const api = createApi('a', f as unknown as typeof fetch)
    await api.ask('q', ['d1'])
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({ question: 'q', document_ids: ['d1'] })
    await api.ask('q', [])
    expect(JSON.parse(f.mock.calls[1][1].body).document_ids).toBeNull()
    await expect(api.deleteDocument('d/1')).resolves.toBeUndefined()
  })
})

describe('precheckFile', () => {
  const file = (name: string, size = 10) => new File([new Uint8Array(size)], name)
  it('accepts supported types', () => expect(precheckFile(file('a.PDF'))).toBeNull())
  it('rejects unsupported, empty and oversize files', () => {
    expect(precheckFile(file('a.exe'))).toMatch(/Unsupported/)
    expect(precheckFile(file('a.txt', 0))).toMatch(/empty/)
    const big = new File([''], 'a.txt')
    Object.defineProperty(big, 'size', { value: 21 * 1024 * 1024 })
    expect(precheckFile(big)).toMatch(/20 MB/)
  })
})
