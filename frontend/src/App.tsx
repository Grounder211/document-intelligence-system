import { useCallback, useEffect, useMemo, useState } from 'react'
import { createApi } from './api'
import { AliasesPanel } from './components/AliasesPanel'
import { Chat } from './components/Chat'
import { DocumentsPanel } from './components/DocumentsPanel'
import { InvoicesPanel } from './components/InvoicesPanel'
import { Login } from './components/Login'
import { SourceViewer } from './components/SourceViewer'
import type { Citation, DocumentInfo } from './types'

const POLL_MS = 1500
const BUSY = new Set(['uploaded', 'processing', 'extracted'])

export default function App() {
  const [userId, setUserId] = useState<string | null>(() => sessionStorage.getItem('docint_user'))
  if (!userId) {
    return <Login onLogin={(id) => { sessionStorage.setItem('docint_user', id); setUserId(id) }} />
  }
  return <Workspace userId={userId} onLogout={() => { sessionStorage.removeItem('docint_user'); setUserId(null) }} />
}

function Workspace({ userId, onLogout }: { userId: string; onLogout: () => void }) {
  const api = useMemo(() => createApi(userId), [userId])
  const [docs, setDocs] = useState<DocumentInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [aliasVersion, setAliasVersion] = useState(0)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [scope, setScope] = useState<Set<string>>(new Set())
  const [source, setSource] = useState<Citation | null>(null)
  const [view, setView] = useState<'chat' | 'invoices'>('chat')

  const refresh = useCallback(async () => {
    try {
      setDocs(await api.listDocuments())
      setLoadError(null)
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : 'Could not load documents.')
    } finally {
      setLoading(false)
    }
  }, [api])

  useEffect(() => { void refresh() }, [refresh])

  // Poll only while something is still being processed.
  const anyBusy = docs.some((d) => BUSY.has(d.status))
  useEffect(() => {
    if (!anyBusy) return
    const t = setInterval(() => void refresh(), POLL_MS)
    return () => clearInterval(t)
  }, [anyBusy, refresh])

  const ready = docs.some((d) => d.status === 'embedded')

  return (
    <div className="app">
      <header className="topbar">
        <h1>Document Intelligence</h1>
        <div className="who">
          <span className="muted">Signed in as <strong>{userId}</strong> (dev)</span>
          <button type="button" className="link" onClick={onLogout}>Switch user</button>
        </div>
      </header>
      {loadError && <div className="banner" role="alert">{loadError}</div>}
      <div className="layout">
        <DocumentsPanel api={api} docs={docs} loading={loading} scope={scope} onScopeChange={setScope} onChanged={() => void refresh()} />
        <div className="main-col">
          <div className="tabs" role="tablist">
            <button type="button" role="tab" aria-selected={view === 'chat'} onClick={() => setView('chat')}>Ask</button>
            <button type="button" role="tab" aria-selected={view === 'invoices'} onClick={() => setView('invoices')}>Invoices</button>
          </div>
          {view === 'chat'
            ? <Chat api={api} scope={scope} hasDocs={ready} onOpenSource={setSource} />
            : <>
                <AliasesPanel api={api} onChanged={() => { setAliasVersion((v) => v + 1); void refresh() }} />
                <InvoicesPanel api={api} refreshKey={`${aliasVersion}:${docs.map((d) => d.status).join(',')}`} />
              </>}
        </div>
        {source && <SourceViewer key={`${source.document_id}:${source.page_number}`} api={api} citation={source} onClose={() => setSource(null)} />}
      </div>
    </div>
  )
}
