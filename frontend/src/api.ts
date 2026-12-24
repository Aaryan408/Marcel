type Stage = { total: number; done: number; failed: number; running: number; waiting: string | null; next: string | null }
export type Doc = {
  id: string; filename: string; page_count: number; mine: boolean; shared: boolean; status: 'processing' | 'ready' | 'ready_with_warnings' | 'failed'
  company: string | null; title: string | null; doc_type: string | null; fiscal_year: number | null
  entities: { name: string; type: string }[]; table_count: number; fact_count: number; warning_count: number; scanned_pages: number
  stages: Record<string, Stage>; processing_ms: number; attempts: { attempts: number; failures: number }
  llm: { calls: number; tokens: number; failures: number }
}
export type Mark = { role: 'table' | 'row' | 'cell' | 'region'; bbox: number[] }
export type Citation = { document_id: string; doc: string; page: number; where: string; quote: string; marks: Mark[]; caution?: string }
export type Event =
  | { type: 'stage'; stage: string; text: string }
  | { type: 'claim'; text: string; status: 'verified' | 'calculated' | 'quote_only'; work: string | null; citations: Citation[] }
  | { type: 'missing' | 'unread' | 'away'; text: string }
  | { type: 'passages'; items: { text: string; citation: Citation }[] }
  | { type: 'withheld'; count: number; reasons: string[] }
  | { type: 'refusal'; text: string; details: string[] }
  | { type: 'done'; outcome: 'answered' | 'partial' | 'refused'; ms: number }
  | { type: 'error'; message: string }
export type Page = { page_no: number; status: string; attempts: number; error: string | null; waiting_for: string | null; kind: string | null; label: string | null; ocr_confidence: number | null; warnings: number; tables: number }
export type Issue = { id: number; stage: string; page_no: number | null; type: string; severity: 'error' | 'warning' | 'info'; message: string; bbox: number[] | null }
export type TableInfo = { id: number; title: string; units_note: string | null; first_page: number; last_page: number; n_rows: number; n_cols: number; facts: number }
export type TableFull = TableInfo & { headers: string[]; fragments: { page_no: number; bbox: number[]; grid: { t: string; h: boolean }[][] }[] }
export type Past = { id: string; question: string; status: string; outcome: string | null; created_at: string }

export type User = { id: string; name: string; email: string }

export class ApiError extends Error {
  status: number
  field?: string
  constructor(message: string, status: number, field?: string) { super(message); this.status = status; this.field = field }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response
  try {
    r = await fetch('/api' + path, init)
  } catch {
    throw new Error('The server cannot be reached. Check that it is running.')
  }
  if (!r.ok) {
    const b = await r.json().catch(() => null)
    if (r.status === 401 && !path.startsWith('/auth/')) dispatchEvent(new Event('signed-out'))
    throw new ApiError(typeof b?.detail === 'string' ? b.detail : b?.detail?.message ?? `The server returned an error (${r.status}).`, r.status, b?.detail?.field)
  }
  return (r.status === 204 ? undefined : await r.json()) as T
}

export const isReady = (d: Doc) => d.status.startsWith('ready')
export const docName = (d: Doc) => (d.company ? `${d.company}${d.fiscal_year ? `, FY${d.fiscal_year}` : ''}` : d.filename)
export const seconds = (ms: number) => (ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(Math.round(ms / 1000) / 60)} min ${Math.round(ms / 1000) % 60} s`)
export const plural = (n: number, w: string) => `${n.toLocaleString()} ${w}${n === 1 ? '' : 's'}`
