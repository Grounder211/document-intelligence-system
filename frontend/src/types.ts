export type DocStatus = 'uploaded' | 'processing' | 'extracted' | 'embedded' | 'failed'

export interface DocumentInfo {
  id: string
  filename: string
  kind: 'pdf' | 'docx' | 'txt' | 'csv'
  size_bytes: number
  status: DocStatus
  detected_type: string | null
  page_count: number | null
  error_code: string | null
  error_message: string | null
  warnings: string[]
  created_at: string
  duplicate: boolean
}

export interface PageInfo {
  page_number: number
  method: string
  text: string
}

export interface Citation {
  ref: number
  document_id: string
  filename: string
  page_number: number
  snippet: string
  similarity: number
}

export interface AskResponse {
  answer: string
  abstained: boolean
  abstain_reason: string | null
  citations: Citation[]
  model: string | null
  usage: { input_tokens?: number; output_tokens?: number; estimated_cost_usd?: number }
  timings_ms: Record<string, number>
  request_id: string
  method?: 'rag' | 'structured_sql'
}

export interface InvoiceInfo {
  document_id: string
  filename: string
  invoice_number: string | null
  customer: string | null
  supplier: string | null
  issue_date: string | null
  due_date: string | null
  currency: string | null
  subtotal: string | null
  vat_rate: string | null
  vat_amount: string | null
  total_amount: string | null
  warnings: string[]
  needs_review: boolean
  source: string
}

export interface InvoiceSummaryRow {
  group: string
  label: string
  currency: string | null
  invoice_count: number
  missing_total: number
  needs_review_count: number
  total_sum: string
}

export interface Alias { alias: string; canonical: string }
