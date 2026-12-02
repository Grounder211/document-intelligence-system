import type { Alias, AskResponse, DocumentInfo, InvoiceInfo, InvoiceSummaryRow, PageInfo } from './types'

export class ApiError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024
export const ALLOWED_EXTENSIONS = ['.pdf', '.docx', '.txt', '.csv']

/** Mirrors the server's checks so users get instant feedback. The server remains the authority. */
export function precheckFile(file: File): string | null {
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!ALLOWED_EXTENSIONS.includes(ext)) return `Unsupported type. Allowed: ${ALLOWED_EXTENSIONS.join(', ')}`
  if (file.size === 0) return 'The file is empty.'
  if (file.size > MAX_UPLOAD_BYTES) return 'File is larger than 20 MB.'
  return null
}

function toApiError(status: number, body: unknown): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const d = detail as { code?: string; message?: string }
    return new ApiError(status, d.code ?? 'error', d.message ?? 'Request failed.')
  }
  if (Array.isArray(detail)) return new ApiError(status, 'validation_error', 'The request was invalid.')
  return new ApiError(status, 'error', `Request failed (${status}).`)
}

export function createApi(userId: string, fetchImpl: typeof fetch = (...a) => fetch(...a)) {
  const headers = { 'X-User-Id': userId }

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    let res: Response
    try {
      res = await fetchImpl(path, { ...init, headers: { ...headers, ...(init.headers ?? {}) } })
    } catch {
      throw new ApiError(0, 'network_error', 'Cannot reach the server. Is the backend running?')
    }
    if (res.status === 204) return undefined as T
    const body = await res.json().catch(() => null)
    if (!res.ok) throw toApiError(res.status, body)
    return body as T
  }

  return {
    listDocuments: () => request<DocumentInfo[]>('/api/v1/documents'),
    getPages: (id: string) => request<PageInfo[]>(`/api/v1/documents/${encodeURIComponent(id)}/pages`),
    deleteDocument: (id: string) => request<void>(`/api/v1/documents/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    listInvoices: () => request<InvoiceInfo[]>('/api/v1/invoices'),
    invoiceSummary: () => request<InvoiceSummaryRow[]>('/api/v1/invoices/summary?group_by=currency'),
    listAliases: () => request<Alias[]>('/api/v1/aliases'),
    setAlias: (alias: string, canonical: string) =>
      request<Alias & { invoices_updated: number }>('/api/v1/aliases', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ alias, canonical }) }),
    deleteAlias: (alias: string) => request<void>(`/api/v1/aliases/${encodeURIComponent(alias)}`, { method: 'DELETE' }),
    ask: (question: string, documentIds?: string[]) =>
      request<AskResponse>('/api/v1/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question, document_ids: documentIds && documentIds.length ? documentIds : null }),
      }),
    /** XHR (not fetch) because fetch cannot report upload progress. */
    uploadDocument(file: File, onProgress: (fraction: number) => void): Promise<DocumentInfo> {
      return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest()
        xhr.open('POST', '/api/v1/documents')
        xhr.setRequestHeader('X-User-Id', userId)
        xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total)
        xhr.onerror = () => reject(new ApiError(0, 'network_error', 'Cannot reach the server. Is the backend running?'))
        xhr.onload = () => {
          let body: unknown = null
          try { body = JSON.parse(xhr.responseText) } catch { /* non-JSON error body */ }
          if (xhr.status >= 200 && xhr.status < 300) resolve(body as DocumentInfo)
          else reject(toApiError(xhr.status, body))
        }
        const form = new FormData()
        form.append('file', file)
        xhr.send(form)
      })
    },
  }
}

export type Api = ReturnType<typeof createApi>
