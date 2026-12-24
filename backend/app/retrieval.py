"""Finds evidence: exact rows from the facts table, and passages by meaning and by words."""
import re

from . import db, embed
from .numbers import human
from .pipeline import METRICS, metric_of, union
from .verify import OTHER, measures

BREAKDOWN = re.compile(r"\b(product|service|segment|region|countr|categor|geograph|business|division|line)", re.I)
EXACT_LIMIT = 20_000  # below this many chunks, exact vector search is fast and never misses a filtered result


def scope(document_ids: list) -> list[dict]:
    return db.rows("""SELECT id, filename, company, title, doc_type, fiscal_year, period_end::text, EXISTS (SELECT 1 FROM documents o WHERE o.id <> d.id AND o.company = d.company
                        AND o.doc_type IS NOT DISTINCT FROM d.doc_type AND o.fiscal_year IS NOT DISTINCT FROM d.fiscal_year AND (o.shared OR o.id = ANY(%(ids)s))) AS twin
                      FROM documents d WHERE id = ANY(%(ids)s) ORDER BY company, fiscal_year DESC NULLS LAST""", {"ids": document_ids})


def name(d: dict) -> str:
    text = " ".join(str(x) for x in (d["company"] or d["filename"], d["doc_type"], f"FY{d['fiscal_year']}" if d["fiscal_year"] else None) if x)
    return f"{text} ({d['filename']})" if d.get("twin") else text  # two files would otherwise have one name in the citations


def labels_in(question: str, docs: list[dict]) -> list[str]:
    """Row names that appear word for word in the question, such as a country, product or segment."""
    q = question.lower()
    words = [(m.start(), m.start(1), m.end(1), m.end()) for m in re.finditer(r"[^\w\s]*(\w+)[^\w\s]*", q)]
    # Every run of words, with and without the marks around it, is looked up in an index, so all rows need not be read.
    runs = {q[a:b][:200] for i, w in enumerate(words) for v in words[i:i + 30] for a in w[:2] for b in v[2:] if b - a >= 4}
    rs = db.rows(r"""SELECT DISTINCT regexp_replace(label, '\s*\(\d\)$', '') AS l FROM facts WHERE document_id = ANY(%s) AND metric IS NULL
                     AND left(lower(regexp_replace(label, '\s*\(\d\)$', '')), 200) = ANY(%s)""", ([d["id"] for d in docs], list(runs)))
    found = [r["l"] for r in rs if len(r["l"]) >= 4 and re.search("[A-Za-z]{3}", r["l"]) and re.search(rf"(?<!\w){re.escape(r['l'].lower())}(?!\w)", question.lower())]
    skip = {"total", "other", "change", "sales", "income", "amount", "year", "years", "company"}
    return sorted((l for l in found if l.lower() not in skip and not any(l != m and l.lower() in m.lower() for m in found)), key=len, reverse=True)[:5]


def short_forms(question: str, docs: list[dict]) -> list[str]:
    """Short names the documents themselves give to words of the question. A table may print "TAC" where the question says "traffic acquisition costs"."""
    words = re.findall(r"[A-Za-z][A-Za-z-]*", question)
    pairs = {(" ".join(run), "".join(w[0] for w in run).upper()) for n in range(2, 7) for i in range(len(words) - n + 1) if (run := words[i:i + n])}
    rs = db.rows("""SELECT DISTINCT p.short FROM unnest(%s::text[], %s::text[]) AS p(phrase, short)
                    WHERE EXISTS (SELECT 1 FROM chunks WHERE document_id = ANY(%s) AND tsv @@ phraseto_tsquery('english', p.phrase || ' ' || p.short) AND position(lower(p.phrase || ' (' || p.short || ')') IN lower(text)) > 0)""",
                 ([p for p, _ in pairs], [s for _, s in pairs], [d["id"] for d in docs])) if pairs else []
    return sorted(r["short"] for r in rs)


def fact_rows(docs: list[dict], metric: str, key: str | None, years: list[int], per_doc: int = 3) -> list[dict]:
    """Best matching table rows per document. The SQL is fixed; the model only supplies values."""
    key = key if key in METRICS else metric_of(metric)
    # Few documents: only their rows are read, so other documents do not slow it down. Many documents: the word indexes find the rows.
    source = "(SELECT * FROM facts WHERE document_id = ANY(%(docs)s) OFFSET 0)" if len(docs) <= 10 else "facts"
    found = db.rows(f"""
      WITH r AS (
        SELECT f.document_id, f.fragment_id, f.row_no, min(f.table_id) AS table_id, min(f.page_no) AS page_no, min(f.label) AS label, min(f.section) AS section,
          min(f.metric) AS metric, bool_or(f.quarterly) AS quarterly, count(DISTINCT f.fiscal_year) FILTER (WHERE f.fiscal_year = ANY(%(years)s)) AS hits,
          count(DISTINCT f.fiscal_year) AS ny, max(f.scale) AS scale,
          CASE WHEN min(f.metric) = %(key)s THEN 1.0 ELSE greatest(similarity(min(f.label), %(m)s), similarity(min(f.section || ' ' || f.label), %(m)s),
               0.9 * word_similarity(%(m)s, min(f.section || ' ' || f.label))) END AS sim
        FROM {source} f WHERE f.document_id = ANY(%(docs)s) AND (f.metric = %(key)s OR %(m)s <%% (f.section || ' ' || f.label) OR f.label %% %(m)s)
        GROUP BY 1, 2, 3),
      ranked AS (SELECT *, row_number() OVER (PARTITION BY document_id ORDER BY
          sim + 0.3 * least(hits, 2) - 0.4 * quarterly::int + 0.1 * (ny > 1)::int + 0.1 * (scale > 1)::int DESC, page_no) AS k FROM r WHERE sim > 0.55)
      SELECT * FROM ranked WHERE k <= %(n)s ORDER BY sim DESC, hits DESC, k""",
                    {"years": years, "key": key, "m": metric, "docs": [d["id"] for d in docs], "n": per_doc})
    return _with_cells(found, docs)


def siblings(question: str, rows: list[dict], docs: list[dict], metric: str, limit: int = 12) -> list[dict]:
    """All rows of the best table that breaks a measure into parts, such as the segments under "Operating Income" or the countries under "Net sales by reportable segment"."""
    parts = {}
    for r in rows:
        if metric_of(re.sub(r"\s+by\s.*", "", r["section"])) == metric:
            parts.setdefault((r["document_id"], r["section"]), r)
    out = []
    if BREAKDOWN.search(question):  # a table may name the measure in its title only: "Revenue, classified by significant product and service offerings"
        for t in db.rows("""SELECT f.id, t.title, t.document_id FROM logical_tables t JOIN table_fragments f ON f.table_id = t.id WHERE t.document_id = ANY(%s)
                            AND t.title ~* '\\m(by|classified|disaggregated)\\M' ORDER BY f.id""", ([d["id"] for d in docs],)):
            if metric in measures(t["title"]) and not OTHER.search(t["title"]):
                parts[t["document_id"], t["id"]] = {"fragment_id": t["id"], "sim": 0.9}
    for (doc, section), r in parts.items():
        section = "" if isinstance(section, int) else section
        out += db.rows("""SELECT document_id, fragment_id, row_no, min(page_no) AS page_no, min(label) AS label, min(section) AS section, min(metric) AS metric, bool_or(quarterly) AS quarterly, %s::float AS sim
                          FROM facts WHERE fragment_id = %s AND section = %s GROUP BY 1, 2, 3 ORDER BY row_no LIMIT %s""", (r["sim"], r["fragment_id"], section, limit))
    return [{**e, "sibling": True} for e in _with_cells(out, docs)]


def _with_cells(found: list[dict], docs: list[dict]) -> list[dict]:
    """Rows with every cell, its place on the page and the table they stand in."""
    if not found:
        return []
    by_id = {d["id"]: d for d in docs}
    at = ([r["fragment_id"] for r in found], [r["row_no"] for r in found])  # everything is fetched at once, so more rows do not mean more trips to the database
    cells_of, table_of = {}, {}
    for c in db.rows("""SELECT f.fragment_id, f.row_no, f.col_label, f.fiscal_year, f.value, f.unit, f.scale, f.raw, f.bbox FROM facts f
                        JOIN unnest(%s::bigint[], %s::int[]) AS w(f, r) ON f.fragment_id = w.f AND f.row_no = w.r ORDER BY f.col_no""", at):
        cells_of.setdefault((c["fragment_id"], c["row_no"]), []).append(c)
    for t in db.rows("""SELECT w.f, w.r, t.title, t.units_note, f.bbox, f.grid -> w.r AS row FROM unnest(%s::bigint[], %s::int[]) AS w(f, r)
                        JOIN table_fragments f ON f.id = w.f JOIN logical_tables t ON t.id = f.table_id""", at):
        table_of[t["f"], t["r"]] = t
    # The same measure and year has a larger value elsewhere in this document, so this row covers only a part, such as one region.
    parts = {(r["fragment_id"], r["row_no"]) for r in db.rows("""SELECT DISTINCT f.fragment_id, f.row_no FROM facts f JOIN unnest(%s::bigint[], %s::int[]) AS w(f, r) ON f.fragment_id = w.f AND f.row_no = w.r
        JOIN facts g ON g.document_id = f.document_id AND g.metric = f.metric AND g.fiscal_year = f.fiscal_year
        WHERE f.unit = 'money' AND g.unit = 'money' AND NOT g.quarterly AND abs(g.value) > abs(f.value) * 1.001""", at)}
    out = []
    for r in found:
        where = (r["fragment_id"], r["row_no"])
        d, t, cells, part = by_id[r["document_id"]], table_of[where], cells_of[where], where in parts
        out.append({"part": part, "type": "row", "document_id": str(d["id"]), "doc": name(d), "company": d["company"], "page": r["page_no"], "fragment_id": r["fragment_id"], "label": r["label"], "section": r["section"],
                    "metric": r["metric"], "title": t["title"], "note": t["units_note"] or "", "table_bbox": t["bbox"], "row_bbox": union([c["b"] for c in t["row"] or []] or [c["bbox"] for c in cells]),
                    "sim": float(r["sim"]), "quarterly": r["quarterly"],
                    "cells": [{"col": c["col_label"], "year": c["fiscal_year"], "value": str(c["value"]), "unit": c["unit"], "raw": c["raw"], "bbox": c["bbox"],
                               "text": human(c["value"], c["unit"])} for c in cells]})
    return out


def core(search: str, docs: list[dict]) -> str:
    """Drop organisation names and years. The documents are already chosen by those, and as search words they drown the topic."""
    names = {w for d in docs for w in re.findall(r"\w{3,}", d["company"] or "")}
    s = re.sub(rf"\b(?:{'|'.join(map(re.escape, sorted(names)))})(?:['’]s)?\b", " ", search, flags=re.I) if names else search
    s = re.sub(r"\s+", " ", re.sub(r"\b(?:fiscal\s+|FY\s?)?(?:19|20)\d\d\b", " ", s, flags=re.I)).strip(" ?.,")
    return s if len(re.findall(r"[A-Za-z]{3,}", s)) >= 1 else search


def passages(docs: list[dict], searches: list[str], limit: int = 10) -> list[dict]:
    """Vector and keyword results merged by reciprocal rank, with a guaranteed share for every document."""
    if not docs:
        return []
    ids = [d["id"] for d in docs]
    small = db.row("SELECT count(*) AS n FROM (SELECT 1 FROM chunks WHERE document_id = ANY(%s) LIMIT %s) x", (ids, EXACT_LIMIT + 1))["n"] <= EXACT_LIMIT
    scores: dict[int, float] = {}
    each = max(4, 24 // len(docs))
    for q in list(dict.fromkeys(core(s, docs) for s in searches))[:3]:
        v = embed.query(q)
        with db.tx() as c:
            if small:
                c.execute("SET LOCAL enable_indexscan = off")
                vec = c.execute("""SELECT id FROM (SELECT id, embedding <=> %s AS s, row_number() OVER (PARTITION BY document_id ORDER BY embedding <=> %s) AS k
                    FROM chunks WHERE document_id = ANY(%s) AND embedding IS NOT NULL) x WHERE k <= %s ORDER BY s""", (v, v, ids, each)).fetchall()
            else:
                c.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                c.execute("SET LOCAL hnsw.ef_search = 100")
                vec = c.execute("SELECT id FROM chunks WHERE document_id = ANY(%s) ORDER BY embedding <=> %s LIMIT 60", (ids, v)).fetchall()
            kw = c.execute("""WITH q AS (SELECT replace(plainto_tsquery('english', %s)::text, ' & ', ' | ')::tsquery AS q)
                SELECT id FROM (SELECT id, ts_rank_cd(tsv, q, 1) AS s, row_number() OVER (PARTITION BY document_id ORDER BY ts_rank_cd(tsv, q, 1) DESC) AS k
                FROM chunks, q WHERE document_id = ANY(%s) AND tsv @@ q) x WHERE k <= %s ORDER BY s DESC LIMIT 60""", (q, ids, each)).fetchall()
        for lst in (vec, kw):
            for i, r in enumerate(lst):
                scores[r["id"]] = scores.get(r["id"], 0) + 1 / (60 + i)
    if not scores:
        return []
    by_id = {d["id"]: d for d in docs}
    rs = {r["id"]: r for r in db.rows("SELECT id, document_id, page_no, kind, heading, text, spans FROM chunks WHERE id = ANY(%s)", (list(scores),))}
    order = sorted(rs, key=lambda i: -scores[i])
    share = max(1, limit // len(docs)) if len(docs) <= limit else 1
    picked, used = [], {}
    for i in order:
        if used.get(rs[i]["document_id"], 0) < share and len(picked) < limit:
            picked.append(i)
            used[rs[i]["document_id"]] = used.get(rs[i]["document_id"], 0) + 1
    picked += [i for i in order if i not in picked][: limit - len(picked)]
    return [{"type": "text", "document_id": str(rs[i]["document_id"]), "doc": name(by_id[rs[i]["document_id"]]), "company": by_id[rs[i]["document_id"]]["company"], "fiscal_year": by_id[rs[i]["document_id"]]["fiscal_year"],
             "page": rs[i]["page_no"], "kind": rs[i]["kind"], "heading": rs[i]["heading"], "text": rs[i]["text"], "spans": rs[i]["spans"]} for i in picked]


def show(e: dict) -> str:
    """How evidence is written in the prompt."""
    if e["type"] == "row":
        cells = "; ".join(f"[{c['col'] or 'value'}] = {c['text']}" for c in e["cells"])
        sec = f"{e['section']} > " if e["section"] and e["section"] != e["label"] else ""
        return f"{e['id']} TABLE ROW | {e['doc']} | page {e['page']} | table: {e['title'][:120]} {e['note'][:80] or '(scale not stated)'}\n  {sec}{e['label']}: {cells}"
    kind = {"table": "TABLE TEXT", "figure": "FIGURE (read by a vision model)"}.get(e["kind"], "TEXT")
    return f"{e['id']} {kind} | {e['doc']} | page {e['page']} | section: {e['heading'][:120]}\n  {e['text'][:1900]}"
