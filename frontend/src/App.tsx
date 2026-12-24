import { LogOut, Moon, Sun } from 'lucide-react'
import { motion, MotionConfig } from 'motion/react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, ApiError, isReady, type Doc, type Past, type User } from './api'
import Ask from './Ask'
import Auth from './Auth'
import { useDesktop, useTheme } from './hooks'
import Library, { DocumentPage } from './Library'
import Logo from './Logo'
import MorphNav, { type Answering } from './MorphNav'
import Sidebar, { type Scope } from './Sidebar'
import Usage from './Usage'

/** Shows the log-in page until the server confirms who the user is. */
export default function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined)  // undefined: not known yet
  const [notice, setNotice] = useState('')
  const emailed = () => /^#\/(reset|verify)\//.test(location.hash)
  const [link, setLink] = useState(emailed)  // opened from an email, which also works while logged in
  useEffect(() => {
    const f = () => { if (emailed()) setLink(true) }
    addEventListener('hashchange', f)
    return () => removeEventListener('hashchange', f)
  }, [])
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>
    const load = () => api<User>('/auth/me').then((u) => live && setUser(u)).catch((e) => {
      if (!live) return
      if (e instanceof ApiError && e.status === 401) setUser(null)
      else { setNotice(e.message); timer = setTimeout(load, 3000) }
    })
    load()
    const out = () => { setNotice('Your session has ended. Log in again to continue.'); setUser(null) }
    addEventListener('signed-out', out)
    return () => { live = false; clearTimeout(timer); removeEventListener('signed-out', out) }
  }, [])
  if (user === undefined) return <p className="page muted" role="status">{notice || 'Loading…'}</p>
  if (!user || link) return <Auth key={String(link)} notice={notice} onContinue={user ? () => { location.hash = '#/'; setLink(false) } : undefined} onDone={(u) => { setLink(false); if (/^#\/(login|signup)/.test(location.hash)) location.hash = '#/'; setNotice(''); setUser(u) }} />
  return <Workspace key={user.id} user={user} onLogout={async () => { await api('/auth/logout', { method: 'POST' }).catch(() => {}); setNotice('You are logged out.'); setUser(null); location.hash = '#/login' }} />
}

function Workspace({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [hash, setHash] = useState(location.hash)
  const [docs, setDocs] = useState<Doc[]>([])
  const [loaded, setLoaded] = useState(false)
  const [offline, setOffline] = useState(false)
  const [off, setOff] = useState<Set<string>>(new Set())
  const [past, setPast] = useState<Past[]>([])
  const [answering, setAnswering] = useState<Answering>(null)
  const theme = useTheme()
  const desktop = useDesktop()
  useEffect(() => {
    const f = () => setHash(location.hash)
    addEventListener('hashchange', f)
    return () => removeEventListener('hashchange', f)
  }, [])
  useEffect(() => {
    let es: EventSource, timer: ReturnType<typeof setTimeout>
    const connect = () => {
      es = new EventSource('/api/events')
      es.onmessage = (m) => { setDocs(JSON.parse(m.data)); setLoaded(true); setOffline(false) }
      es.onerror = () => { setOffline(true); if (es.readyState === EventSource.CLOSED) { timer = setTimeout(connect, 3000); api('/queries').catch(() => {}) } }  // finds out if the session ended
    }
    connect()
    return () => { es.close(); clearTimeout(timer) }
  }, [])
  const [, page = '', id, sub, subId] = hash.split('/')
  const busy = answering !== null
  useEffect(() => { api<Past[]>('/queries').then(setPast).catch(() => {}) }, [id, busy])

  const ready = useMemo(() => docs.filter(isReady), [docs])
  const scope: Scope = {
    off,
    toggle: (x) => setOff((s) => { const n = new Set(s); if (!n.delete(x)) n.add(x); return n }),
    all: (on) => setOff(on ? new Set() : new Set(ready.map((d) => d.id))),
  }
  const ask = useCallback(async (question: string) => {
    const ids = ready.filter((d) => !off.has(d.id)).map((d) => d.id)
    if (ready.length && !ids.length) throw new Error('Select at least one document to search in.')
    const r = await api<{ id: string }>('/queries', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, document_ids: ids.length < ready.length ? ids : [] }) })
    location.hash = `#/ask/${r.id}`
  }, [ready, off])

  const split = page === 'ask' || page === 'doc'
  return (
    <MotionConfig reducedMotion="user">
      <header className="top">
        <a className="brand" href="#/" aria-label="Marcel, library"><Logo busy={busy || docs.some((d) => d.status === 'processing')} />Marcel</a>
        {offline && <span className="offline" role="status">Server not reachable. Retrying…</span>}
        <MorphNav page={page} docs={docs} answering={answering} onAsk={ask} />
        <span className="who" title={user.email}>{user.name}</span>
        <button className="icon" onClick={theme.toggle} aria-label={theme.dark ? 'Use the light theme' : 'Use the dark theme'} title={theme.dark ? 'Light theme' : 'Dark theme'}>{theme.dark ? <Sun size={18} /> : <Moon size={18} />}</button>
        <button className="icon" onClick={onLogout} aria-label="Log out" title="Log out"><LogOut size={18} /></button>
      </header>
      <div className="flex min-h-0 flex-1">
        {desktop && <Sidebar docs={docs} scope={scope} past={past} current={page === 'ask' ? id : undefined} />}
        {/* Fades only: moving or scaling a page that holds a PDF would blur it and shift the highlights. */}
        <motion.div key={split ? `${page}${page === 'doc' ? id : ''}` : page} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.18 }} className="flex min-h-0 min-w-0 flex-1 flex-col">
          {page === 'ask' ? <Ask docs={docs} loaded={loaded} queryId={id} scope={scope} past={past} onAsk={ask} onState={setAnswering} /> : page === 'usage' ? <Usage />
            : page === 'doc' && id ? (loaded ? <DocumentPage id={id} docs={docs} tableId={sub === 'table' ? Number(subId) : undefined} pageNo={sub === 'page' && Number(subId) > 0 ? Number(subId) : undefined} /> : <p className="page muted">Loading…</p>)
            : <Library docs={docs} loaded={loaded} />}
        </motion.div>
      </div>
    </MotionConfig>
  )
}
