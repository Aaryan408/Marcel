"""Reads one PDF page. Boxes are fractions of the page as displayed, measured from the top left."""
import io
import re
from collections import Counter
from functools import lru_cache

import numpy as np
import pdfplumber
import pypdfium2 as pdfium

from .config import settings
from .embed import from_disk_first
from .numbers import is_year_cell, parse_cell, unread_numbers


@lru_cache(maxsize=2)
def _converter(ocr: bool):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    o = PdfPipelineOptions()
    o.do_ocr, o.do_table_structure = ocr, True
    o.table_structure_options.mode = TableFormerMode.FAST
    o.accelerator_options.num_threads = settings.worker_threads
    if ocr:
        # The page is already upright here. Turning single lines makes short numbers read upside down: 1996 becomes 9661.
        o.ocr_options = RapidOcrOptions(force_full_page_ocr=True, use_cls=False)

    def load():
        c = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)})
        c.initialize_pipeline(InputFormat.PDF)  # the models are loaded now, not with the first page
        return c
    return from_disk_first(load)


@lru_cache(maxsize=1)
def _reader():
    from rapidocr import RapidOCR
    return RapidOCR(params={"Global.log_level": "error", "EngineConfig.onnxruntime.intra_op_num_threads": settings.worker_threads})


def read_image(img) -> list[tuple[str, list[float], float]]:
    """Text lines of a picture as (text, box in pixels, confidence). Lines are not turned, so upside-down text scores badly."""
    r = _reader()(np.asarray(img.convert("RGB"))[:, :, ::-1], use_det=True, use_cls=False, use_rec=True)
    if r.boxes is None or r.txts is None:
        return []
    return [(t, [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()), float(b[:, 1].max())], float(s)) for t, b, s in zip(r.txts, r.boxes, r.scores)]


def scan_turn(data: bytes) -> int:
    """Clockwise quarter turns that make a scanned page upright. 0 when it already is, or when no direction reads clearly better."""
    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[0].render(scale=1.5).to_pil()
    finally:
        pdf.close()

    def quality(turns: int) -> tuple[float, bool, float]:
        lines = [x for x in read_image(img.rotate(-90 * turns, expand=True)) if len(x[0].strip()) > 2]
        chars = sum(len(t) for t, _, _ in lines)
        tall = sum(len(t) for t, b, _ in lines if b[3] - b[1] > 1.5 * (b[2] - b[0]))
        return sum(len(t) * s for t, b, s in lines if s > 0.6 and b[3] - b[1] <= 1.5 * (b[2] - b[0])), tall > 0.5 * chars, sum(len(t) * s for t, _, s in lines) / max(chars, 1)

    now, sideways, clear = quality(0)
    if not sideways and clear > 0.85:
        return 0
    best = max(((quality(t)[0], t) for t in ((1, 3) if sideways else (2,))), default=(0, 0))
    return best[1] if best[0] > max(1.3 * now, 40) else 0


def single_page(path: str, page_no: int) -> bytes:
    src = pdfium.PdfDocument(path)
    try:
        one = pdfium.PdfDocument.new()
        one.import_pages(src, [page_no - 1])
        buf = io.BytesIO()
        one.save(buf)
        one.close()
        return buf.getvalue()
    finally:
        src.close()


def render(path: str, page_no: int, bbox: list[float] | None = None, scale: float = 2) -> bytes:
    pdf = pdfium.PdfDocument(path)
    try:
        img = pdf[page_no - 1].render(scale=scale).to_pil()
    finally:
        pdf.close()
    if bbox:
        w, h = img.size
        img = img.crop((int(bbox[0] * w), int(bbox[1] * h), max(int(bbox[2] * w), int(bbox[0] * w) + 1), max(int(bbox[3] * h), int(bbox[1] * h) + 1)))
    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG")
    return out.getvalue()


def digits(s: str) -> list[str]:
    return [x.rstrip(".,") for x in re.findall(r"\d[\d,.]*", s)]


def extract_page(path: str, page_no: int) -> dict:
    from docling.datamodel.base_models import DocumentStream
    from docling_core.types.doc import ContentLayer, PictureItem, TableItem

    data, turns, shown = upright(single_page(path, page_no))
    issues: list[dict] = []
    with pdfplumber.open(io.BytesIO(data)) as p:
        pg = p.pages[0]
        w, h = float(pg.width), float(pg.height)
        image = max((max(min(i["x1"], w) - max(i["x0"], 0), 0) * max(min(i["bottom"], h) - max(i["top"], 0), 0) / (w * h) for i in pg.images), default=0)
        words = [(x["text"], x["x0"] / w, x["top"] / h, x["x1"] / w, x["bottom"] / h) for x in pg.extract_words(x_tolerance=1.5, y_tolerance=2)]
    native = " ".join(x[0] for x in words)
    garbled = len(re.findall(r"\(cid:\d+\)|\ufffd", native))
    kind = "native"
    stamped = image > 0.6 and len(native) < 400  # a scan with a printed line on top, such as a filing stamp or a page footer
    if len(native) < 60 or stamped or garbled > 0.05 * len(words) + 3:
        pdf = pdfium.PdfDocument(data)
        ink = float((np.asarray(pdf[0].render(scale=0.5).to_pil().convert("L")) < 200).mean())
        pdf.close()
        # Almost no ink and no text is a blank page. A few words on white are still native text.
        kind = "blank" if ink < 0.0005 and not words else "native" if ink < 0.01 and words and not garbled else "scanned"
    out = {"width": shown[0], "height": shown[1], "kind": kind, "ocr_confidence": None, "text": native, "regions": [], "fragments": [], "issues": issues, "vision": False}
    if kind == "blank":
        issues.append({"type": "BLANK_PAGE", "severity": "info", "message": "The page has no visible content."})
        return out

    if kind == "scanned" and not turns and (t := scan_turn(data)):
        pdf = pdfium.PdfDocument(data)
        pdf[0].set_rotation((pdf[0].get_rotation() + 90 * t) % 360)
        buf = io.BytesIO()
        pdf.save(buf)
        pdf.close()
        data, turns = buf.getvalue(), -t % 4

    result = _converter(kind == "scanned").convert(DocumentStream(name="page.pdf", stream=io.BytesIO(data)))
    doc = result.document
    size = doc.pages[1].size

    def box(b) -> list[float]:
        b = b.to_top_left_origin(size.height)
        return [round(min(max(v, 0.0), 1.0), 5) for v in (b.l / size.width, b.t / size.height, b.r / size.width, b.b / size.height)]

    second = words
    if kind == "scanned":  # no text layer to compare with, so the page is read once more at another size
        pdf = pdfium.PdfDocument(data)
        img = pdf[0].render(scale=2).to_pil()
        pdf.close()
        second = [(t, b[0] / img.width, b[1] / img.height, b[2] / img.width, b[3] / img.height) for t, b, s in read_image(img) if s > 0.6]
    context: list[str] = []
    empty: list[list[float]] = []
    seen_text: list[str] = []
    for seq, (item, _) in enumerate(doc.iterate_items(included_content_layers={ContentLayer.BODY, ContentLayer.FURNITURE})):
        if not getattr(item, "prov", None):
            continue
        bb = box(item.prov[0].bbox)
        if isinstance(item, TableItem):
            grid = [[{"t": c.text.strip(), "b": box(c.bbox) if c.bbox else None, "h": bool(c.column_header)} for c in r] for r in item.data.grid]
            cells = " ".join(c["t"] for r in grid for c in r)
            seen_text.append(cells)
            if not cells.strip():
                empty.append(bb)
            if len(grid) < 2 or not cells.strip():
                out["regions"].append({"seq": seq, "kind": "text", "bbox": bb, "text": cells})
                continue
            if kind == "native":
                grid = separate_rows(grid, bb, words, issues)
            else:
                reread_cells(grid, bb, data, second, issues)
            out["fragments"].append({"seq": seq, "bbox": bb, "context": "\n".join(context[-3:])[-700:], "grid": grid})
            out["regions"].append({"seq": seq, "kind": "table", "bbox": bb, "text": ""})
            _cross_check(grid, bb, second, issues, kind == "scanned")
        elif isinstance(item, PictureItem):
            if (part := (bb[2] - bb[0]) * (bb[3] - bb[1])) < 0.03:  # logos and rules, but it can be a small chart
                if part > 0.005 and min(bb[2] - bb[0], bb[3] - bb[1]) > 0.03 and kind == "native":
                    issues.append({"type": "SMALL_PICTURE", "severity": "info", "bbox": bb, "message": "A small picture was not read. If it is a chart, look at it on the page."})
                continue
            out["regions"].append({"seq": seq, "kind": "figure", "bbox": bb, "text": ""})
            out["vision"] = True
        else:
            text = (getattr(item, "text", "") or "").strip()
            if not text:
                empty.append(bb)
                continue
            seen_text.append(text)
            label = str(getattr(item.label, "value", item.label))
            k = {"section_header": "heading", "title": "heading", "page_header": "page_header", "page_footer": "page_footer", "footnote": "footnote"}.get(label, "text")
            out["regions"].append({"seq": seq, "kind": k, "bbox": bb, "text": text})
            if not k.startswith("page_"):
                context.append(text)

    joined = " ".join(seen_text)
    if kind == "scanned":
        out["text"] = joined
        conf = float(result.confidence.ocr_score)
        out["ocr_confidence"] = None if np.isnan(conf) else round(conf, 3)
        if not joined.strip() or np.isnan(conf):
            out["vision"] = True
            issues.append({"type": "REGION_UNREADABLE", "severity": "error", "message": "The page looks scanned and OCR found no text.", "bbox": [0, 0, 1, 1]})
        elif conf < 0.85:
            out["vision"] = True
            issues.append({"type": "LOW_OCR_CONFIDENCE", "message": f"OCR confidence is {conf:.0%}. Check text and numbers against the page."})
    elif not any(r["kind"] == "figure" for r in out["regions"]):
        got, want = len(re.sub(r"\W", "", joined)), len(re.sub(r"\W", "", native))
        if want > 200 and got < 0.85 * want:
            issues.append({"type": "REGION_UNREADABLE", "message": f"Only {got / want:.0%} of the page's text was assigned to a region."})
    if kind == "native" and (lost := [b for b in empty if (b[2] - b[0]) * (b[3] - b[1]) > 0.01]):
        issues.append({"type": "REGION_UNREADABLE", "severity": "error", "bbox": lost[0], "message": f"{len(lost)} area{'s' if len(lost) != 1 else ''} of this page look like text or a table, but no text could be read there."})
    if out["vision"] and not any(r["kind"] == "figure" for r in out["regions"]):
        out["regions"].append({"seq": 9999, "kind": "figure", "bbox": [0, 0, 1, 1], "text": ""})
    recover_tables(out, second)
    if kind == "scanned":
        _loose_numbers(out, second)
        if (dpi := _scan_dpi(data)) and dpi < 120:
            issues.append({"type": "LOW_RESOLUTION", "message": f"This page was scanned at only {dpi} dots per inch. On scans this small a digit can be lost or misread without any other warning, so compare its numbers with the page. 200 or more is better."})
    if turns:
        issues.append({"type": "ROTATED_PAGE", "severity": "info", "message": "The text on this page is sideways. It was turned upright before reading."})
        for x in out["regions"] + out["fragments"] + issues:
            if x.get("bbox"):
                x["bbox"] = turn(x["bbox"], turns)
        for f in out["fragments"]:
            for r in f["grid"]:
                for c in r:
                    c["b"] = turn(c["b"], turns) if c["b"] else None
    return out


def upright(data: bytes) -> tuple[bytes, int, tuple[float, float]]:
    """Turn a page whose text runs sideways. Returns the page, the clockwise quarter turns that restore the displayed view, and the displayed size."""
    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[0]
        size, old = page.get_size(), page.get_rotation()
        with pdfplumber.open(io.BytesIO(data)) as p:
            angles = [round(np.degrees(np.arctan2(c["matrix"][1], c["matrix"][0])) / 90) * 90 % 360 for c in p.pages[0].chars if c["text"].strip()]
        if len(angles) < 30:
            return data, 0, size
        seen = max(set(angles), key=angles.count)  # as displayed: the reader already applies the page's own rotation
        if not seen or angles.count(seen) < 0.7 * len(angles):
            return data, 0, size
        best = int(old + seen) % 360
        page.set_rotation(best)
        buf = io.BytesIO()
        pdf.save(buf)
        return buf.getvalue(), (old - best) // 90 % 4, size
    finally:
        pdf.close()


def turn(b: list[float], quarter_turns: int) -> list[float]:
    for _ in range(quarter_turns):
        b = [round(1 - b[3], 5), b[0], round(1 - b[1], 5), b[2]]
    return b


def separate_rows(grid: list, bb: list[float], words: list, issues: list) -> list:
    """The layout model sometimes puts two table rows into one, which also shifts the values of the rows below.
    The rows are then built again from where the words are printed. The result is used only if every number finds one place."""
    if not any(unread_numbers(c["t"]) == "several" for r in grid for j, c in enumerate(r) if j and c["b"] != r[j - 1]["b"]):
        return grid
    from .pipeline import split_header
    head, width = split_header(grid), len(grid[0])
    edges = []
    for j in range(1, width):
        right = sorted(r[j]["b"][2] for r in grid[head:] if r[j]["b"] and parse_cell(r[j]["t"]) and (j == 1 or r[j]["b"] != r[j - 1]["b"]))
        edges.append(right[len(right) // 2] if right else None)
    known = [e for e in edges if e is not None]
    if not head or len(known) != width - 1 or known != sorted(known):
        return grid
    top = max((c["b"][3] for r in grid[:head] for c in r if c["b"]), default=bb[1])
    mid = lambda x: (x[2] + x[4]) / 2
    lines: list[list] = []
    for x in sorted((x for x in words if bb[0] - 0.01 <= x[1] and x[3] <= bb[2] + 0.015 and top < mid(x) <= bb[3] + 0.004), key=mid):
        if lines and mid(x) - mid(lines[-1][0]) < 0.6 * (x[4] - x[2]):
            lines[-1].append(x)
        else:
            lines.append([x])
    span = lambda c: [min(x[1] for x in c), min(x[2] for x in c), max(x[3] for x in c), max(x[4] for x in c)] if c else None
    out, wrapped = [], []
    for line in lines:
        cells: list[list] = [[] for _ in range(width)]
        for x in sorted(line, key=lambda x: x[1]):
            if x[0] in ("$", "(", "€", "£"):
                j = next((n + 1 for n, e in enumerate(edges) if x[1] < e), 0)
            elif x[0] in (")", "%"):
                j = max((n + 1 for n, e in enumerate(edges) if x[1] > e - 0.02), default=0)
            elif parse_cell(x[0]) or re.fullmatch(r"\(\d\)|[—–-]", x[0]) and x[3] > edges[0] - 0.03:
                j = next((n + 1 for n, e in enumerate(edges) if abs(x[3] - e) < 0.015), 0)
                if not j and x[3] > edges[0] - 0.03:
                    return grid  # a number that fits no column: do not guess
            else:
                if x[3] > edges[0] + 0.005:
                    return grid  # words among the values: not a plain table
                j = 0
            cells[j].append(x)
        if any(len([x for x in c if parse_cell(x[0])]) > 1 for c in cells[1:]):
            return grid
        text = " ".join(x[0] for x in cells[0])
        if wrapped and any(cells[1:]) and text[:1].islower():  # the second line of a long row name
            cells[0] = wrapped + cells[0]
            out.pop()
        wrapped = cells[0] if cells[0] and not any(cells[1:]) and not text.endswith(":") else []
        out.append([{"t": " ".join(x[0] for x in c), "b": span(c), "h": False} for c in cells])
    count = lambda g: sorted(d for r in g for j, c in enumerate(r) if not j or c["b"] != r[j - 1]["b"] for d in digits(c["t"]))
    before, after = count(grid[head:]), count(out)
    if any(after.count(d) < before.count(d) for d in set(before)):
        return grid
    issues.append({"type": "TABLE_ROWS_SEPARATED", "severity": "info", "message": "Some rows of this table were read as one. They were separated using the printed position of every word.", "bbox": bb})
    return grid[:head] + out


def _scan_dpi(data: bytes) -> int | None:
    """Dots per inch of the largest picture on the page. None when the page is not one picture."""
    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[0]
        found = []
        for o in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
            x0, y0, x1, y1 = o.get_bounds()
            w, h = o.get_px_size()
            if (x1 - x0) * (y1 - y0) > 0.5 * page.get_width() * page.get_height():
                found.append(round(72 * max(w, h) / max(x1 - x0, y1 - y0)))
        return max(found, default=None)
    finally:
        pdf.close()


def _loose_numbers(out: dict, second: list) -> None:
    """Scans only. Report numbers that no table holds: many of them anywhere, or any that stand in line with a table, whose edge was then cut."""
    boxes = [r["bbox"] for r in out["regions"] if r["kind"] in ("table", "figure")] + [i["bbox"] for i in out["issues"] if i["type"] == "TABLE_MISSED"]
    inside = lambda x, b, dx=0.0, dy=0.0: b[0] - dx <= (x[1] + x[3]) / 2 <= b[2] + dx and b[1] - dy <= (x[2] + x[4]) / 2 <= b[3] + dy
    loose = [x for x in second if parse_cell(x[0]) and not any(inside(x, b) for b in boxes)]
    tables = [f["bbox"] for f in out["fragments"]]
    cut = [x[0] for x in loose if any(inside(x, b, 0.1) or inside(x, b, 0, 1.5 * (x[4] - x[2])) for b in tables)]
    if len(loose) >= 8:
        out["issues"].append({"type": "TABLE_MISSED", "message": f"{len(loose)} numbers on this scan are outside any table that was found. They are searchable as text, but they are not in the facts table."})
    elif cut:
        out["issues"].append({"type": "TABLE_MISSED", "message": f"{len(cut)} number(s) just outside a table may belong to it, but are not in the facts table: {', '.join(cut[:6])}"})


def reread_cells(grid: list, bb: list[float], data: bytes, second: list, issues: list) -> None:
    """Scans only. A lone digit, a minus sign or a decimal point is easily lost on a small or faint scan, so the cells in columns of numbers
    are read once more, enlarged and one at a time. A number changes only when two readings agree or when it holds
    the values of several rows. An empty cell is also filled by one very clear reading. A cell that stays in doubt is reported."""
    from .pipeline import split_header
    head = split_header(grid)
    pdf = pdfium.PdfDocument(data)
    img = pdf[0].render(scale=4).to_pil().convert("RGB")
    pdf.close()
    plain = lambda t: re.sub(r"\s", "", t.translate(_DASHES))
    fixed, doubt = [], []
    for j in range(1, len(grid[0])):
        column = [r[j] for r in grid[head:]]
        read = [plain(c["t"]) for c in column if c["t"]]
        numbers = [t for t in read if parse_cell(t)]
        if not numbers or len(numbers) < 0.6 * len(read):
            continue
        boxes = [c["b"] for c in column if c["b"] and parse_cell(c["t"])]
        if not boxes:
            continue  # the layout model gave no places for this column
        left, right = float(np.median([b[0] for b in boxes])), float(np.median([b[2] for b in boxes]))
        decimals = sum("." in t for t in numbers) >= 0.8 * len(numbers) and len(numbers) >= 5
        signs = any(t.startswith(("-", "(")) for t in numbers)
        beside = lambda i: [t for r in grid[max(i - 1, head):i + 2] if len(v := r[j]["t"].split()) > 1 for t in v]
        for i, row in enumerate(grid[head:], head):
            c, line = row[j], [x["b"] for x in row if x["b"]]
            if c["b"] and any(c["b"] == x["b"] for k, x in enumerate(row) if k != j) or not line:
                continue  # one cell over several columns
            old = plain(c["t"])
            b = c["b"] or [left, min(x[1] for x in line), right, max(x[3] for x in line)]
            values = c["t"].translate(_DASHES).split()
            tall = c["b"] and row[0]["b"] and b[3] - b[1] > 1.6 * (row[0]["b"][3] - row[0]["b"][1]) and all(map(parse_cell, values))
            if tall:  # values of other rows were read into this cell: look only at the height of this row's name
                b = [min(left, b[0]), row[0]["b"][1], max(right, b[2]), row[0]["b"][3]]
            if not c["b"] and any(x[0] < b[2] and x[2] > b[0] for x in line):
                continue  # the place belongs to a wider cell
            seen, sure = _read_cell(img, b)
            seen = plain(seen)
            other = plain(" ".join(x[0] for x in second if b[0] - 0.01 <= (x[1] + x[3]) / 2 <= b[2] + 0.01 and b[1] <= (x[2] + x[4]) / 2 <= b[3]))
            new = seen if parse_cell(seen) and seen != old and (seen == other or not parse_cell(old) and len(old) < 3 and sure >= 0.95) else None
            if tall:
                new = seen if parse_cell(seen) and seen in old and (seen == other or sure >= 0.95) else None
                if not new:
                    doubt.append(old)
            elif new and not old and (new in beside(i) or signs and not new.startswith(("-", "("))):
                new = None  # it may belong to the row beside it, or have lost its minus sign
                doubt.append(seen)
            elif new and "," in old and new.replace(".", ",") == old:
                new = None  # 15,708 or 15.708: the readers cannot tell a comma from a point
                doubt.append(old)
            elif not new and decimals and "." not in old and parse_cell(old):
                new = next((t for t in (seen, other) if parse_cell(t) and "." in t and t.replace(".", "") == old), None)  # the column says the same as this reading
                if not new:
                    doubt.append(old)
            elif not new and not old and (parse_cell(seen) and sure >= 0.8 or parse_cell(other)):
                doubt.append(seen if parse_cell(seen) else other)
            if new:
                fixed.append(f"{old or 'empty'} is {new}")
                c["t"], c["b"] = new, b
        if any(re.search(r"\d,\d{3}$", t) for t in numbers) and (dots := [t for t in numbers if re.search(r"^\W*\d{1,3}\.\d{3}$", t)]):
            doubt += dots
    if fixed:
        issues.append({"type": "CELLS_REREAD", "severity": "info", "message": f"{len(fixed)} cell(s) were corrected after a closer look: {', '.join(fixed[:6])}", "bbox": bb})
    if doubt:
        issues.append({"type": "NUMBER_MISMATCH", "message": f"{len(doubt)} number(s) on this scan are too faint to be sure of: {', '.join(doubt[:6])}", "bbox": bb})


_DASHES = str.maketrans("–—−‐", "----")


def _read_cell(img, b: list[float]) -> tuple[str, float]:
    crop = img.crop((int(b[0] * img.width) - 18, int(b[1] * img.height) - 5, int(b[2] * img.width) + 18, int(b[3] * img.height) + 5))
    if min(crop.size) < 8:
        return "", 0
    r = _reader()(np.asarray(crop)[:, :, ::-1], use_det=False, use_cls=False, use_rec=True)
    return (r.txts[0], float(r.scores[0])) if r.txts else ("", 0)


def printed_in(path: str, page_no: int, bbox: list[float]) -> tuple:
    """The picture of a figure, and what a second reader finds in it, as (text, box): text recognition, and the page's own text when it has any."""
    from PIL import Image
    img = Image.open(io.BytesIO(render(path, page_no, bbox, 3)))
    found = [(t, [b[0] / img.width, b[1] / img.height, b[2] / img.width, b[3] / img.height]) for t, b, s in read_image(img) if s > 0.6]
    with pdfplumber.open(io.BytesIO(single_page(path, page_no))) as p:
        pg, (x0, y0, x1, y1) = p.pages[0], bbox
        for w in pg.extract_words():
            b = [(w["x0"] / pg.width - x0) / (x1 - x0), (w["top"] / pg.height - y0) / (y1 - y0), (w["x1"] / pg.width - x0) / (x1 - x0), (w["bottom"] / pg.height - y0) / (y1 - y0)]
            if min(b) > -0.02 and max(b) < 1.02:
                found.append((w["text"], b))
    return img, found


def confirmed_text(printed: list, text: str) -> tuple[str, int, list[str]]:
    """Check every number an AI read in a figure against the second reader.
    Returns the text without sentences that hold an unconfirmed number, how many numbers agree, and the numbers left out."""
    said, plain = set(digits(text)), {d.replace(",", "") for t, _ in printed for d in digits(t)}
    wrong = {d for d in said if d.replace(",", "") not in plain}
    if not wrong:
        return text, len(said), []
    keep = [s for line in text.split("\n") for s in re.split(r"(?<=[.;])\s+(?=[A-Z])", line) if not wrong & set(digits(s))]
    # Printed values that share a line with a wrong one are still useful.
    keep += [" ".join(w for w in line.split() if not wrong & set(digits(w))) for line in text.split("\n")[-1:] if wrong & set(digits(line))]
    return "\n".join(k for k in keep if k.strip()), len(said - wrong), sorted(wrong)


def confirmed_pairs(printed: list, values: list, img=None) -> tuple[list[str], list[str]]:
    """Check by position which bar or point each value of a chart belongs to. A value is kept only when its category is the nearest one,
    clearly nearer than the next. When a category has several series, the colour of the bar or point must also be the colour beside the series' name in the legend.
    Returns the kept 'category: value' or 'category, series: value' lines and the ones left out."""
    text = lambda v, k: str(v.get(k) or "").strip()
    rows = [(text(v, "label"), text(v, "series"), str(v["value"]).strip()) for v in values if isinstance(v, dict) and v.get("label") and v.get("value") is not None]
    many = len({s for _, s, _ in rows}) > 1
    line = lambda n, s, v: f"{n}, {s}: {v}" if many else f"{n}: {v}"
    same = lambda t: re.sub(r"[\s,$€£%]", "", t).lower()
    places = {n: [b for t, b in printed if same(t) == same(n)] for n in {x for r in rows for x in r}}
    names = list(dict.fromkeys(n for n, _, _ in rows))
    middle = lambda b, axis: (b[axis] + b[axis + 2]) / 2
    marks = {n: places[n][-1] for n in names if places[n]}
    colours = {s: next((c for b in places[s] if (c := _swatch(img, b)) is not None), None) for s in {s for _, s, _ in rows}} if many and img else {}
    if len(names) < 2 or len(marks) < len(names) or many and (not colours or any(c is None for c in colours.values())):
        return [], [line(*r) for r in rows]
    spread = [max(middle(b, a) for b in marks.values()) - min(middle(b, a) for b in marks.values()) for a in (0, 1)]
    axis = 0 if spread[0] > spread[1] else 1  # categories run along the bottom, or down the side
    at = sorted(middle(b, axis) for b in marks.values())
    reach = (0.45 if many else 0.35) * min(b - a for a, b in zip(at, at[1:]))

    def of_series(b: list[float], s: str) -> bool:
        c = _mark_colour(img, b, axis)
        near = sorted((float(np.abs(c - k).max()), n) for n, k in colours.items()) if c is not None else []
        return bool(near) and near[0][1] == s and near[0][0] < 40 and near[1][0] > 2 * near[0][0] + 20
    good, bad = [], []
    for n, s, v in rows:
        ok = sum(r[:2] == (n, s) for r in rows) == 1 and any(abs(middle(b, axis) - middle(marks[n], axis)) < reach and (not many or of_series(b, s)) for b in places[v])
        (good if ok else bad).append(line(n, s, v))
    return good, bad


def _paint(area) -> np.ndarray | None:
    """The main colour of a small area, when a good part of it is painted. White, light grey and black text do not count."""
    px = np.asarray(area.convert("RGB")).reshape(-1, 3).astype(int)
    px = px[(px.min(axis=1) < 225) & (px.max(axis=1) > 60)] if len(px) else px
    if len(px) < 0.25 * area.width * area.height or not len(px):
        return None
    return np.median(px, axis=0)


def _swatch(img, b: list[float]) -> np.ndarray | None:
    """The colour of the small square or line printed just before a name in the legend."""
    x, y0, y1 = int(b[0] * img.width), int(b[1] * img.height), int(b[3] * img.height)
    h = max(y1 - y0, 6)
    for step in range(2, 3 * h, 3):
        if x - step - 4 < 0:
            return None
        c = _paint(img.crop((x - step - 4, (y0 + y1) // 2 - 1, x - step, (y0 + y1) // 2 + 2)))
        if c is not None:
            return c
    return None


def _mark_colour(img, b: list[float], axis: int) -> np.ndarray | None:
    """The colour of the bar or point a value is printed on, just above, or just beside."""
    x0, y0, x1, y1 = int(b[0] * img.width), int(b[1] * img.height), int(b[2] * img.width), int(b[3] * img.height)
    h, xm, ym = max(y1 - y0, 6), (x0 + x1) // 2, (y0 + y1) // 2
    inside = _paint(img.crop((x0, y0, x1, y1)))
    corners = [_paint(img.crop((x, y, x + 3, y + 3))) for x in (x0, x1 - 3) for y in (y0, y1 - 3)]
    if inside is not None and all(c is not None for c in corners):
        return inside
    near = lambda step: _paint(img.crop((xm - 2, y1 + step, xm + 3, y1 + step + 4)) if axis == 0 else img.crop((x0 - step - 4, ym - 2, x0 - step, ym + 3)))
    for step in range(1, int(1.5 * h)):
        c = near(step)
        if c is not None:
            return c if (deeper := near(step + 5)) is None else deeper  # the edge itself is a mix of two colours
    return None


def _dense(text: str) -> bool:
    toks = [t for t in text.split() if t not in ("$", "%", "—")]
    nums = [t for t in toks if parse_cell(t)]
    return len(nums) >= 8 and len(nums) / len(toks) > 0.3


def recover_tables(out: dict, words: list) -> None:
    """The layout model sometimes reads a borderless table as prose. Rebuild it from word positions, and always report it."""
    regs, i = out["regions"], 0
    while i < len(regs):
        if regs[i]["kind"] not in ("text", "heading") or not _dense(regs[i]["text"]):
            i += 1
            continue
        a = b = i
        while b + 1 < len(regs) and regs[b + 1]["kind"] in ("text", "heading") and _dense(regs[b + 1]["text"]):
            b += 1
        if a and regs[a - 1]["kind"] in ("text", "heading") and len(regs[a - 1]["text"]) < 120 and sum(map(is_year_cell, regs[a - 1]["text"].split())) >= 2:
            a -= 1  # the heading row was split off
        bb = [min(r["bbox"][0] for r in regs[a:b + 1]), min(r["bbox"][1] for r in regs[a:b + 1]), max(r["bbox"][2] for r in regs[a:b + 1]), max(r["bbox"][3] for r in regs[a:b + 1])]
        grid = grid_from_words([x for x in words if bb[0] - 0.01 <= x[1] and x[3] <= bb[2] + 0.01 and bb[1] - 0.004 <= (x[2] + x[4]) / 2 <= bb[3] + 0.004])
        if not grid:
            out["issues"].append({"type": "TABLE_MISSED", "message": "This area looks like a table but could not be read as one. Its text is searchable, but its numbers are not in the facts table.", "bbox": bb})
            i = b + 1
            continue
        context = [r["text"] for r in regs[:a] if r["kind"] in ("text", "heading")]
        out["fragments"].append({"seq": regs[a]["seq"], "bbox": bb, "context": "\n".join(context[-3:])[-700:], "grid": grid})
        out["issues"].append({"type": "TABLE_RECOVERED", "severity": "info", "message": "The layout model missed this table. It was rebuilt from word positions.", "bbox": bb})
        regs[a:b + 1] = [{"seq": regs[a]["seq"], "kind": "table", "bbox": bb, "text": ""}]
        i = a + 1
    out["fragments"].sort(key=lambda f: f["seq"])


def grid_from_words(words: list) -> list | None:
    """Rows from vertical position, columns from the right edges that numbers share."""
    lines: list[list] = []
    for x in sorted(words, key=lambda x: (x[2] + x[4]) / 2):
        mid = (x[2] + x[4]) / 2
        if lines and mid - lines[-1][0] < (x[4] - x[2]) * 0.6:
            lines[-1][1].append(x)
        else:
            lines.append([mid, [x]])
    rows_ = [sorted(l[1], key=lambda x: x[1]) for l in lines]
    edges: list[list[float]] = []
    for e in sorted(x[3] for r in rows_ for x in r if parse_cell(x[0])):
        if edges and e - edges[-1][-1] < 0.012:
            edges[-1].append(e)
        else:
            edges.append([e])
    numeric = [r for r in rows_ if any(parse_cell(x[0]) for x in r)]
    cols = [sum(c) / len(c) for c in edges if len(c) >= max(3, 0.6 * len(numeric))]
    if not cols or len(numeric) < 4:
        return None
    grid = []
    for r in rows_:
        cells: list[list] = [[] for _ in range(len(cols) + 1)]
        for k, x in enumerate(r):
            j = next((n + 1 for n, c in enumerate(cols) if abs(x[3] - c) < 0.02), 0) if parse_cell(x[0]) else 0
            if x[0] in ("$", "(", "%") and k:
                after = next((n + 1 for n, c in enumerate(cols) if x[1] < c), len(cols))
                j = max(after - 1, 1) if x[0] == "%" else after
            if not j and parse_cell(x[0]) and x[1] > min(cols) - 0.05:
                return None  # a number that fits no column: do not guess
            cells[j].append(x)
        grid.append([{"t": " ".join(x[0] for x in c), "h": False, "b": [min(x[1] for x in c), min(x[2] for x in c), max(x[3] for x in c), max(x[4] for x in c)] if c else None}
                     for c in cells])
    return grid


def _cross_check(grid: list, bb: list[float], words: list, issues: list, scan: bool = False) -> None:
    """Compare table numbers with a second reader. Numbers missing from the grid, or invented by it, are reported.
    On a scan small numbers are also counted, because "4" is easily lost and is still found inside "14"."""
    inside = [x for x in words if bb[0] - 0.01 <= (x[1] + x[3]) / 2 <= bb[2] + 0.01 and bb[1] - 0.005 <= (x[2] + x[4]) / 2 <= bb[3] + 0.005]
    truth = {d for x in inside for d in digits(x[0])}
    ours = {d for r in grid for c in r for d in digits(c["t"])}
    glued = "".join(c["t"] for r in grid for c in r).replace(" ", "")  # one reader may split a number that the other keeps whole
    lost = sorted(d for d in truth - ours if d not in glued)
    if scan:
        seen = Counter(d for x in inside for d in digits(x[0]) if len(d) < 3)
        have = Counter(d for r in grid for j, c in enumerate(r) if not j or c["b"] != r[j - 1]["b"] for d in digits(c["t"]))
        longer = Counter(d for x in inside for d in digits(x[0]) if len(d) >= 3)
        lost = sorted({*lost, *(d for d in seen if seen[d] > have[d]), *(d for d in longer if longer[d] > glued.count(d))})
        alone = Counter(digits(x[0])[0] for x in inside if re.fullmatch(r"\W*\d[\d,.]*\W*", x[0]))
        cells = Counter(d for r in grid for c in r for d in digits(c["t"]) if parse_cell(c["t"]))
        if joined := sorted(d for d in alone if alone[d] > cells[d] and d not in lost):
            issues.append({"type": "NUMBER_MISMATCH", "message": f"{len(joined)} number(s) printed on their own were read together with other text: {', '.join(joined[:6])}", "bbox": bb})
        columns = [[c["t"] for c in col if c["t"]] for col in list(zip(*grid))[1:]]
        odd = [t for col in columns if sum(bool(parse_cell(t)) for t in col) > 0.5 * len(col) for t in col if len(t) < 3 and re.fullmatch(r"(?!n[ads]$)[^\W\d_]+", t, re.I)]  # NA, ND and NS are real entries
        if odd:
            issues.append({"type": "NUMBER_MISMATCH", "message": f"{len(odd)} cell(s) in columns of numbers were read as letters: {', '.join(odd[:6])}", "bbox": bb})
    invented = sorted({d for r in grid for c in r if parse_cell(c["t"]) and not is_year_cell(c["t"]) for d in digits(c["t"])} - {d for x in words for d in digits(x[0])})
    page = "".join(x[0] for x in words)
    invented = [d for d in invented if d not in page]
    if lost:
        issues.append({"type": "NUMBER_MISMATCH", "message": f"{len(lost)} number(s) printed in this table were not captured: {', '.join(lost[:6])}", "bbox": bb})
    if invented:
        issues.append({"type": "NUMBER_MISMATCH", "severity": "error", "message": f"{len(invented)} extracted number(s) do not match the page: {', '.join(invented[:6])}", "bbox": bb})
