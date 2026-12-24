# Marcel: document Q&A with answers you can check

Upload long PDFs such as annual reports, ask questions in plain English, and get answers where every statement links to the exact passage or table cell that supports it. If the documents do not hold the answer, Marcel says so instead of guessing.

![A question on the left, its answer with a citation, and the cited table row highlighted in the PDF on the right](docs/screenshot.png)

## What it does

- **Reads difficult PDFs:** columns, complex tables, tables split across pages, charts with printed values, and scanned pages.
- **Survives failures:** every page is saved on its own. After a crash or an AI rate limit, work continues from the page that failed, not from page 1.
- **Hides nothing:** unreadable areas, doubtful numbers and uncertain table joins are listed in the library, with a link to the page.
- **Answers two kinds of questions:** exact ones ("What was Apple's net income in 2022?") and open ones ("What supply chain risks does Apple disclose?"), across one or many documents.
- **Proves its answers:** code checks the source, quote, number, year, company and measure of each statement before it is shown. Statements that fail are withheld.
- **Shows the source:** click a citation and the PDF opens at the cited page with the row or passage highlighted.
- **Works within free AI limits:** pages are read by local models. Tokens, time and failures are recorded for each document and each question.

## How it works

```
PDF ──► worker reads each page ──► tables become rows of numbers ──► Postgres
        (local layout model, OCR)   text becomes searchable passages     │
                                                                         │
question ──► plan ──► search rows and passages ──► write ──► check ──► answer + citations
```

1. **Read.** A background worker takes one page at a time from a queue in Postgres and finds its text, tables and figures.
2. **Store.** Each number in a table becomes a database row with its label, year, unit and place on the page. Text is indexed by meaning and by keywords.
3. **Answer.** Simple value questions are answered by code alone. For the others, an AI model writes statements from the evidence that was found.
4. **Check.** Each statement is compared with its source. All arithmetic is done by code. An AI check is used only for the meaning of prose.

[ARCHITECTURE.md](ARCHITECTURE.md) explains why it is built this way, what each choice costs, and the known limits.

| Part | Built with |
|---|---|
| Frontend | React, TypeScript, Vite, Tailwind CSS |
| Backend and worker | Python 3.12, FastAPI, LangGraph |
| Database, queue and search | PostgreSQL 17 with pgvector and pg_trgm |
| Reading PDFs (local) | Docling, RapidOCR, bge-small embeddings |
| AI service | Gemini Flash-Lite, free tier |

## Results

| Question set | Passed |
|---|---|
| 25 questions used during development | 25 |
| 12 questions written afterwards | 12 (11 on the first run) |
| 73 harder questions | 70 |

All 24 questions that the documents cannot answer were refused. The 3 failures were fixed and passed when repeated. Many of these questions had led to fixes before this run. The fairest figure is the first run of 54 new questions: 42 passed, and nearly all the others were refused or only partly answered. So Marcel may sometimes refuse a question that the documents do answer.

The reports are in [eval/reports](eval/reports), and ARCHITECTURE.md explains them.

## Run it

You need Docker and a free [Gemini API key](https://aistudio.google.com/apikey).

```bash
cp .env.example .env          # then put your key, and an email and password for the scripts, in .env
docker compose up -d --build
```

Open http://localhost:8000. The first page takes a few minutes, because the reading models (about 1 GB) are downloaded once.

To read documents faster, run more workers. Each uses about 2 GB of memory and 4 CPU threads:

```bash
docker compose up -d --scale worker=3
```

> Google may use content sent to its free tier to improve its products. Upload public documents only.

### Run without Docker for the app

Needs [uv](https://docs.astral.sh/uv/) and Node 24. Only the database runs in Docker.

```bash
docker compose up -d db
cd frontend && npm install && npm run build && cd ..
cd backend && uv sync
uv run uvicorn app.main:app --port 8000     # terminal 1
uv run python -m app.worker                 # terminal 2, repeat for more workers
```

For frontend work, run `npm run dev` in `frontend`. It forwards `/api` to port 8000, or to `API_URL` if set.

## Test documents

The corpus has 9 documents and 709 pages. The PDFs are in `data/corpus`:

- **6 annual reports (10-K)** of Apple, Microsoft and Alphabet, 2021 and 2022, from SEC EDGAR
- **Microsoft excerpt**, 50 pages, 5 of them turned into scans for testing
- **DocVQA pages**, 10 real scanned pages from different sources
- **Northwind**, 7 pages, a fictional document made for this project to test difficult layouts

With the app running, this command adds them for every account (any Python 3 will do):

```bash
python corpus/upload.py http://localhost:8000
```

It signs in as `MARCEL_EMAIL` from `.env` and creates that account the first time. Only this account can add documents for everyone. Reading all 709 pages takes about 40 minutes with three workers. To see the finished library at once, load the saved results first. They fit a new installation with no documents yet:

```bash
docker compose cp data/corpus/ready.dump db:/tmp/ready.dump
docker compose exec db sh -c "pg_restore -U docqa -d docqa --data-only --disable-triggers /tmp/ready.dump"
python corpus/upload.py http://localhost:8000      # adds the PDF files; nothing is read again
```

To watch the reading itself, upload a PDF of your own in the browser.

The suggested datasets contain text, table images and single page images, not multi-page PDFs. ARCHITECTURE.md explains how each document was prepared. You do not need the next commands: the PDFs are already here. They show how the files were made, on Windows. A 10-K PDF that exists is skipped, so delete it first to make it again. Chrome or Edge is needed (set `CHROME` to its path on other systems), and `SEC_CONTACT` in `.env`:

```bash
cd backend
uv run python ../corpus/fetch_sec.py       # original 10-K filings from SEC EDGAR
uv run python ../corpus/html_to_pdf.py     # printed to PDF
uv run python ../corpus/make_special.py    # scans, split table, sideways page, blank page
```

## Tests and evaluation

```bash
cd backend
uv run pytest                                                    # needs the database, uses no AI quota, sends no email
uv run python ../eval/run_eval.py --base http://localhost:8000   # 25 questions, uses real AI calls
uv run python ../eval/run_eval.py --base http://localhost:8000 --questions holdout.yaml --out holdout   # 12 more
uv run python ../eval/run_eval.py --base http://localhost:8000 --questions fresh.yaml --out fresh   # 73 more, about 200 AI calls
uv run python ../eval/table_test.py                              # reads 50 PubTabNet table images, no AI
```

The evaluation exits with an error unless every trap question is refused, every citation is valid and at least 90% of questions pass.

## Useful to know

- **Retry:** the library shows a retry button when part of a document failed. It repeats only the failed parts.
- **After changing table or chunk rules:** `uv run python -m app.rebuild` rebuilds them without reading pages again.
- **Limits:** set `LLM_RPM`, `LLM_TPM`, `LLM_RPD` and `LLM_MODELS` in `.env` to match your account.
- **Accounts:** the first page is log in or sign up. Only you see what you upload and ask. The test documents are shared with everyone.
- **Account emails:** password reset and email confirmation links go to a test mailbox at http://localhost:8025. To send real emails, set the `SMTP_` values from `.env.example`. New accounts must then confirm their email.
- **Network:** ports are bound to this computer only. Use HTTPS before exposing it.
- **Without the AI service:** a question that names a company and a measure or table row is still answered from the tables, by code alone. Open questions show the closest passages with a warning that no answer was written. When nothing fits, an error says when to try again.
- **Several AI keys:** `GEMINI_API_KEY` may hold a list, `key1,key2`. When one key reaches its limit the next is used. Google counts limits per project, so a second key from the same project adds nothing.

## Layout

```
backend/app/
  main.py       HTTP API and live streams
  worker.py     ingestion worker loop
  queue.py      leases, retries, crash recovery
  extract.py    one PDF page to text, tables and boxes
  pipeline.py   stages, joining split tables, facts, chunks
  retrieval.py  facts lookup, vector and keyword search
  qa.py         question flow (LangGraph)
  verify.py     claim checks and arithmetic, no AI
  auth.py       accounts, sign-in, password reset
  mail.py       account emails
  llm.py        shared rate limiter, fallback, cache, usage records
  schema.sql    database
frontend/src/   library, Q&A workspace, PDF viewer, usage (React, Tailwind CSS, Motion, Lucide, react-resizable-panels, cmdk; all MIT or ISC)
corpus/         scripts that prepare the test documents
eval/           questions, runner, reports
```
