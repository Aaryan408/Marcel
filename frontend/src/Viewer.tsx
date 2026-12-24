import { ChevronLeft, ChevronRight, Minus, Plus } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Document, Page, pdfjs } from 'react-pdf'
import 'react-pdf/dist/Page/TextLayer.css'
import type { Mark } from './api'

pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()

export type Target = { documentId: string; page: number; marks: Mark[]; title: string; key: number }

export default function Viewer({ target }: { target: Target | null }) {
  const [page, setPage] = useState(1)
  const [pages, setPages] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [width, setWidth] = useState(0)
  const [error, setError] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const seen = useRef<Target | null>(null)

  // A new citation moves the viewer. Changing it during render avoids painting the old page first.
  const [current, setCurrent] = useState<Target | null>(null)
  if (target !== current) {
    if (target?.documentId !== current?.documentId) { setPages(0); setError('') }
    setCurrent(target)
    if (target) setPage(target.page)
  }

  useEffect(() => {
    if (!box.current) return
    // Redraw once after a resize has stopped. Redrawing at every step of a drag or sidebar movement would make the page flicker.
    let timer: ReturnType<typeof setTimeout>, first = true
    const o = new ResizeObserver(([e]) => {
      const w = Math.floor(e.contentRect.width)
      clearTimeout(timer)
      if (first) { first = false; setWidth(w) } else timer = setTimeout(() => setWidth(w), 160)
    })
    o.observe(box.current)
    return () => { o.disconnect(); clearTimeout(timer) }
  }, [target === null])

  const reveal = useCallback(() => {
    if (!target || page !== target.page) return
    // The smallest mark first: a list of selectors would return the table, which stands first in the page.
    const m = ['.mark-cell', '.mark-row', '.mark-region', '.mark-table'].map((s) => box.current?.querySelector(s)).find(Boolean)
    m?.scrollIntoView({ block: 'center', inline: 'center', behavior: seen.current ? 'smooth' : 'auto' })
    seen.current = target
  }, [target, page])
  useEffect(reveal, [reveal])

  if (!target) return (
    <div className="viewer viewer-empty">
      <div><h2>The source opens here</h2><p>Select a numbered citation to see the exact passage or table cell behind it.</p></div>
    </div>
  )
  const go = (n: number) => setPage(Math.min(Math.max(1, n), pages || 1))
  return (
    <section className="viewer" aria-label="Document viewer">
      <header className="viewer-bar">
        <strong title={target.title}>{target.title}</strong>
        <div className="tools">
          <button onClick={() => go(page - 1)} disabled={page <= 1} aria-label="Previous page"><ChevronLeft size={17} /></button>
          <label className="page-no"><span className="sr">Page</span>
            <input name="page" type="number" min={1} max={pages || 1} value={page} onChange={(e) => e.target.value && go(+e.target.value)} /> of {pages || '…'}</label>
          <button onClick={() => go(page + 1)} disabled={page >= pages} aria-label="Next page"><ChevronRight size={17} /></button>
        </div>
        <div className="tools">
          <button onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))} disabled={zoom <= 0.5} aria-label="Zoom out"><Minus size={16} /></button>
          <span className="num">{Math.round(zoom * 100)}%</span>
          <button onClick={() => setZoom((z) => Math.min(3, z + 0.25))} disabled={zoom >= 3} aria-label="Zoom in"><Plus size={16} /></button>
        </div>
      </header>
      {page !== target.page && target.marks.length > 0 && <button className="back" onClick={() => setPage(target.page)}>Back to the cited passage on page {target.page}</button>}
      <div className="viewer-scroll" ref={box} tabIndex={0} aria-label={`Page ${page}`}>
        {error ? <p className="notice error">{error}</p> : width > 0 && (
          <Document key={target.documentId} file={`/api/documents/${target.documentId}/file`} loading={<p className="pad muted">Opening the document…</p>}
            onLoadSuccess={(d) => setPages(d.numPages)} onLoadError={() => setError('This PDF could not be opened. The document may have been deleted.')} error="">
            <div className="sheet" style={{ width: (width - 32) * zoom }}>
              <Page pageNumber={page} width={(width - 32) * zoom} renderAnnotationLayer={false} onRenderSuccess={reveal} loading={<p className="pad muted">Loading page {page}…</p>}>
                {page === target.page && target.marks.map((m, i) => (
                  <div key={`${target.key}-${i}`} className={`mark mark-${m.role}`} aria-hidden="true"
                    style={{ left: `${m.bbox[0] * 100}%`, top: `${m.bbox[1] * 100}%`, width: `${(m.bbox[2] - m.bbox[0]) * 100}%`, height: `${(m.bbox[3] - m.bbox[1]) * 100}%` }} />
                ))}
              </Page>
            </div>
          </Document>
        )}
      </div>
    </section>
  )
}
