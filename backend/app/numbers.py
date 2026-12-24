"""Reading numbers, units, scales and years. Exact decimals only."""
import re
from decimal import Decimal

SCALES = {"thousand": Decimal(10**3), "million": Decimal(10**6), "billion": Decimal(10**9), "trillion": Decimal(10**12)}
YEAR = re.compile(r"\b(?:FY\s?)?((?:19|20)\d{2})\b", re.I)
_CELL = re.compile(r"^[^\d(\-–—]*(\(|-|–|—)?\s*[$€£]?\s*(\d{1,3}(?:,\d{2,3})*,\d{3}(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)\s*\)?\s*(%|pts?|x)?\s*\)?\s*[$€£%]?\s*(?:\(\d\))?$")


def parse_cell(text: str) -> tuple[Decimal, str] | None:
    """'$ (1,234)' -> (-1234, 'money'), '12 %' -> (12, 'percent'). None when the cell is not a single number."""
    t = text.replace("\u00a0", " ").replace("\u2212", "-").strip()
    t = re.sub(r"^S\s?(?=\(?\d)", "$ ", t)  # OCR often reads the dollar sign as S
    t = re.sub(r"(?<=[\d)%])\s?\([a-z]\)$", "", t)  # footnote mark: 5,556(a)
    if not t or len(re.findall(r"\d[\d,.]*", re.sub(r"\(\d\)$", "", t))) != 1 or re.search(r"[A-Za-z]{2,}", re.sub(r"pts?$", "", t)):
        return None
    m = _CELL.match(t)
    if not m:
        return None
    v = Decimal(m[2].replace(",", ""))
    if m[1]:
        v = -v
    return v, "percent" if "%" in t else "money" if re.search(r"[$€£]", t) else "number"


def unread_numbers(text: str) -> str | None:
    """Why a cell with amounts is not one value: 'several' (two amounts in one cell), 'range' (0.51-0.56) or 'other'. None for other cells."""
    if not re.search(r"\d,\d{3}|[$€£]\s*\d|^\(?\d[\d,.]*\)?\s+\(?\d[\d,.]*\)?$", text) or len(text) >= 40 or parse_cell(text) or re.search(r"[A-Za-z]{3}", text) or all(map(is_year_cell, text.split())):
        return None
    if re.fullmatch(r"\s*[$€£]?\s*\d[\d,.]*\s*[-–—]\s*[$€£]?\s*\d[\d,.]*\s*%?\s*", text):
        return "range"
    return "several" if re.fullmatch(r"\s*(?:[$€£]?\s*\(?\d[\d,.]*\)?\s*){2,}", text) else "other"


def year_of(text: str) -> int | None:
    ys = YEAR.findall(text)
    return int(ys[-1]) if ys and len(set(ys)) == 1 else None


def is_year_cell(text: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:FY\s?)?(?:19|20)\d{2}\s*(?:\(\w\))?\s*", text))


def scale_of(text: str) -> tuple[Decimal, str] | None:
    """The scale a table declares, e.g. '(In millions, except per share amounts)'."""
    m = re.search(r"\(?[^().]*?\bin\s+(?:U\.?S\.?\s+)?(?:dollars\s+)?(thousand|million|billion)s?\b[^()]*\)?", text, re.I)
    return (SCALES[m[1].lower()], m[0].strip()[:200]) if m else None


def _share_scale(note: str, scale: Decimal) -> Decimal:
    m = re.search(r"shares[^.;)]*?in (thousand|million|billion)s?", note, re.I)
    return SCALES[m[1].lower()] if m else scale


def cell_scale(label: str, unit: str, scale: Decimal, note: str, col: str = "") -> tuple[str, Decimal]:
    """Per-share, percent and share-count cells do not follow the table's money scale. The column heading is asked first, then the row."""
    if unit == "percent":
        return "percent", Decimal(1)
    head = re.sub(r"\([^)]*\)", " ", col).lower()
    own = scale_of(col)
    if re.search(r"\bper (?:class \w+ |ordinary |common )*(?:share|rsu|unit)\b|grant[- ]*date fair value", head):
        return "per_share", Decimal(1)
    if re.search(r"dollar value|\bamount\b", head):
        return "money", own[0] if own else scale
    if unit != "money":
        if re.search(r"\b(?:number|no\.) of (?:\w+ )*(?:shares|rsus|options|units)\b|(?:^|units )shares\s*$", head):
            return "shares", own[0] if own and "share" not in own[1].lower() else _share_scale(note, scale)
        if re.search(r"%|\bpercent", head):
            return "percent", Decimal(1)
        if re.search(r"in years", col, re.I) or re.search(r"useful life", head):
            return "count", Decimal(1)
    low = label.lower()
    counts = re.search(r"common stock equivalents|dilutive effect|shares used|shares outstanding|weighted[- ]average (?:\w+ )?shares|number of shares", low)
    if not counts and re.search(r"per[ -](?:\w+ )?share|per[ -]unit|\beps\b", low):
        return "per_share", Decimal(1)
    if re.search(r"\bpercent|\bas a % of|percentage|\brate\b", low):
        return "percent", Decimal(1)
    if re.search(r"\bemployees|headcount", low):
        return "count", Decimal(1)
    if (counts or re.search(r"\bshares?\b", low)) and unit != "money":
        return "shares", _share_scale(note, scale)
    return "money", scale


_NUM = re.compile(r"(?<![\w.,])(\(|-|−)?\s?[$€£]?\s?(\d{1,3}(?:,\d{2,3})*,\d{3}(?:\.\d+)?|\d+(?:\.\d+)?)\s?(\))?\s*(%|percent\b|trillion\b|billion\b|million\b|thousand\b|bn\b|[MB]\b)?", re.I)
_WORD = {"m": "million", "b": "billion", "bn": "billion"}


def find_numbers(text: str) -> list[dict]:
    """Every number in prose as {raw, value, scaled, percent, places}. 'scaled' includes words such as 'million'."""
    out = []
    for m in _NUM.finditer(text):
        suffix = (m[4] or "").lower()
        suffix = _WORD.get(suffix, suffix)
        v = Decimal(m[2].replace(",", ""))
        places = len(m[2].split(".")[1]) if "." in m[2] else 0
        out.append({"raw": m[0].strip(), "digits": m[2], "value": v, "percent": suffix in ("%", "percent"), "suffix": suffix if suffix in SCALES else "",
                    "scaled": v * SCALES.get(suffix, Decimal(1)), "step": SCALES.get(suffix, Decimal(1)) / (10**places), "pos": m.start()})
    return out


def human(value: Decimal, unit: str) -> str:
    """How a fact is written for people: 26251000000 money -> '$26,251 million'."""
    sign, v = ("-" if value < 0 else ""), abs(value)
    f = lambda d: f"{d.normalize():,f}" if d != d.to_integral() else f"{int(d):,}"
    if unit == "percent":
        return f"{sign}{f(v)}%"
    if unit == "per_share":
        return f"{sign}${v:,.2f}"
    cur = "$" if unit == "money" else ""
    if v >= 10**6:
        return f"{sign}{cur}{f(v / 10**6)} million"
    return f"{sign}{cur}{f(v)}"
