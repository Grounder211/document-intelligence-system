import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../api'
import type { Api } from '../api'
import { splitAnswer } from '../citations'
import type { AskResponse, Citation } from '../types'

type Msg =
  | { role: 'user'; text: string }
  | { role: 'assistant'; resp: AskResponse }
  | { role: 'error'; text: string }

const EXAMPLES = [
  'What is the total amount due on each invoice?',
  'Which customer is on invoice INV-2026-002?',
  'What are the payment terms in the agreement?',
]

interface Props {
  api: Api
  scope: Set<string>
  hasDocs: boolean
  onOpenSource: (c: Citation) => void
}

export function Chat({ api, scope, hasDocs, onOpenSource }: Props) {
  const [messages, setMessages] = useState<Msg[]>([])
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => { end.current?.scrollIntoView?.({ block: 'end' }) }, [messages, busy])

  async function send(q: string) {
    const text = q.trim()
    if (!text || busy) return
    setQuestion('')
    setMessages((m) => [...m, { role: 'user', text }])
    setBusy(true)
    try {
      const resp = await api.ask(text, [...scope])
      setMessages((m) => [...m, { role: 'assistant', resp }])
    } catch (e) {
      setMessages((m) => [...m, { role: 'error', text: e instanceof ApiError ? e.message : 'Something went wrong.' }])
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="chat" aria-label="Document assistant">
      <div className="messages" role="log" aria-live="polite">
        {messages.length === 0 && (
          <div className="welcome">
            <h2>Ask your documents</h2>
            <p className="muted">
              {hasDocs ? 'Answers come only from your uploaded documents, with sources you can open.'
                : 'Upload a document first, then ask a question about it.'}
            </p>
            {hasDocs && (
              <div className="examples">
                {EXAMPLES.map((ex) => <button key={ex} type="button" onClick={() => void send(ex)}>{ex}</button>)}
              </div>
            )}
          </div>
        )}
        {messages.map((m, i) => m.role === 'user' ? (
          <div key={i} className="msg user">{m.text}</div>
        ) : m.role === 'error' ? (
          <div key={i} className="msg error" role="alert">{m.text}</div>
        ) : (
          <Answer key={i} resp={m.resp} onOpenSource={onOpenSource} />
        ))}
        {busy && <div className="msg assistant thinking" aria-label="Thinking">Searching your documents…</div>}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={(e) => { e.preventDefault(); void send(question) }}>
        <input
          value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={2000}
          placeholder={scope.size ? `Ask about the ${scope.size} selected document${scope.size > 1 ? 's' : ''}…` : 'Ask a question about your documents…'}
          aria-label="Question" disabled={!hasDocs}
        />
        <button className="primary" disabled={busy || !question.trim() || !hasDocs}>Ask</button>
      </form>
    </section>
  )
}

function Answer({ resp, onOpenSource }: { resp: AskResponse; onOpenSource: (c: Citation) => void }) {
  const byRef = new Map(resp.citations.map((c) => [c.ref, c]))
  return (
    <div className={`msg assistant${resp.abstained ? ' abstained' : ''}`}>
      {resp.abstained && <div className="abstain-label">Not found in your documents</div>}
      {resp.method === 'structured_sql' && <div className="method-badge" title="Calculated exactly from extracted invoice fields; no language model involved">Calculated from invoice data</div>}
      <p style={{ whiteSpace: 'pre-line' }}>
        {splitAnswer(resp.answer).map((s, i) => {
          if (s.type === 'text') return <span key={i}>{s.value}</span>
          const c = byRef.get(s.n)
          return c ? (
            <button key={i} type="button" className="cite" onClick={() => onOpenSource(c)}
              aria-label={`Open source ${s.n}: ${c.filename}, page ${c.page_number}`}>{s.n}</button>
          ) : <span key={i}>[{s.n}]</span>
        })}
      </p>
      {resp.citations.length > 0 && (
        <ul className="sources" aria-label="Sources">
          {resp.citations.map((c) => (
            <li key={c.ref}>
              <button type="button" onClick={() => onOpenSource(c)}>
                <span className="cite static">{c.ref}</span>
                <span className="src-name">{c.filename}</span>
                <span className="src-page">page {c.page_number}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!resp.abstained && resp.usage.output_tokens !== undefined && (
        <div className="usage">
          {resp.model} · {resp.usage.input_tokens} in / {resp.usage.output_tokens} out
          {resp.usage.estimated_cost_usd !== undefined && ` · ~$${resp.usage.estimated_cost_usd.toFixed(4)}`}
        </div>
      )}
    </div>
  )
}
