"""Scores table reading on PubTabNet: 50 real table images with published answers. Uses no AI quota and no database.

    uv run python ../eval/table_test.py                                  # from backend/
    START=50 OUT=pubtabnet-holdout uv run python ../eval/table_test.py   # the next 50 images

Each image is placed at its own size (1 pixel = 1 point) on a white letter page, then read exactly as the app reads a scanned page.
The sample is taken in order from the validation split, so it is not chosen by hand.
"""
import concurrent.futures, difflib, html.parser, json, os, pathlib, re, sys, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
DATA, START, N = ROOT / "data" / "pubtabnet", int(os.environ.get("START", 0)), int(os.environ.get("TABLES", 50))
ROWS = "https://datasets-server.huggingface.co/rows?dataset=apoidea/pubtabnet-html&config=default&split=validation&offset={}&length={}"


NOTES = {"ROTATED_PAGE", "CELLS_REREAD", "TABLE_RECOVERED", "LOW_RESOLUTION"}  # these do not point at a fault; every image here is low resolution


class Truth(html.parser.HTMLParser):
    """The answer table as {(row, column): text}. A cell that spans several places is kept at its first one."""

    def __init__(self, source: str):
        super().__init__()
        self.cells, self.taken, self.r, self.c, self.open = {}, set(), -1, 0, None
        self.feed(source[source.index("<table"):])
        self.shape = (max(r for r, _ in self.taken) + 1, max(c for _, c in self.taken) + 1)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self.r, self.c = self.r + 1, 0
        elif tag in ("td", "th"):
            while (self.r, self.c) in self.taken:
                self.c += 1
            self.open = (self.r, self.c)
            self.cells[self.open] = ""
            for i in range(int(a.get("rowspan", 1))):
                for j in range(int(a.get("colspan", 1))):
                    self.taken.add((self.r + i, self.c + j))

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.open = None

    def handle_data(self, text):
        if self.open:
            self.cells[self.open] += re.sub(r"\s+", " ", text)


def plain(t: str) -> str:
    return re.sub(r"\s", "", t.translate(str.maketrans("–—−‐", "----"))).lower()


def align(a: list, b: list, score) -> dict[int, int]:
    """Best match between two sequences without changing their order."""
    best = [[0.0] * (len(b) + 1) for _ in range(len(a) + 1)]
    s = [[score(x, y) for y in b] for x in a]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], s[i][j] + best[i + 1][j + 1])
    out, i, j = {}, 0, 0
    while i < len(a) and j < len(b):
        if s[i][j] and best[i][j] == s[i][j] + best[i + 1][j + 1]:
            out[i], i, j = j, i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def download() -> list[dict]:
    DATA.mkdir(parents=True, exist_ok=True)
    index = DATA / f"answers-{START}-{N}.json"
    if not index.exists():
        with urllib.request.urlopen(ROWS.format(START, N), timeout=60) as r:
            rows = [x["row"] for x in json.load(r)["rows"]]

        def save(x):
            with urllib.request.urlopen(x["image"]["src"], timeout=60) as im:
                (DATA / f"{x['imgid']}.img").write_bytes(im.read())
            return {"id": x["imgid"], "html": x["html_table"]}

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            index.write_text(json.dumps(list(pool.map(save, rows))), encoding="utf-8")
    return json.loads(index.read_text(encoding="utf-8"))


def score(row: dict) -> dict:
    from PIL import Image

    from app.extract import extract_page
    img = Image.open(DATA / f"{row['id']}.img").convert("RGB")
    page = Image.new("RGB", (max(612, img.width + 72), max(792, img.height + 144)), "white")
    page.paste(img, ((page.width - img.width) // 2, 72))
    pdf = DATA / f"{row['id']}.pdf"
    page.save(pdf, "PDF", resolution=72, quality=95)
    t0 = time.time()
    out = extract_page(str(pdf), 1)
    return {**grade(row, out), "seconds": round(time.time() - t0, 1)}


def grade(row: dict, out: dict) -> dict:
    """Compare what was read with the published answer."""
    from app.numbers import parse_cell, unread_numbers
    truth = Truth(row["html"])
    grid = [[c["t"] for c in r] for f in out["fragments"] for r in f["grid"]]
    width = max((len(r) for r in grid), default=0)
    grid = [r + [""] * (width - len(r)) for r in grid]
    rows, cols = truth.shape
    near = lambda x, y: bool(x and y) and (1.0 if x == y else r if (r := difflib.SequenceMatcher(None, x, y).ratio()) > 0.6 else 0)
    want = [[plain(truth.cells.get((r, c), "")) for c in range(cols)] for r in range(rows)]
    got = [[plain(t) for t in r] for r in grid]
    col = align(list(range(cols)), list(range(width)), lambda a, b: sum(any(w[a] and w[a] == g[b] for g in got) for w in want))
    line = align(want, got, lambda w, g: sum(near(w[a], g[b]) for a, b in col.items()))
    at = lambda r, c: grid[line[r]][col[c]] if r in line and c in col else ""
    everywhere = [plain(t) for r in grid for t in r] + [plain(x["text"]) for x in out["regions"]]
    numbers = {p: v for p, t in truth.cells.items() if (v := parse_cell(t))}
    right = {p for p, v in numbers.items() if (g := parse_cell(at(*p))) and g[0] == v[0]}
    text = {p for p, t in truth.cells.items() if t.strip()}
    return {"id": row["id"], "found": bool(grid), "shape": [rows, cols], "read_shape": [len(grid), width], "numbers": len(numbers), "right": len(right),
            "misread": sum(bool(parse_cell(at(*p))) for p in numbers.keys() - right), "missing": sum(not parse_cell(at(*p)) for p in numbers.keys() - right),
            "cells": len(text), "cells_right": sum(plain(truth.cells[p]) == plain(at(*p)) for p in text),
            "flagged": [i["type"] for i in out["issues"]] + ["NUMBERS_UNPARSED"] * any(unread_numbers(t) in ("several", "other") for r in grid for t in r[1:]),  # the app adds the last one when it builds the tables
            "confidence": out["ocr_confidence"],
            "wrong": [[truth.cells[p].strip(), at(*p), any(plain(truth.cells[p]) in e for e in everywhere)] for p in sorted(numbers.keys() - right)][:12]}


def main() -> None:
    rows = download()
    with concurrent.futures.ProcessPoolExecutor(int(os.environ.get("JOBS", 2))) as pool:
        done = []
        for x in pool.map(score, rows):
            done.append(x)
            print(f"{len(done):3} {x['id']} numbers {x['right']}/{x['numbers']} cells {x['cells_right']}/{x['cells']} {x['read_shape']} of {x['shape']} {x['flagged']}", flush=True)
    s = lambda k: sum(x[k] for x in done)
    all_right = sum(x["right"] == x["numbers"] for x in done)
    bad = [x for x in done if x["right"] < x["numbers"]]
    lines = ["# PubTabNet table reading", "", f"Run {time.strftime('%Y-%m-%d %H:%M')}. Images {START + 1} to {START + len(done)} of the validation split, read as scanned pages. Made by `eval/table_test.py`.", "",
             "| Measure | Result |", "|---|---|",
             f"| Tables found | {s('found')} of {len(done)} |",
             f"| Same number of rows and columns | {sum(x['shape'] == x['read_shape'] for x in done)} of {len(done)} |",
             f"| Numbers with the right value in the right row and column | {s('right')} of {s('numbers')} ({s('right') / s('numbers'):.1%}) |",
             f"| Numbers with a wrong value in that place | {s('misread')} |",
             f"| Numbers with no single value in that place | {s('missing')} |",
             f"| Cells with exactly the right text | {s('cells_right')} of {s('cells')} ({s('cells_right') / s('cells'):.1%}) |",
             f"| Tables with every number right | {all_right} of {len(done)} |",
             f"| Tables with a wrong number that carried a warning about it | {sum(bool(set(x['flagged']) - NOTES) for x in bad)} of {len(bad)} |",
             f"| Tables with every number right that carried such a warning | {sum(bool(set(x['flagged']) - NOTES) for x in done if x['right'] == x['numbers'])} of {all_right} |", "",
             "## Tables with a wrong or missing number", "", "| Image | Right | Printed → read |", "|---|---|---|"]
    show = lambda t: t.replace("|", "/").replace("\n", " ") or "(empty)"
    lines += [f"| {x['id']} | {x['right']} of {x['numbers']} | {'; '.join(f'{show(a)} → {show(b)}' for a, b, _ in x['wrong'][:4])} |" for x in bad]
    out = ROOT / "eval" / "reports" / os.environ.get("OUT", "pubtabnet")
    out.with_suffix(".json").write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:14]))


if __name__ == "__main__":
    main()
