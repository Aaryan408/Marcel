import { ChevronDown, FileText, RotateCw, Upload } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, docName, plural, seconds, type Doc, type Issue, type Page, type TableFull, type TableInfo } from './api'
import Split from './Split'
import Viewer, { type Target } from './Viewer'

const STEPS = [['extract', 'Reading pages'], ['structure', 'Building tables'], ['embed', 'Indexing'], ['vision', 'Reading figures']] as const
const STATUS = { processing: 'Processing', ready: 'Ready', ready_with_warnings: 'Ready, with warnings', failed: 'Failed' }

function Progress({ d }: { d: Doc }) {
  const ex = d.stages.extract
  const now = STEPS.find(([k]) => { const s = d.stages[k]; return s && s.done + s.failed < s.total })
  const s = now && d.stages[now[0]]
  return (
    <div className="progress">
      {ex && <div className="bar" role="progressbar" aria-valuenow={ex.done} aria-valuemax={ex.total} aria-label="Pages read"><i style={{ width: `${(ex.done / ex.total) * 100}%` }} />{ex.failed > 0 && <b style={{ width: `${(ex.failed / ex.total) * 100}%` }} />}</div>}
      <span>{s ? `${now[1]}: ${s.done} of ${s.total}` : 'Finishing'}</span>
      <Waiting d={d} />
    </div>
  )
}

function Waiting({ d }: { d: Doc }) {
  const [key, label] = STAGES.find(([k]) => d.stages[k]?.waiting) ?? []
  const wait = key && d.stages[key]
  return wait ? <span className="warn text-sm">{label} is waiting: {wait.waiting}{wait.next && `, next try ${new Date(wait.next).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' })}`}</span> : null
}

const failedUnits = (d: Doc) => Object.values(d.stages).reduce((n, s) => n + s.failed, 0)

export default function Library({ docs, loaded }: { docs: Doc[]; loaded: boolean }) {
  const [msg, setMsg] = useState<{ text: string; bad?: boolean }[]>([])
  const [over, setOver] = useState(false)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState('')
  const input = useRef<HTMLInputElement>(null)

  async function upload(files: FileList | null) {
    if (!files?.length) return
    setBusy(true); setMsg([])
    for (const f of files) {
      const body = new FormData()
      body.append('file', f)
      try {
        const r = await api<{ created: boolean; document: Doc }>('/documents', { method: 'POST', body })
        setMsg((m) => [...m, { text: r.created ? (r.document.status === 'processing' ? `${f.name}: ${plural(r.document.page_count, 'page')} queued.` : `${f.name}: added. It was read before, so it is ready now.`) : `${f.name} is already in the library.` }])
      } catch (e) { setMsg((m) => [...m, { text: `${f.name}: ${(e as Error).message}`, bad: true }]) }
    }
    setBusy(false)
    if (input.current) input.current.value = ''
  }

  return (
    <main className="page">
      <div className="flex flex-wrap items-baseline gap-4"><h1>Library</h1>{docs.length > 0 && <p className="muted">{plural(docs.length, 'document')}, {plural(docs.reduce((n, d) => n + d.page_count, 0), 'page')}, {plural(docs.reduce((n, d) => n + d.table_count, 0), 'table')}</p>}</div>
      <div className={`drop ${over ? 'over' : ''}`} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files) }}>
        <input ref={input} id="file" className="sr" type="file" accept="application/pdf" multiple onChange={(e) => upload(e.target.files)} />
        <label htmlFor="file" className="primary"><Upload size={17} aria-hidden />{busy ? 'Uploading…' : 'Upload PDFs'}</label>
        <span>or drop them here. Up to 60 MB and 500 pages each. Only you can see what you upload. Use public documents only: some content is sent to a free AI service.</span>
      </div>
      <div aria-live="polite">{msg.map((m, i) => <p key={i} className={`notice ${m.bad ? 'error' : ''}`}>{m.text}</p>)}</div>
      {!loaded ? <p className="muted py-6">Loading the library…</p> : !docs.length ? <p className="muted py-6">No documents yet. Upload a PDF to begin.</p> : <>
        <div className="card-grid muted px-5 pb-2 text-[13px] max-lg:hidden" aria-hidden="true"><span>Document</span><span>Status</span><span>Pages</span><span>Tables</span><span>Numbers</span><span>Warnings</span><span /></div>
        <ul className="grid gap-2">{docs.map((d) => <Card key={d.id} d={d} open={open === d.id} toggle={() => setOpen(open === d.id ? '' : d.id)} />)}</ul>
      </>}
    </main>
  )
}

const STAGES = [['extract', 'Read pages'], ['structure', 'Build tables'], ['embed', 'Index'], ['profile', 'Identify'], ['vision', 'Read figures']] as const

function Card({ d, open, toggle }: { d: Doc; open: boolean; toggle: () => void }) {
  const count = (n: number, w: string) => <span className="num"><span className="block lg:hidden muted text-[13px]">{w} </span>{n.toLocaleString()}</span>
  return (
    <li className={`card ${open ? 'open' : ''}`}>
      <button className="card-grid card-row" onClick={toggle} aria-expanded={open} aria-controls={`card-${d.id}`}>
        <span className="min-w-0"><strong className="block">{docName(d)}</strong><small className="break-all">{d.filename}{d.scanned_pages > 0 && `, ${d.scanned_pages} scanned`}{d.shared && ', shared with everyone'}</small></span>
        <span className={`status ${d.status}`}>{STATUS[d.status]}</span>
        {count(d.page_count, 'Pages')}{count(d.table_count, 'Tables')}{count(d.fact_count, 'Numbers')}{count(d.warning_count, 'Warnings')}
        <ChevronDown size={18} aria-hidden className={`transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {(d.status === 'processing' || failedUnits(d) > 0) && <div className="flex flex-wrap items-center gap-4 px-5 pb-3">{d.status === 'processing' && <Progress d={d} />}{failedUnits(d) > 0 && <Retry d={d} />}</div>}
      <AnimatePresence initial={false}>{open && <motion.div id={`card-${d.id}`} key="more" className="overflow-hidden" initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.24, ease: [0.3, 0.7, 0.2, 1] }}><CardMore d={d} /></motion.div>}</AnimatePresence>
    </li>
  )
}

function CardMore({ d }: { d: Doc }) {
  const [issues, setIssues] = useState<Issue[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    api<Issue[]>(`/documents/${d.id}/issues`).then((x) => live && setIssues(x.filter((i) => i.severity !== 'info'))).catch((e) => live && setError(e.message))
    return () => { live = false }
  }, [d.id, d.warning_count, d.status])
  return (
    <div className="grid gap-x-10 gap-y-5 border-t border-line px-5 pt-4 pb-5 lg:grid-cols-[1fr_1.25fr]">
      <div>
        <h2 className="mt-0">Stages</h2>
        <dl className="stages">{STAGES.map(([k, l]) => { const s = d.stages[k]; return s && <div key={k}><dt>{l}</dt><dd className="bar" aria-hidden="true"><i style={{ width: `${(s.done / s.total) * 100}%` }} />{s.failed > 0 && <b style={{ width: `${(s.failed / s.total) * 100}%` }} />}</dd><dd className="num">{s.done} of {s.total}{s.failed > 0 && `, ${s.failed} failed`}</dd></div> })}</dl>
        {d.status !== 'processing' && <Waiting d={d} />}
        <h2>Entities</h2>
        <p className="muted text-sm">{d.entities.length ? d.entities.slice(0, 8).map((e) => e.name).join(', ') : d.stages.profile?.done === d.stages.profile?.total ? 'None found' : 'Not identified yet'}</p>
        <p className="muted text-sm">{plural(d.llm.calls, 'AI call')}, {d.llm.tokens.toLocaleString()} tokens. {seconds(d.processing_ms)} of processing.</p>
        <a className="btn mt-3" href={`#/doc/${d.id}`}><FileText size={16} aria-hidden />Open document</a>
      </div>
      <div>
        <h2 className="mt-0">To check</h2>
        {error ? <p className="notice error" role="alert">{error}</p> : !issues ? <p className="muted">Loading…</p> : !issues.length ? <p className="muted">Nothing needs checking{d.status === 'processing' ? ' so far' : ''}.</p> :
          <ul className="checks">{issues.slice(0, 6).map((i) => <li key={i.id}><a href={`#/doc/${d.id}${i.page_no ? `/page/${i.page_no}` : ''}`} className="num">{i.page_no ? `p. ${i.page_no}` : 'All'}</a><span>{i.message}</span></li>)}</ul>}
        {issues && issues.length > 6 && <a href={`#/doc/${d.id}`}>All {issues.length} notes</a>}
      </div>
    </div>
  )
}

function Retry({ d }: { d: Doc }) {
  const [state, setState] = useState('')
  return <button className="btn" disabled={!!state} title={state} onClick={() => { setState('Retrying…'); api(`/documents/${d.id}/retry`, { method: 'POST' }).catch((e) => setState(e.message)).then(() => setTimeout(() => setState(''), 3000)) }}><RotateCw size={15} aria-hidden />{state || `Retry ${plural(failedUnits(d), 'failed part')}`}</button>
}

export function DocumentPage({ id, docs, tableId, pageNo = 1 }: { id: string; docs: Doc[]; tableId?: number; pageNo?: number }) {
  const d = docs.find((x) => x.id === id)
  const [tab, setTab] = useState<'issues' | 'tables' | 'pages' | 'details'>('issues')
  const [pages, setPages] = useState<Page[]>([])
  const [issues, setIssues] = useState<Issue[] | null>(null)
  const [tables, setTables] = useState<TableInfo[] | null>(null)
  const [table, setTable] = useState<TableFull | null>(null)
  const [target, setTarget] = useState<Target | null>(null)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState(false)
  const label = d ? docName(d) : ''
  const start = useMemo<Target>(() => ({ documentId: id, page: pageNo, marks: [], title: label, key: 0 }), [id, label, pageNo])
  const version = d ? JSON.stringify([d.status, d.stages, d.warning_count]) : ''

  useEffect(() => {
    if (!version) return
    let live = true
    Promise.all([api<Page[]>(`/documents/${id}/pages`), api<Issue[]>(`/documents/${id}/issues`), api<TableInfo[]>(`/documents/${id}/tables`)])
      .then(([p, i, t]) => { if (live) { setPages(p); setIssues(i); setTables(t); setError('') } }).catch((e) => live && setError(e.message))
    return () => { live = false }
  }, [id, version])

  const show = (page: number, bbox?: number[] | null, role: 'region' | 'table' = 'region') => setTarget({ documentId: id, page, marks: bbox ? [{ role, bbox }] : [], title: label, key: Date.now() })
  const openTable = (t: number) => api<TableFull>(`/tables/${t}`).then((x) => { setTable(x); show(x.fragments[0].page_no, x.fragments[0].bbox, 'table') }).catch((e) => setError(e.message))
  const inside = !!d
  useEffect(() => { if (inside && tableId) { setTab('tables'); openTable(tableId) } }, [inside, tableId])

  if (!d) return <main className="page"><p className="notice">This document is not in the library. <a href="#/">Back to the library</a></p></main>
  const real = issues?.filter((i) => i.severity !== 'info').length ?? 0

  return (
    <Split left={<main className="pane flex-1"><div className="pane-scroll">
        <p><a href="#/">Library</a></p>
        <h1>{docName(d)}</h1>
        <p className="muted">{d.title && `${d.title}. `}{d.filename}</p>
        <p><span className={`status ${d.status}`}>{STATUS[d.status]}</span></p>
        {d.status === 'processing' && <Progress d={d} />}
        <div className="actions">{failedUnits(d) > 0 && <Retry d={d} />}
          {!d.mine ? <span className="muted text-sm">Shared with everyone. Only the person who added it can delete it.</span> : confirm ? <><button className="btn danger" onClick={() => api(`/documents/${id}`, { method: 'DELETE' }).then(() => { location.hash = '#/' }).catch((e) => setError(e.message))}>Delete this document</button><button className="btn" onClick={() => setConfirm(false)}>Keep it</button></>
            : <button className="btn" onClick={() => setConfirm(true)}>Delete</button>}</div>
        {error && <p className="notice error" role="alert">{error}</p>}
        <div className="tabs" role="tablist">{([['issues', `Issues (${real})`], ['tables', `Tables (${d.table_count})`], ['pages', `Pages (${d.page_count})`], ['details', 'Details']] as const).map(([k, l]) =>
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}{tab === k && <motion.i layoutId="tab" className="tab-line" transition={{ duration: 0.2 }} />}</button>)}</div>

        {tab === 'issues' && (issues === null ? <p className="muted">Loading…</p> : !issues.length ? <p className="muted">{d.status === 'processing' ? 'Nothing to report so far.' : 'Every page was read without a problem.'}</p> :
          <ul className="issues">{issues.map((i) => <li key={i.id} className={i.severity}><button onClick={() => i.page_no && show(i.page_no, i.bbox)} disabled={!i.page_no}>
            <strong>{i.type.replaceAll('_', ' ').toLowerCase()}</strong>{i.page_no && <span className="num">p. {i.page_no}</span>}<span>{i.message}</span></button></li>)}</ul>)}

        {tab === 'tables' && (table ? <div>
          <button className="link" onClick={() => setTable(null)}>All tables</button>
          <h2>{table.title || 'Untitled table'}</h2><p className="muted">{table.units_note || 'No scale was printed.'}</p>
          {table.fragments.map((f, k) => <div key={k}><button className="link" onClick={() => show(f.page_no, f.bbox, 'table')}>Page {f.page_no}</button>
            <div className="scroll-x"><table className="grid-table"><tbody>{f.grid.map((r, y) => <tr key={y}>{r.map((c, x) => c.h ? <th key={x}>{c.t}</th> : <td key={x} className={x ? 'r' : ''}>{c.t}</td>)}</tr>)}</tbody></table></div></div>)}
        </div> : !tables?.length ? <p className="muted">No tables found yet.</p> :
          <ul className="plain">{tables.map((t) => <li key={t.id}><button className="rowbtn" onClick={() => openTable(t.id)}><span>{t.title || 'Untitled table'}</span><span className="num">p. {t.first_page}{t.last_page > t.first_page && `–${t.last_page}`}</span><small>{plural(t.n_rows, 'row')}, {plural(t.facts, 'number')}</small></button></li>)}</ul>)}

        {tab === 'pages' && <><p className="muted">Select a page to open it. Yellow pages have warnings, red pages failed, striped pages were scanned.</p>
          <div className="pages">{pages.map((p) => <button key={p.page_no} className={`pg ${p.status} ${p.kind ?? ''} ${p.warnings ? 'has-warning' : ''}`} onClick={() => show(p.page_no)}
            title={[`Page ${p.page_no}`, p.status, p.kind, p.ocr_confidence && `OCR ${Math.round(p.ocr_confidence * 100)}%`, p.tables && plural(p.tables, 'table'), p.error, p.waiting_for].filter(Boolean).join(', ')}>{p.page_no}</button>)}</div></>}

        {tab === 'details' && <dl className="facts">
          <dt>Type</dt><dd>{d.doc_type ?? 'Not identified'}</dd>
          <dt>Processing time</dt><dd>{seconds(d.processing_ms)} across all workers</dd>
          <dt>Attempts</dt><dd>{d.attempts.attempts} ({d.attempts.failures} failed or delayed)</dd>
          <dt>AI use</dt><dd>{plural(d.llm.calls, 'call')}, {d.llm.tokens.toLocaleString()} tokens, {d.llm.failures} failed</dd>
          <dt>Entities</dt><dd>{d.entities.length ? d.entities.map((e) => `${e.name} (${e.type})`).join(', ') : 'None yet'}</dd></dl>}
      </div></main>} right={<Viewer target={target ?? start} />} />
  )
}
