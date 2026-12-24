"""Checks every claim against its evidence before anyone sees it. No AI is used in this file."""
import re
from decimal import Decimal

from .numbers import YEAR, find_numbers, human, scale_of
from .pipeline import METRICS

STOP = set("the a an of and or in for to from by on at with as is was were are its their total net other per year years fiscal ended company inc percentage percent".split())
SAME = [{"sales", "revenue"}, {"income", "profit", "earnings"}, {"expense", "cost", "spending"}, {"stockholder", "shareholder"}]
UP = r"\b(increas\w*|rose|risen|grew|grow\w*|higher|up|more|gain\w*|exceed\w*)\b"
DOWN = r"\b(decreas\w*|fell|fallen|declin\w*|lower|down|less|drop\w*|shr[aiu]nk)\b"

CAUSE = r"\b(because|due to|driven|owing to|thanks to|result(ed|s|ing)? (of|from|in)|caused?|led by|amid|despite|than|compared)\b"
MOST, LEAST = r"\b(highest|most|largest|biggest|greatest|best|top|maximum)\b", r"\b(lowest|least|smallest|worst|fewest|minimum)\b"
OTHER = re.compile(r"goodwill|intangible|unearned|deferred|long-lived|carrying amount|property|inventor|depreciat|amortiz|lease|employee", re.I)  # headings of tables that measure something outside METRICS
OPPOSITE = [("receivable", "payable"), ("asset", "liabilit"), ("short-term", "long-term"), ("current", "non-current"), ("basic", "diluted"), ("beginning", "ending"), ("issuance", "repurchase"), ("domestic", "foreign"), ("federal", "state")]


class Rejected(Exception):
    pass


def norm(s: str) -> str:
    s = s.lower().replace("\u00ad", "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[\u2010-\u2015]", "-", s)
    return re.sub(r"\s+", " ", re.sub(r"(\w)-\s+(\w)", r"\1-\2", s)).strip()


def _stem(w: str) -> str:
    return re.sub(r"(ies|es|e|s|y)$", "", w)  # share = shares, expense = expenses


def words(s: str) -> set[str]:
    s = re.sub(r"\br\s?&\s?d\b", "research development", s.lower())
    out = {_stem(w) for w in re.findall(r"[a-z]{3,}", s) if w not in STOP}
    for g in SAME:
        g = {_stem(w) for w in g}
        if out & g:
            out |= g
    return out


def years_in(text: str) -> set[int]:
    return {int(y) for y in YEAR.findall(text)}


MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"


def claim_numbers(text: str) -> list[dict]:
    """Numbers that need proof: not years, form names (10-K) or item references."""
    out = []
    for n in find_numbers(text):
        at = text.find(n["digits"], n["pos"])
        after, before = text[at + len(n["digits"]):], text[:at]
        if re.fullmatch(r"(19|20)\d\d", n["digits"]) and not n["suffix"] and not n["percent"] and not before.rstrip().endswith("$"):
            continue
        if re.match(r"-?[A-Za-z]\b", after) or re.search(r"\b(item|note|page|part|form|section|level|covid-?|windows|top)\s*$", before, re.I):
            continue
        if re.search(rf"\b({MONTHS})\s*$", before, re.I) or re.match(rf"(st|nd|rd|th)?\s+(of\s+)?({MONTHS.title()})\b", after) and n["digits"].isdigit() and 1 <= int(n["digits"]) <= 31:
            continue
        out.append(n)
    return out


def close(claimed: dict, value: Decimal, percent: bool) -> bool:
    return claimed["percent"] == percent and abs(abs(value) - claimed["scaled"]) <= claimed["step"] / 2


def _company(text: str, ev: dict, companies: list[str]) -> None:
    short = lambda c: re.sub(r"[,.]?\s+(inc|corporation|corp|ltd|plc|co|company|group)\b\.?.*$", "", c, flags=re.I).lower()
    named = {c for c in companies if short(c) and re.search(rf"\b{re.escape(short(c))}\b", text.lower())}
    if named and ev["company"] and ev["company"] not in named:
        raise Rejected(f"the claim names {', '.join(sorted(named))} but {ev['id']} is from {ev['company']}")
    if not named and len(companies) > 1 and ev["company"]:
        raise Rejected("the claim must name the company it is about")


def cite(ev: dict, cells: list[dict] | None = None, quote: str = "") -> dict:
    """What the viewer needs to jump and highlight."""
    c = {"evidence": ev["id"], "document_id": ev["document_id"], "doc": ev["doc"], "page": ev["page"]}
    if ev["type"] == "row" and not ev["note"] and any(x["unit"] == "money" and abs(Decimal(x["value"])) >= 1000 for x in cells or []):
        c["caution"] = "The table prints no scale, such as millions. The value is shown exactly as printed."
    if ev["type"] == "row":
        return c | {"where": f"Table: {ev['title'][:90] or 'untitled'}", "quote": f"{ev['label']}: " + ", ".join(f"{x['col'] or 'value'} {x['raw']}" for x in cells or ev["cells"]),
                    "marks": [{"role": "table", "bbox": ev["table_bbox"]}, {"role": "row", "bbox": ev["row_bbox"]}] + [{"role": "cell", "bbox": x["bbox"]} for x in cells or []]}
    q = norm(quote)
    spans = [s for s in ev["spans"] if q and q in norm(s["text"])]
    if q and not spans:  # the quote runs across regions: mark every one it touches, also those it covers only in part
        joined, places = "", []
        for s in ev["spans"]:
            places.append((len(joined), len(joined) + len(norm(s["text"])), s))
            joined += norm(s["text"]) + " "
        at = joined.find(q)
        spans = [s for a, b, s in places if at >= 0 and min(b, at + len(q)) - max(a, at) > 3]
    if not spans:
        spans = sorted(ev["spans"], key=lambda s: -len(set(q.split()) & set(norm(s["text"]).split())))[:2]
    page = spans[0]["page"]
    return c | {"page": page, "where": {"table": "Table", "figure": "Figure"}.get(ev["kind"], "Text") + (f": {ev['heading'][:90]}" if ev["heading"] else ""), "quote": quote,
                "marks": [{"role": "region", "bbox": s["bbox"]} for s in spans if s["page"] == page]}


def evidence_for(claim: dict, evidence: dict) -> list[dict]:
    ids = claim.get("evidence") or []
    ids = [ids] if isinstance(ids, str) else ids
    if not ids or any(i not in evidence for i in ids):
        raise Rejected("the claim does not point to evidence that was supplied")
    return [evidence[i] for i in ids]


def check_claim(claim: dict, evidence: dict, companies: list[str], years: list[int]) -> list[dict]:
    """Returns citations, or raises Rejected with a reason the model can act on."""
    text, evs, quote = str(claim.get("text") or ""), evidence_for(claim, evidence), str(claim.get("quote") or "")
    if len(text) < 8:
        raise Rejected("the claim is empty")
    said = years_in(text)
    if any(e["type"] == "row" for e in evs):
        if years and said - set(years):
            raise Rejected(f"the question is not about {', '.join(map(str, sorted(said - set(years))))}")
        if len(said) > 1:
            raise Rejected("a claim about a table value may mention only one year; split it")
    if any(e["type"] == "text" and e["kind"] == "table" for e in evs) and len(said) > 1 and claim_numbers(text):
        raise Rejected("a claim about a table value may mention only one year; split it")
    for e in evs:
        _company(text, e, companies)
    used: dict[str, list] = {e["id"]: [] for e in evs}
    proven = named = 0
    for n in claim_numbers(text):
        ok = False
        for e in evs:
            if e["type"] == "row":
                hits = [c for c in e["cells"] if close(n, Decimal(c["value"]), c["unit"] == "percent")]
                right = [c for c in hits if not said or c["year"] in said or c["year"] is None and not any(x["year"] for x in e["cells"])]
                if hits and not right:
                    raise Rejected(f"{n['raw']} in {e['id']} belongs to {hits[0]['year'] or hits[0]['col']}, not {', '.join(map(str, said))}")
                if right and not said and any(c["year"] for c in right):
                    raise Rejected("the claim must state the year of the value")
                if right:
                    used[e["id"]].append(right[0])
                    ok = True
            else:
                sc, where = None, e["text"]
                if e["kind"] == "figure":  # a chart's value counts only for the category printed beside it
                    where = "\n".join(ln for ln in where.split("\n") if not (m := PAIR.match(ln)) or _same_category(m[1], text))
                if e["kind"] == "table":  # the number must sit on the quoted row, in the column of the stated year
                    sc, q = scale_of(e["heading"]), norm(quote)
                    lines = [s["text"] for s in e["spans"] if q and (q in norm(s["text"]) or norm(s["text"]) in q)]
                    parts = [p for ln in lines for p in ln.split(" | ")]
                    where = "\n".join(p.split(": ", 1)[-1] for p in parts if not said or not years_in(p.split(": ", 1)[0]) or years_in(p.split(": ", 1)[0]) & said)
                ok = ok or any(close(n, m["scaled"], m["percent"]) or (sc and close(n, m["value"] * sc[0], m["percent"])) for m in find_numbers(where))
        proven += ok
        if not ok and n["raw"].isdigit() and any(e["type"] == "text" and e["kind"] == "table" and re.search(rf"(?<![\d.,]){n['raw']}(?![\d.,])", heads(e, quote)) for e in evs):
            ok, named = True, 1  # part of the column's name, such as "ordinary shares of 1/- each". It cannot stand for the value
        if not ok:
            raise Rejected(f"the number {n['raw']} is not in the cited evidence")
    if named and not proven:
        raise Rejected("the claim repeats a number from a column heading but states no value")
    for e in evs:
        if e["type"] == "row":
            if not used[e["id"]]:
                raise Rejected(f"the claim cites {e['id']} but states none of its values")
            _metric(text, e)
            _sign(text, e, used[e["id"]])
        elif not quote:
            raise Rejected("a claim from text needs an exact quote")
    texts = [e for e in evs if e["type"] == "text"]
    if texts:
        q = norm(quote)
        pairs = {norm(ln) for e in texts if e["kind"] == "figure" for ln in e["text"].split("\n") if PAIR.match(ln)}  # "2022: 520" is short but complete
        if len(q) < 12 and q not in pairs or not any(q in norm(e["text"]) for e in texts):
            raise Rejected("the quote is not in the cited text word for word")
        texts = [e for e in texts if q in norm(e["text"])]
        _prose_year(said, quote, texts)
    return [cite(e, used[e["id"]]) for e in evs if e["type"] == "row"] + [cite(e, None, quote) for e in texts]


def heads(e: dict, quote: str) -> str:
    """The column names on the quoted rows of a table kept as text."""
    q = norm(quote)
    return "\n".join(p.rsplit(": ", 1)[0] for s in e["spans"] if q and (q in norm(s["text"]) or norm(s["text"]) in q) for p in s["text"].split(" | ")[1:] if ": " in p)


PAIR = re.compile(r"^(.+): (?=\S*\d)(.{1,25})$")  # "2022: 520" or "2022, Services: 45", as written by confirmed_pairs


def _same_category(label: str, claim: str) -> bool:
    """The claim names every part of a chart label: its years, and at least one word of each other part."""
    said = set(re.findall(r"\w+", claim.lower()))
    return all(w & said if not (y := {str(x) for x in years_in(part)}) else y <= said for part in label.split(", ") if (w := set(re.findall(r"\w+", part.lower()))))


def _prose_year(said: set[int], quote: str, texts: list[dict]) -> None:
    """The year in a claim from prose must be printed in the quote. When the quote names no year, it must be the last year printed before the quote,
    a year in the heading, or the fiscal year of the document."""
    printed, known = years_in(quote), set()
    for e in texts:
        if e["kind"] == "table":
            return  # checked against the column of the value
        before = YEAR.findall(norm(e["text"]).split(norm(quote))[0])
        known |= years_in(e["text"]) if e["kind"] == "figure" else printed or years_in(e["heading"]) | {e["fiscal_year"]} | {int(y) for y in before[-1:]}
    if said - known:
        raise Rejected(f"the quote does not say {', '.join(map(str, sorted(said - known)))}. Quote the words that give that year, or leave the year out")


def measures(text: str) -> set[str]:
    """Known measures named in a sentence. 'Cost of revenue' names one measure, not revenue as well."""
    low = re.sub(r"\br\s?&\s?d\b", "research and development", re.sub(r"\b(operating|net) loss", r"\1 income", text.lower()))
    spans = [(m.start(), m.end(), k) for k, p in METRICS.items() for m in re.finditer(rf"\b(?:{p}|{k.replace('_', ' ')})\b", low) if m.end() > m.start()]
    return {k for a, b, k in spans if not any(x <= a and b <= y and (y - x) > (b - a) and o != k for x, y, o in spans)}


def context_measure(e: dict) -> tuple[str | None, bool]:
    """What a row such as 'Services' measures: its section heading ('Gross margin:'), or else the table title."""
    if e["metric"]:
        return None, False
    for text, sure in ((e.get("section") or "", True), (e.get("title") or "", False)):
        low = text.lower().strip()
        best = max(((m.end(), k) for k, p in METRICS.items() if (m := re.match(rf"(?:{p})(?!\w)", low))), default=(0, None))
        if best[0]:
            return best[1], sure
    return None, False


def measured(e: dict) -> set[str] | None:
    """The known measures a row such as 'Google Cloud' is about, by its own name, its heading or the title of its table. An empty set means
    another measure, such as goodwill. None means nothing around the row says it."""
    if e["metric"]:
        return {e["metric"]}
    around = f"{e.get('section') or ''} {e.get('title') or ''}"
    own = measures(e["label"]) or {k for k in (context_measure(e)[0],) if k}
    return own or (set() if OTHER.search(around) else measures(around) or None)


def _sign(text: str, e: dict, cells: list[dict]) -> None:
    """A loss may not be stated as income, nor income as a loss."""
    plain = re.sub(r"income tax\w*", " ", text, flags=re.I)
    minus = re.search(r"\b(loss(es)?|negative|minus|deficit|outflow)\b|[-−(]\s?[$€£]?\s?\d", plain, re.I)
    if any(Decimal(c["value"]) < 0 for c in cells) and re.search(r"\b(income|profit|earnings|gains?)\b", plain, re.I) and not minus:
        raise Rejected(f"the value in {e['id']} is negative. Call it a loss, or write its minus sign")
    if any(Decimal(c["value"]) > 0 for c in cells) and re.search(r"\b(net|operating) loss\b", plain, re.I) and not re.search(r"loss", f"{e['label']} {e['section']} {e['title']}", re.I):
        raise Rejected(f"the value in {e['id']} is positive, so it is not a loss")


def sentence(e: dict, cell: dict) -> str:
    """A table value in fixed words: nothing is said that the cell does not hold."""
    under = (e["section"] or "").strip(" :") or ("" if re.search(r"\d", e["title"]) else e["title"][:80].strip(" :"))
    under = under.split(", ")[0]
    under = f" ({under})" if (measures(under) or OTHER.search(under)) and not e["metric"] and under.lower() != e["label"].lower() else ""  # only a heading that says what is measured
    return f"{e['company'] or e['doc']}: {re.sub(r'(\s*\(\d\))+$', '', e['label'])}{under}" + (f" in {cell['year']}" if cell["year"] else f", {cell['col']}" if cell["col"] else "") + f": {cell['text']}."


def settle(text: str, cites: list[dict], evidence: dict) -> str:
    """The number of a table claim is proven, but not a direction, a rank, a comparison or a cause added around it. Those words stay only when
    code can prove them from the table. Otherwise the value is stated in fixed words."""
    rows = [evidence[c["evidence"]] for c in cites]
    said = text
    for x in {x for e in rows for x in (e["label"], (e["section"] or "").strip(" :"), e["title"], e["company"] or "") if x}:
        said = re.sub(re.escape(re.sub(r"(\s*\(\d\))+$", "", x)), " ", said, flags=re.I)
    moves, ranks, why = re.search(f"{UP}|{DOWN}", said, re.I), re.search(f"{MOST}|{LEAST}", said, re.I), re.search(CAUSE, said, re.I)
    if not (moves or ranks or why):
        return text
    if len(rows) != 1:
        raise Rejected("state one table value per claim, without comparing or explaining it")
    e, boxes = rows[0], [m["bbox"] for m in cites[0]["marks"] if m["role"] == "cell"]
    cell = next(c for c in e["cells"] if c["bbox"] in boxes)
    if moves and not ranks and not why and cell["unit"] == "percent" and re.search(r"chang|growth", cell["col"], re.I):
        if bool(re.search(UP, said, re.I)) == (Decimal(cell["value"]) > 0) and bool(re.search(DOWN, said, re.I)) == (Decimal(cell["value"]) < 0):
            return text
    if ranks and not moves and not why and e.get("sibling") and not re.search(r"\b(ever|histor\w*|compan(y|ies)|compet\w*|industry|record|since)\b", re.sub(re.escape(e["company"] or "~"), " ", text, flags=re.I), re.I):
        beside = [Decimal(c["value"]) for o in evidence.values() if o.get("sibling") and (o["fragment_id"], o["section"]) == (e["fragment_id"], e["section"]) and not re.search(r"\btotal\b", o["label"], re.I)
                  for c in o["cells"] if c["col"] == cell["col"]]
        best = (max if re.search(MOST, said, re.I) else min)(beside, default=None)
        if len(beside) > 1 and Decimal(cell["value"]) == best and not (re.search(MOST, said, re.I) and re.search(LEAST, said, re.I)):
            return text
    return sentence(e, cell)


def _metric(text: str, e: dict) -> None:
    label = words(f"{e['label']}")
    said = words(text)
    if label and not label & said:
        raise Rejected(f"the claim does not name what {e['id']} measures ({e['label']})")
    about = measures(text)
    extra = label - said
    if about and e["metric"] not in about and extra:
        raise Rejected(f"{e['id']} is '{e['label']}', which is not the same measure as the claim")
    has = lambda w, s: re.search(rf"(?<![\w-]){w}", s, re.I)
    for a, b in OPPOSITE:
        for one, other in ((a, b), (b, a)):
            if has(one, e["label"]) and not has(other, e["label"]) and has(other, text) and not has(one, text):
                raise Rejected(f"{e['id']} is '{e['label']}', which is the opposite of what the claim names")
    if about and not e["metric"]:
        own = measured(e)
        if own is None and about != {"revenue"} or own and not own & about or own == set() and not any(w.lower() in text.lower() for w in OTHER.findall(f"{e['section']} {e['title']}")):
            raise Rejected(f"{e['id']} '{e['label']}' stands under '{(e['section'] or e['title'])[:80]}', which is not the measure the claim names")
    if e.get("part") and e["section"] and not words(e["section"]) & said:
        raise Rejected(f"{e['id']} covers only '{e['section'].strip(' :')}', not the whole organisation. Name that part, or use the row for the total")
    ctx, sure = context_measure(e)
    if ctx and about and ctx not in about or ctx and sure and not about and ctx != "revenue":
        raise Rejected(f"{e['id']} '{e['label']}' is under '{(e['section'] if sure else e['title'])[:80]}'. Name that measure, or use the row for the measure you mean")


def _margin_text(top: str, a: tuple, b: tuple) -> str:
    """Checks that two rows give this margin, for the whole organisation or for one part of it, and says in fixed words whose margin it is."""
    (e1, c1), (e2, c2) = a, b
    kind = {"gross_margin": "gross", "operating_income": "operating"}.get(top, "net profit")
    if (e1["company"], c1["year"]) != (e2["company"], c2["year"]) or not c1["year"]:
        raise Rejected("a margin needs two values of one organisation and one year")
    whole = e1["metric"] == top and e2["metric"] == "revenue" and not any(e.get("part") and e["section"] for e in (e1, e2))
    name = lambda e: re.sub(r"(\s*\(\d\))+$", "", e["label"])
    if not whole and (e1["metric"] or e2["metric"] or name(e1).lower() != name(e2).lower() or measured(e1) != {top} or measured(e2) != {"revenue"}):
        raise Rejected(f"a {kind} margin needs {top.replace('_', ' ')} and revenue of the same organisation, segment or product")
    return f"{e1['company'] or e1['doc']}: {'' if whole else name(e1) + ' '}{kind} margin in {c1['year']} was {{result}} of revenue."


def margin_of(text: str) -> str | None:
    """The measure that a margin named in the text divides by revenue."""
    m = re.search(r"\b(gross|operating|net|profit)(?:\s+(?:profit|income))?\s+margins?\b", text, re.I)
    return {"gross": "gross_margin", "operating": "operating_income"}.get(m[1].lower(), "net_income") if m else None


def check_calc(claim: dict, evidence: dict, companies: list[str]) -> tuple[str, list[dict]]:
    """The arithmetic is done here, never by the model."""
    text, op, picked = str(claim.get("text") or ""), claim.get("op"), []
    if re.search(CAUSE.replace("|than|compared", "") + f"|{MOST}|{LEAST}", text, re.I):  # no arithmetic proves a cause or a rank
        if op not in ("pct_change", "difference"):
            raise Rejected("give only the calculated value, without a cause or a rank")
        text = ""  # so that code writes the sentence
    # The value is written with its own currency and unit, so drop any the model put around the placeholder.
    text = re.sub(r"[$€£]?\{result\}(?:\s*%|\s+(?:percent|thousand|million|billion|dollars)\b)*", "{result}", text)
    # Without the placeholder or a clear direction the inputs may still be right, so code writes the sentence itself.
    own = "{result}" not in text or op in ("pct_change", "difference") and bool(re.search(UP, text, re.I)) == bool(re.search(DOWN, text, re.I))
    for a in claim.get("args") or []:
        e = evidence.get(a.get("evidence"))
        if not e or e["type"] != "row":
            raise Rejected("a calculation may only use table rows that were supplied")
        col = str(a.get("column", "")).strip().strip("[]\"'").strip()
        cells = [c for c in e["cells"] if c["col"] == col] or [c for c in e["cells"] if c["year"] and years_in(col) == {c["year"]}]
        if not cells and not years_in(col) and len(years_in(text)) == 1:  # the row's name was given as the column; the sentence says the year
            cells = [c for c in e["cells"] if c["year"] and {c["year"]} == years_in(text)]
        if not cells:
            raise Rejected(f"{e['id']} has no column '{col}'")
        picked.append((e, cells[0]))
    if len(picked) < 2 or (op in ("pct_change", "difference", "ratio") and len(picked) != 2):
        raise Rejected("wrong number of inputs")
    if len({c["unit"] for _, c in picked}) > 1:
        raise Rejected("the inputs have different units")
    if op != "ratio" and len({e["metric"] or e["label"].lower() for e, _ in picked}) > 1:
        raise Rejected("the inputs measure different things")
    under = {context_measure(e)[0] or "revenue" for e, _ in picked}  # a row with no heading may be compared with a revenue row only
    if op != "ratio" and len(under) > 1:
        raise Rejected("the inputs are under different headings, so they measure different things")
    if op in ("pct_change", "difference"):
        picked.sort(key=lambda x: x[1]["year"] or 0)  # earlier year first, whatever order the model gave
        (e1, c1), (e2, c2) = picked
        step = Decimal(c2["value"]) - Decimal(c1["value"])
        if step and {c1["year"], c2["year"]} == years_in(text) and (e1["company"] == e2["company"]) != (c1["year"] == c2["year"]):
            # The model's sentence is kept only if it plainly says "from <earlier> to <later>" in the true direction.
            # Two companies are always worded by code, because "A is higher than B" cannot be checked from the words alone.
            plain = c1["year"] != c2["year"] and re.search(rf"from\D*{c1['year']}\D*\bto\D*{c2['year']}", text, re.I)
            own = own or not plain or bool(re.search(UP, text, re.I)) != (step > 0)
    if own:
        (e1, c1), (e2, c2) = picked if op in ("pct_change", "difference") else [(None, None)] * 2
        if not e1 or not c1["year"] or not c2["year"] or (e1["company"] == e2["company"]) == (c1["year"] == c2["year"]) or c1["value"] == c2["value"]:
            raise Rejected("a calculation needs {result} where the value goes, and must say clearly whether the second value is higher or lower than the first")
        what = {i: re.sub(r"(\s*\(\d\))+$", "", e["label"]) + (f" ({e['section'].strip(' :')})" if e["section"] and (e.get("part") or context_measure(e)[0]) else "") for i, e in ((1, e1), (2, e2))}
        more = Decimal(c2["value"]) > Decimal(c1["value"])
        same = what[1].lower() == what[2].lower()
        if e1["company"] == e2["company"]:
            text = f"{e1['company']}: {what[1]}{'' if same else f' (later named {what[2]})'} {'rose' if more else 'fell'} by {{result}} from {c1['year']} to {c2['year']}."
        else:
            text = f"{what[2]} in {c1['year']} was {{result}} {'higher' if more else 'lower'} for {e2['company']} than {'' if same else what[1] + ' '}for {e1['company'].rstrip('.')}."
    values = (f" ({c1['text']} to {c2['text']})." if e1["company"] == e2["company"] else f" ({c2['text']} against {c1['text']}).") if own else ""
    v = [Decimal(c["value"]) for _, c in picked]
    unit = picked[0][1]["unit"]
    if op in ("pct_change", "ratio") and v[0 if op == "pct_change" else 1] == 0:
        raise Rejected("division by zero")
    if op == "pct_change":
        r, out = (v[1] - v[0]) / abs(v[0]) * 100, None
    elif op == "difference":
        r, out = v[1] - v[0], None
    elif op == "ratio":
        r = v[0] / v[1] * 100
        out = f"{r:.1f}%"
    elif op == "sum":
        r = sum(v)
        out = human(r, unit)
    else:
        raise Rejected("unknown operation")
    if out is None:
        up, down = re.search(UP, text, re.I), re.search(DOWN, text, re.I)
        if bool(up) == bool(down):
            raise Rejected("say clearly whether the second value is higher or lower than the first")
        if (r > 0) != bool(up) and r != 0:
            raise Rejected(f"the direction is wrong: the second value is {'higher' if r > 0 else 'lower'}")
        if op == "difference" and unit == "percent":
            out = f"{abs(r).normalize():f} percentage points"
        else:
            out = f"{abs(r):.1f}%" if op == "pct_change" else human(abs(r), unit)
    want = {c["year"] for _, c in picked if c["year"]}
    if years_in(text) != want:
        raise Rejected(f"the claim must mention exactly the years used: {', '.join(map(str, sorted(want)))}")
    for c in {e["company"] for e, _ in picked if e["company"]}:
        if len(companies) > 1 and c.split()[0].lower().strip(",.") not in text.lower():
            raise Rejected(f"the claim must name {c}")
    if top := margin_of(text) if op == "ratio" else None:
        text = _margin_text(top, *picked)
    else:
        for e, _ in picked:
            _metric(text.replace("{result}", ""), e)
    if claim_numbers(text.replace("{result}", "")):
        raise Rejected("put other values in separate claims")
    cites: dict[tuple, dict] = {}
    for e, c in picked:
        key = e["id"]
        if key in cites:
            cites[key]["marks"].append({"role": "cell", "bbox": c["bbox"]})
            cites[key]["quote"] += f", {c['col']} {c['raw']}"
        else:
            cites[key] = cite(e, [c])
    sign = {"pct_change": "({b} - {a}) / {a}", "difference": "{b} - {a}", "ratio": "{a} / {b}", "sum": "sum of inputs"}[op]
    work = sign.format(a=picked[0][1]["text"], b=picked[1][1]["text"]) + f" = {out}"
    text = text.replace("{result}", out)
    if values:  # both come from the cited cells, so a sentence written by code also states them
        text = text.removesuffix(".") + values
    return text, [dict(x) for x in cites.values()] + [{"work": work}]
