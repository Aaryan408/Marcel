"""Rules used while reading a page. The layout and text recognition models are not needed here."""
import io

import pypdfium2 as pdfium
import pytest

from app import extract
from app.numbers import unread_numbers


def words(lines):
    """[(y, [(text, left, right)])] as the reader returns them."""
    return [(t, a, y, b, y + 0.01) for y, line in lines for t, a, b in line]


def cell(t, box=None, h=False):
    return {"t": t, "b": box, "h": h}


HEAD = [cell("In millions", [0.05, 0.1, 0.2, 0.11], True), cell("2021", [0.7, 0.1, 0.74, 0.11], True), cell("2020", [0.85, 0.1, 0.89, 0.11], True)]
WORDS = words([(0.10, [("In", 0.05, 0.07), ("millions", 0.08, 0.2), ("2021", 0.7, 0.74), ("2020", 0.85, 0.89)]),
               (0.12, [("Cash", 0.05, 0.1), ("$", 0.65, 0.66), ("100", 0.71, 0.74), ("90", 0.87, 0.89)]),
               (0.14, [("Long-term", 0.05, 0.12), ("debt", 0.13, 0.16), ("13,932", 0.69, 0.74), ("14,817", 0.84, 0.89)]),
               (0.16, [("Deferred", 0.05, 0.12), ("revenue", 0.13, 0.18), ("481", 0.71, 0.74), ("535", 0.86, 0.89)])])
MERGED = [HEAD, [cell("Cash", [0.05, 0.12, 0.1, 0.13]), cell("$ 100", [0.65, 0.12, 0.74, 0.13]), cell("90", [0.87, 0.12, 0.89, 0.13])],
          [cell("Long-term debt", [0.05, 0.14, 0.16, 0.15]), cell("13,932 481", [0.69, 0.14, 0.74, 0.17]), cell("14,817", [0.84, 0.14, 0.89, 0.15])],
          [cell("Deferred revenue", [0.05, 0.16, 0.18, 0.17]), cell(""), cell("535", [0.86, 0.16, 0.89, 0.17])]]
BOX = [0.05, 0.09, 0.9, 0.18]


def test_two_rows_read_as_one_are_separated():
    issues = []
    grid = extract.separate_rows(MERGED, BOX, WORDS, issues)
    assert [[c["t"] for c in r] for r in grid[1:]] == [["Cash", "$ 100", "90"], ["Long-term debt", "13,932", "14,817"], ["Deferred revenue", "481", "535"]]
    assert grid[3][1]["b"] == [0.71, 0.16, 0.74, 0.17] and issues[0]["type"] == "TABLE_ROWS_SEPARATED"


def test_a_table_is_left_alone_when_a_number_has_no_clear_place():
    for extra in [("77", 0.78, 0.80), ("note", 0.78, 0.82)]:
        issues = []
        assert extract.separate_rows(MERGED, BOX, WORDS + words([(0.14, [extra])]), issues) is MERGED and not issues
    clean = [HEAD, MERGED[1]]
    assert extract.separate_rows(clean, BOX, WORDS, []) is clean


@pytest.mark.parametrize("text, why", [("13,932 481", "several"), ("(922) (27,577)", "several"), ("0 0", "several"), ("$ 0.51-0.56", "range"),
                                       ("$ 1,234", None), ("2021 2020", None), ("Level 1", None), ("", None), ("(1,234)", None)])
def test_cells_that_are_not_one_value(text, why):
    assert unread_numbers(text) == why


def test_figure_numbers_need_a_second_reader(tmp_path, monkeypatch):
    p = pdfium.PdfDocument.new()
    p.new_page(300, 300)
    p.save(tmp_path / "a.pdf")
    monkeypatch.setattr(extract, "read_image", lambda img: [("310 455", [0, 0, 90, 90], 0.99), ("2020 2021", [0, 0, 90, 90], 0.99), ("999", [0, 0, 90, 90], 0.2)])
    _, printed = extract.printed_in(str(tmp_path / "a.pdf"), 1, [0, 0, 1, 1])
    assert printed == [("310 455", [0, 0, 0.1, 0.1]), ("2020 2021", [0, 0, 0.1, 0.1])]  # the uncertain reading is not used
    text, agreed, wrong = extract.confirmed_text(printed, "Units shipped. It was 310 in 2020. It rose to 999 in 2021.\n310 455 999 2020 2021")
    assert text == "Units shipped.\nIt was 310 in 2020.\n310 455 2020 2021" and agreed == 4 and wrong == ["999"]


def test_a_chart_value_belongs_to_the_nearest_category():
    at = lambda t, x, y: (t, [x - 0.03, y - 0.01, x + 0.03, y + 0.01])
    bars = [at("2020", 0.2, 0.9), at("2021", 0.5, 0.9), at("2022", 0.8, 0.9), at("310", 0.2, 0.6), at("455", 0.51, 0.4), at("$520", 0.8, 0.3)]
    values = lambda *p: [{"label": l, "value": v} for l, v in p]
    right = values(("2020", "310"), ("2021", "455"), ("2022", "520"))
    assert extract.confirmed_pairs(bars, right) == (["2020: 310", "2021: 455", "2022: 520"], [])
    assert extract.confirmed_pairs([(t, [b[1], b[0], b[3], b[2]]) for t, b in bars], right)[1] == []  # bars that run sideways
    assert extract.confirmed_pairs(bars, values(("2020", "455"), ("2021", "310"), ("2022", "520"))) == (["2022: 520"], ["2020: 455", "2021: 310"])
    assert extract.confirmed_pairs(bars, values(("2020", "310"), ("2021", "999"))) == (["2020: 310"], ["2021: 999"])  # not printed
    assert extract.confirmed_pairs(bars, values(("2020", "310"), ("2020", "311"), ("2021", "455")))[0] == ["2021: 455"]  # two series: which is which is not proven
    assert extract.confirmed_pairs(bars, values(("Austria", "310"), ("2021", "455")))[0] == []  # a category that was not found
    assert extract.confirmed_pairs(bars, []) == ([], [])


def test_values_of_several_rows_in_one_cell_are_read_at_the_height_of_each_row(monkeypatch):
    p, b = pdfium.PdfDocument.new(), io.BytesIO()
    p.new_page(300, 300)
    p.save(b)
    name = lambda t, y: cell(t, [0.1, y, 0.3, y + 0.05])
    grid = [[cell("Study", [0.1, 0, 0.3, 0.05], True), cell("No.", [0.5, 0, 0.6, 0.05], True), cell("Sum", [0.7, 0, 0.8, 0.05], True)],
            [name("A", 0.1), cell(""), cell("248 329", [0.7, 0.1, 0.8, 0.15])], [name("B", 0.2), cell("5620", [0.5, 0.1, 0.6, 0.35]), cell("7", [0.7, 0.2, 0.8, 0.25])], [name("C", 0.3), cell(""), cell("9", [0.7, 0.3, 0.8, 0.35])]]
    printed = {(5, 1): "55", (5, 2): "6", (5, 3): "20", (7, 1): "248", (7, 2): "7", (7, 3): "9"}
    monkeypatch.setattr(extract, "_read_cell", lambda img, b: (printed[round(b[0] * 10), round(b[1] * 10)], 0.99))
    extract.reread_cells(grid, [0, 0, 1, 1], b.getvalue(), [], issues := [])
    assert [[c["t"] for c in r[1:]] for r in grid[1:]] == [["55", "248 329"], ["6", "7"], ["20", "9"]]  # two values on one line may be one number, so they stay
    assert [i["type"] for i in issues] == ["CELLS_REREAD"]


@pytest.mark.parametrize("dpi", [72, 200])
def test_the_resolution_of_a_scan_is_measured(dpi):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (int(8.5 * dpi), 11 * dpi), "white").save(b, "PDF", resolution=dpi)
    assert extract._scan_dpi(b.getvalue()) == dpi


def test_a_column_without_places_is_left_alone():
    p, b = pdfium.PdfDocument.new(), io.BytesIO()
    p.new_page(300, 300)
    p.save(b)
    grid = [[cell("Group", [0.1, 0, 0.3, 0.05], True), cell("Mean", None, True)], [cell("A", [0.1, 0.1, 0.3, 0.15]), cell("12")], [cell("B", [0.1, 0.2, 0.3, 0.25]), cell("")]]
    extract.reread_cells(grid, [0, 0, 1, 1], b.getvalue(), [], issues := [])
    assert [r[1]["t"] for r in grid[1:]] == ["12", ""] and not issues


def test_a_chart_with_several_series_needs_the_colour_of_the_legend():
    from PIL import Image
    img, blue, red = Image.new("RGB", (400, 400), "white"), (20, 60, 160), (210, 60, 40)
    box = lambda x, y: [x / 400, y / 400, (x + 30) / 400, (y + 12) / 400]
    img.paste(blue, (20, 12, 30, 22)), img.paste(red, (120, 12, 130, 22))
    printed = [("2021", box(36, 11)), ("2022", box(136, 11)), ("Norway", box(100, 380)), ("Sweden", box(280, 380))]
    for value, x, y, colour in (("310", 80, 200, blue), ("455", 120, 120, red), ("520", 260, 90, blue), ("610", 300, 60, red)):
        printed.append((value, box(x, y)))
        img.paste(colour, (x, y + 15, x + 30, 370))
    says = lambda *r: [{"label": a, "series": b, "value": c} for a, b, c in r]
    right = says(("Norway", "2021", "310"), ("Norway", "2022", "455"), ("Sweden", "2021", "520"), ("Sweden", "2022", "610"))
    assert extract.confirmed_pairs(printed, right, img) == (["Norway, 2021: 310", "Norway, 2022: 455", "Sweden, 2021: 520", "Sweden, 2022: 610"], [])
    swapped = says(("Norway", "2022", "310"), ("Norway", "2021", "455"), ("Sweden", "2021", "610"), ("Sweden", "2022", "520"))
    assert extract.confirmed_pairs(printed, swapped, img)[0] == []
    assert extract.confirmed_pairs(printed, right, Image.new("RGB", (400, 400), "white"))[0] == []  # no colours, so no proof


@pytest.mark.parametrize("old, reading, second, new, reported", [
    ("", ("6", 0.99), "6", "6", False), ("", ("6", 0.6), "", "", False), ("", ("6", 0.9), "", "", True), ("II", ("11", 0.99), "", "11", False),
    ("41.5", ("47.5", 0.99), "47.5", "47.5", False), ("41.5", ("47.5", 0.99), "41.5", "41.5", False), ("25", ("2.5", 0.7), "25", "2.5", False), ("25", ("25", 0.99), "25", "25", True)])
def test_a_cell_on_a_scan_changes_only_when_two_readings_agree(old, reading, second, new, reported, monkeypatch):
    p, b = pdfium.PdfDocument.new(), io.BytesIO()
    p.new_page(300, 300)
    p.save(b)
    at = lambda n: [0.5, n / 10, 0.6, n / 10 + 0.05]
    values = ["1.5", "2.5", "3.5", "4.5", "5.5", "6.5"]
    grid = [[cell("Group", [0.1, 0, 0.2, 0.05], True), cell("Mean", at(0), True)]] + [[cell("row", [0.1, i / 10, 0.2, i / 10 + 0.05]), cell(v, at(i))] for i, v in enumerate(values, 1)]
    grid.append([cell("last", [0.1, 0.8, 0.2, 0.85]), cell(old, at(8) if old else None)])
    monkeypatch.setattr(extract, "_read_cell", lambda img, b: reading if b[1] > 0.75 else (values[round(b[1] * 10) - 1], 0.99))
    issues = []
    extract.reread_cells(grid, [0, 0, 1, 1], b.getvalue(), [(second, 0.5, 0.81, 0.6, 0.84)] if second else [], issues)
    assert grid[-1][1]["t"] == new and [c[1]["t"] for c in grid[1:-1]] == values
    assert ("NUMBER_MISMATCH" in [i["type"] for i in issues]) == reported and ("CELLS_REREAD" in [i["type"] for i in issues]) == (new != old)


@pytest.mark.parametrize("turned", [0, 1, 2, 3])
def test_a_scan_is_turned_upright(turned, monkeypatch):
    """The reader is replaced: it reads text well only when the picture is upright, which a dark top edge marks."""
    from PIL import Image
    img = Image.new("L", (612, 792), 255)
    img.paste(0, (0, 0, 612, 80))
    b = io.BytesIO()
    img.rotate(-90 * turned, expand=True).convert("RGB").save(b, "PDF", resolution=72)

    def reader(img):
        g = img.convert("L")
        w, h = g.size
        side = [g.getpixel(p) < 128 for p in ((w // 2, 5), (w - 5, h // 2), (w // 2, h - 5), (5, h // 2))].index(True)
        long, tall = [0, 0, 300, 10], [0, 0, 10, 300]
        return [("some printed words", long if side in (0, 2) else tall, 0.99 if side == 0 else 0.4)] * 10
    monkeypatch.setattr(extract, "read_image", reader)
    assert (extract.scan_turn(b.getvalue()) + turned) % 4 == 0


def test_doubtful_numbers_on_a_scan_are_reported():
    grid = [[cell("Group"), cell("Before", [0.4, 0, 0.6, 1]), cell("After", [0.7, 0, 0.9, 1])]] + [[cell(n), cell(a, [0.4, 0, 0.6, 1]), cell(b, [0.7, 0, 0.9, 1])] for n, a, b in (("A", "14", "12"), ("B", "II", "31"), ("C", "18", ""), ("D", "25", "27"), ("E", "33", "NA"), ("F", "35", "36"))]
    second = [(t, 0.5, 0.5, 0.5, 0.5) for t in ("14", "12", "31", "18", "25", "27", "33", "35", "36", "4")]
    found = lambda scan: (issues := [], extract._cross_check(grid, [0, 0, 1, 1], second, issues, scan))[0]
    assert found(False) == []  # "4" is inside "14"
    assert [i["message"] for i in found(True)] == ["1 cell(s) in columns of numbers were read as letters: II", "1 number(s) printed in this table were not captured: 4"]


def test_models_on_disk_are_loaded_without_the_network():
    from huggingface_hub import constants
    from app.embed import from_disk_first
    seen = []

    def load(on_disk):
        seen.append(constants.is_offline_mode())
        if constants.is_offline_mode() and not on_disk:
            raise OSError("not downloaded")
        return "model"
    before = constants.HF_HUB_OFFLINE
    assert from_disk_first(lambda: load(True)) == from_disk_first(lambda: load(False)) == "model"
    assert seen == [True, True, False] and constants.HF_HUB_OFFLINE == before


@pytest.mark.parametrize("text,cover,ocr", [("Case 1:22-cv-01234 Document 56-7 Filed 03/04/2022 Page 8 of 90 of the public record", 1.0, True),
                                            ("Annual report 2022. This page has a small picture and a normal line of printed text on it.", 0.2, False)])
def test_a_scan_with_a_printed_stamp_is_still_read_as_a_scan(text, cover, ocr, monkeypatch, tmp_path):
    import ctypes
    from PIL import Image, ImageDraw
    pdf = pdfium.PdfDocument.new()
    page = pdf.new_page(600, 800)
    picture = Image.new("L", (600, 800), "white")
    ImageDraw.Draw(picture).rectangle((50, 100, 550, 500), fill="black")
    obj = pdfium.PdfImage.new(pdf)
    obj.set_bitmap(pdfium.PdfBitmap.from_pil(picture))
    obj.set_matrix(pdfium.PdfMatrix().scale(600 * cover, 800 * cover))
    page.insert_obj(obj)
    raw = pdfium.raw
    stamp = raw.FPDFPageObj_NewTextObj(pdf, b"Helvetica", 9)
    data = (text + chr(0)).encode("utf-16-le")
    raw.FPDFText_SetText(stamp, ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_ushort)))
    raw.FPDFPageObj_Transform(stamp, 1, 0, 0, 1, 40, 780)
    raw.FPDFPage_InsertObject(page, stamp)
    page.gen_content()
    pdf.save(tmp_path / "s.pdf")

    class Stop(Exception):
        pass

    def converter(with_ocr):
        raise Stop(with_ocr)
    monkeypatch.setattr(extract, "_converter", converter)
    monkeypatch.setattr(extract, "scan_turn", lambda data: 0)
    with pytest.raises(Stop) as e:
        extract.extract_page(str(tmp_path / "s.pdf"), 1)
    assert e.value.args == (ocr,)
