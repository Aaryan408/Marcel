"""Crash, rate limit, concurrency and bad input."""
import io
import json
import threading
import time
import uuid

import httpx
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from app import extract, llm, pipeline, qa, queue, retrieval
from app.config import settings
from app.queue import Permanent, RetryLater


def pdf(pages=1, width=300):
    p = pdfium.PdfDocument.new()
    for _ in range(pages):
        p.new_page(width, 300)
    b = io.BytesIO()
    p.save(b)
    return b.getvalue()


@pytest.fixture
def client(db):
    with TestClient(__import__("app.main", fromlist=["app"]).app) as c:
        c.post("/api/auth/signup", json={"name": "Test", "email": "test@example.com", "password": "password 1"})
        c.post("/api/auth/login", json={"email": "test@example.com", "password": "password 1"})
        yield c


@pytest.fixture
def stages(monkeypatch):
    """Replace slow stages. Each test decides what a page does."""
    ran = []

    def page(task, doc):
        ran.append(task["unit"])
        behaviour = page.on.get(task["unit"])
        if behaviour:
            behaviour()
        return lambda c: c.execute("INSERT INTO pages (document_id, page_no) VALUES (%s, %s)", (doc["id"], task["unit"]))
    page.on = {}
    monkeypatch.setitem(pipeline.STAGES, "extract", page)
    for s in ("embed", "profile"):
        monkeypatch.setitem(pipeline.STAGES, s, lambda t, d: lambda c: None)
    return page, ran


def upload(client, data, name="a.pdf"):
    return client.post("/api/documents", files={"file": (name, data, "application/pdf")})


def drain(limit=200):
    for _ in range(limit):
        t = queue.claim()
        if not t:
            return
        pipeline.process(t)


def test_resume_after_crash_at_page_30_of_50(client, db, stages):
    page, ran = stages
    d = upload(client, pdf(50)).json()["document"]["id"]
    for _ in range(29):
        pipeline.process(queue.claim())
    dead = queue.claim()  # the worker dies here, holding page 30
    assert dead["unit"] == 30
    before = db.rows("SELECT unit, finished_at FROM tasks WHERE status = 'done' ORDER BY unit")
    assert len(before) == 29
    db.run("UPDATE tasks SET lease_until = now() - interval '1 second' WHERE id = %s", (dead["id"],))
    queue.reap()
    drain()
    assert ran == list(range(1, 51))  # every page ran once; none of the first 29 ran again
    assert db.rows("SELECT unit, finished_at FROM tasks WHERE stage = 'extract' AND unit < 30 ORDER BY unit") == before
    assert client.get(f"/api/documents/{d}").json()["status"] == "ready"


def test_a_late_worker_cannot_overwrite(client, db, stages):
    upload(client, pdf(1))
    slow = queue.claim()
    db.run("UPDATE tasks SET lease_until = now() - interval '1 second'")
    queue.reap()
    pipeline.process(queue.claim())
    pipeline.process(slow)  # wakes up after its page was given to someone else
    assert db.row("SELECT count(*) AS n FROM pages")["n"] == 1
    assert db.row("SELECT count(*) AS n FROM task_attempts WHERE stage = 'extract' AND outcome = 'ok'")["n"] == 1


def test_rate_limit_waits_without_using_attempts(client, db, stages):
    page, ran = stages

    def limited():
        raise RetryLater(30, "provider rate limit")
    page.on[2] = limited
    upload(client, pdf(3))
    drain()
    t = db.row("SELECT status, attempts, waiting_for, next_run_at > now() + interval '20 seconds' AS later FROM tasks WHERE stage = 'extract' AND unit = 2")
    assert t == {"status": "pending", "attempts": 0, "waiting_for": "provider rate limit", "later": True}
    assert db.row("SELECT count(*) AS n FROM tasks WHERE stage = 'extract' AND status = 'done'")["n"] == 2


def test_failed_page_is_reported_and_retry_runs_only_that_page(client, db, stages):
    page, ran = stages

    def broken():
        raise Permanent("cannot read")
    page.on[2] = broken
    d = upload(client, pdf(3)).json()["document"]["id"]
    drain()
    doc = client.get(f"/api/documents/{d}").json()
    assert doc["status"] == "ready_with_warnings" and doc["stages"]["extract"]["failed"] == 1
    assert [(i["type"], i["page_no"]) for i in client.get(f"/api/documents/{d}/issues").json()] == [("PAGE_FAILED", 2)]
    page.on.clear()
    ran.clear()
    assert client.post(f"/api/documents/{d}/retry").json() == {"retried": 1}
    drain()
    assert ran == [2]
    assert client.get(f"/api/documents/{d}").json()["status"] == "ready" and client.get(f"/api/documents/{d}/issues").json() == []


def test_transient_errors_back_off_then_fail(client, db, stages):
    page, _ = stages

    def flaky():
        raise TimeoutError("slow")
    page.on[1] = flaky
    upload(client, pdf(1))
    for _ in range(settings.max_attempts):
        db.run("UPDATE tasks SET next_run_at = now()")
        pipeline.process(queue.claim())
    assert db.row("SELECT status, attempts FROM tasks WHERE stage = 'extract'") == {"status": "failed", "attempts": settings.max_attempts}
    assert db.row("SELECT status FROM documents")["status"] == "failed"


def test_a_page_that_kills_workers_cannot_block_the_queue(client, db, stages):
    upload(client, pdf(1))
    for _ in range(3):
        assert queue.claim()
        db.run("UPDATE tasks SET lease_until = now() - interval '1 second'")
        queue.reap()
    assert queue.claim() is None
    assert db.row("SELECT type FROM issues")["type"] == "PAGE_FAILED"


def test_workers_never_share_a_page(client, db, stages):
    _, ran = stages
    upload(client, pdf(40))
    ts = [threading.Thread(target=drain) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(ran) == list(range(1, 41))
    assert db.row("SELECT status FROM documents")["status"] == "ready"


def test_delete_while_processing(client, db, stages):
    d = upload(client, pdf(2)).json()["document"]["id"]
    t = queue.claim()
    assert client.delete(f"/api/documents/{d}").status_code == 204
    pipeline.process(t)
    assert db.row("SELECT count(*) AS n FROM pages")["n"] == 0 and queue.claim() is None


def test_uploads(client, db):
    same = pdf(2)  # generated PDFs contain a timestamp, so reuse the bytes
    ok = upload(client, same, "../../etc/x.pdf").json()
    assert ok["created"] and ok["document"]["filename"] == "x.pdf"
    again = upload(client, same).json()
    assert not again["created"] and again["document"]["id"] == ok["document"]["id"]
    for data, code in [(b"hello", 415), (b"", 415), (b"%PDF-1.7 broken", 422), (same[:200], 422)]:
        assert upload(client, data).status_code == code
    settings.max_pages, old = 1, settings.max_pages
    try:
        assert upload(client, pdf(2, 301)).status_code == 413
    finally:
        settings.max_pages = old
    assert client.get("/api/documents/not-an-id").status_code == 422
    assert client.get("/api/documents/00000000-0000-0000-0000-000000000000").status_code == 404


# ---------- AI provider ----------

@pytest.fixture
def provider(monkeypatch, db):
    """A fake provider. script maps a model to a list of (status, text or error body)."""
    monkeypatch.setattr(settings, "gemini_api_key", "test")
    monkeypatch.setattr(settings, "llm_models", "gemini:first,gemini:second")
    script, calls = {}, []

    def handle(req):
        model = req.url.path.split("/")[-1].split(":")[0]
        calls.append(model)
        status, body = script[model].pop(0) if len(script[model]) > 1 else script[model][0]
        if status != 200:
            return httpx.Response(status, json=body)
        chunk = {"candidates": [{"content": {"parts": [{"text": body}]}}], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}
        return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\n")
    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(handle)))
    return script, calls


LIMIT = {"error": {"message": "quota", "details": [{"retryDelay": "40s"}, {"violations": [{"quotaId": "GenerateRequestsPerMinute"}]}]}}


def test_falls_back_and_remembers_the_limit(provider, db):
    script, calls = provider
    script.update(first=[(429, LIMIT)], second=[(200, '{"a": 1}')])
    did = db.row("INSERT INTO documents (sha256, filename, page_count, pipeline_version) VALUES ('x','x',1,'1') RETURNING id")["id"]
    assert llm.complete("vision", "p", document_id=did) == {"a": 1}
    assert llm.complete("vision", "q", document_id=did) == {"a": 1}
    assert calls == ["first", "second", "second"]  # the limited model is not asked again
    llm.complete("vision", "p", document_id=did)
    assert len(calls) == 3  # answered from the cache
    assert [r["outcome"] for r in db.rows("SELECT outcome FROM llm_calls ORDER BY id")] == ["rate_limited", "ok", "ok", "cache"]


def test_all_limited_means_wait_until_the_provider_says(provider, db):
    script, _ = provider
    script.update(first=[(429, LIMIT)], second=[(429, LIMIT)])
    with pytest.raises(RetryLater) as e:
        llm.complete("vision", "p")
    assert 35 < e.value.seconds <= 41


def test_ingestion_leaves_quota_for_questions(provider, db, monkeypatch):
    script, _ = provider
    script.update(first=[(200, "{}")], second=[(200, "{}")])
    monkeypatch.setattr(settings, "llm_rpd", 10)
    monkeypatch.setattr(settings, "llm_rpm", 100)
    db.run("INSERT INTO llm_reservations (model, tokens, at) SELECT m, 1, greatest(now() - interval '2 minutes', %s) FROM generate_series(1, 7), (VALUES ('gemini:first'), ('gemini:second')) v(m)", (llm.day_start(),))
    with pytest.raises(RetryLater, match="daily"):
        llm.complete("vision", "p")
    assert llm.reserve("gemini:first", 1, interactive=True)[0]


def test_quota_outage_is_explained_and_nothing_unverified_is_shown(provider, db):
    script, _ = provider
    script.update(first=[(429, LIMIT)], second=[(429, LIMIT)])
    LIMIT["error"]["details"][0]["retryDelay"] = "300s"
    q = db.row("INSERT INTO queries (question, document_ids) VALUES ('x', '{}') RETURNING id")["id"]
    qa.answer(q, "What was revenue?", [])
    ev = [r["event"] for r in db.rows("SELECT event FROM query_events WHERE query_id = %s ORDER BY seq", (q,))]
    assert ev[-1]["type"] == "error" and "Try again after" in ev[-1]["message"] and not any(e["type"] == "claim" for e in ev)


def test_overload_wait_grows_only_for_failures_in_a_row(provider, db):
    script, _ = provider
    script.update(first=[(503, {}), (503, {}), (200, "{}"), (503, {})], second=[(200, "{}")])
    waits = []
    for _ in range(4):
        llm.complete("vision", "p")
        b = db.row("SELECT extract(epoch FROM until - now())::float AS s FROM llm_blocks WHERE model = 'gemini:first'")
        waits.append(round(b["s"]) if b else 0)
        db.run("DELETE FROM llm_blocks")
    assert waits == [3, 6, 0, 3]


def test_search_finds_table_rows_and_treats_wildcards_as_text(client, db, stages):
    d = upload(client, pdf(1)).json()["document"]["id"]
    for label in ("Total assets", "Total current assets", "Total other assets, net", "Gross margin 100%"):
        t = db.row("INSERT INTO logical_tables (document_id, title) VALUES (%s, 'T') RETURNING id", (d,))["id"]
        f = db.row("INSERT INTO table_fragments (document_id, page_no, seq, table_id, bbox, grid) VALUES (%s, 1, %s, %s, '{0,0,1,1}', '[]') RETURNING id", (d, t, t))["id"]
        for col in (1, 2):
            db.run("INSERT INTO facts (document_id, table_id, fragment_id, page_no, row_no, col_no, label, col_label, value, unit, scale, raw, bbox) VALUES (%s, %s, %s, 1, 1, %s, %s, '2022', 5, 'USD', 1, '5', '{0,0,1,1}')", (d, t, f, col, label))
    find = lambda q: [r["label"] for r in client.get("/api/search", params={"q": q}).json()]
    assert find("total assets") == ["Total assets"]
    assert find("assets") == ["Total assets", "Total current assets"]
    assert find("0%") == ["Gross margin 100%"]
    assert find("%%") == find("__") == []
    assert client.get("/api/search", params={"q": "a"}).status_code == 422


def test_row_names_are_found_with_marks_and_in_a_large_selection(client, db, stages):
    d = upload(client, pdf(1)).json()["document"]["id"]
    t = db.row("INSERT INTO logical_tables (document_id, title) VALUES (%s, 'T') RETURNING id", (d,))["id"]
    f = db.row("INSERT INTO table_fragments (document_id, page_no, seq, table_id, bbox, grid) VALUES (%s, 1, 1, %s, '{0,0,1,1}', '[]') RETURNING id", (d, t))["id"]
    for i, label in enumerate(("Derivatives, net (a)", "Level 1:", "(Increase)/decrease in allowance", "Greater China (1)", "Rest of Asia")):
        db.run("INSERT INTO facts (document_id, table_id, fragment_id, page_no, row_no, col_no, label, col_label, fiscal_year, value, unit, scale, raw, bbox) VALUES (%s, %s, %s, 1, %s, 1, %s, '2022', 2022, 5, 'money', 1, '5', '{0,0,1,1}')", (d, t, f, i, label))
    docs = retrieval.scope([d])
    for q, label in (("How much was Derivatives, net (a) in 2022?", "Derivatives, net (a)"), ("What is Level 1: in 2022?", "Level 1:"), ("Explain (increase)/decrease in allowance.", "(Increase)/decrease in allowance"),
                     ("Net sales in Greater China?", "Greater China")):
        assert retrieval.labels_in(q, docs) == [label]
    assert retrieval.labels_in("Sales in Asian markets", docs) == []
    many = docs + [{**docs[0], "id": uuid.uuid4()} for _ in range(12)]  # more than 10 documents use the word indexes, and must find the same rows
    assert [r["label"] for r in retrieval.fact_rows(many, "greater china", None, [2022])] == [r["label"] for r in retrieval.fact_rows(docs, "greater china", None, [2022])] == ["Greater China (1)"]


def test_a_company_in_a_document_not_identified_yet_is_not_refused(client, db, stages, monkeypatch):
    d = upload(client, pdf(1)).json()["document"]["id"]
    db.run("INSERT INTO chunks (document_id, unit, page_no, kind, text, spans) VALUES (%s, 0, 1, 'text', 'Zephyr Tools Ltd earned revenue of $ 512 million.', '[]')", (d,))
    docs = db.rows("SELECT * FROM documents")
    monkeypatch.setattr(qa, "get_stream_writer", lambda: lambda e: None)

    def ask(*names):
        monkeypatch.setattr(qa.llm, "complete", lambda *a, **k: {"unknown_companies": list(names)})
        return qa.plan({"question": "What was revenue?", "query_id": None, "docs": docs, "until": time.monotonic() + 30})
    out = ask("Zephyr Tools Ltd")
    assert out["missing"] == [] and [str(x["id"]) for x in out["use"]] == [d]
    assert ask("Tesla")["missing"] == ["Tesla is not covered by the selected documents."]
    assert ask("Zeph")["missing"]  # part of a word is not a match


def test_a_sentence_read_as_a_heading_stays_searchable(client, db, stages):
    d = upload(client, pdf(1)).json()["document"]["id"]
    rows = [("heading", "Results"), ("text", "Costs fell 5% in 2024."), ("heading", "Revenue was $ 512 million in fiscal 2024."), ("heading", "Risk factors"), ("heading", "Outlook")]
    for n, (kind, text) in enumerate(rows):
        db.run("INSERT INTO regions (document_id, page_no, seq, kind, bbox, text, method) VALUES (%s, 1, %s, %s, '{0,0,1,1}', %s, 'native')", (d, n, kind, text))
    save = pipeline.do_structure({"unit": 0}, {"id": d})
    with db.tx() as c:
        save(c)
    assert [r["text"] for r in db.rows("SELECT text FROM chunks ORDER BY id")] == ["Costs fell 5% in 2024.", "Revenue was $ 512 million in fiscal 2024."]


def test_when_a_key_is_used_up_the_next_key_then_the_next_model_answers(provider, db, monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "one, two")
    assert llm.models() == ["gemini:first", "gemini@2:first", "gemini:second", "gemini@2:second"]
    assert llm._split("gemini@2:first") == ("gemini", "two", "first")
    used, problem = [], [llm.ProviderError(429, "quota per day", 5000, True)]

    def fake(http, key, model, *a):
        used.append((key, model))
        if model == "first":
            raise problem[0]
        yield "{}"
    monkeypatch.setitem(llm.PROVIDERS, "gemini", fake)
    assert llm.complete("plan", "p") == {}
    assert used == [("one", "first"), ("two", "first"), ("one", "second")]
    assert llm.complete("plan", "p") == {} and len(used) == 4  # used-up keys are not asked again
    # A busy model is busy for every key, so the second key is not wasted on it.
    db.run("DELETE FROM llm_blocks")
    used.clear()
    problem[0] = llm.ProviderError(503, "high demand", 5)
    assert llm.complete("plan", "p") == {} and used == [("one", "first"), ("one", "second")]


def test_a_silent_or_interrupted_model_hands_over(provider, db, monkeypatch):
    monkeypatch.setattr(settings, "llm_models", "gemini:first,gemini:second")
    used, script = [], {"first": ["silent"], "second": ["ok"]}

    def fake(http, key, model, *a):
        used.append((model, http.timeout.read))
        what = script[model][0]
        if what == "silent":
            raise httpx.ReadTimeout("silent")
        yield '{"type":"missing","text":"half"}\n'
        if what == "cut":
            raise httpx.ReadError("cut")
    monkeypatch.setitem(llm.PROVIDERS, "gemini", fake)
    monkeypatch.setattr(llm.httpx, "Client", httpx._client.Client)
    q = db.row("INSERT INTO queries (question, document_ids) VALUES ('x', '{}') RETURNING id")["id"]
    assert "half" in "".join(llm.stream("write", "p", query_id=q))
    assert used == [("first", settings.first_reply_seconds), ("second", settings.first_reply_seconds)]
    assert db.row("SELECT until - now() > interval '4 seconds' AS ok FROM llm_blocks WHERE model = 'gemini:first'")["ok"]
    # An answer cut in the middle starts over with the next model, without repeating or losing anything.
    db.run("DELETE FROM llm_blocks")
    script["first"] = ["cut"]
    used.clear()
    state = {"query_id": q, "question": "x", "evidence": {}, "plan": {"years": [], "unknown_companies": [], "companies": []}, "docs": [], "use": [], "until": time.monotonic() + 60}
    assert qa._write(state, "p", "write")["missing"] == ["half"] and [m for m, _ in used] == ["first", "second"]
    db.run("DELETE FROM llm_blocks")
    assert llm.complete("plan", "p", query_id=q)["text"] == "half"


def test_the_known_company_is_answered_when_another_is_missing():
    s = {"plan": {"unknown_companies": ["Tesla"], "companies": ["Apple Inc."]}}
    assert "nothing about Tesla" in qa._covered(s) and "for Apple Inc. alone" in qa._covered(s)
    missing = []
    for text in ("Tesla revenue for 2022", "Apple's revenue for 2030"):
        qa._handle({**s, "question": "x", "evidence": {}}, {"type": "missing", "text": text}, [], [], missing, [])
    assert missing == ["Apple's revenue for 2030"]  # Tesla is already reported once
    s["plan"]["unknown_companies"] = []
    assert qa._covered(s) == ""


def _state(question, evidence, years, key=None):
    docs = [{"id": d, "company": c} for d, c in {(e["document_id"], e["company"]) for e in evidence}]
    return {"question": question, "evidence": {e["id"]: e for e in evidence}, "docs": docs, "use": docs,
            "plan": {"years": years, "metrics": [{"name": "x", "key": key}], "companies": [], "unknown_companies": []}}


def test_code_adds_the_change_a_model_left_out(monkeypatch):
    from test_verify import ROW
    out = []
    monkeypatch.setattr(qa, "get_stream_writer", lambda: out.append)
    monkeypatch.setattr(qa.db, "rows", lambda *a: [])
    row = {**ROW, "quarterly": False}
    ask = lambda q, shown=(): (out.clear(), qa.finish({**_state(q, [row], [2021, 2022], "research_and_development"), "shown": list(shown)}), [e["text"] for e in out if e["type"] == "claim"])[2]
    assert ask("By what percentage did Apple's R&D change from 2021 to 2022?") == ["Apple Inc.: Research and development rose by 19.8% from 2021 to 2022 ($ 21,914 to $ 26,251)."]
    assert "$4,337 million" in ask("How much did R&D grow from 2021 to 2022?")[0]
    japan = _state("How did Apple's net sales in Japan change between 2021 and 2022?", [{**row, "label": "Japan", "metric": None}], [2021, 2022])
    japan["plan"]["metrics"] = [{"name": "net sales", "key": "revenue"}, {"name": "Japan", "key": None}]
    assert [text for text, _ in qa._change(japan)] == ["Apple Inc.: Japan rose by $4,337 million from 2021 to 2022 ($ 21,914 to $ 26,251)."]
    assert ask("What was R&D in 2021 and 2022?") == [] and ask("How did R&D change?", ["calculated..."]) == []


def test_a_change_is_given_as_amount_and_percentage_when_both_are_asked(monkeypatch):
    from test_verify import ROW
    out = []
    monkeypatch.setattr(qa, "get_stream_writer", lambda: out.append)
    monkeypatch.setattr(qa.db, "rows", lambda *a: [])
    s = _state("How much did Apple's R&D grow in 2022, in dollars and in percent?", [{**ROW, "quarterly": False}], [2021, 2022], "research_and_development")
    both = [text for text, _ in qa._change(s)]
    assert len(both) == 2 and "$4,337 million" in both[0] and "19.8%" in both[1]
    # The model gave the amount, so only the percentage is added.
    text, cites = qa._change(s)[0]
    shown = []
    qa._show(s, text, cites, "calculated", shown)
    out.clear()
    qa.finish({**s, "shown": shown})
    assert [e["text"] for e in out if e["type"] == "claim"] == [both[1]]


def test_a_margin_is_calculated_by_code_when_the_model_leaves_it_out(monkeypatch):
    from test_verify import ROW, cell
    out = []
    monkeypatch.setattr(qa, "get_stream_writer", lambda: out.append)
    monkeypatch.setattr(qa.db, "rows", lambda *a: [])
    rows = [{**ROW, "id": i, "label": label, "metric": key, "quarterly": False, "cells": [cell(2022, v, str(v))]} for i, label, key, v in (("E1", "Operating income", "operating_income", 30), ("E2", "Net sales", "revenue", 120))]
    s = _state("What was Apple's operating margin in 2022?", rows, [2022])
    qa.finish({**s, "shown": []})
    assert [e["text"] for e in out if e["type"] == "claim"] == ["Apple Inc.: operating margin in 2022 was 25.0% of revenue."]
    out.clear()
    qa.finish({**_state("What was Apple's gross margin in 2022?", rows, [2022]), "shown": []})  # the row it needs is not there
    assert [e["type"] for e in out] == ["refusal", "done"]


def test_search_finds_short_names_and_every_part_of_a_breakdown(client, db, stages):
    d = upload(client, pdf(1)).json()["document"]["id"]
    db.run("INSERT INTO chunks (document_id, unit, page_no, kind, text, spans) VALUES (%s, 0, 1, 'text', 'We pay traffic acquisition costs (TAC) to partners.', '[]')", (d,))
    docs = [{"id": uuid.UUID(d), "company": "Zephyr", "filename": "z.pdf", "doc_type": "10-K", "fiscal_year": 2022}]
    assert retrieval.short_forms("What were Zephyr's traffic acquisition costs in 2022?", docs) == ["TAC"]
    assert retrieval.short_forms("What were Zephyr's total advertising costs in 2022?", docs) == []
    grid = json.dumps([[{"t": "x", "b": [0, 0, 1, 1]}]] * 5)
    t = db.row("INSERT INTO logical_tables (document_id, title) VALUES (%s, 'Segments') RETURNING id", (d,))["id"]
    f = db.row("INSERT INTO table_fragments (document_id, page_no, seq, table_id, bbox, grid) VALUES (%s, 1, 0, %s, '{0,0,1,1}', %s) RETURNING id", (d, t, grid))["id"]
    for i, (label, section) in enumerate([("Cloud", "Operating Income"), ("Games", "Operating Income"), ("Office", "Operating Income"), ("Cloud", "Revenue")]):
        db.run("""INSERT INTO facts (document_id, table_id, fragment_id, page_no, row_no, col_no, label, section, col_label, fiscal_year, value, unit, scale, raw, bbox)
                  VALUES (%s, %s, %s, 1, %s, 1, %s, %s, '2022', 2022, 5, 'money', 1, '5', '{0,0,1,1}')""", (d, t, f, i, label, section))
    one = [r for r in retrieval.fact_rows(docs, "Operating Income Cloud", None, [2022]) if r["section"] == "Operating Income"][:1]
    assert [r["label"] for r in retrieval.siblings("Which segment earned the most?", one, docs, "operating_income")] == ["Cloud", "Games", "Office"]
    assert retrieval.siblings("Which segment earned the most?", one, docs, "revenue") == []


def test_an_empty_answer_gets_one_more_try_and_the_checks_stay(db, monkeypatch):
    """The first two versions claim too much. The third is accepted. When none is right, nothing is shown."""
    D = "00000000-0000-0000-0000-000000000001"
    text = "Zen makes money by selling sensors to laboratories in many countries."
    ev = {"id": "E1", "type": "text", "document_id": D, "doc": "Zen", "company": "Zen", "page": 1, "kind": "prose", "fiscal_year": 2022, "heading": "", "text": text, "spans": [{"page": 1, "bbox": [0, 0, 1, 1], "text": text}]}
    monkeypatch.setattr(qa.retrieval, "scope", lambda ids: [{"id": D, "company": "Zen", "title": "", "filename": "z", "doc_type": "", "fiscal_year": 2022}])

    def retrieve(s):
        return {"evidence": {"E1": ev}}
    monkeypatch.setattr(qa, "retrieve", retrieve)
    drafts = []

    accepted = ""

    def stream(purpose, prompt, *a, **k):
        if purpose == "check":
            yield json.dumps({"i": 0, "supported": accepted in prompt, "reason": "too strong"})
            return
        drafts.append(purpose)
        yield json.dumps({"type": "claim", "text": f"Zen sells sensors, version {'one two three four'.split()[len(drafts) - 1]}.", "evidence": ["E1"], "quote": "selling sensors to laboratories"})
    monkeypatch.setattr(qa.llm, "stream", stream)

    def run(good):
        nonlocal accepted
        accepted = good
        drafts.clear()
        monkeypatch.setattr(qa.llm, "complete", lambda purpose, prompt, **k: {"companies": ["Zen"]})
        q = db.row("INSERT INTO queries (question, document_ids) VALUES ('x', '{}') RETURNING id")["id"]
        monkeypatch.setattr(qa, "GRAPH", qa.build())
        qa.answer(q, "How does Zen make money?", [])
        return [r["event"]["type"] for r in db.rows("SELECT event FROM query_events WHERE query_id = %s ORDER BY seq", (q,)) if r["event"]["type"] != "stage"]
    assert run("version three") == ["claim", "done"] and drafts == ["write", "repair", "repair"]
    assert run("version nine") == ["withheld", "refusal", "done"] and len(drafts) == 3


def test_values_asked_for_by_name_are_answered_by_code_alone(client, db, stages, monkeypatch):
    d = upload(client, pdf(1)).json()["document"]["id"]
    db.run("UPDATE documents SET status = 'ready', company = 'Zen Corp', fiscal_year = 2022, doc_type = 'report'")
    t = db.row("INSERT INTO logical_tables (document_id, title, units_note) VALUES (%s, 'Results', 'in millions') RETURNING id", (d,))["id"]
    f = db.row("INSERT INTO table_fragments (document_id, page_no, seq, table_id, bbox, grid) VALUES (%s, 1, 0, %s, '{0,0,1,1}', %s) RETURNING id", (d, t, json.dumps([[{"t": "Revenue", "b": [0, 0, 1, 1]}]])))["id"]
    for col, year, value in ((1, 2022, 1200), (2, 2021, 1000)):
        db.run("""INSERT INTO facts (document_id, table_id, fragment_id, page_no, row_no, col_no, label, col_label, fiscal_year, value, unit, scale, raw, bbox, metric)
                  VALUES (%s, %s, %s, 1, 0, %s, 'Revenue', %s, %s, %s, 'money', 1000000, 'x', %s, 'revenue')""", (d, t, f, col, str(year), year, value * 1000000, [col / 4, 0.0, 1.0, 1.0]))
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "retrieval_mode", "facts")  # the embedding model is not needed

    def ask(question):
        q = db.row("INSERT INTO queries (question, document_ids) VALUES (%s, '{}') RETURNING id", (question,))["id"]
        qa.answer(q, question, [d])
        return [r["event"] for r in db.rows("SELECT event FROM query_events WHERE query_id = %s ORDER BY seq", (q,)) if r["event"]["type"] != "stage"]
    first = ask("What was Zen's revenue in 2022?")
    assert [e["type"] for e in first] == ["claim", "done"] and first[-1]["outcome"] == "answered"
    assert first[0]["text"] == "Zen Corp: Revenue in 2022: $1,200 million." and first[0]["citations"][0]["page"] == 1
    assert "rose by 20.0% from 2021 to 2022" in ask("By what percentage did Zen's revenue change from 2021 to 2022?")[2]["text"]
    for question in ("What was Tesla's revenue in 2022?", "What was Zen's revenue in 2015?", "Compare the revenue of Zen and Tesla in 2022.", "What risks does Zen describe?", "What was Zen's revenue as a percentage of assets in 2022?"):  # nothing that code can prove
        assert [e["type"] for e in ask(question)] == ["error"], question
    # The same year with another value in the table: code does not choose, so the AI is asked.
    f = db.row("INSERT INTO table_fragments (document_id, page_no, seq, table_id, bbox, grid) VALUES (%s, 1, 1, %s, '{0,0,1,1}', %s) RETURNING id", (d, t, json.dumps([[{"t": "Revenue", "b": [0, 0, 1, 1]}]])))["id"]
    db.run("""INSERT INTO facts (document_id, table_id, fragment_id, page_no, row_no, col_no, label, col_label, fiscal_year, value, unit, scale, raw, bbox, metric)
              VALUES (%s, %s, %s, 1, 0, 1, 'Revenue', '2022', 2022, 1300000000, 'money', 1000000, 'y', %s, 'revenue')""", (d, t, f, [0.2, 0.0, 1.0, 1.0]))
    assert [e["type"] for e in ask("What was Zen's revenue in 2022?")][-2:] == ["away", "done"]


def test_an_open_question_shows_the_closest_passages_when_the_ai_is_away(monkeypatch):
    out = []
    monkeypatch.setattr(qa, "get_stream_writer", lambda: out.append)
    text = "The weather was mild. Our suppliers may stop production. Such supply interruptions are a risk for Zen."
    ev = {"id": "E1", "type": "text", "document_id": "d", "doc": "Zen", "company": "Zen", "page": 3, "kind": "prose", "heading": "", "text": text, "spans": [{"page": 3, "bbox": [0, 0, 1, 1], "text": text}]}
    away = RetryLater(60, "provider unavailable")

    def ask(question):
        out.clear()
        s = {**_state(question, [ev, {**ev, "id": "E2"}], []), "away": away}
        s["plan"].update(needs_text=True, metrics=[])
        return qa.tables(s)
    assert ask("What supply risks does Zen describe?")["shown"] == []
    assert [e["type"] for e in out] == ["away", "passages"] and "no answer was written" in out[0]["text"]  # the warning comes first
    assert len(out[1]["items"]) == 1 and out[1]["items"][0]["text"] == "Our suppliers may stop production. Such supply interruptions are a risk for Zen." and out[1]["items"][0]["citation"]["page"] == 3
    for question in ("What supply risks does Tesla describe?", "Who sits on the board of Zen?"):  # another organisation, another subject
        with pytest.raises(RetryLater):
            ask(question)


def test_an_open_question_is_read_twice_before_it_is_refused(monkeypatch):
    monkeypatch.setattr(qa, "get_stream_writer", lambda: lambda e: None)
    empty = {"held": [], "shown": [], "failed": [], "away": None, "missing": ["nothing"]}
    calls = []
    monkeypatch.setattr(qa, "_write", lambda s, prompt, purpose: calls.append(prompt) or (empty if len(calls) == 1 else {**empty, "held": ["a claim"]}))
    state = lambda open_question: {"question": "What risks?", "evidence": {}, "plan": {"needs_text": open_question, "unknown_companies": [], "companies": []}}
    assert qa.write(state(True))["held"] and len(calls) == 2 and "Read every passage again" in calls[1]
    calls.clear()
    assert not qa.write(state(False))["held"] and len(calls) == 1  # a value that is not there stays refused


def test_a_document_stalled_between_two_stages_goes_on(client, db, stages, monkeypatch):
    """The worker saves the last page and dies before it starts the next stage. No task is open, so only the sweep can see it."""
    d = upload(client, pdf(2)).json()["document"]["id"]
    real, stop = pipeline.advance, [True]
    monkeypatch.setattr(pipeline, "advance", lambda i: None if stop[0] else real(i))
    drain()
    assert client.get(f"/api/documents/{d}").json()["status"] == "processing" and not queue.claim()
    stop[0] = False
    queue.reap()
    drain()
    assert client.get(f"/api/documents/{d}").json()["status"] == "ready"


def test_a_hanging_page_stops_the_worker(db, monkeypatch):
    left = []
    monkeypatch.setattr(queue.os, "_exit", lambda code: (left.append(code), beat.stop.set()))
    monkeypatch.setattr(settings, "lease_seconds", 0.04)
    monkeypatch.setattr(settings, "unit_seconds", 0.05)
    beat = queue.heartbeat({"id": 0, "lease_token": uuid.uuid4(), "stage": "extract", "unit": 1})
    with beat:
        time.sleep(0.6)
    assert left == [1]


def test_the_title_pages_are_read_again_for_the_company_name(client, db, stages):
    d = upload(client, pdf(5)).json()["document"]["id"]
    drain()
    open_profile = lambda: db.row("SELECT status FROM tasks WHERE document_id = %s AND stage = 'profile'", (d,))
    assert open_profile()["status"] == "done"
    db.run("UPDATE tasks SET status = 'failed' WHERE stage = 'extract' AND unit = 5")
    pipeline.retry_failed(d)
    assert open_profile()["status"] == "done"
    db.run("UPDATE tasks SET status = 'failed' WHERE stage = 'extract' AND unit = 1")
    pipeline.retry_failed(d)
    assert open_profile() is None


def test_an_unknown_company_is_refused_for_margins_and_changes_too(monkeypatch):
    out = []
    monkeypatch.setattr(qa, "get_stream_writer", lambda: out.append)
    monkeypatch.setattr(qa.db, "rows", lambda *a: [])
    docs = [{"id": 1, "company": "Apple Inc."}]
    for question in ("What was Tesla's operating margin in 2022?", "How did Tesla's revenue change from 2021 to 2022?"):
        out.clear()
        qa.finish({"question": question, "docs": docs, "use": docs, "plan": {"years": [2021, 2022], "metrics": [{"name": "revenue", "key": "revenue"}], "companies": [], "unknown_companies": ["Tesla"]}, "missing": ["Tesla is not covered."]})
        assert [e["type"] for e in out] == ["refusal", "done"]


def test_code_does_not_take_a_segment_value_from_the_wrong_table():
    from test_verify import SEG
    rows = [{**SEG(i, "Google Cloud", section, v, title), "quarterly": False} for i, section, v, title in (("R", "", 26280, "Disaggregated Revenues"), ("G", "", 30182, "Changes in the carrying amount of goodwill"), ("O", "Operating income (loss):", -2968, "Segments"))]
    ask = lambda q: [e["id"] for e in qa._rows_for(_state(q, rows, [2022]), "Apple Inc.", {"name": "Google Cloud", "key": None})]
    assert ask("What was the operating income of Google Cloud in 2022?") == ["O"]
    assert ask("What was the revenue of Google Cloud in 2022?") == ["R"]
    assert ask("What was the net income of Google Cloud in 2022?") == []


def test_tables_across_pages_are_joined_only_when_they_are_one_table():
    grid = lambda *rows: [[{"t": t, "b": [0, 0, 1, 1], "h": not i} for t in r] for i, r in enumerate(rows)]
    part = lambda page, seq, box, g: {"id": page, "page_no": page, "seq": seq, "bbox": box, "context": "", "grid": g}
    one = part(1, 5, [0, 0.4, 1, 0.9], grid(("Country", "North", "South"), ("Peru", "10", "20")))
    two = lambda *head: part(2, 5, [0, 0.1, 1, 0.5], grid(head, ("Chile", "30", "40")))
    kinds = lambda second, regions=(): (lambda g, i: (len(g), [x["type"] for _, x in i]))(*pipeline.join_tables([dict(one), second], list(regions)))
    assert kinds(two("Country", "North", "South")) == (1, ["TABLE_SPLIT"])  # the same heading again, without any year in it
    assert kinds(two("Country", "East", "West")) == (2, ["TABLE_JOIN_UNSURE"])
    title = {"page_no": 2, "seq": 1, "kind": "heading", "bbox": [0, 0, 1, 0.1], "text": "Statement of equity"}
    assert kinds(two("Country", "North", "South"), [title]) == (2, [])  # a table with a title of its own is another table
    again = {**title, "text": "Sales by country (continued)"}
    assert kinds(two("Country", "North", "South"), [{**title, "page_no": 1, "text": "Sales by country"}, again]) == (1, ["TABLE_SPLIT"])
    # The running header of the page before, read as a heading on this one, is not a title.
    header = {"page_no": 1, "seq": 0, "kind": "page_header", "bbox": [0, 0, 1, 0.1], "text": "PART II Item 7"}
    assert kinds(two("Country", "East", "West"), [header, {**title, "text": "PART II Item 7"}]) == (2, ["TABLE_JOIN_UNSURE"])


def test_each_prose_statement_appears_when_its_own_verdict_arrives(monkeypatch):
    log = []
    monkeypatch.setattr(qa, "get_stream_writer", lambda: lambda e: log.append(e.get("text")) if e["type"] == "claim" else None)

    def stream(*a, **k):
        for i, ok in enumerate((True, False, True)):
            yield json.dumps({"i": i, "supported": ok, "reason": "no"}) + "\n"
            log.append(f"verdict {i}")
        raise llm.Interrupted(1, "stopped")  # the fourth never gets a verdict
    monkeypatch.setattr(qa.llm, "stream", stream)
    ev = {"id": "E1", "type": "text", "doc": "Zen", "heading": "", "text": "a b c d"}
    held = [{"text": f"statement {i}", "quote": "a", "citations": [{"evidence": "E1", "marks": [{"role": "region", "bbox": [0, 0, 1, 1]}]}], "line": str(i)} for i in range(4)]
    out = qa.meaning({"held": held, "failed": [], "shown": [], "evidence": {"E1": ev}, "query_id": None, "until": time.monotonic() + 30})
    assert log[:4] == ["statement 0", "verdict 0", "verdict 1", "statement 2"] and log[-1] == "statement 3" and log.count("statement 0") == 1
    assert [f["line"] for f in out["failed"]] == ["1"]


def test_a_range_of_years_means_every_year_between():
    f = qa._between_years
    assert f("What was Apple's revenue from 2020 to 2022?") == f("Revenue between 2020 and 2022?") == [2020, 2021, 2022]
    assert f("How did revenue change from 2020 to 2022?") == f("Compare 2020 and 2022.") == f("Revenue in 2022?") == []


def test_a_chart_keeps_the_heading_above_it_and_two_files_get_two_names(client, db, stages, monkeypatch):
    d = upload(client, pdf(1)).json()["document"]["id"]
    for seq, kind, text in ((0, "heading", "Old title"), (1, "heading", "Zen: units shipped by year"), (2, "figure", "")):
        db.run("INSERT INTO regions (document_id, page_no, seq, kind, bbox, text, method) VALUES (%s, 1, %s, %s, '{0,0.2,1,0.8}', %s, 'text')", (d, seq, kind, text))
    monkeypatch.setattr(pipeline.llm, "complete", lambda *a, **k: {"kind": "chart", "description": "Bars.", "values": []})
    monkeypatch.setattr(extract, "render", lambda *a: b"")
    monkeypatch.setattr(extract, "printed_in", lambda *a: (None, []))
    monkeypatch.setattr(extract, "confirmed_pairs", lambda *a: (["2021: 455", "2022: 520"], []))
    monkeypatch.setattr(pipeline.embed, "passages", lambda texts: [None for _ in texts])
    with db.tx() as c:
        pipeline.do_vision({"unit": 1}, {"id": d, "path": ""})(c)
    assert db.row("SELECT heading FROM chunks WHERE document_id = %s AND kind = 'figure'", (d,))["heading"] == "Zen: units shipped by year (chart)"
    e = upload(client, pdf(2), "b.pdf").json()["document"]["id"]
    db.run("UPDATE documents SET company = 'Zen', doc_type = '10-K', fiscal_year = 2022")
    assert sorted(retrieval.name(x) for x in retrieval.scope([d, e])) == ["Zen 10-K FY2022 (a.pdf)", "Zen 10-K FY2022 (b.pdf)"]
    db.run("UPDATE documents SET fiscal_year = 2021 WHERE id = %s", (e,))
    assert sorted(retrieval.name(x) for x in retrieval.scope([d, e])) == ["Zen 10-K FY2021", "Zen 10-K FY2022"]


def test_a_letterhead_names_the_subject_only_in_a_file_without_an_author(client, db, stages):
    d = upload(client, pdf(1)).json()["document"]["id"]
    db.run("INSERT INTO pages (document_id, page_no, text) VALUES (%s, 1, 'THE WELCH FOUNDATION Budget: $15,000')", (d,))
    e = {"id": "E1", "type": "text", "document_id": d, "page": 1, "heading": "", "text": "Budget: $15,000"}
    ask = lambda company: qa._about({"plan": {"mentioned": ["Welch Foundation"]}, "evidence": {"E1": {**e, "company": company}}}, "The Welch Foundation was asked for $15,000.", [{"evidence": "E1"}])
    ask(None)
    with pytest.raises(qa.Rejected):
        ask("Microsoft")
