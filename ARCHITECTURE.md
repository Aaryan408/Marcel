# Marcel: architecture and trade-offs

## Summary

- **Storage and retrieval are hybrid.** Every number in every table becomes a typed row in Postgres. Prose, tables and figures are also indexed for vector and keyword search. A question uses both.
- **The checkpoint is one database row per page per stage.** A page's results and its "done" mark commit in one transaction, so a crash can only cost the page in progress.
- **Claims are checked before they are shown.** Ordinary code checks source, quote, number, scale, year, company and measure. Code does all arithmetic. An AI check is used only for the meaning of prose. When it is unavailable, prose that passed every other check is shown with the label "Quote verified, meaning not checked".
- **AI is the exception during ingestion.** Pages are read by local models. Only document identification and figures use AI quota.

Measured on 9 documents, 709 pages. Results are in [Measured results](#measured-results).

```
             upload                                    question
                │                                          │
          ┌─────▼─────┐        ┌───────────────┐     ┌─────▼─────┐
          │  FastAPI  │───────►│   Postgres    │◄────│ LangGraph │
          └───────────┘ tasks  │ queue, facts, │     │   flow    │
          ┌───────────┐        │ chunks+vector,│     └─────┬─────┘
          │ worker ×N │◄──────►│ usage, limits │           │ claims
          └─────┬─────┘ leases └───────────────┘     ┌─────▼─────┐
                │                                    │ verify.py │ no AI
     Docling, OCR, embeddings                        └─────┬─────┘
           (local)                                         │ checked claims
                                                      live stream to browser
```

## 1. Storage and retrieval

### Why hybrid

| Approach | Works for | How it fails |
|---|---|---|
| Chunks and vectors only | "What supply chain risks were disclosed?" | Rows for 2021 and 2022 have nearly the same embedding. A chunk cut from its table loses "in millions" and the year. Nothing can prove that all six values of a three-company, two-year comparison were found |
| Tables and SQL only | "Compare R&D for 2021 and 2022" | Cannot answer from prose. Headcount for 2022, for example, is printed only in sentences ("we had 190,234 employees"). An unfamiliar row name returns nothing. A row name alone is not enough either: "Google Cloud" is a row in the revenue table and in the operating income table |
| **Hybrid (chosen)** | Both | More code, and two sources can disagree: Apple reports share repurchases of $89,402 million in the cash flow statement and $90,186 million in the equity statement. Table rows are preferred for numbers, and the searches run together, so one wrong routing choice does not lose the answer |

`RETRIEVAL_MODE=text` or `facts` switches one half off, so this choice can be measured. See [the comparison](#hybrid-against-each-half).

### What is stored

- **`facts`**: value (exact decimal), unit, scale, fiscal year, row name, section, printed text, page and cell box. A fact cannot exist without its table and page fragment.
- **`table_fragments` and `logical_tables`**: a table split across pages is one logical table with one fragment per page. Each row keeps its real page, so citations stay correct.
- **`chunks`**: prose split by heading, table text and figure descriptions. Each holds the boxes of the regions it came from.

Boxes are fractions of the page as displayed, so they work at any zoom and on rotated pages.

### Why the model does not write SQL

Generated SQL can run and still be wrong, for example by mixing millions with thousands or quarters with years. Here the model returns a small plan (companies, measures, years) and code runs fixed, parameterised queries. The cost is flexibility: "list every company whose margin grew three years running" is not supported.

### Finding the right row

1. Row names that appear word for word in the question ("Greater China", "Google Cloud").
2. A short, reviewed synonym list for common measures ("net sales" and "revenue").
3. Text similarity for anything else, with a minimum score.

Synonyms are never guessed. "Capitalized research and development" is not treated as R&D expense, and the verifier rejects a claim that confuses them.

## 2. Ingestion

| Stage | Unit | Uses AI quota |
|---|---|---|
| extract | page | No. Docling for layout and tables, RapidOCR for scans |
| structure | document | No. Joins split tables, builds facts and chunks |
| embed | 64 chunks | No. `bge-small-en-v1.5`, local |
| profile | document | Yes, 1 call: company, year, entities |
| vision | page with figures | Yes, 1 call per figure |

`profile` and `vision` run beside the main path. If the AI provider is down, documents still become searchable, and unread figures are listed as pending.

### Checkpoints and retry

1. A worker claims a task with `FOR UPDATE SKIP LOCKED` and gets a lease with a unique token.
2. It works outside any transaction while a heartbeat renews the lease.
3. One transaction marks the task done **only if the token is still current**, and saves the output.

If a worker dies, its lease expires and another worker repeats that one page. If a frozen worker wakes up late, its token is stale and its result is discarded.

| Failure | Response |
|---|---|
| AI rate limit | Waits as long as the provider asks. Not counted as a failed attempt |
| AI timeout or outage | Waits 3 to 120 seconds and tries again until the service is back. Not counted as a failed attempt, and recorded as "unavailable" |
| Any other error | Retries with growing random delays, up to 5 attempts |
| Worker crash | Repeats that unit. After 3 crashes the page is marked failed so it cannot block the queue |
| Worker stops between two stages | The last page is saved but the next stage was not started. Every worker looks for such documents every 10 seconds and starts it |
| A page that hangs | After 15 minutes the worker stops itself and is started again. It counts as a crash, so the third time the page is marked failed |
| Unreadable page | Marked failed and shown. Other pages continue |
| Retry button | Repeats failed units only, then rebuilds tables and chunks from saved pages |

Reading models are loaded from disk first. The download site is asked only when a model is missing, so a slow or blocked site cannot stop a worker that already has its models.

AI replies during ingestion are cached, so a crash between the reply and the save does not spend quota twice.

**Why Postgres instead of Redis and Celery?** With a separate queue, "page saved" and "task finished" are two systems that can disagree after a crash. Here they are one commit. The limit is throughput: a dedicated broker handles far more tasks per second. Ours take seconds each, so the queue is not the slow part.

### No silent data loss

Every page ends as saved or reported, and a final check compares the page count with both. The library lists:

- tables joined across pages, and joins that were uncertain and left apart
- tables the layout model missed, rebuilt from word positions
- numbers that two readers disagree about. Digital pages are compared with their own text, scans with a second reading at another size
- unreadable or low-confidence scans, sideways pages and blank pages. A scan with a printed stamp or footer is still read as a scan
- areas that look like text or a table but gave no text, and small pictures that were not read
- tables that print no scale, which are never guessed
- cells whose numbers could not be read as a single value, such as ranges
- two printed rows that were read as one, and whether they could be separated
- chart values that could not be confirmed at their own bar or point, which are dropped
- figures read by a vision model, or still waiting

## 3. Citations and verification

The model receives numbered evidence and must return one JSON object per line: a claim, its evidence and a quote.

| Check | Catches | By |
|---|---|---|
| Evidence exists | Invented sources | Code |
| Quote is in the source word for word | Invented or edited quotes | Code |
| Number is in the cited cell, or on the quoted row, at the right scale | Altered numbers, millions for billions | Code |
| Year, company and measure match that cell, including the heading above the row and the title of the table | A real number attached to the wrong thing, such as Google Cloud's revenue given as its operating income | Code |
| A negative value is called a loss or keeps its minus sign | A loss stated as income | Code |
| Words around a table value: a direction, a rank, a comparison or a cause | "The highest of any company". A rank within the table stays when the table proves it. Otherwise code states the value in fixed words | Code |
| In prose: the year is printed in the quote. If the quote names none, it is the last year before it, the heading's or the report's | A true sentence moved to another year | Code |
| Calculation | Model arithmetic. The model names the inputs. Code puts the years in order, calculates, checks "rose" or "fell", and writes the sentence itself when the model's is unclear | Code |
| Quote supports the statement | Overstatement in prose | AI |

When the model finds nothing for an open question, it reads the evidence once more. A rejected claim is sent back once with the reason, and one more time if the answer would otherwise be empty. If it still fails it is withheld, and the user is told how many were withheld and why.

**Streaming.** Token streaming would show text before it was checked. Instead whole claims are sent. A claim from a table is checked and sent as soon as its line is complete. Claims from prose are held until the model has finished writing. One AI call then checks their meaning, and each claim appears as soon as its own verdict arrives. A separate check for each claim, while the model is still writing, would show the first one sooner but cost more quota. Progress messages fill the wait. Events are stored, so a refresh continues the same answer.

**Refusal.** If no claim survives, the answer is a refusal. If part of the question is answered, the missing part is named. If unread pages or unfinished documents could hold the answer, the message says so, because "not found" and "not read" are different.

**Limits of this method**

- The last check is an AI judgement and can be wrong.
- When the AI check is unavailable or slow, prose claims are shown with the label "Quote verified, meaning not checked". Their source, quote, numbers and year have been checked.
- Checks prove that shown claims are supported. They cannot prove that nothing relevant was left out.
- Claims from table text are bound to a row and year, but not to a measure as strictly as claims from `facts`.

## 4. Rate limits and cost

- One limiter in Postgres covers all workers and the API. Capacity is reserved before each call and corrected afterwards.
- When a model is limited, the next key is tried, then the next model: Gemini 3.5 Flash-Lite, then 3.1 Flash-Lite. A limit belongs to one key. An overloaded model is overloaded for every key, so then the next model is tried at once.
- A question waits 8 seconds for a model to start answering, then moves on (about 97 of 100 whole replies are faster). If a model stops in the middle, the next one starts over. All waiting for one question is limited to about 30 seconds; after that it shows what can be proven without the AI.
- 30% of the daily limit is kept for questions, so ingestion cannot use it all.
- A model that fails or is limited is skipped for a while and the next is used. The pause grows each time it fails in a row: from 3 seconds when it reports being busy, from 5 seconds when it is silent, up to 2 minutes.
- Tokens, time and failures are stored for every call and shown per document and per question.

### Using fewer tokens

- **No AI for plain value questions.** When a question holds only known names (organisations, measures or table rows, years and plain question words), code takes the values from the table rows, calculates the change or the difference, and checks every claim as usual. The AI is asked only when code cannot answer all of it, or when one report gives two different values for the same year. One unknown word is enough to hand over, because "Amazon Web Services" must not be answered with a row named "Services".
- **Less evidence per question.** In 324 answers already measured, a value was cited from a table row 278 times out of 281, and 95% of the quotes came from the first 12 passages. So a value question now sends 3 passages instead of up to 20, and an open question 12 to 14.

Gemini does not publish its free limits for these models outside the account, so the configured values (15 per minute, 500 per day per model and key) are our own assumption, and so are 200,000 tokens per minute. Set them to match your account.

### When the AI service is away

Plain value questions do not need it. For an open question the app shows the closest passages, exactly as printed and with their page, and says that no answer was written and that they may not contain it. A passage is shown only when it holds most of the question's words and every name in it, so a question about Tesla shows nothing. When there is nothing to show, an error says when to try again.

Tested with the AI switched off on the first 105 questions: 28 were answered correctly by code, none wrongly, and none of the 23 traps was given an answer. The other 54 got no written answer, only passages or a message to try again later.

### Who sees what

An uploaded document is visible only to the person who added it. The test documents are shared with everyone, and only the account named in `MARCEL_EMAIL` can add shared documents. If two people upload the same file, it is read once and both have access. Deleting removes it for one person, and the data goes when nobody has it. Every route checks this, and other people's documents look the same as missing ones. Questions are private too.

## 5. Scaling

**Ingestion.** Workers hold no state. `--scale worker=N` adds workers on one machine. Other machines can run `python -m app.worker` with `DATABASE_URL` pointing to the same database and the same file storage. Reading speeds up with CPU. AI calls do not, because the quota is shared. For several machines, replace the local file folder with object storage and open the database port to them, which the supplied setup does not.

**Questions.** The number of passages and rows sent to the model is capped, so AI time does not grow with the corpus. Passage search is exact for selections under 20,000 chunks and uses an HNSW index above that. Table rows are read directly for up to 10 documents and found through word indexes above that. Measured times are below. The AI provider, not the database, sets most of the response time.

**What breaks first**

1. AI quota, long before anything else.
2. Keyword ranking on very common words over the whole corpus. Fix: a dedicated search engine or partitions.
3. The library page, which sends all documents to each browser. Fix: paging.

## 6. Test documents

None of the suggested datasets contains multi-page PDFs. Two hold filing text, PubTabNet holds images of single tables, and the linked DocVQA dataset asks for a login (the public copy `nielsr/docvqa_1200_examples` was used). The PDFs are in `data/corpus`. PubTabNet cannot be a document in the library, so it is used to [score table reading](#table-reading-on-pubtabnet), from the copy `apoidea/pubtabnet-html`. The 10-Ks were taken from SEC EDGAR itself, because the two suggested sets hold their text without pages.

| Documents | How they were made |
|---|---|
| Apple, Microsoft and Alphabet 10-Ks, FY2021 and FY2022 | Original SEC filings with their pictures, printed to PDF with Chrome. The page breaks in the filings leave 79 of the 642 pages empty or with a page number only |
| Microsoft excerpt, 50 pages | Every tenth page replaced by a tilted, noisy scan of itself, so the right answer is known |
| DocVQA pages, 10 pages | Real scans from different sources, combined into one PDF |
| Northwind, 7 pages | Written for this project: two columns, a table split across pages, sideways, blank and unreadable pages, a chart, and hidden instructions to the AI |

## Measured results

All figures are from one Windows laptop with free-tier AI models, on 23 and 24 December 2026.

### Answers

| Question set | Passed | Citations valid | Traps refused | Median time |
|---|---|---|---|---|
| 25 development questions ([report](eval/reports/latest.md)) | 25 | 51 of 51 | 5 of 5 | 4.4 s |
| The same 25 on the final code ([report](eval/reports/final.md)) | 25 | 47 of 47 | 5 of 5 | 0.2 s |
| 12 holdout questions, first run ([report](eval/reports/holdout-first-run.md)) | 11 | 17 of 17 | 2 of 2 | 4.7 s |
| The same 12 after fixes ([report](eval/reports/holdout.md)) | 12 | 21 of 21 | 2 of 2 | 3.9 s |
| The same 12 on the final code ([report](eval/reports/holdout-final.md)) | 12 | 25 of 25 | 2 of 2 | 1.2 s |
| 24 new questions, first run ([report](eval/reports/fresh-1.md)) | 16 | 36 of 37 | 5 of 5 | 8.7 s |
| 16 more, first run after those fixes ([report](eval/reports/fresh-2.md)) | 14 | 32 of 32 | 3 of 3 | 7.5 s |
| 14 more, first run after those fixes ([report](eval/reports/fresh-3.md)) | 12 | 15 of 15 | 3 of 3 | 5.0 s |
| 14 hard questions about known mistakes, after the fixes ([report](eval/reports/tough.md)) | 14 | 16 of 16 | 5 of 5 | 14.8 s |
| All 68 above and 5 about charts and a range of years, on the final code ([report](eval/reports/fresh-final.md)) | 70 of 73 | 129 of 129 | 17 of 17 | 5.3 s |

**The 3 failures of the last run.** One answer was right (47.7%) but the test accepted only 48%. Two were false refusals on scanned pages: a number in a column name ("shares of 1/- each") was taken for a wrong value, and a budget was refused because the organisation's name stands only in the letterhead. All three were fixed and passed when repeated, and 9 of the 14 hard questions were asked again after these fixes and passed. The full sets were not run again after them.

A citation is valid when the box on the page holds the cited value or words. On scanned pages without a text layer this cannot be compared, and the reports say how many there were.

**The new questions are the fairest measure.** They ask for things the first 37 did not: margins, shares of a total, rankings, "which segment", and the largest year. First runs passed 42 of 54 (78%). One of the 12 failures was an error in the test script, which is fixed. The other 11 were questions the documents could answer but the system refused or answered only in part. No trap was answered. The causes were fixed, so these 54 questions are no longer independent. After the first round, 9 questions were repeated and 8 passed ([report](eval/reports/fresh-1-again.md)). The ninth, a profit margin, is now calculated by code. The run of all questions on the final code is the last row of the table.

**Wrong answers found by a separate review.** The first 37 questions had not shown them. Google Cloud's operating income was answered with its revenue, the operating income of Intelligent Cloud with its goodwill, and a segment's margin was given as the whole company's, all marked as verified. The value was really in the document, but it belonged to another measure. The verifier now works out which measure each row is about, from its label, section and table title, and refuses a claim about a different one. The 14 hard questions cover these cases.

**Between the first and the last run.** Full runs in between passed 23 to 25 of 25 and 11 or 12 of 12, with different failures: false refusals of open questions, too few points in an answer, a highlight that covered only part of a quote, and a comparison without its change or amounts. No run answered a trap. Each cause was fixed. The slowest answer in a saved report took 47 seconds, because the AI service was busy. Before the shared time limit, one took 69. In one run both models were silent for one question, so it showed passages instead of an answer; the waiting rule was then changed to try once more.

**Tokens per question, before and after answering plain value questions by code**

| Questions | Before | After |
|---|---|---|
| 25 development questions | 5,447 | 2,496 |
| 12 holdout questions | 5,388 | 2,385 |

"Before" is the final run of commit `c93e388`. Questions that need the AI cost more: the new questions took 3,700 to 4,800 tokens on average.

**How to read this.** The 25 questions were used while building, so their score is optimistic. The holdout questions were written afterwards, so their first run says more. Its one failure, and a review of it, led to fixes in the verifier, so the later run is no longer independent. Model output varies between runs, and 110 questions are still a small sample from few documents.

Expected values were read from the PDF text separately. For digital pages, the evaluation also opens the PDF with a different library and checks that the highlighted box holds the cited value or words.

### Hybrid against each half

| Mode | Passed | Calculations | Cross-document | Narrative |
|---|---|---|---|---|
| **Hybrid** | **25 of 25** | 2 of 2 | 4 of 4 | 4 of 4 |
| Text search only ([report](eval/reports/text-only.md)) | 18 of 25 | 0 of 2 | 1 of 4 | 3 of 4 |
| Table facts only ([report](eval/reports/facts-only.md)) | 20 of 25 | 2 of 2 | 3 of 4 | 0 of 4 |

These three runs were made one after another on the same version, before the last fixes. Each half fails where section 1 predicts. Text search missed some companies' values in comparisons, and 2 of its 34 citations failed the check. Facts alone could not answer from prose. Text-only calculations fail partly by design, because the verifier calculates only from table rows. All modes refused every trap.

### Reading documents

| Measure | Result |
|---|---|
| Pages saved | 709 of 709 |
| Found | 480 tables (10 joined across pages), 9,660 numbers, 2,579 searchable passages |
| Time to read one page | median 5.6 s, 95th percentile 15.6 s, per worker |
| Whole set, 3 to 4 workers | about 37 minutes |
| Table numbers on scanned pages, compared with the original digital pages | 101 of 101 correct in value, unit and year. One row name had a misread letter |
| Three workers killed while reading | 3 pages repeated, none lost |

The scans were made for this test (tilted and noisy), so real scans may do worse, as the next table shows.

### Table reading on PubTabNet

PubTabNet publishes real table images with their correct cells. Each image is placed on a white page at its own small size and read as a scanned page (`eval/table_test.py`). A number counts only when its value is right and it stands in the right row and column.

| Images | Numbers right | Wrong value | Tables with every number right |
|---|---|---|---|
| 1 to 50, first version | 644 of 744 (87%) | 41 | 22 of 50 |
| 1 to 50, final version ([report](eval/reports/pubtabnet.md)) | 701 of 744 (94%) | 4 | 36 of 50 |
| 51 to 100, final version ([report](eval/reports/pubtabnet-holdout.md)) | 1,158 of 1,252 (92%) | 27 | 33 of 50 |
| 101 to 150, final version ([report](eval/reports/pubtabnet-fresh.md)) | 1,297 of 1,354 (96%) | 16 | 36 of 50 |
| 151 to 200, without the enlarged reading of cells | 826 of 999 (83%) | 11 | 30 of 50 |
| 151 to 200, final version ([report](eval/reports/pubtabnet-unseen.md)) | 862 of 999 (86%) | 11 | 30 of 50 |

Images 1 to 150 were used to improve the reader. Images 151 to 200 were not, so their row is the fairest. Their first run stopped at a table whose cells had no positions; that crash was fixed and no reading rule was changed afterwards.

**What this test changed.** The first run showed that the text reader turned short numbers upside down (1996 became 9661), which is fixed. The second showed a table with 160 numbers read as plain text without any warning. Such tables on scans are now rebuilt from word positions, or reported. Scans are also read a second time at another size, and numbers that differ are reported. In the last version every cell in a column of numbers is read once more, enlarged and alone. A number that was read changes only when two readings agree, or when it runs together the values of several rows. An empty cell is also filled by one very clear reading. What stays in doubt is reported. A page scanned at less than 120 dots per inch always carries a warning, because a digit can still be lost there unnoticed.

**How to read this.** These images are much smaller than a normal scan, so this is a hard case. Most remaining errors are values of neighbouring cells read as one, or single digits that were lost. A cell with two numbers is left out of the facts, not guessed. Of the 65 tables with a wrong or missing number, 49 carried a warning about it. All 65 also carried the low-resolution warning. The price is false alarms: 72 of the 135 fully correct tables had a warning too.

### Search time

Measured with 200 documents made from the real ones: 100,000 passages and 270,673 table values, on a laptop with other programs running, without AI time (`eval/load_test.py`). A question uses all three kinds of search, some of them more than once.

| Search | 3 documents, median | 95th percentile | All 200 documents, median | 95th percentile |
|---|---|---|---|---|
| Passages | 138 ms | 233 ms | 327 ms | 651 ms |
| Table rows | 183 ms | 362 ms | 566 ms | 1,015 ms |
| Row names in the question | 71 ms | 166 ms | 113 ms | 369 ms |

**What this test changed.** An earlier version of it measured passages only. With table rows included, a search in all 200 documents took 2,669 ms (median) and 5,116 ms (95th percentile), because every row was compared with the question. Word indexes now find the rows. For 10 documents or fewer only the rows of those documents are read, so documents that were not selected add little. The old and new search gave the same result in all 765 comparisons.

## 7. Known limitations

- **Accounts.** Sign-up is open. Email confirmation is required only when a mail server is set in `.env`. Without one, emails go to a local test mailbox. Passwords are scrypt hashes, sessions are HttpOnly cookies, and emailed links work once. Ports are bound to the local machine.
- **Many documents.** The AI that plans an answer sees the names of the first 60 selected documents. Code compares the organisations in its plan with all of them, and searches all of them when it names none.
- **Charts.** The heading above a chart is stored with it, because it says what the numbers mean. A value may be cited only for the category printed beside it. The four stock charts in the 10-Ks print no values, so only their words are used. An AI reads a chart, then code compares positions: a value is kept only when a second reader finds it nearest to its own category. With several series per category, the colour of the bar or point must also match the colour beside the series' name in the legend. In four drawn charts with 40 values, all right readings were kept and all readings with swapped series or categories were refused. Pie charts, stacked bars, charts whose series have similar colours and charts without printed values give no numbers.
- **Sideways scans** are turned upright by comparing how well each direction reads. This was tested on two pages in all four directions. It adds about 5 seconds to an upright scan and 15 to a turned one.
- **Two rows read as one.** On digital pages the rows are rebuilt from word positions, but only if every number finds exactly one place. Otherwise the table is left as it was and flagged. On scans such cells are only flagged.
- **One AI provider.** All models come from Google. If Gemini is down, only values asked for by name can be answered; open questions show passages, not an answer. Another provider needs one function in `llm.py`.
- **Fiscal years** are compared by label. Apple's ends in September, Microsoft's in June and Alphabet's in December.
- **Two files with one name.** When two files have the same company, type and year, citations also show the file name.
- **Joined tables** need the same number of columns, and the same headings or none on the second page. A table that seems to continue but does not meet this is flagged and left apart. One that starts under a title of its own counts as a new table.
- **Small pictures**, under 3% of the page, are not read. They are listed.
- **English only** for keyword search and the synonym list.
- **Very small corpus.** Accuracy on other document types has not been measured.
