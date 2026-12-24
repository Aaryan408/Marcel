from decimal import Decimal as D

import pytest

from app.numbers import cell_scale, find_numbers, human, is_year_cell, parse_cell, scale_of, year_of
from app.pipeline import metric_of, split_header


@pytest.mark.parametrize("text,want", [
    ("$ 26,251", (D(26251), "money")), ("(1,234)", (D(-1234), "number")), ("$ (3,099)", (D(-3099), "money")), ("$ 72,732 $", (D(72732), "money")),
    ("12 %", (D(12), "percent")), ("(5)%", (D(-5), "percent")), ("9.70", (D("9.70"), "number")), ("—", None), ("", None), ("Item 8", None), ("2022 2021", None)])
def test_parse_cell(text, want):
    assert parse_cell(text) == want


def test_scale():
    assert scale_of("(In millions, except per share amounts)")[0] == 10**6
    assert scale_of("as follows (dollars in millions):")[0] == 10**6
    assert scale_of("Year ended June 30") is None
    # The first scale is the table's; the second only covers share counts.
    v, note = scale_of("(In millions, except number of shares, which are reflected in thousands, and per-share amounts)")
    assert v == 10**6 and cell_scale("Diluted", "number", v, note)[1] == 10**6 and "thousands" in note


def test_rows_that_ignore_table_scale():
    m = D(10**6)
    assert cell_scale("Diluted earnings per share", "money", m, "") == ("per_share", 1)
    assert cell_scale("Research and development", "number", m, "") == ("money", m)
    assert cell_scale("Gross margin percentage", "number", m, "") == ("percent", 1)
    assert cell_scale("Diluted shares", "number", m, "except number of shares, which are reflected in thousands") == ("shares", 1000)


def test_share_counts_are_not_per_share_amounts():
    note = "In millions, except number of shares, which are reflected in thousands"
    assert cell_scale("Shares used in computing earnings per share: Basic", "number", D(10**6), note) == ("shares", 1000)
    assert cell_scale("Earnings per share: Basic", "money", D(10**6), note) == ("per_share", 1)


def test_years():
    assert year_of("Year Ended June 30, 2022") == 2022
    assert year_of("2022 vs 2021") is None
    assert is_year_cell("2022") and not is_year_cell("2,022")


def test_find_numbers():
    n = find_numbers("rose 20% to $26.3 billion from 21,914")
    assert [(x["percent"], x["scaled"]) for x in n] == [(True, D(20)), (False, D(26300000000)), (False, D(21914))]


def test_human():
    assert human(D(26251000000), "money") == "$26,251 million"
    assert human(D(-3099000000), "money") == "-$3,099 million"
    assert human(D("6.11"), "per_share") == "$6.11"


def test_metric_names_are_strict():
    assert metric_of("Research and development") == "research_and_development"
    assert metric_of("Capitalized research and development") is None


def test_column_heading_decides_the_unit():
    m = D(10**6)
    assert cell_scale("Open market", "money", m, "", "Average Price Paid Per Share") == ("per_share", 1)
    assert cell_scale("October 1 - 31", "money", D(1000), "", "Average Price Paid per Class A Share (2)") == ("per_share", 1)
    assert cell_scale("RSUs vested", "number", D(1000), "", "Number of RSUs (in thousands)") == ("shares", 1000)
    assert cell_scale("Total", "money", D(1000), "", "Approximate Dollar Value of Shares that May Yet Be Purchased (in millions)") == ("money", m)
    assert cell_scale("Net income", "number", m, "", "(In millions, except earnings per share) 2021") == ("money", m)
    assert cell_scale("Patents", "number", m, "", "Weighted-Average Useful Life (in years)") == ("count", 1)


def test_scan_damage_is_repaired():
    from app.pipeline import col_labels, header_scale, unglue
    c = lambda *ts: [{"t": t, "b": None, "h": True} for t in ts]
    g = unglue([c("", "(In millions)", "(In millions)"), c("June 30, Land", "2022 $ 4,734", "2021 $ 3,660"), c("Buildings", "55,014", "43,928")])
    assert [[x["t"] for x in r] for r in g[1:3]] == [["June 30,", "2022", "2021"], ["Land", "$ 4,734", "$ 3,660"]]
    assert split_header(g) == 2
    cut = [c("millions, except lease term and discount rate)", "(In", "(In"), c("June 30,", "2022", "2021")]
    assert header_scale(cut)[0] == 10**6 and col_labels(cut, 2)[1:] == ["2022", "2021"]
    assert parse_cell("S 1,060") == (D(1060), "money")
    assert parse_cell("$ 23,577(a)") == (D(23577), "money") and parse_cell("24,26,435")[0] == D(2426435)
    assert parse_cell("0 163,401") is None  # two values in one cell are never guessed


def test_header_detection():
    c = lambda *ts: [{"t": t, "b": None, "h": False} for t in ts]
    assert split_header([c("(In millions)", "2022", "2021"), c("Revenue:", "", ""), c("Product", "$ 1", "$ 2")]) == 1
    assert split_header([c("Product", "$ 1", "$ 2"), c("Service", "3", "4")]) == 0
