"""GEN-1205 f2: one synthetic test per judge2 finding (6, 8, 9, 11, 13); inputs are invented, no Test data.
Set F2_ROOT=<dir holding an old packs/> to run the same tests against an older pack set."""
import importlib
import inspect
import os
import pathlib
import sys
from types import SimpleNamespace

import pandas as pd

ROOT = os.environ.get("F2_ROOT") or str(pathlib.Path(__file__).resolve().parents[1])
sys.path.insert(0, ROOT)

w2b, w3a, w5a, w5b, w6b = (importlib.import_module(f"packs.pk_{n}") for n in ("w2b", "w3a", "w5a", "w5b", "w6b"))


def _route3(q, g):
    try:
        return w3a._route(q, g)
    except TypeError:  # older one-argument router
        return w3a._route(q)


# ---------- finding 6: w5a answers only fields the question names ----------
def _d5a(tmp_path):
    w5a.K.update({"id": "ref", "plot": "lots", "cover": "share", "addr": "addrs"})
    main = tmp_path / "s1__recs.json"
    main.write_text("[]")
    rec = {"ref": "QX9", "storeys": 3, "addrs": [], "lots": [{"id": "L4", "share": 0.4}]}
    return SimpleNamespace(objs=[rec], by_id={"QX9": rec}, index={"QX9": 0}, main=main, details=main, guide=None, geom={})


def test_f6_w5a_question_naming_no_field_gets_no_answer(tmp_path):
    D, q = _d5a(tmp_path), "Tell me something interesting about QX9."
    h = w5a._route(q, D)
    assert h is None or h(q, D) is None


# ---------- finding 8: w5a writes no meaning the source guide does not give ----------
def test_f8_w5a_parcel_share_needs_a_guide_sentence(tmp_path):
    D = _d5a(tmp_path)
    assert w5a.h_parcel_pct("What percent of QX9 sits on lot L4?", D) is None


# ---------- finding 9: routing by ops / concepts / header tokens, no single-question phrases ----------
def test_f9_w3a_header_word_must_exist_in_the_feed(tmp_path):
    p = tmp_path / "links.txt"
    p.write_text("link_id,from_id,to_id,secs\nk1,a,b,0\n")
    g = {"path": {"links": p}, "files": [p]}
    assert _route3("If links whose traversal time is 0 were removed, how many remain?", g) is not w3a.a_zero


def test_f9_w3a_no_fixed_phrase_route():
    assert w3a._route("Do pathways that run both ways make the walk seconds too short?").__name__ != "a_understate"


def test_f9_w2b_router_has_no_single_question_phrases():
    src = inspect.getsource(w2b._pick)
    for p in ("no_containing", "from above", "understate", "drop it", "green inventory", "plant inventory"):
        assert f'"{p}"' not in src


def test_f9_w6b_alpha_uses_the_loaded_response_names(monkeypatch):
    monkeypatch.setattr(w6b, "RESP", ["Ua", "Ub"])
    monkeypatch.setattr(w6b, "FEATS", ["f1"])
    monkeypatch.setattr(w6b, "COLS", ["f1", "Ua", "Ub"])
    db = SimpleNamespace(rows=[{"row": 2, "Ua": 1.0, "Ub": 3.0}, {"row": 3, "Ua": 2.0, "Ub": 1.0}], ex=lambda *a: None)
    out = w6b.h_alpha(db, "For which weight do rows 2 and 3 tie?")
    assert "Y1" not in out and "Ua" in out and "Ub" in out


def test_f9_w6b_plain_binds_without_heat_and_cool(tmp_path):
    p = tmp_path / "plain.csv"
    p.write_text("compactness,wall_area,roof_area,surface_area,height,orientation,glazing\n"
                 "0.9,300,100,500,7,2,0.1\n0.8,310,110,520,3.5,3,0.25\n0.7,320,120,540,7,4,0.4\n")
    got = w6b._plain(str(p))
    assert got is not None and len(got[1]) >= 6


# ---------- finding 11: w5b codes checked against a legend in the loaded text ----------
def _d5b(tmp_path, note):
    csv = tmp_path / "s2__t.csv"
    csv.write_text("x")
    df = pd.DataFrame({"k": ["R", "C", "R", "C"], "use": ["Residential", "Commercial", "Commercial", "Retail"]})
    return SimpleNamespace(df=df, cols=list(df), desc={}, note_text=note, note=tmp_path / "s2__n.txt", csv=csv)


def test_f11_w5b_no_legend_no_answer(tmp_path):
    D = _d5b(tmp_path, "")
    assert w5b.h_codes("Do the codes agree with the labels?", "", D, ["k", "use"]) is None


def test_f11_w5b_legend_mismatch_counted(tmp_path):
    D = _d5b(tmp_path, "Legend: R = Residential; C = Commercial.")
    ans, _ = w5b.h_codes("Do the codes agree with the labels?", "", D, ["k", "use"])
    assert "2 of 4" in ans and "R = Residential" in ans


# ---------- finding 13: guards instead of crashes / refusals; no dead branches ----------
def test_f13_w3a_radius_without_metres_is_none():
    assert w3a.a_radius("Which stops lie within the radius?", "", {}) is None


def test_f13_w3a_answer_never_returns_a_refusal(tmp_path):
    assert w3a.answer("Describe the colour scheme of the maps.", "", []) is None


def test_f13_w5b_has_no_dead_false_branches():
    src = inspect.getsource(w5b)
    assert "and False" not in src and "if False" not in src
