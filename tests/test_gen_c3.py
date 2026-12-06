"""Generalisation tests for pk_w7b (utility period workbook) and pk_w2b (city graph) on synthetic
inputs invented here: headers renamed in English and German, questions reworded. No Test data."""
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import pytest

from packs import pk_w2b, pk_w7b
from run_gen import correct

# ---------- utility workbook (pk_w7b) ----------
UHDR = {
    "en": ["Reporting year", "Max demand (kVA)", "Energy bought in (kWh)", "Energy sold to customers (kWh)"],
    "de": ["Berichtsjahr", "Spitzenlast (kVA)", "Energiebezug (kWh)", "Energieabsatz (kWh)"],
}
UROWS = [["2041/42", 120000, 600000000, 540000000],
         ["2042/43", 150000, 700000000, 610000000],
         ["2043/44", 135000, 650000000, 590000000],
         ["2044/45", 142000, 720000000, 640000000]]


@pytest.fixture(params=["en", "de"])
def wb(request, tmp_path):
    import openpyxl
    f = tmp_path / "SRC_t1__supply_figures.xlsx"
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Figures"
    ws.append(UHDR[request.param])
    for r in UROWS:
        ws.append(r)
    book.save(f)
    return [f]


def _ua(q, files):
    assert pk_w7b.match(files)
    return (pk_w7b.answer(q, "", files) or {}).get("answer", "")


def test_util_loss_share(wb):
    p, pu, so = UROWS[1][0], UROWS[1][2], UROWS[1][3]
    exp = [round((pu - so) / pu * 100, 2)]
    for q in (f"How large were the losses in {p}, as a percentage of the energy bought in?",
              f"Loss rate for {p}: purchased minus sold as a share of purchased?"):
        assert correct(_ua(q, wb), exp, "utility"), q


def test_util_max_demand(wb):
    exp = [max(UROWS, key=lambda r: r[1])[0]]
    assert correct(_ua("During which year did peak kVA reach its highest value?", wb), exp, "utility")


def test_util_total_sold(wb):
    exp = [sum(r[3] for r in UROWS)]
    assert correct(_ua("Add up the energy sold over every year shown: what is the total?", wb), exp, "utility")


def test_util_change_sold(wb):
    a, b = UROWS[0], UROWS[-1]
    exp = [round((b[3] - a[3]) / a[3] * 100, 2)]
    q = f"How much did units sold change, in percent, from {a[0]} to {b[0]}?"
    assert correct(_ua(q, wb), exp, "utility")


def test_util_unknown_field_is_safe(wb):
    # no tariff column exists: the pack must not invent a number
    a = _ua("What was the average tariff per kWh in 2042/43?", wb)
    assert not a or "tariff" in a.lower() or "not" in a.lower()


# ---------- city graph (pk_w2b) ----------
GKEYS = {"en": ("building_height", "use_type"), "de": ("gebaeudehoehe", "nutzungsart")}
BLD = [(10.5, "housing"), (None, "office"), (22.0, "housing"), (7.25, "school"), (None, "housing"),
       (15.0, "office"), (31.0, "housing"), (None, "school")]


@pytest.fixture(params=["en", "de"])
def gdb(request, tmp_path):
    hk, uk = GKEYS[request.param]
    f = tmp_path / "SRC_t2__district_graph.sqlite"
    c = sqlite3.connect(f)
    c.executescript("""CREATE TABLE nodes(node_id INTEGER PRIMARY KEY, original_id TEXT, labels_json TEXT,
        properties_json TEXT); CREATE TABLE edges(start_node_id INTEGER, end_node_id INTEGER,
        relationship_type TEXT, properties_json TEXT); CREATE TABLE projection_metadata(key TEXT, value_json TEXT);""")
    n = 0
    for i, (h, u) in enumerate(BLD):
        n += 1
        pr = {uk: u, "tags": ["x", "y"]}  # a list-valued property must not break value matching
        if h is not None:
            pr[hk] = h
        c.execute("insert into nodes values(?,?,?,?)", (n, f"bx{i}", json.dumps(["Entity", "Building"]), json.dumps(pr)))
    for i in range(5):
        n += 1
        c.execute("insert into nodes values(?,?,?,?)", (n, f"way/{i}", json.dumps(["Entity", "OsmFeature", "OsmRoad"]),
                                                         json.dumps({"osm_type": "way"})))
    c.commit()
    c.close()
    return [f]


def _ga(q, files):
    assert pk_w2b.match(files)
    return (pk_w2b.answer(q, "", files) or {}).get("answer", "")


def test_graph_count(gdb):
    assert correct(_ga("What is the total number of building nodes stored in this graph?", gdb), [len(BLD)], "graph")


def test_graph_share(gdb):
    exp = [round(100 * sum(1 for h, _ in BLD if h is not None) / len(BLD), 2)]
    assert correct(_ga("Which percentage of the buildings carry a height?", gdb), exp, "graph")


def test_graph_count_where(gdb):
    exp = [sum(1 for _, u in BLD if u == "office")]
    assert correct(_ga("How many buildings are marked as office?", gdb), exp, "graph")


def test_graph_unknown_value_is_safe(gdb):
    # no building has this use: never a made-up positive count
    a = _ga("How many buildings are marked as stadium?", gdb)
    assert not a or not correct(a, [1], "graph")
