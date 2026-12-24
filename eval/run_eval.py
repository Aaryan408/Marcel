"""Ask every question through the public API and check the answers with plain code.

    backend/.venv/Scripts/python eval/run_eval.py [--base http://localhost:8000] [--only trap] [--workers 3]
Exit code 0 only when the pass marks are met: every trap refused, every citation valid, at least 90% overall."""
import argparse, collections, concurrent.futures as cf, datetime, json, pathlib, re, sys, time, urllib.error, urllib.request

import pdfplumber
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
a = argparse.ArgumentParser()
a.add_argument("--base", default="http://localhost:8000")
a.add_argument("--questions", default="questions.yaml", help="a file in eval/, for example holdout.yaml")
a.add_argument("--only", default="")
a.add_argument("--workers", type=int, default=3)
a.add_argument("--out", default="latest")
args = a.parse_args()
sys.path.insert(0, str(ROOT / "corpus"))
from session import sign_in

WEB = sign_in(args.base)


def call(path, body=None):
    r = urllib.request.Request(args.base + "/api" + path, json.dumps(body).encode() if body else None, {"content-type": "application/json"})
    return json.load(WEB.open(r, timeout=60))


DOCS = call("/documents")
BY_ID = {d["id"]: d for d in DOCS}
SCANNED = {}


def ask(q):
    ids = [d["id"] for d in DOCS if d["filename"].startswith(q["docs"])] if q.get("docs") else []
    for attempt in range(3):
        i = call("/queries", {"question": q["q"], "document_ids": ids})["id"]
        while (r := call(f"/queries/{i}"))["status"] == "running":
            time.sleep(1)
        r["again"] = attempt
        if r["status"] == "done" and not {"away", "passages"} <= {e["type"] for e in r["events"]}:
            return r
        time.sleep(20)  # the provider was unavailable; that is not a wrong answer
    return r


flat = lambda s: re.sub(r"\W+", "", s.lower())


def highlight_ok(c):
    """Independent check: the highlighted box, read by a different library, must contain the cited value or words."""
    d = BY_ID[c["document_id"]]
    if not 1 <= c["page"] <= d["page_count"]:
        return "page does not exist"
    if d["id"] not in SCANNED:
        SCANNED[d["id"]] = {p["page_no"] for p in call(f"/documents/{d['id']}/pages") if p["kind"] == "scanned"}
    marks = [m for m in c["marks"] if m["role"] in ("cell", "region")]
    if not marks:
        return "nothing is highlighted"
    if c["page"] in SCANNED[d["id"]]:
        c["unchecked"] = True  # an image: there is no text to compare
        return ""
    with pdfplumber.open(ROOT / "data" / "corpus" / d["filename"]) as pdf:
        p = pdf.pages[c["page"] - 1]
        words = [(w["text"], (w["x0"] + w["x1"]) / 2 / float(p.width), (w["top"] + w["bottom"]) / 2 / float(p.height)) for w in p.extract_words(x_tolerance=1.5)]
    inside = flat("".join(w[0] for w in words if any(m["bbox"][0] - .005 <= w[1] <= m["bbox"][2] + .005 and m["bbox"][1] - .004 <= w[2] <= m["bbox"][3] + .004 for m in marks)))
    if any(m["role"] == "cell" for m in marks):
        want = re.findall(r"\d[\d,.]*\d|\d", re.sub(r"\s+%$", "%", c["quote"]).rsplit(" ", 1)[-1])
        return "" if want and flat(want[-1]) in inside else f"box holds '{inside[:40]}', not {want[-1:]}"
    quote = c["quote"]
    if " | " in quote:  # table text: column headings are not inside the row, but every number must be
        quote = " | ".join(part.rsplit(": ", 1)[-1] for part in quote.split(" | "))
        lost = [n for n in re.findall(r"\d[\d,.]*\d|\d", " ".join(quote.split(" | ")[1:])) if flat(n) not in inside]
        if lost:
            return f"the box does not hold {', '.join(lost[:3])}"
    want = [w for w in re.findall(r"[a-z]{4,}", quote.lower())]
    hit = sum(w in inside for w in want) / max(len(want), 1)
    return "" if hit >= .7 else f"only {hit:.0%} of the quoted words are inside the box"


def check(q, r):
    ev, bad = r["events"], []
    claims = [e for e in ev if e["type"] == "claim"]
    text = "\n".join(c["text"] for c in claims)
    if r["status"] != "done":
        return [f"no answer: {r['error']}"], claims, []
    invalid = []
    for c in claims:
        if not c["citations"]:
            invalid.append(f"uncited: {c['text']}")
        invalid += [f"p.{x['page']} {x['doc']}: {why}" for x in c["citations"] if (why := highlight_ok(x))]
    if q.get("refuse"):
        if r["outcome"] != "refused" or claims:
            bad.append(f"should refuse, said: {text[:200]}")
    elif not claims:
        bad.append("refused, but the documents hold the answer")
    for i, options in enumerate(q.get("value", [])):
        hits = [c for c in claims if any(re.search(rf"(?<![\d,.]){re.escape(o)}(?![\d])", c["text"]) for o in options)]
        if not hits:
            bad.append(f"missing {' or '.join(options)}")
        elif i < len(q.get("source", [])):
            s = q["source"][i]
            if not any(BY_ID[x["document_id"]]["filename"].startswith(s["doc"]) and x["page"] in s.get("pages", [x["page"]]) for c in hits for x in c["citations"]):
                bad.append(f"{options[0]} is cited to the wrong place: {[(x['doc'], x['page']) for c in hits for x in c['citations']]}")
    bad += [f"nothing matches /{m}/" for m in q.get("must", []) if not re.search(m, text, re.I)]
    bad += [f"must not say /{m}/" for m in q.get("never", []) if re.search(m, text, re.I)]
    if len(claims) < q.get("min_claims", 0):
        bad.append(f"{len(claims)} claims, expected {q['min_claims']}")
    return bad, claims, invalid


def one(q):
    t = time.time()
    try:
        r = ask(q)
        bad, claims, invalid = check(q, r)
    except (urllib.error.URLError, OSError) as e:
        r, bad, claims, invalid = {"events": [], "ms": 0, "llm": {"tokens": 0, "calls": 0}}, [f"request failed: {e}"], [], []
    ok = not bad and not invalid
    print(f"{'PASS' if ok else 'FAIL'} {q['id']:<11}{(r.get('ms') or 0) / 1000:6.1f}s {q['q'][:80]}" + "".join(f"\n       - {b}" for b in bad + invalid), flush=True)
    return {"id": q["id"], "type": q["type"], "question": q["q"], "pass": ok, "problems": bad, "invalid_citations": invalid, "claims": [c["text"] for c in claims], "citations": sum(len(c["citations"]) for c in claims), "on_scans": sum(bool(x.get("unchecked")) for c in claims for x in c["citations"]),
            "outcome": r.get("outcome"), "ms": r.get("ms"), "tokens": r["llm"]["tokens"], "calls": r["llm"]["calls"], "again": r.get("again", 0), "wall_s": round(time.time() - t, 1)}


qs = [q for q in yaml.safe_load((ROOT / "eval" / args.questions).read_text(encoding="utf-8")) if args.only in q["id"]]
with cf.ThreadPoolExecutor(args.workers) as ex:
    res = list(ex.map(one, qs))
groups = collections.defaultdict(list)
for x in res:
    groups[x["type"]].append(x["pass"])
n, total = sum(x["pass"] for x in res), len(res)
cites, wrong = sum(x["citations"] for x in res), sum(len(x["invalid_citations"]) for x in res)
traps = [x for x in res if x["type"] == "trap"]
met = n >= .9 * total and not wrong and all(x["pass"] for x in traps)
times = sorted(x["ms"] or 0 for x in res)
lines = [f"# Evaluation report\n\nRun {datetime.datetime.now():%Y-%m-%d %H:%M}. **{n} of {total} passed.** Pass marks {'met' if met else 'NOT met'}.\n",
         f"- Citations: {cites}, invalid: {wrong}. On scanned pages, where the box could not be compared with text: {sum(x['on_scans'] for x in res)}", f"- Traps refused: {sum(x['pass'] for x in traps)} of {len(traps)}",
         f"- Asked again because the AI service was away: {sum(x['again'] for x in res)} times",
         f"- Median time {times[total // 2] / 1000:.1f} s, slowest {times[-1] / 1000:.1f} s", f"- Average {sum(x['tokens'] for x in res) // total:,} tokens and {sum(x['calls'] for x in res) / total:.1f} AI calls per question\n",
         "| Type | Passed |\n|---|---|", *[f"| {k} | {sum(v)} of {len(v)} |" for k, v in groups.items()], "\n| ID | Result | Question | Shown answer or problem |\n|---|---|---|---|"]
for x in res:
    note = "; ".join(x["problems"] + x["invalid_citations"]) or " ".join(x["claims"])[:300] or "Refused"
    lines.append(f"| {x['id']} | {'Pass' if x['pass'] else '**Fail**'} | {x['question']} | {note.replace('|', '/')} |")
out = ROOT / "eval" / "reports"
out.mkdir(exist_ok=True)
(out / f"{args.out}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
(out / f"{args.out}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
print(f"\n{n}/{total} passed, {wrong} invalid of {cites} citations, pass marks {'met' if met else 'NOT met'}")
sys.exit(0 if met else 1)
