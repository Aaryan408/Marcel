import { ChevronDown, Files, History, PanelLeftClose, PanelLeftOpen, Plus } from 'lucide-react'
import { motion } from 'motion/react'
import { docName, isReady, type Doc, type Past } from './api'
import { useStored } from './hooks'

export type Scope = { off: Set<string>; toggle: (id: string) => void; all: (on: boolean) => void }

export function ScopeList({ docs, scope }: { docs: Doc[]; scope: Scope }) {
  return <>
    {docs.map((d) => <div key={d.id} className="side-row">
      <input type="checkbox" id={`s-${d.id}`} disabled={!isReady(d)} checked={isReady(d) && !scope.off.has(d.id)} onChange={() => scope.toggle(d.id)} aria-label={`Search in ${docName(d)}, ${d.filename}`} />
      <label htmlFor={`s-${d.id}`} title={d.filename}><span className="flex gap-1.5"><b>{d.company ? d.company.replace(/,? (inc|corporation|corp|ltd|limited|plc)\.?$/i, '') : d.filename}</b>{d.company && d.fiscal_year && <span>FY{d.fiscal_year}</span>}</span>{docs.some((x) => x !== d && docName(x) === docName(d)) && <small>{d.filename}</small>}</label>
      <span className="num">{isReady(d) ? d.page_count : d.status === 'failed' ? 'Failed' : `${Math.round(((d.stages.extract?.done ?? 0) / d.page_count) * 100)}%`}</span>
    </div>)}
  </>
}

export default function Sidebar({ docs, scope, past, current }: { docs: Doc[]; scope: Scope; past: Past[]; current?: string }) {
  const [open, setOpen] = useStored('sidebar', innerWidth > 1180)
  const some = scope.off.size > 0
  return (
    <motion.aside aria-label="Documents and questions" className="side" initial={false} animate={{ width: open ? 248 : 58 }} transition={{ type: 'spring', stiffness: 420, damping: 40 }}>
      <div className="flex items-center justify-between gap-2 p-2.5">
        {open && <a href="#/ask" className="btn flex-1 whitespace-nowrap"><Plus size={16} aria-hidden />New question</a>}
        <button className="icon" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={open ? 'Close the sidebar' : 'Open the sidebar'} title={open ? 'Close the sidebar' : 'Open the sidebar'}>{open ? <PanelLeftClose size={18} /> : <PanelLeftOpen size={18} />}</button>
      </div>
      {open ? <div className="w-[246px] flex-1 overflow-y-auto px-2.5 pb-4">
        <div className="side-head"><h2>Search in</h2><button className="link" onClick={() => scope.all(some)}>{some ? 'Select all' : 'Clear all'}</button></div>
        {docs.length ? <ScopeList docs={docs} scope={scope} /> : <p className="muted px-2 text-sm">No documents yet.</p>}
        {past.length > 0 && <details open className="group mt-5"><summary className="side-head cursor-pointer"><h2>Earlier questions</h2><ChevronDown size={16} aria-hidden className="-rotate-90 group-open:rotate-0" /></summary>
          {past.filter((p, i) => past.findIndex((x) => x.question === p.question) === i || p.id === current).slice(0, 12).map((p) => <a key={p.id} href={`#/ask/${p.id}`} title={p.question} aria-current={p.id === current ? 'page' : undefined} className="side-link">{p.question}</a>)}</details>}
      </div> : <div className="flex flex-col items-center gap-1">
        <a href="#/ask" className="icon" aria-label="New question" title="New question"><Plus size={18} /></a>
        <button className="icon" onClick={() => setOpen(true)} aria-label={`Choose documents. ${docs.filter((d) => isReady(d) && !scope.off.has(d.id)).length} selected`} title="Choose documents"><Files size={18} /></button>
        <button className="icon" onClick={() => setOpen(true)} aria-label="Earlier questions" title="Earlier questions"><History size={18} /></button>
      </div>}
    </motion.aside>
  )
}
