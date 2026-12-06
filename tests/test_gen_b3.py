"""GEN-1205 b3: per-operation-family tests for pk_w1a / pk_w3b / pk_w7b on synthetic inputs we invent (no Test data)."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest

from packs import pk_w1a, pk_w3b, pk_w7b


# ---------- pk_w1a: table / percent calculators on a fake paper ----------
def _doc(lines):
    d = pk_w1a.Doc.__new__(pk_w1a.Doc)
    d.path = pathlib.Path("synthetic_paper.pdf")
    d.sid, d.fn = "S1", "synthetic_paper.pdf"
    d.lines = [(1, t) for t in lines]
    d.text = "\n".join(lines)
    return d


EN_PAPER = [
    "Results of the commuter survey",
    "Table 2 Main reason for choosing a commute mode (n = 250)",
    "Cost 100 (41.7)",
    "Travel time 90 (37.5)",
    "Comfort 50 (20.8)",
    "Discussion of the reasons follows.",
    "Table 3 Distance to the nearest clinic (n = 300)",
    "Less than 1 km 60 (20.0)",
    "1-2 km 90 (30.0)",
    "3-5 km 100 (33.3)",
    "6 km or more 50 (16.7)",
    "A total of 412 households took part in the panel.",
    "Among them 37.6% said they cycle every week.",
]
# same tables, labels in Spanish / French
ES_PAPER = [
    "Tabla 2 Motivo principal del modo de transporte (n = 250)",
    "Costo 100 (41.7)",
    "Tiempo de viaje 90 (37.5)",
    "Comodidad 50 (20.8)",
    "Tableau 3 Distance au centre de sante (n = 300)",
    "< 1 km 60 (20.0)",
    "1-2 km 90 (30.0)",
    "3-5 km 100 (33.3)",
    "6 km ou plus 50 (16.7)",
]


def _q(f, q, d):
    return f(q, d, pk_w1a._words(q))


@pytest.mark.parametrize("lines,q", [
    (EN_PAPER, "Do the rows of the commute-reason table add up to its printed total, and which denominator fits the cost share?"),
    (ES_PAPER, "How many responses are unaccounted for in the costo / tiempo / comodidad table?"),
])
def test_w1a_rowsum_gap_and_denominator(lines, q):
    r = _q(pk_w1a._op_rowsum, q, _doc(lines))
    assert r and "add to 240" in r["answer"] and "10 responses are unaccounted" in r["answer"]
    assert "240 (the sum of the rows)" in r["answer"]


def test_w1a_rowsum_balanced_table():
    d = _doc(["Table 1 Tenure (n = 150)", "Owner 100 (66.7)", "Renter 50 (33.3)"])
    r = _q(pk_w1a._op_rowsum, "Do the tenure rows sum to the total?", d)
    assert "Nothing is unaccounted" in r["answer"]


def test_w1a_lookup_named_row():
    r = _q(pk_w1a._op_lookup, "What proportion of people named comfort as the main reason?", _doc(EN_PAPER))
    assert r and "Comfort: 50 (20.8%)" in r["answer"] and "n = 250" in r["answer"]


@pytest.mark.parametrize("q,want", [
    ("How many respondents live within 3 km of a clinic?", "exact count of 150 of 300"),
    ("At most how many respondents live closer than 4 km to the clinic?", "minimum of 150"),
])
def test_w1a_bands_threshold(q, want):
    r = _q(pk_w1a._op_bands, q, _doc(EN_PAPER))
    assert r and want in r["answer"]
    if "minimum" in want:
        assert "maximum of 250" in r["answer"]


def test_w1a_bands_other_language():
    r = _q(pk_w1a._op_bands, "How many people live under 3 km from the centre de sante?", _doc(ES_PAPER))
    assert r and "exact count of 150 of 300" in r["answer"]


def test_w1a_pctfit_unique_count():
    r = _q(pk_w1a._op_pctfit, "Which whole-number count of households is consistent with the 37.6% figure?", _doc(EN_PAPER))
    assert r and r["answer"].startswith("155.") and "412" in r["answer"]


def test_w1a_pctfit_absent_percent_is_no_match():
    assert _q(pk_w1a._op_pctfit, "Which whole-number count is consistent with 12.3%?", _doc(EN_PAPER)) is None


def test_w1a_answer_routes_and_falls_back(monkeypatch):
    d = _doc(EN_PAPER)
    monkeypatch.setattr(pk_w1a, "_pick", lambda q, c, f: d.path)
    monkeypatch.setattr(pk_w1a, "_doc", lambda p: d)
    r = pk_w1a.answer("Which whole-number count of households is consistent with the 37.6% figure?", "", [])
    assert r and r["answer"].startswith("155.")
    assert pk_w1a.answer("Who funded the study and when was it published?", "", []) is None


def test_w1a_match_needs_papers(tmp_path):
    (tmp_path / "a.html").write_text("<p>x</p>")
    assert not pk_w1a.match([str(tmp_path / "a.html")])


# ---------- pk_w3b: numbered meter series, prefix read from the header ----------
def _series_csv(tmp_path, prefix, zero_first=True):
    rows = [";".join([""] + [f"{prefix}{i}" for i in (1, 2, 3)])]
    vals = {1: ["0,0", "0,0", "2,5", "3,5", "0,0", "4,0"],
            2: ["1,0", "987,5", "2,0", "3,0", "4,0", "5,0"],
            3: ["0,0", "0,0", "0,0", "0,0", "6,0", "7,0"]}
    for j in range(6):
        ts = f"2015-01-01 {j // 4:02d}:{(j % 4) * 15:02d}:00"
        rows.append(";".join([ts] + [vals[i][j] for i in (1, 2, 3)]))
    p = tmp_path / "meters.txt"
    p.write_text("\n".join(rows) + "\n")
    m = tmp_path / "meters_meta.json"   # f3b: the unit is published in metadata, the pack no longer assumes kW
    m.write_text(json.dumps({"data": {"additional_info": {"summary": "Readings are power in kW."}}}))
    return [str(p), str(m)]


@pytest.mark.parametrize("prefix", ["Kunde_", "cliente"])
def test_w3b_match_binds_any_prefix(tmp_path, prefix):
    assert pk_w3b.match(_series_csv(tmp_path, prefix))


def test_w3b_no_series_is_no_match(tmp_path):
    p = tmp_path / "plain.csv"
    p.write_text("date;temp;wind\n2015-01-01;3,1;4,0\n")
    assert not pk_w3b.match([str(p)])


@pytest.mark.parametrize("prefix", ["Kunde_", "cliente"])
def test_w3b_count_family(tmp_path, prefix):
    a = pk_w3b.answer("How many meters does the file contain?", "", _series_csv(tmp_path, prefix))["answer"]
    assert "3" in a


def test_w3b_first_positive_family(tmp_path):
    a = pk_w3b.answer("When does Kunde_3 first show a non-zero reading?", "", _series_csv(tmp_path, "Kunde_"))["answer"]
    assert "01:00" in a


def test_w3b_peak_family(tmp_path):
    a = pk_w3b.answer("When does cliente2 reach its highest single reading?", "", _series_csv(tmp_path, "cliente"))["answer"]
    assert "987.5" in a or "987,5" in a


def test_w3b_mean_without_zeros_family(tmp_path):
    a = pk_w3b.answer("What is the mean of Kunde_1 after dropping zero readings?", "", _series_csv(tmp_path, "Kunde_"))["answer"]
    assert "3.33" in a


def test_w3b_zero_rows_family(tmp_path):
    a = pk_w3b.answer("How many zero values does cliente3 have?", "", _series_csv(tmp_path, "cliente"))["answer"]
    assert "4" in a


# ---------- pk_w7b: utility workbook, headers renamed / other units ----------
def _wb(tmp_path, name, head, rows):
    import openpyxl
    w = openpyxl.Workbook()
    s = w.active
    s.append(head)
    for r in rows:
        s.append(r)
    p = tmp_path / name
    w.save(p)
    return [str(p)]


UTIL_A = (["Period", "Maximum demand (kVA)", "Units billed (kWh)", "Energy purchased (kWh)", "Loss %", "Customer accounts"],
          [["2018/19", 1000, 8000, 9000, 11.1, 400], ["2019/20", 1100, 8500, 9300, 8.6, 420],
           ["2020/21", 1200, 9000, 10200, 11.8, 450]])
UTIL_B = (["Fiscal year", "Peak MVA", "Sales (MWh)", "Bulk purchases (MWh)"],
          [["2018/19", 10, 80, 90], ["2019/20", 12, 85, 93]])


def _a7(tmp_path, wb, q):
    r = pk_w7b.answer(q, "", _wb(tmp_path, "util.xlsx", *wb))
    return r and r["answer"]


def test_w7b_match_needs_known_columns(tmp_path):
    assert pk_w7b.match(_wb(tmp_path, "a.xlsx", *UTIL_A))
    assert pk_w7b.match(_wb(tmp_path, "b.xlsx", *UTIL_B))
    assert not pk_w7b.match(_wb(tmp_path, "c.xlsx", ["Periodo", "Demanda maxima", "Energia vendida"], [["2018/19", 1, 2]]))


@pytest.mark.parametrize("wb,q,want", [
    (UTIL_A, "By how much did maximum demand change between 2018/19 and 2020/21?", "increase of 200.00 kVA"),
    (UTIL_B, "How much did the peak MVA change from 2018/19 to 2019/20?", "increase of 2,000.00 kVA"),
])
def test_w7b_change_family(tmp_path, wb, q, want):
    a = _a7(tmp_path, wb, q)
    assert want in a and "+20.00%" in a


def test_w7b_screen_family(tmp_path):
    a = _a7(tmp_path, UTIL_A, "In which periods was the loss above 10%?")
    assert "2 period labels qualify" in a and "2018/19" in a and "2020/21" in a


@pytest.mark.parametrize("wb,q,want", [
    (UTIL_A, "What is the gap between energy purchased and units billed in 2019/20?", "800.00 kWh"),
    (UTIL_B, "What was the gap between bulk purchases and sales in 2018/19?", "10,000.00 kWh"),
])
def test_w7b_gap_family(tmp_path, wb, q, want):
    assert want in _a7(tmp_path, wb, q)


def test_w7b_extreme_family(tmp_path):
    a = _a7(tmp_path, UTIL_A, "Which period had the highest maximum demand?")
    assert "1,200.00 kVA" in a and "2020/21" in a


def test_w7b_per_account_family(tmp_path):
    a = _a7(tmp_path, UTIL_A, "What were units billed per customer account in 2020/21?")
    assert "20.00 kWh per account" in a


def test_w7b_claims_count_family(tmp_path):
    f = _wb(tmp_path, "claims.xlsx", ["Year", "Claims (avg)"], [["2019/20", 3.5], ["2020/21", 4.0], ["2021/22", 2.5]])
    a = pk_w7b.answer("How many records does the claims table contain?", "", f)["answer"]
    assert "3 records" in a


def test_w7b_catalogue_threshold_family(tmp_path):
    p = tmp_path / "catalogue.json"
    p.write_text(json.dumps({"programmes": [{"name": "Lifeline", "description":
                 "Households using less than 50 kWh a month qualify. Proof of address is needed."}]}))
    files = _wb(tmp_path, "util.xlsx", *UTIL_A) + [str(p)]
    a = pk_w7b.answer("Would households using 45 kWh and 50 kWh qualify for the programme?", "", files)["answer"]
    assert "45 kWh satisfies" in a and "50 kWh does not satisfy" in a


def test_w7b_unknown_question_is_no_match(tmp_path):
    assert _a7(tmp_path, UTIL_A, "Who is the chief executive of the utility?") is None
