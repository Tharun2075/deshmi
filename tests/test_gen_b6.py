"""GEN-1205 b6: per-operation-family tests for pk_w2b / pk_w3a / pk_w7a on synthetic inputs we invent (no Test data)."""
import pathlib
import sys
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest

from packs import pk_w2b, pk_w3a, pk_w7a


# ---------- pk_w2b: header binding by multilingual pieces ----------
EN = {"Street Address": "12 Mill Lane", "Floor Count": 4, "Completed On": "1998-05-01", "Ground Elev": 3.2, "osm_id": 7}
DE = {"Anschrift": "Bergweg 5", "Anzahl Geschosse": 6, "Baujahr Fertig": "2004-01-01", "Gelaende Hoehe m": 41.0}


@pytest.mark.parametrize("props", [EN, DE])
def test_w2b_pkey_binds_renamed_headers(props):
    keys = list(props)
    assert pk_w2b.pkey(props, "address", want=pk_w2b._is_addr) == keys[0]
    assert pk_w2b.pkey(props, "storeys", want=pk_w2b._is_int_small) == keys[1]
    assert pk_w2b.pkey(props, "completion", want=pk_w2b._is_date) == keys[2]
    assert pk_w2b.pkey(props, "ground", want=pk_w2b._is_num) == keys[3]


def test_w2b_unknown_header_gives_no_match():
    assert pk_w2b.pkey({"colour": "red", "owner": "x"}, "storeys") is None
    assert pk_w2b.fnum("n/a") is None and pk_w2b.fnum("3.5") == 3.5


# ---------- pk_w3a: rule families on reworded questions ----------
@pytest.mark.parametrize("q,fn", [
    ("If links whose traversal_time is 0 were dropped, how many go?", "a_zero"),
    ("What does a ticket on this network cost?", "a_fares"),
    ("Which stop is nearest to the harbour entrance as the crow flies?", "a_nearest"),
    ("Give the quickest way between platform A and B.", "a_fastest"),
    ("On what last service date does the calendar expire?", "a_enddate"),
    ("Is the bus running on time right now?", "a_realtime"),
    ("Which route_type values occur?", "a_route_type"),
])
def test_w3a_route_families(q, fn):
    assert pk_w3a._route(q).__name__ == fn


def test_w3a_unknown_question_falls_to_general():
    assert pk_w3a._route("Describe the colour scheme of the maps.") is pk_w3a.a_general


def test_w3a_zero_time_rows_counted_on_synthetic_feed(tmp_path):
    p = tmp_path / "pathways.txt"
    p.write_text("pathway_id,from_stop_id,to_stop_id,pathway_mode,traversal_time\n"
                 "pw1,s1,s2,1,0\npw2,s2,s3,2,45\npw3,s3,s4,1,0.0\n")
    g = {"path": {"pathways": p}, "files": [p]}
    ans, evs = pk_w3a.a_zero("", "", g)
    assert "remove 2 source links" in ans and "pw1" in ans and "pw3" in ans and "pw2" not in ans
    assert len(evs) == 2


def test_w3a_time_helpers():
    assert pk_w3a.hms("25:01:05") == 90065
    assert pk_w3a.hms_str(90065) == "25:01:05"
    assert pk_w3a.dur_str(150) == "150 seconds (2 min 30 s)"


# ---------- pk_w7a: concept table, model terms, operation families ----------
def test_w7a_concept_in_two_languages():
    assert pk_w7a._has(pk_w7a._qwords("How much heated floor area is there?"), "heat")
    assert pk_w7a._has(pk_w7a._qwords("Wie viele Wohnungen hat das Gebäude?"), "dwelling")
    assert not pk_w7a._has(pk_w7a._qwords("What colour is the door?"), "heat")


def test_w7a_model_terms_from_model_psets():
    B = SimpleNamespace(pset_names={("PsetX", "FireRating"), ("PsetY", "AcousticClass")})
    words = pk_w7a._qwords("List the fire rating and the net floor area")
    got = pk_w7a._model_terms(B, words | {"firerating", "netfloorarea"})
    assert got == {"firerating", "netfloorarea"}
    assert pk_w7a._model_terms(B, {"colour"}) == set()


def _fam(**kw):
    base = dict(words=set(), ops=set(), sp=[], sts=[], flat=None, money=None, pkey=None, mterms=set())
    base.update(kw)
    F = SimpleNamespace(**base)
    F.has = lambda c: pk_w7a._has(F.words, c)
    return next((n for n, t in pk_w7a._FAMILIES if t(F)), None)


@pytest.mark.parametrize("q,kw,fam", [
    ("What would it cost per square metre for this room?", dict(sp=["r1"], money=True), "charge"),
    ("How much energy in kWh does it use a year?", {}, "kwh"),
    ("Are the two rooms touching each other (Abstand)?", dict(sp=["a", "b"]), "touch"),
    ("What is the net floor area?", dict(mterms={"netfloorarea"}), "netfloor"),
])
def test_w7a_family_selection(q, kw, fam):
    assert _fam(words=pk_w7a._qwords(q), ops=set(pk_w7a.lib_ops.ops_of(q)), **kw) == fam


def test_w7a_unknown_question_selects_no_family():
    assert _fam(words=pk_w7a._qwords("Tell me a story about trees.")) is None
