"""c1 general families on invented data: single tree layer aggregates (pk_w2a.h_agg) and
register vs inventory layers (pk_w4a.h_simple). Headers in two invented languages, reworded questions."""
import json, pathlib, sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from packs import pk_w2a, pk_w4a  # noqa: E402

GEN = ["Ilex", "Morus", "Celtis"]
HT = {"en": dict(id="ref_no", genus="genus_txt", year="plant_yr", height="height_m", crown="crown_w", trunk="trunk_circ"),
      "de": dict(id="kenn_nr", genus="genus_de", year="pflanz_jahr", height="hoehe_m", crown="krone_b", trunk="stamm_umf")}


def _fc(path, feats):
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    return str(path)


def _pt(x, y, props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [x, y]}, "properties": props}


def make_tree(tmp, lang, n=24):
    h = HT[lang]
    rows = [dict(id=f"RQ{700 + i}", genus=GEN[i % 3], year=1955 + 2 * i, height=4 + (i * 7) % 13,
                 crown=2 + i % 5, trunk=30 + 4 * i) for i in range(n)]
    feats = [_pt(9.1 + 0.0002 * i, 48.7 + 0.0001 * (i % 4), {h[k]: r[k] for k in r}) for i, r in enumerate(rows)]
    d = tmp / ("t" + lang)
    d.mkdir()
    return [_fc(d / "S7__layer_x.geojson", feats)], rows


@pytest.mark.parametrize("lang", ["de", "en"])
def test_tree_year_threshold_and_mean(tmp_path, lang):
    files, rows = make_tree(tmp_path, lang)
    assert pk_w2a.match(files)
    n = sum(r["year"] < 1980 for r in rows)
    r = pk_w2a.answer("How many records have a planting year before 1980?", "", files)
    assert r and str(n) in r["answer"]
    r = pk_w2a.answer("Count the features whose year of planting falls after 1990.", "", files)
    assert r and str(sum(r_["year"] > 1990 for r_ in rows)) in r["answer"]
    m = sum(r_["height"] for r_ in rows) / len(rows)
    r = pk_w2a.answer("What is the average height value across all records?", "", files)
    assert r and f"{m:.2f}" in r["answer"]


@pytest.mark.parametrize("lang", ["de", "en"])
def test_tree_unknown_is_none(tmp_path, lang):
    files, _ = make_tree(tmp_path, lang)
    assert pk_w2a.answer("What colour are the benches?", "", files) is None


HI = {"en": dict(id="asset_id", year="plant_yr", genus="genus_txt", date="survey_date", height="height_m"),
      "de": dict(id="objekt_nr", year="pflanz_jahr", genus="genus_de", date="datum", height="hoehe")}


def make_reg_inv(tmp, lang, n=30, missing=(3, 8, 17, 21)):
    h = HI[lang]
    reg, inv = [], []
    for i in range(n):
        x, y = 7.6 + 0.0003 * i, 47.5 + 0.0001 * (i % 3)
        tid = f"KV{300 + i}"
        reg.append(_pt(x, y, {h["id"]: tid, h["year"]: 1970 + i, h["genus"]: GEN[i % 3]}))
        if i not in missing:
            inv.append(_pt(x, y, {h["id"]: tid, h["date"]: f"2021-0{1 + i % 9}-10", h["height"]: 5 + i % 7}))
    d = tmp / ("r" + lang)
    d.mkdir()
    return [_fc(d / "S1__register.geojson", reg), _fc(d / "S2__inventory.geojson", inv)], n, len(inv)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_reg_inv_counts_and_difference(tmp_path, lang):
    files, n, ninv = make_reg_inv(tmp_path, lang)
    assert pk_w4a.match(files)
    r = pk_w4a.answer("How many register records have no matching record in the inventory layer?", "", files)
    assert r and str(n - ninv) in r["answer"]
    r = pk_w4a.answer("How many features does the inventory layer hold?", "", files)
    assert r and str(ninv) in r["answer"]
    r = pk_w4a.answer("How many records were planted before 1980?", "", files)
    assert r and "10" in r["answer"]


@pytest.mark.parametrize("lang", ["de", "en"])
def test_reg_inv_unknown_name_is_none(tmp_path, lang):
    files, _, _ = make_reg_inv(tmp_path, lang)
    assert pk_w4a.answer("How many records are in Zone7B?", "", files) is None
