"""Database retrieval time as the corpus grows. Uses its own database with synthetic chunks, copied table rows and no AI.

    backend/.venv/Scripts/python eval/load_test.py 100000"""
import pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "backend"))
import numpy as np
import psycopg

from app import db, embed, retrieval
from app.config import settings

N, PER_DOC = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000, 500
base = settings.database_url
settings.database_url = base.rsplit("/", 1)[0] + "/docqa_load"
with psycopg.connect(base, autocommit=True) as c:
    c.execute("DROP DATABASE IF EXISTS docqa_load WITH (FORCE)")
    c.execute("CREATE DATABASE docqa_load")
    real = c.execute("SELECT heading, text, embedding::text FROM chunks WHERE embedding IS NOT NULL ORDER BY id LIMIT 3000").fetchall()
    reports = [r[0] for r in c.execute("SELECT id FROM documents WHERE doc_type = '10-K' ORDER BY filename")]
    tables = {d: c.execute("SELECT f.id, t.title, t.units_note, f.page_no, f.seq, f.bbox, f.grid::text FROM table_fragments f JOIN logical_tables t ON t.id = f.table_id WHERE f.document_id = %s", (d,)).fetchall() for d in reports}
    FACT = "fragment_id, page_no, row_no, col_no, label, section, metric, col_label, fiscal_year, quarterly, value, unit, scale, raw, bbox"
    facts = {d: c.execute(f"SELECT {FACT} FROM facts WHERE document_id = %s", (d,)).fetchall() for d in reports}
db.init()
rng = np.random.default_rng(1)
vecs = np.array([np.fromstring(r[2].strip("[]"), sep=",") for r in real], dtype="float32")
start = time.time()
with psycopg.connect(settings.database_url) as c:
    c.execute("DROP INDEX chunks_vec")
    c.execute("INSERT INTO documents (sha256, filename, page_count, pipeline_version, status, company) SELECT g::text, g || '.pdf', 100, '1', 'ready', 'Company ' || g FROM generate_series(1, %s) g", (N // PER_DOC,))
    ids = [r[0] for r in c.execute("SELECT id FROM documents")]
    with c.cursor().copy("COPY chunks (document_id, unit, page_no, kind, heading, text, spans, embedding) FROM STDIN") as cp:
        for i in range(N):  # real passages with slightly moved vectors, so the distribution is realistic
            j = i % len(real)
            v = vecs[j] + rng.normal(0, .02, 384)
            cp.write_row((ids[i // PER_DOC], 0, i % 100 + 1, "prose", real[j][0], real[j][1], "[]", "[" + ",".join(f"{x:.4f}" for x in v / np.linalg.norm(v)) + "]"))
    n, ftotal = 0, 0
    for i, d in enumerate(ids):  # the tables and rows of a real 10-K for every document
        real_id, new = reports[i % len(reports)], {}
        for t in tables[real_id]:
            n += 1
            new[t[0]] = n
        with c.cursor() as cur:
            with cur.copy("COPY logical_tables (id, document_id, title, units_note) FROM STDIN") as cp:
                for t in tables[real_id]:
                    cp.write_row((new[t[0]], d, t[1], t[2]))
            with cur.copy("COPY table_fragments (id, document_id, page_no, seq, table_id, bbox, grid) FROM STDIN") as cp:
                for t in tables[real_id]:
                    cp.write_row((new[t[0]], d, t[3], t[4], new[t[0]], t[5], t[6]))
            with cur.copy(f"COPY facts (document_id, table_id, {FACT}) FROM STDIN") as cp:
                for f in facts[real_id]:
                    cp.write_row((d, new[f[0]], new[f[0]], *f[1:]))
                    ftotal += 1
    c.execute("SET maintenance_work_mem = '1GB'")
    c.execute("SET max_parallel_maintenance_workers = 0")
    c.execute("CREATE INDEX chunks_vec ON chunks USING hnsw (embedding vector_cosine_ops)")
with psycopg.connect(settings.database_url, autocommit=True) as c:
    c.execute("VACUUM ANALYZE")
print(f"{ftotal:,} table values. {N:,} chunks in {len(ids)} documents, prepared in {time.time() - start:.0f} s")
docs = [{**d, "fiscal_year": None} for d in db.rows("SELECT id, filename, company, doc_type FROM documents")]
qs = ["supply chain risk", "research and development expense", "how revenue is recognized", "cyber attack", "number of employees", "share repurchase program", "effective tax rate", "lease obligations"]
embed.query("warm up")
asks = {"passages": lambda sel, q: retrieval.passages(sel, [q]), "table rows": lambda sel, q: retrieval.fact_rows(sel, q, None, [2022], 2),
        "names": lambda sel, q: (retrieval.labels_in(f"What was the {q} of Google Cloud in 2022?", sel), retrieval.short_forms(f"What was the {q} of Google Cloud in 2022?", sel))}
for name, sel in (("all documents", docs), ("3 documents", docs[:3])):
    for part, ask in asks.items():
        ask(sel, qs[0])
        ts = []
        for q in qs * 3:
            s = time.perf_counter()
            ask(sel, q)
            ts.append((time.perf_counter() - s) * 1000)
        ts.sort()
        print(f"{name:<14} {part:<11} median {ts[len(ts) // 2]:.0f} ms, 95th percentile {ts[int(len(ts) * .95)]:.0f} ms", flush=True)
db.pool().close()
with psycopg.connect(base, autocommit=True) as c:
    c.execute("DROP DATABASE docqa_load WITH (FORCE)")
