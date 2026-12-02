import { useRef, useState } from 'react'
import { ApiError, precheckFile } from '../api'
import type { Api } from '../api'
import { formatBytes } from '../citations'
import type { DocumentInfo } from '../types'

interface Upload {
  key: string
  name: string
  progress: number
  error?: string
  note?: string
  done?: boolean
}

const STATUS_LABEL: Record<DocumentInfo['status'], string> = {
  uploaded: 'Queued',
  processing: 'Processing…',
  extracted: 'Embedding…',
  embedded: 'Ready',
  failed: 'Failed',
}

interface Props {
  api: Api
  docs: DocumentInfo[]
  loading: boolean
  scope: Set<string>
  onScopeChange: (s: Set<string>) => void
  onChanged: () => void
}

export function DocumentsPanel({ api, docs, loading, scope, onScopeChange, onChanged }: Props) {
  const [uploads, setUploads] = useState<Upload[]>([])
  const [dragging, setDragging] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  const patch = (key: string, p: Partial<Upload>) =>
    setUploads((u) => u.map((x) => (x.key === key ? { ...x, ...p } : x)))

  async function handleFiles(files: FileList | File[]) {
    for (const file of Array.from(files)) {
      const key = `${file.name}-${file.size}-${Date.now()}-${Math.random()}`
      const problem = precheckFile(file)
      setUploads((u) => [{ key, name: file.name, progress: 0, error: problem ?? undefined }, ...u])
      if (problem) continue
      try {
        const doc = await api.uploadDocument(file, (f) => patch(key, { progress: f }))
        patch(key, { progress: 1, done: true, note: doc.duplicate ? 'Already uploaded: reusing the existing copy.' : undefined })
        onChanged()
      } catch (e) {
        patch(key, { error: e instanceof ApiError ? e.message : 'Upload failed.' })
      }
    }
  }

  async function remove(d: DocumentInfo) {
    if (!window.confirm(`Delete "${d.filename}"? This removes the file, its text and its embeddings.`)) return
    setDeleteError(null)
    try {
      await api.deleteDocument(d.id)
      if (scope.has(d.id)) {
        const next = new Set(scope)
        next.delete(d.id)
        onScopeChange(next)
      }
      onChanged()
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : 'Delete failed.')
    }
  }

  function toggle(id: string) {
    const next = new Set(scope)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    onScopeChange(next)
  }

  return (
    <section className="panel" aria-label="Documents">
      <h2>Documents</h2>
      <div
        className={`dropzone${dragging ? ' dragging' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); void handleFiles(e.dataTransfer.files) }}
      >
        <p>Drop files here</p>
        <button type="button" onClick={() => input.current?.click()}>Choose files</button>
        <p className="hint">PDF, DOCX, TXT or CSV · up to 20 MB</p>
        <input
          ref={input} type="file" multiple hidden aria-label="Upload documents"
          accept=".pdf,.docx,.txt,.csv"
          onChange={(e) => { if (e.target.files) void handleFiles(e.target.files); e.target.value = '' }}
        />
      </div>

      {uploads.length > 0 && (
        <ul className="uploads" aria-label="Uploads">
          {uploads.slice(0, 5).map((u) => (
            <li key={u.key} className={u.error ? 'error' : ''}>
              <span className="name">{u.name}</span>
              {u.error ? <span role="alert">{u.error}</span> : u.done ? <span>{u.note ?? 'Uploaded'}</span> : (
                <progress value={u.progress} max={1} aria-label={`Uploading ${u.name}`} />
              )}
            </li>
          ))}
        </ul>
      )}
      {deleteError && <p role="alert" className="error-text">{deleteError}</p>}

      {scope.size > 0 && (
        <p className="scope-note">
          Questions limited to {scope.size} selected document{scope.size > 1 ? 's' : ''}.{' '}
          <button type="button" className="link" onClick={() => onScopeChange(new Set())}>Clear</button>
        </p>
      )}

      {loading && docs.length === 0 ? <p className="muted">Loading…</p> : docs.length === 0 ? (
        <p className="muted empty">No documents yet. Upload an invoice or contract to begin.</p>
      ) : (
        <ul className="docs">
          {docs.map((d) => (
            <li key={d.id} className="doc">
              <input
                type="checkbox" checked={scope.has(d.id)} disabled={d.status !== 'embedded'}
                onChange={() => toggle(d.id)} aria-label={`Limit questions to ${d.filename}`}
                title={d.status === 'embedded' ? 'Limit questions to this document' : 'Available once processing finishes'}
              />
              <div className="doc-main">
                <div className="doc-title" title={d.filename}>{d.filename}</div>
                <div className="doc-meta">
                  <span className={`badge ${d.status}`}>{STATUS_LABEL[d.status]}</span>
                  {d.detected_type && d.detected_type !== 'other' && <span className="tag">{d.detected_type}</span>}
                  <span>{d.kind.toUpperCase()} · {formatBytes(d.size_bytes)}{d.page_count ? ` · ${d.page_count} p` : ''}</span>
                </div>
                {d.status === 'failed' && <div className="error-text" role="alert">{d.error_message ?? 'Processing failed.'}</div>}
                {d.warnings.map((w) => <div key={w} className="warn-text">{w}</div>)}
              </div>
              <button type="button" className="icon" aria-label={`Delete ${d.filename}`} onClick={() => void remove(d)}>✕</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
