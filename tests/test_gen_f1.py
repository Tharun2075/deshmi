"""GEN-1205 f1: one synthetic test per judge2 finding (1, 3, 6, 7, 8, 9, 13)."""
import pathlib
import sys
from collections import namedtuple
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from packs import pk_w1b, pk_w4a, pk_w4b, pk_w6a, pk_w7b  # noqa: E402


# finding 1: the dictionary locator names the PDF page the term sits on, not page 1
def test_f1_w7b_dict_page_is_real_page():
    t = "Page one intro text only.\n" + "Power factor numeric The ratio of real power to apparent power at the meter."
    D = {"dict_txt": t, "dict_starts": [0, t.index("Power")]}
    snip, page = pk_w7b._dict_hit(D, "power factor")
    assert page == 2 and pk_w7b._dict_loc(page) == "page 2"
    assert "ratio" in snip.lower()


# finding 8 (w7b): the kW estimate does not claim the power factor is "at system peak"
def test_f8_w7b_pkw_no_system_peak_claim(monkeypatch):
    monkeypatch.setattr(pk_w7b, "_q_periods", lambda q: [])
    monkeypatch.setattr(pk_w7b, "_evc", lambda U, r, k: "ev")
    monkeypatch.setattr(pk_w7b, "_kva_kind", lambda D: "a monthly maximum")
    monkeypatch.setattr(pk_w7b, "_dict_line", lambda D, w: None)
    monkeypatch.setattr(pk_w7b, "_ev_dict", lambda *a: None)
    monkeypatch.setattr(pk_w7b, "_hd", lambda D, k, d: d)
    D = {"util": {"rows": [{"label": "FY 2020", "kva": 1000.0, "pf": 0.9}]}}
    s, _ = pk_w7b._a_pkw(D, "What is the real power?")
    assert "900" in s and "system peak" not in s.lower()
    assert "peak" not in pk_w7b._LABEL["pf"]


Bnd = namedtuple("Bnd", "left bottom right top")


def _tile_ctx(geom_bounds, rb, q):
    from shapely.geometry import box, mapping
    r = SimpleNamespace(bounds=Bnd(*rb), tile="N10E020", name="t.tif", year=2020, t={},
                        ev=lambda s: s)
    return SimpleNamespace(city=lambda: "X", raster=lambda n: r, feats={"X": {"geometry": mapping(box(*geom_bounds))}},
                           ql=q.lower(), q=q, gtext="", adp=1, add=lambda e: None, gev=lambda n, s: s,
                           notes="", nev=lambda *a: None, meta=None, tev=lambda *a: a)


# finding 3: directions come from the computed overflow, never a fixed "west"/"southwest corner" text
def test_f3_w6a_tile_directions_computed():
    c = _tile_ctx((20.2, 10.2, 20.8, 11.3), (20.0, 10.0, 21.0, 11.0), "Which extra tile is needed?")
    a = pk_w6a.h_tile(c)
    assert "north" in a and "west" not in a and "south" not in a
    c2 = _tile_ctx((20.2, 10.2, 20.8, 10.8), (20.0, 10.0, 21.0, 11.0), "Which extra tile is needed?")
    assert pk_w6a.h_tile(c2) == ""


# finding 6 (w6a): metadata keys answer only lookup questions whose words name the whole key
def test_f6_w6a_meta_needs_lookup_and_whole_key(monkeypatch):
    monkeypatch.setattr(pk_w6a, "_meta", lambda c: {})
    c = _tile_ctx((0, 0, 1, 1), (0, 0, 1, 1), "")
    c.raster(0).t = {"buildDate": "2020-05-01", "coverage": "global"}
    c.q = "What percentage of the district has tree coverage above 30%?"
    assert pk_w6a.h_meta(c, "X") is None


def _w4a_S(reg_stem="tree-register", inv_stem="tree-inventory"):
    reg = [{"baum_id": str(i), "gattung": "Acer" if i % 2 else "Tilia", "pflanzjahr": 1990 + i % 5} for i in range(40)]
    inv = [{"baum_id": str(i)} for i in range(30)]
    return {"reg": reg, "inv": inv, "xml": 'numberOfFeatures="77"',
            "r": {"reg": f"/x/{reg_stem}.geojson", "inv": f"/x/{inv_stem}.geojson", "parts": "/x/tree-parts-count.xml"},
            "C": {"uuid": "uuid_tlm3d"}}


# finding 6 (w4a): a count question naming a register column gets no plain register-count fallback
def test_f6_w4a_register_fallback_not_for_named_column():
    S = _w4a_S()
    a, ev = pk_w4a.h_simple("How many register trees have a pflanzjahr recorded?", S)
    assert a is None and ev == []


# finding 9: routing is by op + named header/layer/number, not a one-question phrase
def test_f9_w4a_routes_by_header_and_number():
    S = _w4a_S()
    assert pk_w4a._r_uuid("How many rows have an empty uuid_tlm3d?", S)
    assert not pk_w4a._r_uuid("Are there twice as many trees as 3D features in the inventory?", S)
    assert pk_w4a._r_hits("The WFS reports 77 features; how does that compare?", S)
    assert not pk_w4a._r_hits("Are there twice as many 3D features as inventory trees?", S)
    routed = [fn for pat, fn in pk_w4a.ROUTES if isinstance(pat, str) and "twice as many" in pat]
    assert routed == []


class _FD(dict):
    pass


# finding 7: "(no ...)" notes list only the fare files / wheelchair fields that are really absent
def test_f7_w1b_notes_only_real_absences(monkeypatch):
    src = pathlib.Path(pk_w1b.__file__).read_text()
    assert '" (no %s)" % " / ".join(miss) if miss else ""' in src
    assert "(no fare_attributes.txt / fare_rules.txt)" not in src
    assert "(no wheelchair_boarding / wheelchair_accessible)" not in src


# finding 13: coverage % is read only from a sentence that states coverage; otherwise None
def test_f13_w1b_stated_coverage():
    assert pk_w1b._stated("Assume roof coverage is 40% of the area.", "", "coverage", r"(\d+(?:\.\d+)?)\s*%") == 40.0
    assert pk_w1b._stated("What share of 25% of trips?", "Panels give 200 Wp/m2.", "coverage",
                          r"(\d+(?:\.\d+)?)\s*%") is None
    assert pk_w1b._stated("", "Panels give 200 Wp/m2.", None, r"(\d+(?:\.\d+)?)\s*Wp/m") == 200.0


# finding 8 (w4b): the "Still needed" list is the location concepts no column binds to
def test_f8_w4b_scope_missing_is_computed(monkeypatch):
    monkeypatch.setattr(pk_w4b, "_ev", lambda S, w, loc, what: what)
    S = {"cols": ["date", "street_name", "total"], "hourc": "hour", "d": [1, 2], "h": [1, 2, 3]}
    ans, _ = pk_w4b.f_scope_location(S, "Which street has the most bikes?")
    assert "station id" not in ans and "bike stock" not in ans
    tail = ans.split("no column binds to", 1)[1]
    assert "latitude" in tail and "street," not in tail.split("so no row")[0]
