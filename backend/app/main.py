import asyncio
import hashlib
import json
import mimetypes
import os
import re
import shutil
import threading
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg
import pypdfium2 as pdfium
from fastapi import Depends, FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import auth, db, llm, pipeline
from .config import ROOT, settings

FILES = settings.data_dir / "files"
_pdfium = threading.Lock()  # pdfium is not thread safe


def _seed_corpus() -> None:
    """Link preloaded corpus PDFs into FILES by SHA-256 so ephemeral hosts can serve them after restart."""
    corpus = settings.data_dir / "corpus"
    if not corpus.is_dir():
        return
    for src in sorted(corpus.glob("*.pdf")):
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        dst = FILES / f"{sha}.pdf"
        if not dst.exists():
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)


@asynccontextmanager
async def lifespan(_: FastAPI):
    FILES.mkdir(parents=True, exist_ok=True)
    _seed_corpus()
    db.init()
    db.run("UPDATE queries SET status = 'failed', error = 'The server restarted.' WHERE status = 'running'")
    yield


app = FastAPI(title="Marcel document Q&A", lifespan=lifespan, dependencies=[Depends(auth.required)])
app.include_router(auth.router)


@app.exception_handler(psycopg.DataError)
async def bad_text(_: Request, e: psycopg.DataError):
    """Input the database cannot hold, such as a NUL character."""
    return JSONResponse({"detail": "The text contains characters that cannot be used."}, 422)


VISIBLE = "(d.shared OR EXISTS (SELECT 1 FROM document_users m WHERE m.document_id = d.id AND m.user_id = %(user)s))"
SUMMARY = """SELECT d.*, EXISTS (SELECT 1 FROM document_users m WHERE m.document_id = d.id AND m.user_id = %(user)s) AS mine,
  (SELECT count(*) FROM logical_tables t WHERE t.document_id = d.id) AS table_count,
  (SELECT count(*) FROM facts f WHERE f.document_id = d.id) AS fact_count,
  (SELECT count(*) FROM issues i WHERE i.document_id = d.id AND i.severity <> 'info') AS warning_count,
  (SELECT count(*) FROM pages p WHERE p.document_id = d.id AND p.kind = 'scanned') AS scanned_pages,
  (SELECT coalesce(jsonb_object_agg(stage, s), '{}') FROM (SELECT stage, jsonb_build_object('total', count(*), 'done', count(*) FILTER (WHERE status = 'done'),
      'failed', count(*) FILTER (WHERE status = 'failed'), 'running', count(*) FILTER (WHERE status = 'running'),
      'waiting', max(waiting_for), 'next', min(next_run_at) FILTER (WHERE status = 'pending')) AS s
      FROM tasks WHERE document_id = d.id GROUP BY stage) x) AS stages,
  (SELECT coalesce(sum(ms), 0) FROM task_attempts a WHERE a.document_id = d.id) AS processing_ms,
  (SELECT jsonb_build_object('attempts', count(*), 'failures', count(*) FILTER (WHERE outcome <> 'ok')) FROM task_attempts a WHERE a.document_id = d.id) AS attempts,
  (SELECT jsonb_build_object('calls', count(*), 'tokens', coalesce(sum(tokens_in + tokens_out), 0), 'failures', count(*) FILTER (WHERE outcome NOT IN ('ok','cache')))
      FROM llm_calls l WHERE l.document_id = d.id) AS llm
FROM documents d WHERE """ + VISIBLE


def _user(request: Request) -> uuid.UUID:
    return request.state.user["id"]


Me = Annotated[uuid.UUID, Depends(_user)]


def _get(document_id: uuid.UUID, user: uuid.UUID) -> dict:
    """The document, if this person may see it. Someone else's private document looks the same as a missing one."""
    d = db.row(SUMMARY + " AND d.id = %(id)s", {"user": user, "id": document_id})
    if not d:
        raise HTTPException(404, "Document not found")
    return d


def _save_upload(name: str, data: bytes, user: uuid.UUID, shared: bool) -> tuple[dict, bool]:
    if not data.startswith(b"%PDF-"):
        raise HTTPException(415, "This file is not a PDF.")
    try:
        with _pdfium:
            pdf = pdfium.PdfDocument(data)
            pages = len(pdf)
            pdf.close()
    except pdfium.PdfiumError as e:
        locked = "password" in str(e).lower()
        raise HTTPException(422, "This PDF is password protected." if locked else "This PDF is damaged and cannot be opened.")
    if not pages:
        raise HTTPException(422, "This PDF has no pages.")
    if pages > settings.max_pages:
        raise HTTPException(413, f"This PDF has {pages} pages. The limit is {settings.max_pages}.")
    sha = hashlib.sha256(data).hexdigest()
    path = FILES / f"{sha}.pdf"
    tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    name = re.sub(r"[^\w .()&,+-]", "_", os.path.basename(name or "document.pdf"))[:200]
    with db.tx() as c:
        d = c.execute("""INSERT INTO documents (sha256, filename, page_count, pipeline_version, shared) VALUES (%s,%s,%s,%s,%s)
                         ON CONFLICT (sha256) DO NOTHING RETURNING id""", (sha, name, pages, settings.pipeline_version, shared)).fetchone()
        new = bool(d)
        if new:
            c.execute("INSERT INTO tasks (document_id, stage, unit) SELECT %s, 'extract', g FROM generate_series(1, %s) g", (d["id"], pages))
        else:  # the same file is stored already, so it is not read again. The lock keeps it from being deleted meanwhile
            d = c.execute("SELECT id, shared FROM documents WHERE sha256 = %s FOR UPDATE", (sha,)).fetchone()
            if not d:
                raise HTTPException(409, "This file was just being deleted. Upload it again.")
        if new or not d["shared"]:
            new = c.execute("INSERT INTO document_users VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING 1 AS x", (d["id"], user)).fetchone() is not None
    return _get(d["id"], user), new


@app.post("/api/documents", status_code=202)
async def upload(request: Request, file: UploadFile, me: Me, shared: bool = False):
    """shared makes a new document visible to everyone. Only the account of the corpus script may do that."""
    if shared and request.state.user["email"] != settings.marcel_email.strip().lower():
        raise HTTPException(403, "Only the account set as MARCEL_EMAIL can add documents for everyone.")
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"The file is larger than {settings.max_upload_mb} MB.")
    doc, created = await run_in_threadpool(_save_upload, file.filename or "", data, me, shared)
    return {"document": doc, "created": created}


@app.get("/api/documents")
def documents(me: Me):
    return db.rows(SUMMARY + " ORDER BY d.created_at", {"user": me})


@app.get("/api/documents/{document_id}")
def document(document_id: uuid.UUID, me: Me):
    return _get(document_id, me)


@app.get("/api/documents/{document_id}/file")
def file(document_id: uuid.UUID, me: Me):
    d = _get(document_id, me)
    path = FILES / f"{d['sha256']}.pdf"
    if not path.exists():
        raise HTTPException(410, "The stored file is missing.")
    return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/documents/{document_id}/pages")
def pages(document_id: uuid.UUID, me: Me):
    _get(document_id, me)
    return db.rows("""SELECT t.unit AS page_no, t.status, t.attempts, t.error, t.waiting_for, t.ms, p.kind, p.label, p.ocr_confidence,
        (SELECT count(*) FROM issues i WHERE i.document_id = t.document_id AND i.page_no = t.unit AND i.severity <> 'info') AS warnings,
        (SELECT count(*) FROM table_fragments f WHERE f.document_id = t.document_id AND f.page_no = t.unit) AS tables
        FROM tasks t LEFT JOIN pages p ON p.document_id = t.document_id AND p.page_no = t.unit
        WHERE t.document_id = %s AND t.stage = 'extract' ORDER BY t.unit""", (document_id,))


@app.get("/api/documents/{document_id}/issues")
def issues(document_id: uuid.UUID, me: Me):
    _get(document_id, me)
    return db.rows("""SELECT id, stage, page_no, type, severity, message, bbox FROM issues WHERE document_id = %s
                      ORDER BY array_position(ARRAY['error','warning','info'], severity), page_no NULLS FIRST""", (document_id,))


@app.get("/api/documents/{document_id}/tables")
def tables(document_id: uuid.UUID, me: Me):
    _get(document_id, me)
    return db.rows("""SELECT t.id, t.title, t.units_note, t.first_page, t.last_page, t.n_rows, t.n_cols,
        (SELECT count(*) FROM facts f WHERE f.table_id = t.id) AS facts FROM logical_tables t WHERE t.document_id = %s ORDER BY t.first_page, t.id""", (document_id,))


@app.get("/api/tables/{table_id}")
def table(table_id: int, me: Me):
    t = db.row(f"SELECT t.* FROM logical_tables t JOIN documents d ON d.id = t.document_id WHERE t.id = %(id)s AND {VISIBLE}", {"id": table_id, "user": me})
    if not t:
        raise HTTPException(404, "Table not found")
    t["fragments"] = db.rows("SELECT page_no, bbox, grid FROM table_fragments WHERE table_id = %s ORDER BY page_no, seq", (table_id,))
    return t


@app.get("/api/search")
def search(me: Me, q: str = Query(min_length=2, max_length=100)):
    """Table rows for the search bar, best match first: one per table, at most two per document."""
    like = "%" + re.sub(r"([%_\\\\])", r"\\\1", q.strip()) + "%"
    return db.rows(f"""SELECT * FROM (SELECT *, row_number() OVER (PARTITION BY document_id ORDER BY sim DESC, page_no) AS nth FROM (SELECT DISTINCT ON (f.table_id) f.table_id, f.document_id, f.page_no, f.label, t.title, d.filename, d.company, d.fiscal_year, similarity(f.label, %(q)s) AS sim
        FROM facts f JOIN logical_tables t ON t.id = f.table_id JOIN documents d ON d.id = f.document_id
        WHERE f.label ILIKE %(like)s AND {VISIBLE} ORDER BY f.table_id, sim DESC, f.page_no) t) x WHERE nth <= 2 ORDER BY sim DESC, fiscal_year DESC NULLS LAST, page_no LIMIT 6""", {"q": q.strip(), "like": like, "user": me})


@app.post("/api/documents/{document_id}/retry")
def retry(document_id: uuid.UUID, me: Me):
    _get(document_id, me)
    return {"retried": pipeline.retry_failed(document_id)}


@app.delete("/api/documents/{document_id}", status_code=204)
def delete(document_id: uuid.UUID, me: Me):
    """Removes the document from this person's library. The file and its data go when nobody else has it."""
    d = _get(document_id, me)
    if not d["mine"]:
        raise HTTPException(403, "This is a shared document. Only the person who added it can delete it.")
    with db.tx() as c:
        c.execute("SELECT 1 FROM documents WHERE id = %s FOR UPDATE", (document_id,))
        c.execute("DELETE FROM document_users WHERE document_id = %s AND user_id = %s", (document_id, me))
        if c.execute("SELECT 1 FROM document_users WHERE document_id = %s LIMIT 1", (document_id,)).fetchone():
            return
        c.execute("DELETE FROM documents WHERE id = %s", (document_id,))
    try:
        (FILES / f"{d['sha256']}.pdf").unlink(missing_ok=True)
    except PermissionError:
        pass  # a Windows worker has it open; the file is unreachable without its row


@app.get("/api/events")
async def events(request: Request, me: Me):
    """Library updates: sends the list whenever it changes."""
    async def gen():
        last = None
        while not await request.is_disconnected():
            data = json.dumps(await run_in_threadpool(documents, me), default=str)
            yield f"data: {data}\n\n" if data != last else ": keep-alive\n\n"
            last = data
            await asyncio.sleep(1.5)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Ask(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=3, max_length=1000)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)  # empty means every document


@app.post("/api/queries", status_code=202)
def ask(body: Ask, request: Request):
    from . import qa
    chosen = db.rows(f"SELECT d.id, d.filename, d.status FROM documents d WHERE {VISIBLE} AND (%(all)s OR d.id = ANY(%(ids)s))", {"user": request.state.user["id"], "all": not body.document_ids, "ids": body.document_ids})
    ids = [d["id"] for d in chosen if d["status"].startswith("ready")]
    skipped = [d["filename"] for d in chosen if not d["status"].startswith("ready")]
    if not ids:
        raise HTTPException(409, "No selected document is ready yet.")
    q = db.row("INSERT INTO queries (question, document_ids, user_id) VALUES (%s, %s, %s) RETURNING id", (body.question.strip(), ids, request.state.user["id"]))
    threading.Thread(target=qa.answer, args=(q["id"], body.question.strip(), ids, skipped), daemon=True).start()
    return {"id": q["id"]}


@app.get("/api/queries")
def history(request: Request):
    return db.rows("SELECT id, question, status, outcome, created_at FROM queries WHERE user_id = %s ORDER BY created_at DESC LIMIT 30", (request.state.user["id"],))


@app.get("/api/queries/{query_id}")
def query(query_id: uuid.UUID, request: Request):
    q = db.row("""SELECT q.*, (SELECT jsonb_build_object('calls', count(*), 'tokens', coalesce(sum(tokens_in + tokens_out), 0),
        'failures', count(*) FILTER (WHERE outcome <> 'ok')) FROM llm_calls l WHERE l.query_id = q.id) AS llm FROM queries q WHERE id = %s AND user_id = %s""", (query_id, request.state.user["id"]))
    if not q:
        raise HTTPException(404, "Question not found")
    q["events"] = [r["event"] for r in db.rows("SELECT event FROM query_events WHERE query_id = %s ORDER BY seq", (query_id,))]
    return q


@app.get("/api/queries/{query_id}/stream")
async def stream(query_id: uuid.UUID, request: Request):
    """Events are stored, so a refresh or a dropped connection continues from Last-Event-ID."""
    await run_in_threadpool(query, query_id, request)
    seen = request.headers.get("last-event-id", "")

    async def gen():
        last = int(seen) if seen.isdigit() else 0
        idle = 0
        while not await request.is_disconnected():
            rs = await run_in_threadpool(db.rows, "SELECT seq, event FROM query_events WHERE query_id = %s AND seq > %s ORDER BY seq", (query_id, last))
            for r in rs:
                last = r["seq"]
                yield f"id: {last}\ndata: {json.dumps(r['event'])}\n\n"
                if r["event"]["type"] in ("done", "error"):
                    return
            idle = 0 if rs else idle + 1
            if idle and idle % 40 == 0:
                yield ": keep-alive\n\n"
                q = await run_in_threadpool(db.row, "SELECT status, error FROM queries WHERE id = %s", (query_id,))
                if q["status"] == "failed":
                    yield f"data: {json.dumps({'type': 'error', 'message': q['error'] or 'The question failed.'})}\n\n"
                    return
            await asyncio.sleep(0.15)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/metrics")
def metrics(request: Request):
    out = {}
    out["models"] = [{"model": m, "used_today": llm.day_used(m)[0], "daily_limit": settings.llm_rpd, "resets_at": llm.day_used(m)[1],
                      "blocked": db.row("SELECT until, reason FROM llm_blocks WHERE model = %s AND until > now()", (m,))} for m in llm.models()]
    out["calls"] = db.rows("""SELECT purpose, count(*) AS calls, sum(tokens_in) AS tokens_in, sum(tokens_out) AS tokens_out, round(avg(ms))::int AS avg_ms,
        count(*) FILTER (WHERE outcome NOT IN ('ok','cache')) AS failures, count(*) FILTER (WHERE outcome = 'cache') AS cached FROM llm_calls GROUP BY purpose ORDER BY purpose""")
    out["stages"] = db.rows("""SELECT stage, count(*) AS attempts, count(*) FILTER (WHERE outcome <> 'ok') AS failures,
        round(avg(ms) FILTER (WHERE outcome = 'ok'))::int AS avg_ms FROM task_attempts GROUP BY stage ORDER BY stage""")
    out["queries"] = db.rows("""SELECT q.id, q.question, q.outcome, q.status, q.ms, coalesce(sum(l.tokens_in + l.tokens_out), 0) AS tokens, count(l.id) AS calls,
        count(l.id) FILTER (WHERE l.outcome <> 'ok') AS failures FROM queries q LEFT JOIN llm_calls l ON l.query_id = q.id
        WHERE q.user_id = %s GROUP BY q.id ORDER BY q.created_at DESC LIMIT 50""", (request.state.user["id"],))
    return out


@app.get("/api/health")
def health():
    db.row("SELECT 1 AS ok")
    return {"ok": True, "ai_configured": bool(llm.models())}


for ext in (".js", ".mjs"):  # some Windows machines register these as text/plain, which browsers refuse to run
    mimetypes.add_type("text/javascript", ext)
if (ROOT / "frontend" / "dist").exists():
    app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True))
