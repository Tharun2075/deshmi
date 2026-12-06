"""f3 tests for judge2 findings 2, 4, 5, 8, 9, 10, 11 (pk_w2a, pk_w3b, pk_w7a), on files invented here."""
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packs import pk_w2a, pk_w3b, pk_w7a
from tests.test_gen_c4 import _ifc_files, _has_num, _load_files, _reading, SPACES


def _ans(pack, q, files):
    return ((pack.answer(q, "", files) or {}).get("answer"))


# ---------------------------------------------------------------- pk_w2a
STREETS = ["Elm Row", "Elm Row", "Elm Row", "Birch Lane", "Birch Lane", "Oak Way"]
VERN = ["maple", None, "", "lime", None, "oak"]


def _tree_files(tmp_path, meta=None):
    feats = [{"type": "Feature", "id": f"trees.{i}", "geometry": {"type": "Point", "coordinates": [7.0 + i / 100, 50.0]},
              "properties": {"tree_ref": f"t{i}", "genus": "Acer" if i % 2 else "Tilia", "genus_vernacular": VERN[i],
                             "street_name": STREETS[i], "crown_m": 3 + i, "trunk_cm": 20 + i, "plant_year": 1990 + i}}
             for i in range(len(STREETS))]
    p = tmp_path / "SRC_aa11__trees.geojson"
    p.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    out = [str(p)]
    if meta:
        m = tmp_path / "SRC_aa11__about.xml"
        m.write_text(meta)
        out.append(str(m))
    return out


def test_f2_null_local_genus_counted_from_data(tmp_path):
    d = pk_w2a._load(_tree_files(tmp_path))
    a, e = pk_w2a.h_null_genus(d, "", "")
    assert "\0" not in a and a.startswith("3 genus_vernacular values are null"), a
    assert "German" not in a


def test_f10_single_non_street_layer_and_generic_licence(tmp_path):
    files = _tree_files(tmp_path, "<gmd:otherConstraints>Open Data Commons ODbL 1.0 applies</gmd:otherConstraints>")
    d = pk_w2a._load(files)
    assert list(d.layers) == ["park"]          # one layer, no street-named layer
    a, _ = pk_w2a.h_top_street(d, "", "")
    assert "Elm Row" in a and _has_num(a, 3), a
    a, _ = pk_w2a.h_licence(d, "", "")
    assert "ODbL" in a, a


# ---------------------------------------------------------------- pk_w3b
def _series(tmp_path, step_min, header):
    t0 = dt.datetime(2041, 3, 9, 0, 0)
    lines = [";".join(header)]
    for i in range(48 * 60 // step_min):
        ts = (t0 + dt.timedelta(minutes=step_min * i)).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"{ts};" + ";".join(f"{10.0 + (i % 5) + k:.3f}" for k in range(2)))
    p = tmp_path / "SRC_bb22__series.txt"
    p.write_text("\n".join(lines) + "\n")
    return [str(p)], t0


def test_f4_hourly_step_and_unit_from_data():
    t0 = dt.datetime(2041, 3, 9)
    hourly = [(t0 + dt.timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(30)]
    assert pk_w3b._step_minutes(hourly) == 60                      # hourly labels: 1 h per row, not a fixed quarter hour
    assert pk_w3b._step_minutes(hourly[::2]) == 120
    assert pk_w3b._value_unit(["moment", "meter 21 [kW]"], {})[0] == "kW"
    assert pk_w3b._value_unit(["moment", "meter 21"], {}) == (None, None)   # no unit named: the pack must not assume kW


def test_f9_reworded_questions_route_alike(tmp_path):
    files = _load_files(tmp_path, "en")
    want = max(_reading(i, 1) for i in range(192))
    for q in ("Give the largest value meter 22 ever logged.", "Which reading of meter 22 was the top one in the file?"):
        a = _ans(pk_w3b, q, files)
        assert a and _has_num(a, want), (q, a)


# ---------------------------------------------------------------- pk_w7a
_REFUSE = re.compile(r"not determinable|cannot be (?:determined|answered)|building operator|certificate|only by chance", re.I)


def test_f5_unmatched_question_returns_none_not_a_dump(tmp_path):
    files = _ifc_files(tmp_path, "NetFloorArea")
    assert _ans(pk_w7a, "Which colour is the front door painted?", files) is None


def test_f8_no_fixed_domain_claims(tmp_path):
    files = _ifc_files(tmp_path, "NetFloorArea")
    for q in ("What is the annual heating consumption in kWh?", "Is room X10 open to the public?",
              "Do the area labels match the computed areas?"):
        a = _ans(pk_w7a, q, files)
        assert a is None or not _REFUSE.search(a), (q, a)


def test_f11_unbound_area_quantity_gives_no_confident_number(tmp_path):
    files = _ifc_files(tmp_path, "Volume")   # no area quantity at all
    a = _ans(pk_w7a, "What is the total net floor area of all spaces?", files)
    assert a is None or not _has_num(a, sum(sum(v) for v in SPACES.values())), a
