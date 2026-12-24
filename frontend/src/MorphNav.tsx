import { Command } from 'cmdk'
import { ChartNoAxesColumn, FileText, LibraryBig, MessageSquareText, Search, Table2 } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { api, docName, type Doc, type Past } from './api'
import { useDesktop } from './hooks'

const LINKS = [['', 'Library', LibraryBig], ['ask', 'Ask', MessageSquareText], ['usage', 'Usage', ChartNoAxesColumn]] as const
const SPRING = { type: 'spring', stiffness: 420, damping: 38, mass: 0.8 } as const

export type Answering = { text: string; checked: number } | null
type Hit = { table_id: number; document_id: string; page_no: number; label: string; title: string; filename: string; company: string | null; fiscal_year: number | null }

/** One bar with three shapes: links, links with live status, and search. Its real size is animated, so the text inside is never stretched. */
export default function MorphNav({ page, docs, answering, onAsk }: { page: string; docs: Doc[]; answering: Answering; onAsk: (q: string) => Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [size, setSize] = useState<{ width: number; height: number } | null>(null)
  const inner = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const desktop = useDesktop()

  useLayoutEffect(() => {
    const el = inner.current!
    const read = () => setSize({ width: el.offsetWidth, height: el.offsetHeight })
    read()
    const o = new ResizeObserver(read)
    o.observe(el)
    return () => o.disconnect()
  }, [])

  const close = (refocus = true) => { setOpen(false); if (refocus) requestAnimationFrame(() => trigger.current?.focus()) }
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setOpen((x) => !x) } }
    const down = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    addEventListener('keydown', key); addEventListener('pointerdown', down)
    return () => { removeEventListener('keydown', key); removeEventListener('pointerdown', down) }
  }, [])

  const reading = docs.filter((d) => d.status === 'processing')
  const done = reading.reduce((n, d) => n + (d.stages.extract?.done ?? 0), 0), total = reading.reduce((n, d) => n + d.page_count, 0)
  const status: ReactNode = answering ? <><i className="beat" /><span className="max-w-44 truncate max-sm:sr-only">{answering.text}</span><span className="num">{answering.checked} checked</span></>
    : reading.length ? <a href="#/" className="flex items-center gap-3 !p-0"><span className="max-sm:sr-only">Reading {reading.length === 1 ? 'a PDF' : `${reading.length} PDFs`}</span><i className="h-1.5 w-20 overflow-hidden rounded-full bg-nav-soft max-sm:w-10"><i className="block h-full bg-hi transition-[width] duration-500" style={{ width: `${(done / Math.max(total, 1)) * 100}%` }} /></i><span className="num">{done}/{total}</span></a> : null

  return (
    <motion.div ref={box} className="morph" initial={false} animate={size ?? undefined} transition={SPRING}>
      <div ref={inner} className={open ? 'w-[min(640px,calc(100vw-24px))]' : 'w-max'}>
        {open ? <SearchPanel docs={docs} onAsk={onAsk} close={close} /> : (
          <div className="flex h-[46px] items-center gap-0.5 px-[5px]">
            <nav className="flex" aria-label="Main">{LINKS.map(([k, label, Icon]) => {
              const on = page === k || (k === '' && page === 'doc')
              return <a key={k} href={`#/${k}`} aria-current={on ? 'page' : undefined} aria-label={label} title={label} className="morph-link">
                {on && <motion.i layoutId="here" className="absolute inset-0 rounded-full bg-hi" transition={SPRING} />}
                <Icon size={18} aria-hidden className="relative" />{(!status || on) && desktop && <span className="relative">{label}</span>}</a>
            })}</nav>
            <AnimatePresence initial={false}>{status && <motion.div key="status" role="status" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex items-center gap-3 border-l border-nav-soft px-4 text-sm whitespace-nowrap">{status}</motion.div>}</AnimatePresence>
            <button ref={trigger} className="morph-link" onClick={() => setOpen(true)} aria-label="Search" aria-keyshortcuts="Control+K" title="Search (Ctrl K)"><Search size={18} aria-hidden />{!status && desktop && <><span>Search</span><kbd>Ctrl K</kbd></>}</button>
          </div>
        )}
      </div>
    </motion.div>
  )
}

function SearchPanel({ docs, onAsk, close }: { docs: Doc[]; onAsk: (q: string) => Promise<void>; close: (refocus?: boolean) => void }) {
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<Hit[]>([])
  const [past, setPast] = useState<Past[]>([])
  const [error, setError] = useState('')
  const text = q.trim(), low = text.toLowerCase()

  useEffect(() => { api<Past[]>('/queries').then(setPast).catch(() => {}) }, [])
  useEffect(() => {
    if (text.length < 2) { setHits([]); return }
    const stop = new AbortController()
    const t = setTimeout(() => api<Hit[]>(`/search?q=${encodeURIComponent(text.slice(0, 100))}`, { signal: stop.signal }).then((r) => !stop.signal.aborted && setHits(r)).catch(() => {}), 180)
    return () => { clearTimeout(t); stop.abort() }
  }, [text])

  const go = (hash: string) => { location.hash = hash; close(false) }
  const files = docs.filter((d) => !low || `${docName(d)} ${d.filename}`.toLowerCase().includes(low)).slice(0, low ? 5 : 4)
  const asked = [...new Map(past.map((p) => [p.question, p])).values()].filter((p) => !low || p.question.toLowerCase().includes(low)).slice(0, low ? 3 : 4)
  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.15 }}>
      <Command shouldFilter={false} loop label="Search" className="cmd" onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); close() } }}>
        <div className="flex items-center gap-3 border-b border-nav-soft px-5"><Search size={18} aria-hidden /><Command.Input autoFocus value={q} onValueChange={setQ} maxLength={1000} placeholder="Search documents and tables, or ask a question" />
          <button onClick={() => close()} className="cmd-esc">Esc</button></div>
        {error && <p role="alert" className="px-5 pt-3">{error}</p>}
        <Command.List>
          <Command.Empty>Nothing matches yet. Type at least 3 letters to ask a question.</Command.Empty>
          {text.length > 2 && <Command.Group><Command.Item value="ask" onSelect={() => onAsk(text).then(() => close(false)).catch((e) => setError(e.message))}><MessageSquareText size={16} aria-hidden /><span>{text}</span><small>Ask</small></Command.Item></Command.Group>}
          {hits.length > 0 && <Command.Group heading="In tables">{hits.map((h) => <Command.Item key={h.table_id} value={`t${h.table_id}`} onSelect={() => go(`#/doc/${h.document_id}/table/${h.table_id}`)}><Table2 size={16} aria-hidden /><span>{h.label}</span><small>{h.company ? `${h.company}${h.fiscal_year ? ` FY${h.fiscal_year}` : ''}` : h.filename}, p. {h.page_no}</small></Command.Item>)}</Command.Group>}
          {files.length > 0 && <Command.Group heading="Documents">{files.map((d) => <Command.Item key={d.id} value={`d${d.id}`} onSelect={() => go(`#/doc/${d.id}`)}><FileText size={16} aria-hidden /><span>{docName(d)}</span><small>{d.page_count} pages</small></Command.Item>)}</Command.Group>}
          {asked.length > 0 && <Command.Group heading="Earlier questions">{asked.map((p) => <Command.Item key={p.id} value={`q${p.id}`} onSelect={() => go(`#/ask/${p.id}`)}><MessageSquareText size={16} aria-hidden /><span>{p.question}</span></Command.Item>)}</Command.Group>}
        </Command.List>
      </Command>
    </motion.div>
  )
}
