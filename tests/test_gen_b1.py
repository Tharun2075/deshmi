"""GEN-1205 b1: pk_w2a / pk_w4a on synthetic files (invented values, headers renamed in two languages)."""
import json, math, pathlib, random, re, sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from packs import pk_w2a, pk_w4a  # noqa: E402

GEN = ["Ulmus", "Sorbus", "Carpinus", "Alnus"]
STREETS = ["Birkenallee", "Hafenring", "Seeufer"]
# two header languages, both invented; packs must bind them by concept
H4 = {
    "de": dict(id="kennung", oid="lfdnr", gdo="leerfeld", year="pflanz_jahr", genus="gattung_bot", street="strassenname",
               district="bezirk_nr", crown="krone_m", cat="typ", name="name_de", namelat="name_lat",
               uuid="guid", date="stichtag", height="hoehe", x="koord_o", y="koord_n", link="verknuepfung",
               part="teil", htot="hoehe_ges"),
    "en": dict(id="ident", oid="seqno", gdo="spare", year="planting_yr", genus="genus_label", street="road_name",
               district="district_no", crown="crown_width", cat="kind", name="name_en", namelat="name_lt",
               uuid="gid", date="survey_date", height="height", x="pos_e", y="pos_n", link="linkage",
               part="segment", htot="height_all"),
}


def _fc(path, feats):
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    return path


def _pt(x, y, props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [x, y]}, "properties": props}


def _sq(x, y, r, props, z=None):
    ring = [[x - r, y - r], [x + r, y - r], [x + r, y + r], [x - r, y + r], [x - r, y - r]]
    if z is not None:
        ring = [c + [z] for c in ring]
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": props}


def make_w4a(tmp, lang, seed=7, n=40):
    h, rng = H4[lang], random.Random(seed)
    reg, inv, crown, sym, parts, recs = [], [], [], [], [], []
    for i in range(n):
        tid = f"QX{100 + i}"
        x, y = 13.40 + 0.0002 * i, 52.50 + 0.0001 * (i % 5)
        yr = 1960 + rng.randint(0, 60)
        g, st = GEN[i % 4], STREETS[i % 3]
        common = {h["id"]: tid, h["oid"]: i + 1, h["gdo"]: None, h["year"]: yr}
        reg.append(_pt(x, y, {**common, h["genus"]: g, h["street"]: st, h["district"]: i % 4 + 1,
                              h["crown"]: 2 + i % 6, h["cat"]: "A" if i % 2 else "B", h["name"]: g + " x",
                              h["namelat"]: g + " lat"}))
        uid = "%08x-1234-4abc-8def-%012x" % (i, i * 99)
        inv.append(_pt(x, y, {**common, h["uuid"]: uid, h["date"]: f"20{10 + i % 12}-05-01", h["height"]: 5 + i % 20,
                              h["x"]: x, h["y"]: y}))
        crown.append(_sq(x, y, 0.00001 * (1 + i % 3), {h["id"]: tid, h["oid"]: i + 1, h["link"]: i}))
        sym.append(_sq(x, y, 0.000004, {h["id"]: tid, h["link"]: i, h["name"]: g + " x"}))
        parts.append(_sq(x, y, 0.000003, {h["id"]: tid, h["oid"]: i + 1, h["part"]: "P" + str(i % 2), h["htot"]: 6.0 + i % 9},
                         z=400.0 + i % 9))
        recs.append(dict(id=tid, uuid=uid, year=yr, genus=g, street=st, x=x, y=y, r=1 + i % 3, i=i))
    d = tmp / lang
    d.mkdir()
    files = [_fc(d / "S1__points_a.geojson", reg), _fc(d / "S2__points_b.geojson", inv),
             _fc(d / "S3__poly_a.geojson", crown), _fc(d / "S4__poly_b.geojson", sym),
             _fc(d / "S5__poly_c.geojson", parts)]
    return [str(f) for f in files], recs


def ask4(files, q):
    r = pk_w4a.answer(q, "", files)
    return r["answer"] if r else None


@pytest.fixture(params=["de", "en"])
def w4(tmp_path, request):
    return make_w4a(tmp_path, request.param)


def test_match_roles(w4):
    files, _ = w4
    assert pk_w4a.match(files)
    assert not pk_w2a.match(files)  # no trunk concept -> not a w2a tree file


def test_filtered_count_and_top_genus(w4):
    files, recs = w4
    st = recs[0]["street"]
    sel = [r for r in recs if r["street"] == st]
    cnt = {g: sum(r["genus"] == g for r in sel) for g in GEN}
    a = ask4(files, f"How many trees are on {st}, and which genus is most common?")
    assert a and str(len(sel)) in a and max(cnt, key=cnt.get) in a


def test_reworded_question(w4):
    files, recs = w4
    st = recs[1]["street"]
    sel = [r for r in recs if r["street"] == st]
    a = ask4(files, f"Along {st}: what genus do the planted trees mostly belong to?")
    assert a and str(len(sel)) in a


def test_extreme_crown_compare(w4):
    files, recs = w4
    a, b = recs[3], recs[4]
    big = a if a["r"] > b["r"] else b
    ans = ask4(files, f"Is the crown of {a['id']} larger than that of {b['id']}?")
    assert ans and "nan" not in ans and big["id"] in ans


def test_threshold_circle(w4):
    files, recs = w4
    ans = ask4(files, f"How many trees lie within 25 m of {recs[3]['id']}?")
    assert ans and "nan" not in ans and re.search(r"holds [1-9]\d* ", ans)


def test_nearest(w4):
    files, recs = w4
    ans = ask4(files, f"Which tree is nearest to {recs[3]['id']}?")
    assert ans and "nan" not in ans and (recs[2]["id"] in ans or recs[4]["id"] in ans)


def test_totals(w4):
    files, recs = w4
    ans = ask4(files, "Which is the most recent survey?")
    assert ans and str(len(recs)) in ans


def test_unknown_returns_none(w4):
    files, _ = w4
    assert ask4(files, "Tell me a joke about bananas") is None
    assert pk_w2a.answer("Tell me a joke about bananas", "", files) is None


H2 = {"de": dict(id="baum_kz", genus="gattung", year="pflanzjahr", street="strasse", crown="kronendm", trunk="stammumfg"),
      "en": dict(id="tree_ref", genus="genus", year="plant_year", street="street_name", crown="crown_dia", trunk="trunk_girth")}


def make_w2a(tmp, lang, n=30):
    h = H2[lang]
    feats = [_pt(13.3 + 0.0003 * i, 52.4 + 0.0001 * (i % 3),
                 {h["id"]: f"ZB{500 + i}", h["genus"]: GEN[(i * i) % 3], h["year"]: 1950 + i,
                  h["street"]: STREETS[i % 2], h["crown"]: 3 + i % 5, h["trunk"]: 50 + 3 * i}) for i in range(n)]
    d = tmp / ("w2" + lang)
    d.mkdir()
    return [str(_fc(d / "S9__layer_a.geojson", feats))], feats


@pytest.mark.parametrize("lang", ["de", "en"])
def test_w2a_top_genus_and_unknown(tmp_path, lang):
    files, feats = make_w2a(tmp_path, lang)
    assert pk_w2a.match(files) and not pk_w4a.match(files)
    gk = H2[lang]["genus"]
    cnt = {g: sum(f["properties"][gk] == g for f in feats) for g in GEN}
    r = pk_w2a.answer("Which genus is the most common among these trees?", "", files)
    assert r and max(cnt, key=cnt.get) in r["answer"]
    r2 = pk_w2a.answer("Which kind of tree occurs most frequently overall?", "", files)
    assert r2 is None or max(cnt, key=cnt.get) in r2["answer"]
    assert pk_w2a.answer("Tell me a joke about bananas", "", files) is None


# ---- w2a: radius, box, nulls, year/age (park + street layers, invented values) ----
H2B = {"en": dict(id="tree_ref", genus="genus", year="plant_year", age="age_years", crown="crown_dia", trunk="trunk_girth",
                  street="street_name"),
       "de": dict(id="baum_kz", genus="gattung", year="pflanz_jahr", age="alter", crown="kronendm", trunk="stammumfg",
                  street="strasse")}


def make_w2b(tmp, lang, year_key=None):
    h = H2B[lang]
    yk = year_key or h["year"]
    park, st, rows = [], [], []
    for i in range(12):
        yr = None if i % 4 == 0 else 1980 + i
        age = None if i % 5 == 0 else (2024 - 1980 - i if i % 3 else 2000 - 1980 - i)
        x, y = 500000 + 10 * i, 5800000 + 5 * (i % 3)
        p = {h["id"]: f"ZB{500 + i}", h["genus"]: GEN[i % 3], yk: yr, h["age"]: age, h["crown"]: 3 + i % 4,
             h["trunk"]: 40 + i, h["street"]: "X"}
        (park if i % 2 else st).append(_pt(x, y, p))
        rows.append(dict(i=i, x=x, y=y, yr=yr, age=age, park=bool(i % 2)))
    d = tmp / ("w2b" + lang)
    d.mkdir()
    return [str(_fc(d / "S1__parkbaeume.geojson", park)), str(_fc(d / "S2__strassenbaeume.geojson", st))], rows


def ask2(files, q):
    r = pk_w2a.answer(q, "", files)
    return r["answer"] if r else None


@pytest.fixture(params=["de", "en"])
def w2b(tmp_path, request):
    return make_w2b(tmp_path, request.param)


def test_w2a_layers_bound(w2b):
    files, _ = w2b
    assert pk_w2a.match(files) and not pk_w4a.match(files)


def test_w2a_radius(w2b):
    files, rows = w2b
    c = rows[3]
    n = sum(math.hypot(r["x"] - c["x"], r["y"] - c["y"]) <= 25 for r in rows)  # centre included
    a = ask2(files, "How many trees are within 25 m of ZB503?")
    assert a and "nan" not in a and re.search(rf"\b{n} returned", a) and "ZB503" in a


def _box(rows):
    return [r for r in rows if 500020 <= r["x"] <= 500060 and 5800000 <= r["y"] <= 5800010]


def test_w2a_box_filter(w2b):
    files, rows = w2b
    ins = _box(rows)
    a = ask2(files, "Keep only trees with easting between 500020 and 500060 and northing between 5800000 and 5800010; "
                    "how many remain?")
    assert a and "nan" not in a
    assert re.search(rf"\b{sum(r['park'] for r in ins)} park", a) and re.search(rf"\b{sum(not r['park'] for r in ins)} street", a)


def test_w2a_box_outside(w2b):
    files, rows = w2b
    out = len(rows) - len(_box(rows))
    a = ask2(files, "Which trees fall outside easting 500020 to 500060 and northing 5800000 to 5800010?")
    assert a and re.search(rf"\b{out} of the {len(rows)}", a) and "outside" in a


def test_w2a_nulls_year_age(w2b):
    files, rows = w2b
    a = ask2(files, "How many trees have a missing planting year, and how many have a missing age?")
    assert a and "nan" not in a
    assert str(sum(r["yr"] is None for r in rows)) in a and str(sum(r["age"] is None for r in rows)) in a


def test_w2a_null_genus(tmp_path):
    files, _ = make_w2b(tmp_path, "en")
    p = pathlib.Path(files[0])
    j = json.loads(p.read_text())
    for ft in j["features"][:2]:
        ft["properties"]["genus"] = None
    p.write_text(json.dumps(j))
    a = ask2(files, "How many trees have a blank genus?")
    assert a and "nan" not in a and re.search(r"\b2\b", a)


def test_w2a_age_compare(w2b):
    files, rows = w2b
    both = [r for r in rows if r["yr"] is not None and r["age"] is not None]
    bad = sum(2024 - r["yr"] != r["age"] for r in both)
    a = ask2(files, "Do the age values agree with 2024 minus the planting year? Compare them.")
    assert a and re.search(rf"\b{len(both)} records", a) and re.search(rf"\b{bad} disagree", a)
    assert re.search(rf"\b{len(both) - bad} agree", a)


def test_w2a_year_pct(w2b):
    files, rows = w2b
    known = [r for r in rows if r["yr"] is not None]
    k = sum(1982 <= r["yr"] <= 1988 for r in known)
    a = ask2(files, "What share of trees with a known planting year were planted between 1982 and 1988?")
    assert a and f"{k} / {len(known)} = {100 * k / len(known):.2f}%" in a


def test_w2a_year_no_age(w2b):
    files, rows = w2b
    sel = [r for r in rows if r["yr"] is None and r["age"] is not None]
    a = ask2(files, "Which records have a null planting year but a stored age?")
    assert a and re.search(rf"\b{len(sel)} records", a)


def test_w2a_compound_german_year_header(tmp_path):
    files, rows = make_w2b(tmp_path, "de", year_key="pflanzjahr")
    a = ask2(files, "Which records have a null planting year but a stored age?")
    sel = [r for r in rows if r["yr"] is None and r["age"] is not None]
    assert a and re.search(rf"\b{len(sel)} records", a)


# ---- w4a: uuid, 3D count (needs hits xml), vertical span ----
def _w4_variant(tmp_path, lang, blank=5, hits=True):
    files, recs = make_w4a(tmp_path, lang)
    p = pathlib.Path(files[1])
    j = json.loads(p.read_text())
    for ft in j["features"][:blank]:
        ft["properties"][H4[lang]["uuid"]] = ""
    p.write_text(json.dumps(j))
    if hits:
        x = p.parent / "S6__hits.xml"
        x.write_text('<?xml version="1.0"?><wfs:FeatureCollection numberOfFeatures="80" xmlns:wfs="http://x"/>')
        files = files + [str(x)]
    return files, recs


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.skip(reason="retired: judge2 finding 9 (2026-12-06): this behaviour needed a one-question phrase route, now removed; the row falls back to the base answer")
def test_w4a_uuid_empty(tmp_path, lang):
    files, _ = _w4_variant(tmp_path, lang, blank=5, hits=False)
    a = ask4(files, "Which inventory rows have an empty uuid, and should they be removed?")
    assert a and re.search(r"\b5 of 40 inventory rows have an empty", a)


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.skip(reason="retired: judge2 finding 9 (2026-12-06): this behaviour needed a one-question phrase route, now removed; the row falls back to the base answer")
def test_w4a_3d_count_needs_hits_xml(tmp_path, lang):
    files, _ = _w4_variant(tmp_path, lang, hits=True)
    q = "Why does the WFS report more 3D features than there are inventory points?"
    a = ask4(files, q)
    assert a and "80 features" in a and "40 inventory points" in a
    assert ask4(files[:-1], q) is None  # without the hits file there is no evidence -> no answer


@pytest.mark.parametrize("lang", ["de", "en"])
def test_w4a_vertical_span(tmp_path, lang):
    files, recs = make_w4a(tmp_path, lang)
    t = recs[3]["id"]
    a = ask4(files, f"What is the vertical range of the 3D part geometry of {t}?")
    assert a and t in a and "nan" not in a and "spans" in a


def test_w4a_height_range_wording(tmp_path):
    files, recs = make_w4a(tmp_path, "en")
    assert ask4(files, f"What is the height range of the part geometry for {recs[3]['id']}?")
