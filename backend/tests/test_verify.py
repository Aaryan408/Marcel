"""Altered or misattributed citations must be rejected."""
import pytest

from app.verify import Rejected, check_calc, check_claim

CO = ["Apple Inc.", "Microsoft Corporation"]
cell = lambda y, v, raw, unit="money": {"col": str(y), "year": y, "value": str(v), "unit": unit, "raw": raw, "bbox": [0.7, 0.3, 0.8, 0.32], "text": raw}
ROW = {"id": "E1", "type": "row", "document_id": "d1", "doc": "Apple 10-K FY2022", "company": "Apple Inc.", "page": 32, "label": "Research and development", "section": "", "metric": "research_and_development",
       "title": "Operating expenses", "note": "", "table_bbox": [0, 0, 1, 1], "row_bbox": [0, 0.3, 1, 0.32], "cells": [cell(2022, 26251000000, "$ 26,251"), cell(2021, 21914000000, "$ 21,914")]}
CAP = {**ROW, "id": "E2", "label": "Capitalized research and development", "metric": None, "cells": [cell(2022, 1267000000, "1,267")]}
TXT = {"id": "E3", "type": "text", "document_id": "d1", "doc": "Apple 10-K FY2022", "company": "Apple Inc.", "page": 9, "kind": "prose", "fiscal_year": 2022, "heading": "Supply", "text": "The Company relies on single-source\noutsourcing partners in the U.S. and Asia. It had 164,000 employees.",
       "spans": [{"page": 9, "bbox": [0.1, 0.1, 0.9, 0.2], "text": "The Company relies on single-source outsourcing partners in the U.S. and Asia."}, {"page": 10, "bbox": [0.1, 0.1, 0.9, 0.2], "text": "It had 164,000 employees."}]}
EV = {"E1": ROW, "E2": CAP, "E3": TXT}
claim = lambda text, ev="E1", quote="": {"text": text, "evidence": [ev], "quote": quote}


def test_correct_value_is_cited_to_its_cell():
    c = check_claim(claim("Apple's R&D expense was $26,251 million in 2022."), EV, CO, [2022])
    assert c[0]["page"] == 32 and [m["role"] for m in c[0]["marks"]] == ["table", "row", "cell"]
    check_claim(claim("Apple's R&D expense was $26.3 billion in fiscal 2022."), EV, CO, [2022])


@pytest.mark.parametrize("text,ev", [
    ("Apple's R&D expense was $26,252 million in 2022.", "E1"),       # altered number
    ("Apple's R&D expense was $21,914 million in 2022.", "E1"),       # real number, wrong year
    ("Microsoft's R&D expense was $26,251 million in 2022.", "E1"),   # wrong company
    ("Apple's R&D expense was $26,251 billion in 2022.", "E1"),       # wrong scale
    ("Apple's R&D expense was $26,251 in 2022.", "E1"),               # scale dropped
    ("Apple's R&D expense was $1,267 million in 2022.", "E2"),        # different measure
    ("Apple's net sales were $26,251 million in 2022.", "E1"),        # wrong measure
    ("Apple's R&D expense was $26,251 million.", "E1"),               # no year
    ("R&D expense was $26,251 million in 2022.", "E1"),               # no company
    ("Apple's R&D was $26,251 million in 2022 and $21,914 million in 2021.", "E1"),
    ("Apple's R&D expense was $26,251 million in 2022.", "E9"),       # invented source
    ("Apple's R&D expense was high in 2022.", "E1")])
def test_bad_table_claims_are_rejected(text, ev):
    with pytest.raises(Rejected):
        check_claim(claim(text, ev), EV, CO, [2021, 2022])


def test_text_quotes():
    c = check_claim(claim("Apple depends on single-source partners.", "E3", "relies on single-source outsourcing partners"), EV, CO, [])
    assert c[0]["page"] == 9 and len(c[0]["marks"]) == 1
    assert check_claim(claim("Apple had 164,000 employees.", "E3", "It had 164,000 employees"), EV, CO, [])[0]["page"] == 10
    for text, q in [("Apple depends on partners.", "relies on many outsourcing partners"), ("Apple depends on partners.", ""), ("Apple had 165,000 employees.", "It had 164,000 employees")]:
        with pytest.raises(Rejected):
            check_claim(claim(text, "E3", q), EV, CO, [])


def test_the_year_of_a_claim_from_prose_is_checked_by_code():
    t = "In 2020 the board approved a plan. The plan pays $3 per share. In 2021 the company employed 154,000 people. It has offices in Asia."
    ev = {"E3": {**TXT, "text": t, "spans": [{"page": 9, "bbox": [0, 0, 1, 1], "text": t}]}}
    ask = lambda text, quote: check_claim(claim(text, "E3", quote), ev, CO, [])
    assert ask("Apple employed 154,000 people in 2021.", "In 2021 the company employed 154,000 people")  # printed in the quote
    assert ask("Apple approved a plan in 2020 that pays $3 per share.", "The plan pays $3 per share")  # the last year before the quote
    assert ask("Apple had offices in Asia in 2022.", "It has offices in Asia")  # the year of the report
    for text, quote in [("Apple employed 154,000 people in 2022.", "In 2021 the company employed 154,000 people"), ("Apple's plan paid $3 per share in 2021.", "The plan pays $3 per share"),
                        ("Apple had offices in Asia in 2019.", "It has offices in Asia")]:
        with pytest.raises(Rejected, match="does not say"):
            ask(text, quote)


def test_table_text_binds_numbers_to_row_and_year():
    t = {**TXT, "kind": "table", "heading": "Net sales (in millions)", "text": "iPhone | 2022: $ 205,489 | 2021: $ 191,973\nMac | 2022: $ 40,177 | 2021: $ 35,190",
         "spans": [{"page": 48, "bbox": [0, 0, 1, .1], "text": "iPhone | 2022: $ 205,489 | 2021: $ 191,973"}, {"page": 48, "bbox": [0, .1, 1, .2], "text": "Mac | 2022: $ 40,177 | 2021: $ 35,190"}]}
    q = "iPhone | 2022: $ 205,489 | 2021: $ 191,973"
    check_claim(claim("Apple's iPhone sales were $205,489 million in 2022.", "E3", q), {"E3": t}, CO, [])
    for bad in ("Apple's iPhone sales were $191,973 million in 2022.", "Apple's iPhone sales were $40,177 million in 2022.", "Apple's iPhone sales were $205,489 million in 2022 and $191,973 million in 2021."):
        with pytest.raises(Rejected):
            check_claim(claim(bad, "E3", q), {"E3": t}, CO, [])


def test_calculations_are_done_by_code():
    calc = lambda text, op="pct_change", cols=("2021", "2022"): check_calc({"text": text, "op": op, "args": [{"evidence": "E1", "column": c} for c in cols]}, EV, CO)
    text, cites = calc("Apple's R&D rose by {result} from 2021 to 2022.")
    assert "19.8%" in text and len([m for m in cites[0]["marks"] if m["role"] == "cell"]) == 2
    assert "$4,337 million" in calc("Apple's R&D was {result} higher in 2022 than in 2021.", "difference")[0]
    assert calc("Apple's R&D rose by ${result} million from 2021 to 2022, an increase.", "difference")[0] == "Apple's R&D rose by $4,337 million from 2021 to 2022, an increase."
    assert calc("Apple's R&D rose {result}% from 2021 to 2022.")[0] == "Apple's R&D rose 19.8% from 2021 to 2022."
    assert "19.8%" in calc("Apple's R&D rose by {result} from 2021 to 2022.", cols=("[2021]", "FY 2022"))[0]
    margin = {**ROW, "id": "E5", "label": "Services", "section": "Gross margin:", "metric": None}
    with pytest.raises(Rejected):  # the right row name under the wrong heading
        check_calc({"text": "Apple's Services net sales rose by {result} from 2021 to 2022.", "op": "pct_change", "args": [{"evidence": "E5", "column": "2021"}, {"evidence": "E5", "column": "2022"}]}, {"E5": margin}, CO)
    for bad in ("Apple's R&D rose by {result} from 2020 to 2022.", "R&D rose by {result} from 2021 to 2022."):
        with pytest.raises(Rejected):
            calc(bad)
    # The model forgot the placeholder or did its own arithmetic: its words are dropped and code writes the sentence.
    for op, want in (("pct_change", "19.8%"), ("difference", "$4,337 million")):
        assert calc("Apple's R&D rose by 25% from 2021 to 2022.", op, ("2022", "2021"))[0] == f"Apple Inc.: Research and development rose by {want} from 2021 to 2022 ($ 21,914 to $ 26,251)."


def test_statements_are_read_in_any_layout():
    from app.qa import _close, objects
    a, b = '{"type":"claim","text":"a {result}"}', '{"type":"missing","text":"b"}'
    assert [x["type"] for x in objects(a + " " + b)[0]] == ["claim", "missing"]
    assert objects('```json\n{"type":"calc",\n "args":[\n {"evidence":"E1"},\n {"evidence":"E2"}]}\n```')[0][0]["args"][1]["evidence"] == "E2"
    assert objects(a[:12]) == ([], a[:12])  # still streaming
    got, rest = objects('{"type":"calc","args":[{"evidence":"E1"}]\n' + b)
    assert [x["type"] for x in got] == ["calc", "missing"] and rest == ""
    assert _close('{"type": nonsense')["type"] == "broken"


def test_table_text_is_tied_to_the_exact_cell():
    from app.qa import exact_cell
    t = {**TXT, "kind": "table", "text": "Research and development | 2022: $ 26,251"}
    c = claim("Apple's R&D expense was $26,251 million in 2022.", "E3", "Research and development | 2022: $ 26,251")
    assert exact_cell(c, {**EV, "E3": t}, CO, [2022])[0]["marks"][-1]["role"] == "cell"
    assert exact_cell({**c, "text": "Apple's R&D expense was $26,252 million in 2022."}, {**EV, "E3": t}, CO, [2022]) is None


def test_same_row_name_under_another_heading_is_rejected():
    row = lambda i, section, title="Results": {**ROW, "id": i, "label": "Services", "section": section, "title": title, "metric": None}
    ev = {"E5": row("E5", "Gross margin:"), "E6": row("E6", "Net sales:"), "E7": row("E7", "", "Cost of sales by category"), "E8": row("E8", "Operating Income")}
    ok = lambda text, i: check_claim(claim(text, i), ev, CO, [2022])
    ok("Apple's Services net sales were $26,251 million in 2022.", "E6")
    ok("Apple's Services gross margin was $26,251 million in 2022.", "E5")
    ev["E9"] = {**ev["E8"], "id": "E9", "cells": [cell(2022, -26251000000, "(26,251)")]}
    ok("Apple's Services had an operating loss of $26,251 million in 2022.", "E9")
    for text, i in [("Apple's Services net sales were $26,251 million in 2022.", "E5"), ("Apple's Services net sales were $26,251 million in 2022.", "E7"),
                    ("Apple's Services cost of sales was $26,251 million in 2022.", "E6"), ("Apple's Services came to $26,251 million in 2022.", "E5")]:
        with pytest.raises(Rejected):
            ok(text, i)
    with pytest.raises(Rejected):
        check_calc({"text": "Apple's Services net sales rose by {result} from 2021 to 2022.", "op": "pct_change", "args": [{"evidence": "E5", "column": "2021"}, {"evidence": "E6", "column": "2022"}]}, ev, CO)


def test_a_region_is_not_quoted_as_the_whole_company():
    ev = {"E5": {**ROW, "id": "E5", "label": "Net sales", "section": "Japan:", "metric": "revenue", "part": True}}
    check_claim(claim("Apple's net sales in Japan were $26,251 million in 2022.", "E5"), ev, CO, [2022])
    with pytest.raises(Rejected, match="only 'Japan'"):
        check_claim(claim("Apple's net sales were $26,251 million in 2022.", "E5"), ev, CO, [2022])
    args = [{"evidence": "E5", "column": "2021"}, {"evidence": "E5", "column": "2022"}]
    text = check_calc({"text": "Apple's net sales changed by {result} from 2021 to 2022.", "op": "pct_change", "args": args}, ev, CO)[0]
    assert text == "Apple Inc.: Net sales (Japan) rose by 19.8% from 2021 to 2022 ($ 21,914 to $ 26,251)."  # no direction given, so code writes it


def test_a_missing_line_cannot_carry_an_unchecked_amount():
    from app import qa
    s = {"question": "Why did R&D fall in 2022?", "query_id": None, "evidence": {}, "plan": {"years": [2022]}}
    for text, bad in [("It rose from $21,914 million in 2021 to $26,251 million in 2022.", True), ("R&D grew by 19.8%.", True), ("Revenue was 26,251.", True),
                      ("The 10-K for 2025 is not in the library.", False), ("The evidence has no value for fiscal 2022 or Q3.", False)]:
        failed, missing = [], []
        qa._handle(s, {"type": "missing", "text": text}, [], failed, missing, [])
        assert (len(failed), len(missing)) == ((1, 0) if bad else (0, 1)), text


def test_code_decides_the_order_and_direction_of_a_change():
    true = "Apple Inc.: Research and development rose by 19.8% from 2021 to 2022 ($ 21,914 to $ 26,251)."
    calc = lambda text, cols, ev=EV: check_calc({"text": text, "op": "pct_change", "args": [{"evidence": e, "column": c} for e, c in cols]}, ev, CO)[0]
    ahead, back = [("E1", "2021"), ("E1", "2022")], [("E1", "2022"), ("E1", "2021")]
    # A right sentence is kept when the model lists the years backwards.
    assert calc("Apple's research and development rose by {result} from 2021 to 2022.", back) == "Apple's research and development rose by 19.8% from 2021 to 2022."
    # A wrong or ambiguous direction never reaches the reader, in either order.
    for cols in (ahead, back):
        for text in ("Apple's R&D fell by {result} from 2021 to 2022.", "Apple's R&D was {result} higher in 2021 than in 2022.", "Apple's R&D rose by {result} from 2022 to 2021."):
            assert calc(text, cols) == true
    ms = {**ROW, "id": "E9", "company": "Microsoft Corporation", "label": "R&D expense", "cells": [cell(2022, 24512000000, "24,512")]}
    ev = {**EV, "E9": ms}
    for cols in ([("E1", "2022"), ("E9", "2022")], [("E9", "2022"), ("E1", "2022")]):
        text = calc("Microsoft's R&D was {result} higher than Apple's in 2022.", cols, ev)
        assert ("lower for Microsoft" in text) != ("higher for Apple" in text), text


def test_correct_answers_are_not_refused_for_small_wording_reasons():
    shares = {**ROW, "id": "E4", "label": "Total share repurchases", "metric": None}
    check_claim(claim("Apple repurchased $26,251 million of its shares in 2022.", "E4"), {"E4": shares}, CO, [2022])
    ms = {**ROW, "id": "E9", "company": "Microsoft Corporation", "cells": [cell(2022, 24512000000, "24,512")]}
    args = [{"evidence": "E1", "column": "Research and development"}, {"evidence": "E9", "column": "Research and development"}]
    total = lambda text: check_calc({"text": text, "op": "sum", "args": args}, {"E1": ROW, "E9": ms}, CO)[0]
    assert "was $50,763 million." in total("The combined research and development expense of Apple and Microsoft in 2022 was {result} million dollars.")
    with pytest.raises(Rejected, match="no column"):  # no year in the sentence, so nothing is guessed
        total("The combined research and development expense of Apple and Microsoft was {result}.")


def test_a_quote_across_regions_marks_each_region_it_touches():
    box = lambda y: [0.1, y, 0.9, y + 0.05]
    parts = ["We generate revenues primarily by delivering advertising on:", "Google Search and other properties, including traffic from partners who use it.", "YouTube properties; and"]
    e = {**TXT, "text": "\n".join(parts), "spans": [{"page": 9, "bbox": box(n / 10), "text": t} for n, t in enumerate(parts)]}
    marks = lambda q: [m["bbox"][1] for m in check_claim(claim("Apple generates revenues by delivering advertising.", "E3", q), {"E3": e}, CO, [2022])[0]["marks"]]
    assert marks("primarily by delivering advertising on: Google Search and other properties") == [0.0, 0.1]
    assert marks("delivering advertising on") == [0.0]
    assert marks(" ".join(parts)) == [0.0, 0.1, 0.2]


def test_a_margin_needs_its_own_numerator_and_may_leave_revenue_unsaid():
    rev = {**ROW, "id": "R", "label": "Total net sales", "metric": "revenue", "cells": [cell(2022, 394328000000, "394,328")]}
    net = {**ROW, "id": "N", "label": "Net income", "metric": "net_income", "cells": [cell(2022, 99803000000, "99,803")]}
    gross = {**net, "id": "G", "label": "Gross margin", "metric": "gross_margin"}
    ask = lambda text, top: check_calc({"text": text, "op": "ratio", "args": [{"evidence": top, "column": "2022"}, {"evidence": "R", "column": "2022"}]}, {"R": rev, "N": net, "G": gross}, CO)
    text, cites = ask("Apple's net profit margin in 2022 was {result}.", "N")
    assert text == "Apple Inc.: net profit margin in 2022 was 25.3% of revenue." and len([c for c in cites if "work" not in c]) == 2
    assert "25.3%" in ask("Apple's profit margin in 2022 was {result}.", "N")[0]
    for text, top in (("Apple's net profit margin in 2022 was {result}.", "G"), ("Apple's operating margin in 2022 was {result}.", "N"), ("Apple's gross margin in 2022 was {result}.", "N")):
        with pytest.raises(Rejected):
            ask(text, top)


def test_a_day_of_the_month_is_not_a_value():
    from app.verify import claim_numbers
    digits = lambda t: [n["digits"] for n in claim_numbers(t)]
    assert digits("Y.C. Deveshwar held 24,26,435 shares on 31 March 2013.") == ["24,26,435"]
    assert digits("As on 31st March, 2013 or March 31, 2013, 5 of 12 members may vote.") == ["5", "12"]
    assert digits("It paid 120 march fees. Up to 25 may attend.") == ["120", "25"]


SEG = lambda i, label, section, v, title="Results", y=2022, **k: {**ROW, "id": i, "label": label, "section": section, "title": title, "metric": None, "sibling": True, "fragment_id": 1, "cells": [cell(y, v, str(v))], **k}


def test_a_row_answers_only_for_the_measure_its_table_is_about():
    ev = {"R": SEG("R", "Google Cloud", "", 26280, "Disaggregated Revenues"), "O": SEG("O", "Google Cloud", "Operating income (loss):", -2968), "G": SEG("G", "Google Cloud", "", 30182, "Changes in the carrying amount of goodwill"),
          "U": SEG("U", "Google Cloud", "", 5, "Unearned revenue by segment was as follows:"), "N": SEG("N", "Google Cloud", "", 7, "Other data")}
    ok = lambda text, i: check_claim(claim(text, i), ev, CO, [2022])
    ok("Apple's Google Cloud revenue was $26,280 in 2022.", "R")
    ok("Apple's Google Cloud goodwill was $30,182 in 2022.", "G")
    ok("Apple's Google Cloud unearned revenue was $5 in 2022.", "U")
    for text, i in (("Apple's Google Cloud operating income was $26,280 in 2022.", "R"), ("Apple's Google Cloud operating income was $30,182 in 2022.", "G"), ("Apple's Google Cloud revenue was $30,182 in 2022.", "G"),
                    ("Apple's Google Cloud revenue was $5 in 2022.", "U"), ("Apple's Google Cloud net income was $7 in 2022.", "N")):
        with pytest.raises(Rejected):
            ok(text, i)


def test_a_loss_is_not_income_and_an_opposite_row_is_not_accepted():
    ev = {"O": SEG("O", "Google Cloud", "Operating income (loss):", -2968), "P": SEG("P", "Accounts payable", "Current liabilities:", 64115), "I": SEG("I", "Other income", "", -334, "Statements"), "B": SEG("B", "Repurchases of common stock", "", -89402, "Cash")}
    ok = lambda text, i: check_claim(claim(text, i), ev, CO, [2022])
    for text, i in (("Apple's Google Cloud had an operating loss of $2,968 in 2022.", "O"), ("Apple's Google Cloud operating income was -$2,968 in 2022.", "O"), ("Apple repurchased $89,402 of common stock in 2022.", "B"), ("Apple's accounts payable were $64,115 in 2022.", "P")):
        ok(text, i)
    for text, i in (("Apple's Google Cloud operating income was $2,968 in 2022.", "O"), ("Apple had other income of $334 in 2022.", "I"), ("Apple's accounts receivable were $64,115 in 2022.", "P")):
        with pytest.raises(Rejected):
            ok(text, i)


def test_words_that_the_cell_does_not_prove_are_not_shown():
    from app.verify import settle
    ev = {i: SEG(i, label, "Operating Income", v) for i, label, v in (("A", "Cloud", 32), ("B", "More Personal Computing", 20), ("C", "Office", 29), ("T", "Total", 81))} | {"E1": {**ROW, "fragment_id": 2}}
    say = lambda text, i: settle(text, check_claim(claim(text, i), ev, CO, [2022]), ev)
    plain = "Apple Inc.: Research and development in 2022: $ 26,251."
    for extra in ("fell to $26,251 million in 2022", "was $26,251 million in 2022, the highest of any company", "was $26,251 million in 2022 because of a new car project", "was $26,251 million in 2022, more than Microsoft Corporation"):
        assert settle(f"Apple Inc. research and development {extra}.", check_claim(claim("Apple's R&D expense was $26,251 million in 2022."), ev, CO, [2022]), ev) == plain
    # A rank within the table is provable, and stays only when it is true.
    assert say("Apple's Cloud earned the most operating income in 2022, $32.", "A") == "Apple's Cloud earned the most operating income in 2022, $32."
    assert say("Apple's More Personal Computing earned the least operating income in 2022, $20.", "B").endswith("the least operating income in 2022, $20.")
    assert say("Apple's More Personal Computing had an operating income of $20 in 2022.", "B").startswith("Apple's More")
    assert say("Apple's Office earned the most operating income in 2022, $29.", "C") == "Apple Inc.: Office (Operating Income) in 2022: 29."
    text = check_calc({"text": "Apple's R&D rose by {result} from 2021 to 2022 because of a one-off lawsuit.", "op": "pct_change", "args": [{"evidence": "E1", "column": "2021"}, {"evidence": "E1", "column": "2022"}]}, ev, CO)[0]
    assert "lawsuit" not in text and "19.8%" in text


def test_a_margin_belongs_to_the_part_whose_rows_were_used():
    from app.verify import margin_of
    ev = {"O": SEG("O", "Cloud", "Operating Income", 30), "R": SEG("R", "Cloud", "Revenue", 120), "X": SEG("X", "Office", "Revenue", 60),
          "TO": {**SEG("TO", "Operating income", "", 90), "metric": "operating_income"}, "TR": {**SEG("TR", "Revenue", "", 200), "metric": "revenue"}}
    ask = lambda text, a, b: check_calc({"text": text, "op": "ratio", "args": [{"evidence": a, "column": "2022"}, {"evidence": b, "column": "2022"}]}, ev, CO)[0]
    assert ask("Apple's Cloud operating margin in 2022 was {result}.", "O", "R") == "Apple Inc.: Cloud operating margin in 2022 was 25.0% of revenue."
    assert ask("The operating margin of Apple's Cloud in 2022 was {result}.", "TO", "TR") == "Apple Inc.: operating margin in 2022 was 45.0% of revenue."  # the whole company, and it says so
    for a, b in (("O", "X"), ("O", "TR"), ("R", "R")):
        with pytest.raises(Rejected):
            ask("Apple's Cloud operating margin in 2022 was {result}.", a, b)
    assert [margin_of(t) for t in ("net sales and gross margin", "net interest margin", "operating expenses and gross margin", "net profit margin", "operating cash flow margin", "profit margin")] == ["gross_margin", None, "gross_margin", "net_income", None, "net_income"]


def test_an_organisation_the_filing_only_mentions():
    from app import qa
    row = {**ROW, "metric": "revenue", "label": "Revenue"}
    text = {**TXT, "text": "We agreed to acquire Activision Blizzard, Inc. for $95.00 per share."}
    s = {"plan": {"mentioned": ["Activision Blizzard"], "companies": []}, "evidence": {"E1": row, "E3": text}, "use": [{"company": "Apple Inc."}]}
    qa._about(s, "Activision Blizzard costs $95.00 per share.", [{"evidence": "E3"}])
    with pytest.raises(Rejected, match="nothing about Activision"):
        qa._about(s, "Activision Blizzard's revenue was $26,251 million.", [{"evidence": "E1"}])
    assert qa._sure(s) == [] and qa._sure({**s, "plan": {"companies": [], "mentioned": []}}) == ["Apple Inc."]


def test_a_chart_value_belongs_to_the_category_beside_it():
    text = "Bars for each year.\n2021: 455\n2022: 520\n2022, Services: 45\n2022, Sensors: 60"
    e = {"E1": {"id": "E1", "type": "text", "document_id": "d", "doc": "Zen", "company": "Zen", "page": 6, "kind": "figure", "fiscal_year": 2022, "heading": "Zen: units shipped by year (chart)", "text": text, "spans": [{"page": 6, "bbox": [0, 0, 1, 1], "text": text}]}}
    ask = lambda claim, quote: check_claim({"text": claim, "evidence": ["E1"], "quote": quote}, e, ["Zen"], [2021, 2022])
    assert ask("Zen shipped 520 units in 2022.", "2022: 520")  # short, but the whole line
    assert ask("Zen shipped 45 units of services in 2022.", "2022, Services: 45")
    for claim, quote in (("Zen shipped 455 units in 2022.", "2021: 455 2022: 520"), ("Zen shipped 60 units of services in 2022.", "2022, Sensors: 60"), ("Zen shipped 520 units in 2022.", "520")):
        with pytest.raises(Rejected):
            ask(claim, quote)


def test_a_number_in_a_column_name_is_not_the_value():
    text = "Y.C. Deveshwar | No. of Ordinary shares of 1/- each held as on 31st March, 2013: 24,26,435 | No. of Options granted: 2,70,000"
    e = {"E1": {"id": "E1", "type": "text", "document_id": "d", "doc": "R", "company": None, "page": 9, "kind": "table", "fiscal_year": None, "heading": "Shares and Options of Directors", "text": text, "spans": [{"page": 9, "bbox": [0, 0, 1, 1], "text": text}]}}
    ask = lambda claim: check_claim({"text": claim, "evidence": ["E1"], "quote": text}, e, [], [2013])
    assert ask("Y.C. Deveshwar held 24,26,435 ordinary shares of 1 each in 2013.")
    for claim in ("Y.C. Deveshwar held 1 ordinary share in 2013.", "Y.C. Deveshwar held 24,26,436 ordinary shares in 2013."):
        with pytest.raises(Rejected):
            ask(claim)
