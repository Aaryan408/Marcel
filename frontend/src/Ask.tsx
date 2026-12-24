import { ArrowUp, BadgeCheck, Calculator, Quote, SlidersHorizontal } from 'lucide-react'
import { motion } from 'motion/react'
import { useEffect, useState } from 'react'
import { api, isReady, plural, seconds, type Citation, type Doc, type Event, type Past } from './api'
import { useDesktop } from './hooks'
import type { Answering } from './MorphNav'
import { ScopeList, type Scope } from './Sidebar'
import Split from './Split'
import Viewer, { type Target } from './Viewer'

const LABEL = { verified: ['Verified', BadgeCheck], calculated: ['Calculated', Calculator], quote_only: ['Quote verified, meaning not checked', Quote] } as const
const EXAMPLES = ['Compare R&D spending in 2021 and 2022 for Apple, Microsoft and Alphabet', 'What supply chain risks does Apple disclose?', 'What was Microsoft’s operating income in 2022?']

type Props = { docs: Doc[]; loaded: boolean; queryId?: string; scope: Scope; past: Past[]; onAsk: (q: string) => Promise<void>; onState: (a: Answering) => void }

export default function Ask({ docs, loaded, queryId, scope, past, onAsk, onState }: Props) {
  const ready = docs.filter(isReady)
  const chosen = ready.filter((d) => !scope.off.has(d.id))
  const desktop = useDesktop()
  const [text, setText] = useState('')
  const [asked, setAsked] = useState('')
  const [events, setEvents] = useState<Event[]>([])
  const [target, setTarget] = useState<Target | null>(null)
  const [active, setActive] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const [lost, setLost] = useState(false)

  useEffect(() => {
    setEvents([]); setTarget(null); setActive(''); setError(''); setLost(false); setAsked('')
    if (!queryId) return
    let first = true
    api<{ question: string }>(`/queries/${queryId}`).then((q) => setAsked(q.question)).catch((e) => setError(e.message))
    const es = new EventSource(`/api/queries/${queryId}/stream`)  // reconnects by itself and continues where it stopped
    es.onopen = () => setLost(false)
    es.onerror = () => (es.readyState === EventSource.CLOSED ? setError('This answer could not be loaded.') : setLost(true))
    es.onmessage = (m) => {
      const e = JSON.parse(m.data) as Event
      setEvents((x) => [...x, e])
      // Open the first source beside the answer. On small screens the viewer is below, so wait for a click.
      if (e.type === 'claim' && first && e.citations[0] && innerWidth > 860) { first = false; open(e.citations[0], '0-0') }
      if (e.type === 'done' || e.type === 'error') es.close()
    }
    return () => es.close()
  }, [queryId])

  const open = (c: Citation, id: string) => { setActive(id); setTarget({ documentId: c.document_id, page: c.page, marks: c.marks, title: c.doc, key: Date.now() }) }
  async function ask(q: string) {
    if (q.trim().length < 3 || sending) return
    setError(''); setSending(true)
    try { await onAsk(q); setText('') } catch (e) { setError((e as Error).message) }
    setSending(false)
  }

  const end = events.find((e) => e.type === 'done' || e.type === 'error')
  const busy = !!queryId && !end && !error
  const stage = events.filter((e) => e.type === 'stage').at(-1)
  const working = lost ? 'Connection lost. Reconnecting…' : (stage?.type === 'stage' && stage.text) || 'Starting'
  const claims = events.filter((e) => e.type === 'claim')
  useEffect(() => { onState(busy ? { text: lost ? 'Reconnecting' : 'Checking claims', checked: claims.length } : null) }, [busy, lost, claims.length, onState])
  useEffect(() => () => onState(null), [onState])
  let n = 0

  const composer = (
    <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(text) }}>
      <label htmlFor="q" className="sr">Ask about your documents</label>
      <textarea id="q" rows={desktop ? 1 : 2} maxLength={1000} value={text} placeholder={ready.length && chosen.length < ready.length ? `Ask about ${plural(chosen.length, 'selected document')}` : 'Ask about your documents'} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (!busy && chosen.length) ask(text) } }} />
      <button className="primary" disabled={!chosen.length || busy || sending || text.trim().length < 3} aria-label={busy ? 'Answering' : 'Ask'}><ArrowUp size={18} aria-hidden /></button>
      {!desktop && ready.length > 0 && <details className="basis-full"><summary className="flex cursor-pointer items-center gap-2 py-1 text-sm"><SlidersHorizontal size={15} aria-hidden />{chosen.length < ready.length ? `${chosen.length} of ${plural(ready.length, 'document')}` : `All ${plural(ready.length, 'document')}`}</summary>
        <div className="max-h-64 overflow-auto"><button type="button" className="link text-sm" onClick={() => scope.all(scope.off.size > 0)}>{scope.off.size ? 'Select all' : 'Clear all'}</button><ScopeList docs={docs} scope={scope} /></div></details>}
    </form>
  )

  return (
    <Split left={
      <main className="pane flex-1" aria-label="Question and answer">
        {!desktop && composer}
        <div className="pane-scroll">
          {error && <p className="notice error" role="alert">{error}</p>}
          {loaded && !ready.length && <p className="notice">No document is ready yet. <a href="#/">Open the library</a> to upload one or follow its progress.</p>}

          {queryId ? (
            <article aria-live="polite" aria-busy={busy}>
              <h1 className="text-[22px]">{asked}</h1>
              {busy && <p className="muted flex items-center gap-2.5"><i className="beat" />{working}</p>}
              <ol className="claims">
                {claims.map((c, i) => {
                  if (c.type !== 'claim') return null
                  const [label, Icon] = LABEL[c.status]
                  return <motion.li key={i} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.2 }}>
                    <p>{c.text}{c.citations.map((x, j) => {
                      const id = `${i}-${j}`
                      return <button key={id} className={`cite ${active === id ? 'on' : ''}`} aria-pressed={active === id} onClick={() => open(x, id)} aria-label={`Source ${++n}: ${x.doc}, page ${x.page}`} title={`${x.doc}, page ${x.page}`}>{n}</button>
                    })}</p>
                    {c.work && <p className="work">{c.work}</p>}
                    {c.citations.find((x) => x.caution) && <p className="work">{c.citations.find((x) => x.caution)?.caution}</p>}
                    <p className="src"><span className={`tag ${c.status}`}><Icon size={15} aria-hidden />{label}</span>
                      {c.citations.map((x, j) => <button key={j} className="link" onClick={() => open(x, `${i}-${j}`)}>{x.doc}, p. {x.page}, {x.where}</button>)}</p>
                  </motion.li>
                })}
              </ol>
              {events.map((e, i) => {
                if (e.type === 'refusal') return <div key={i} className="notice refusal"><strong>{e.text}</strong>{e.details.map((d) => <p key={d}>{d}</p>)}</div>
                if (e.type === 'missing') return <p key={i} className="notice"><strong>Not found in the documents: </strong>{e.text}</p>
                if (e.type === 'unread' || e.type === 'away') return <p key={i} className="notice">{e.text}</p>
                if (e.type === 'passages') return <ul key={i} className="claims">{e.items.map(({ text, citation: c }, j) => <li key={j}><p>“{text}”</p><p className="src"><button className="link" aria-pressed={active === `p-${j}`} onClick={() => open(c, `p-${j}`)}>{c.doc}, p. {c.page}, {c.where}</button></p></li>)}</ul>
                if (e.type === 'withheld') return <details key={i} className="notice"><summary>{plural(e.count, 'statement')} withheld because {e.count === 1 ? 'it' : 'they'} could not be verified</summary><ul className="list-disc pl-5">{e.reasons.map((r, j) => <li key={j}>{r}</li>)}</ul></details>
                if (e.type === 'error') return <p key={i} className="notice error" role="alert">{e.message}</p>
                if (e.type === 'done') return <p key={i} className="muted text-sm">Answered in {seconds(e.ms)}. <button className="link" onClick={() => ask(asked)}>Ask again</button></p>
                return null
              })}
            </article>
          ) : ready.length > 0 && (
            <div className="max-w-xl">
              <h1>What do you want to check?</h1>
              <p className="muted">Every statement in the answer links to the passage or table cell that supports it.</p>
              <div className="mt-6">{EXAMPLES.map((q) => <button key={q} className="example" disabled={!chosen.length || sending} onClick={() => ask(q)}>{q}</button>)}</div>
            </div>
          )}
          {!desktop && past.length > 0 && <details className="mt-6" open={!queryId}><summary className="cursor-pointer font-semibold">Earlier questions</summary>{past.filter((p) => p.id !== queryId).slice(0, 12).map((p) => <a key={p.id} href={`#/ask/${p.id}`} className="side-link">{p.question}</a>)}</details>}
        </div>
        {desktop && composer}
      </main>
    } right={<Viewer target={target} />} />
  )
}
