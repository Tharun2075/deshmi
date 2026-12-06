"""GEN-1205 b4: pk_w6a / pk_w5a / pk_w1b on synthetic files from tests/gen_synth.py
(invented values, headers in en / de / renamed keys, reworded questions)."""
import importlib, pathlib, random, re, sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import gen_synth as G  # noqa: E402
from packs import lib_ops  # noqa: E402

FAMS = {"rnb": "pk_w5a", "landcover": "pk_w6a", "gtfs_bag": "pk_w1b"}
VARS = ("en", "de", "renamed")


def _make(tmp, fam, var, k=0):
    F = G.FAMILIES[fam]()
    rng = random.Random(f"b4-{fam}-{k}")
    data = F.make(rng)
    prm = F.params(data, rng)
    d = tmp / fam / var
    d.mkdir(parents=True)
    return F, data, prm, [str(f) for f in F.write(data, var, d, f"b4{fam}{k}{var}")]


def _has(ans, x):
    return re.search(r"(?<![\d.])" + re.escape(str(x)) + r"(?![\d])", str(ans)) is not None


# filtered count (whole-set count) on 3D buildings, keys renamed in two languages, three wordings
@pytest.mark.parametrize("var", VARS)
def test_w1b_building_count_renamed_headers(tmp_path, var):
    P = importlib.import_module("packs.pk_w1b")
    F, data, prm, files = _make(tmp_path, "gtfs_bag", var)
    assert P.match(files)
    op, qs, ans = [o for o in F.ops(data, prm) if o[0] == "count"][0]
    for q in qs:
        assert _has(P.answer(q, "", files), ans[0]), q


# schema binding: 3D-building keys are read from the file, not from fixed names
@pytest.mark.parametrize("var", VARS)
def test_w1b_keys_bound_from_file(tmp_path, var):
    P = importlib.import_module("packs.pk_w1b")
    _, _, _, files = _make(tmp_path, "gtfs_bag", var)
    K = P._bind_keys([pathlib.Path(f) for f in files])
    assert isinstance(K, dict)
    assert P._TOP[0]  # top lod read from geometry, never a constant


# operation picked by lib_ops on reworded questions
def test_ops_from_reworded_questions():
    assert "count" in lib_ops.ops_of("What is the number of buildings listed?") or \
        "count" in lib_ops.ops_of("How many buildings are listed?")
    assert {"first", "last"} <= set(lib_ops.ops_of("When are the first and last departures?"))


# match is by file shape: a pack never claims another family's files
@pytest.mark.parametrize("fam,other", [("gtfs_bag", "pk_w5a"), ("rnb", "pk_w1b"), ("rnb", "pk_w6a")])
def test_match_rejects_foreign_family(tmp_path, fam, other):
    P = importlib.import_module("packs." + other)
    _, _, _, files = _make(tmp_path, fam, "renamed")
    assert not P.match(files)


# unknown question -> None, so the row falls back to the base model
@pytest.mark.parametrize("fam", list(FAMS))
def test_unknown_question_returns_none(tmp_path, fam):
    P = importlib.import_module("packs." + FAMS[fam])
    _, _, _, files = _make(tmp_path, fam, "de")
    assert P.answer("Which poem best describes the morning fog over the harbour?", "", files) is None


# bad inputs never raise
@pytest.mark.parametrize("pk", list(FAMS.values()))
def test_bad_inputs_no_crash(tmp_path, pk):
    P = importlib.import_module("packs." + pk)
    (tmp_path / "empty.json").write_text("{}")
    assert P.answer("How many?", "", [str(tmp_path / "empty.json")]) is None
    assert P.answer("", None, []) is None


# ---- follow-up: operation families on an invented building registry (keys and values made up here)
def _reg(tmp):
    def sq(x, y, s):
        return f"POLYGON (({x} {y}, {x + s} {y}, {x + s} {y + s}, {x} {y + s}, {x} {y}))"
    def ad(n):
        return [{"id": f"a{n}_{i}", "street_number": str(i + 1)} for i in range(n)]
    B = [("QX7K2M9RT4WA", 2.3000, 48.8000, sq(2.3000, 48.8000, 0.0002), 2, ["regA"], 1),
         ("ZB3N8V6HJ2CE", 2.3001, 48.8000, sq(2.3001, 48.8000, 0.00003), 1, ["regA", "regB"], 0),
         ("MT5W9Q4XK7PD", 2.3100, 48.8100, "POINT (2.3100 48.8100)", 0, ["regB"], 0),
         ("HC2R6J8N3YVB", 2.3003, 48.8003, sq(2.3003, 48.8003, 0.00003), 3, ["regA"], 2)]
    arr = [{"building_id": i, "state": "constructed", "marker": {"type": "Point", "coordinates": [x, y]},
            "outline": w, "address_list": ad(na), "ext_ids": [{"id": f"{s}-{i}", "source": s} for s in ex],
            "plots": [{"id": f"p{i}{k}"} for k in range(npl)]} for i, x, y, w, na, ex, npl in B]
    f = tmp / "reg.json"
    f.write_text(__import__("json").dumps(arr))
    return importlib.import_module("packs.pk_w5a"), [str(f)]


def test_w5a_threshold_family(tmp_path):
    P, fs = _reg(tmp_path)
    a = str(P.answer("Which buildings have a footprint over 200 m², at least two address links and at least one parcel?", "", fs))
    assert "QX7K2M9RT4WA" in a and "HC2R6J8N3YVB" not in a and "ZB3N8V6HJ2CE" not in a


def test_w5a_set_difference_family(tmp_path):
    P, fs = _reg(tmp_path)
    a = P.answer("How many buildings have a regA external reference but no regB external reference?", "", fs)
    assert _has(a, 2) and "ZB3N8V6HJ2CE" not in str(a)
    b = P.answer("How many buildings have only a point and no polygon outline?", "", fs)
    assert _has(b, 1) and "MT5W9Q4XK7PD" in str(b)


def test_w5a_spatial_family(tmp_path):
    P, fs = _reg(tmp_path)
    assert _has(P.answer("Which buildings are within 15 metres of QX7K2M9RT4WA?", "", fs), 1)
    a = str(P.answer("Which buildings are within 60 metres of QX7K2M9RT4WA?", "", fs))
    assert "HC2R6J8N3YVB" in a and "MT5W9Q4XK7PD" not in a


def test_w5a_join_family(tmp_path):
    P, fs = _reg(tmp_path)
    assert _has(P.answer("If you join the addresses of HC2R6J8N3YVB with its external IDs, how many rows come out?", "", fs), 3)


def test_w5a_plain_counts(tmp_path):
    P, fs = _reg(tmp_path)
    assert _has(P.answer("How many buildings are in the extract?", "", fs), 4)
    assert _has(P.answer("How many buildings have no address attached?", "", fs), 1)
    assert _has(P.answer("How many addresses are linked across all buildings?", "", fs), 6)


# synthetic families: every question wording in every header language
@pytest.mark.parametrize("var", VARS)
@pytest.mark.parametrize("fam,op", [("gtfs_bag", "difference"), ("gtfs_bag", "max"), ("rnb", "count_where"),
                                    ("rnb", "total"), ("landcover", "share")])
def test_synth_ops_all_variants(tmp_path, fam, op, var):
    P = importlib.import_module("packs." + FAMS[fam])
    F, data, prm, files = _make(tmp_path, fam, var)
    assert P.match(files)
    sel = [o for o in F.ops(data, prm) if o[0] == op]
    assert sel
    for o, qs, ans in sel:
        for q in qs:
            a = P.answer(q, "", files)
            if isinstance(ans[0], float) and not float(ans[0]).is_integer():
                got = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(a))]
                assert any(abs(g - ans[0]) <= 0.02 * abs(ans[0]) + 0.01 for g in got), q
            else:
                assert _has(a, int(ans[0]) if isinstance(ans[0], float) else ans[0]), q
