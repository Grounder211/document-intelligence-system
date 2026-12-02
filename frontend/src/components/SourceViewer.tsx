import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../api'
import type { Api } from '../api'
import type { Citation } from '../types'

export function SourceViewer({ api, citation, onClose }: { api: Api; citation: Citation; onClose: () => void }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const mark = useRef<HTMLElement>(null)

  useEffect(() => {
    let live = true
    api.getPages(citation.document_id)
      .then((pages) => live && setText(pages.find((p) => p.page_number === citation.page_number)?.text ?? ''))
      .catch((e) => live && setError(e instanceof ApiError ? e.message : 'Could not load the document.'))
    return () => { live = false }
  }, [api, citation.document_id, citation.page_number])

  useEffect(() => { mark.current?.scrollIntoView?.({ block: 'center' }) }, [text])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const at = text ? text.indexOf(citation.snippet) : -1
  return (
    <aside className="viewer" role="dialog" aria-label={`Source: ${citation.filename}, page ${citation.page_number}`}>
      <header>
        <div>
          <strong>{citation.filename}</strong>
          <div className="muted">Page {citation.page_number} · match {(citation.similarity * 100).toFixed(0)}%</div>
        </div>
        <button type="button" className="icon" onClick={onClose} aria-label="Close source">✕</button>
      </header>
      <div className="viewer-body">
        {error ? <p role="alert" className="error-text">{error}</p> : text === null ? <p className="muted">Loading…</p> : at >= 0 ? (
          <pre>
            {text.slice(0, at)}
            <mark ref={mark}>{citation.snippet}</mark>
            {text.slice(at + citation.snippet.length)}
          </pre>
        ) : <pre>{text || 'This page has no text.'}</pre>}
      </div>
    </aside>
  )
}
