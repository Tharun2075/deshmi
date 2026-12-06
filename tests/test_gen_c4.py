"""c4 generalisation tests for pk_w3b (load), pk_w7a (ifc) and the pk_w2a finders, on files we invent here.

Headers are renamed in two languages, questions are reworded; no Test data, ids or values are used.
"""
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytest

from packs import pk_w2a, pk_w3b, pk_w7a


def _nums(text):
    return [float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text or "")]


def _has_num(text, want, tol=0.01):
    return any(abs(v - want) <= max(tol, abs(want) * 0.002) for v in _nums(text))


# ---------------------------------------------------------------- load (pk_w3b)
LOAD_HEADERS = {
    "en": ("moment", "meter 21", "meter 22", "meter 23"),
    "de": ("Zeitpunkt", "Zaehler_21", "Zaehler_22", "Zaehler_23"),
}
# invented readings (kW per 15 min): two days of 96 rows, meter 23 is always biggest, meter 22 smallest
def _reading(i, k):
    return [10.0 + (i % 7), 1.0 + (i % 3) * 0.5, 40.0 + (i % 11)][k]


def _load_files(tmp_path, lang):
    h = LOAD_HEADERS[lang]
    t0 = dt.datetime(2041, 3, 9, 0, 15)
    lines = [";".join(f'"{x}"' for x in h)]
    for i in range(192):
        ts = (t0 + dt.timedelta(minutes=15 * i)).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f'"{ts}";' + ";".join(f"{_reading(i, k):.6f}".replace(".", ",") for k in range(3)))
    p = tmp_path / f"SRC_{lang}0a1b2c__series_{lang}.txt"
    p.write_text("\n".join(lines) + "\n")
    m = tmp_path / f"SRC_{lang}0a1b2c__meta.json"   # f3b: unit published in metadata, the pack no longer assumes kW
    m.write_text(json.dumps({"data": {"additional_info": {"summary": "Values are electrical power in kW."}}}))
    return [str(p), str(m)]


def _ans(pack, q, files):
    r = pack.answer(q, "", files)
    return (r or {}).get("answer")


@pytest.mark.parametrize("lang", ["en", "de"])
def test_load_peak_single_client_renamed(tmp_path, lang):
    files = _load_files(tmp_path, lang)
    assert pk_w3b.match(files)
    want = max(_reading(i, 2) for i in range(192))
    for q in ("What is the highest reading recorded for meter 23?",
              "Over the whole file, what was the maximum value logged by meter 23?"):
        a = _ans(pk_w3b, q, files)
        assert a and _has_num(a, want), (q, a)


@pytest.mark.parametrize("lang", ["en", "de"])
def test_load_total_energy_day(tmp_path, lang):
    files = _load_files(tmp_path, lang)
    rows = [i for i in range(192)
            if (dt.datetime(2041, 3, 9, 0, 15) + dt.timedelta(minutes=15 * i)).date() == dt.date(2041, 3, 10)]
    want = sum(_reading(i, 0) for i in rows) / 4
    a = _ans(pk_w3b, "How many kWh did meter 21 consume on 2041-03-10 in total?", files)
    assert a and _has_num(a, want, tol=0.05), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_load_rank_clients(tmp_path, lang):
    files = _load_files(tmp_path, lang)
    a = _ans(pk_w3b, "Which meter used the most energy across the entire period?", files)
    assert a and "23" in a, a
    a = _ans(pk_w3b, "Which meter had the lowest total consumption?", files)
    assert a and "22" in a.split(".")[0], a


def test_load_unknown_client_falls_back(tmp_path):
    files = _load_files(tmp_path, "en")
    assert _ans(pk_w3b, "What is the highest reading recorded for meter 99?", files) is None


# ---------------------------------------------------------------- ifc (pk_w7a)
SPACES = {"Ebene 0": [12.5, 30.25], "Ebene 1": [8.0, 41.75, 19.5]}


def _ifc_files(tmp_path, qname, prefix=""):
    out, n = [], 10
    out.append("#1=IFCPROJECT('p0',$,'Invented',$,$,$,$,$,$);")
    out.append("#2=IFCSITE('s0',$,'Site',$,$,$,$,$,.ELEMENT.,$,$,$,$,$);")
    out.append("#3=IFCBUILDING('b0',$,'House',$,$,$,$,$,.ELEMENT.,$,$,$);")
    out.append("#4=IFCRELAGGREGATES('a0',$,$,$,#1,(#2));")
    out.append("#5=IFCRELAGGREGATES('a1',$,$,$,#2,(#3));")
    st_ids, rel = [], []
    for k, name in enumerate(SPACES):
        sid = 6 + k
        st_ids.append(sid)
        out.append(f"#{sid}=IFCBUILDINGSTOREY('st{k}',$,'{name}',$,$,$,$,$,.ELEMENT.,{3.0 * k});")
    out.append(f"#9=IFCRELAGGREGATES('a2',$,$,$,#3,({','.join('#%d' % s for s in st_ids)}));")
    for k, (name, areas) in enumerate(SPACES.items()):
        ids = []
        for j, a in enumerate(areas):
            sp, qa, eq, rd = n, n + 1, n + 2, n + 3
            n += 4
            ids.append(sp)
            out.append(f"#{sp}=IFCSPACE('sp{k}{j}',$,'{prefix}X{k}{j}','Room',$,$,$,$,.ELEMENT.,.INTERNAL.,$);")
            out.append(f"#{qa}=IFCQUANTITYAREA('{qname}',$,$,{a},$);")
            out.append(f"#{eq}=IFCELEMENTQUANTITY('q{k}{j}',$,'Qto_SpaceBaseQuantities',$,$,(#{qa}));")
            out.append(f"#{rd}=IFCRELDEFINESBYPROPERTIES('r{k}{j}',$,$,$,(#{sp}),#{eq});")
        rel.append(f"#{n}=IFCRELAGGREGATES('g{k}',$,$,$,#{st_ids[k]},({','.join('#%d' % i for i in ids)}));")
        n += 1
    txt = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('x'),'2;1');\nFILE_NAME('m.ifc','2040-01-01',(''),(''),'t','t','');\n"
           "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n" + "\n".join(out + rel) + "\nENDSEC;\nEND-ISO-10303-21;\n")
    p = tmp_path / "SRC_ffee00__house.ifc"
    p.write_text(txt)
    return [str(p)]


@pytest.mark.parametrize("qname", ["NetFloorArea", "NettoGrundflaeche"])
def test_ifc_total_area_two_languages(tmp_path, qname):
    files = _ifc_files(tmp_path, qname)
    assert pk_w7a.match(files)
    want = sum(sum(v) for v in SPACES.values())
    for q in ("What is the total net floor area of all spaces?",
              "Add up the floor area of every room in the model: what is the combined figure?"):
        a = _ans(pk_w7a, q, files)
        assert a and _has_num(a, want), (q, a)


def test_ifc_count_spaces(tmp_path):
    files = _ifc_files(tmp_path, "NetFloorArea")
    a = _ans(pk_w7a, "How many rooms does the model hold?", files)
    assert a and _has_num(a, sum(len(v) for v in SPACES.values())), a


def test_ifc_area_pick_prefers_net_floor_not_wall():
    names = ["NetWallArea", "GrossFloorArea", "NetFloorArea"]
    assert pk_w7a._area_qty_pick(names, "total net floor area?") == "NetFloorArea"
    assert pk_w7a._area_qty_pick(["Wandflaeche"], "Gesamte Flaeche?") is None


# ---------------------------------------------------------------- pk_w2a finders (licence, partial extract)
@pytest.mark.parametrize("text,stem", [
    ("<gmd:otherConstraints>Open Data Commons ODbL 1.0 applies to this set</gmd:otherConstraints>", "ODbL"),
    ("<useLimitation>Nutzung nach Datenlizenz Beispiel - Namensnennung - Version 9.9</useLimitation>", "Datenlizenz"),
])
def test_licence_name_finder(text, stem):
    m = pk_w2a._licence_name(text)
    assert m and stem in m.group(1)


def test_licence_url_finder_and_none():
    t = 'see <a href="https://example.org/licenses/open-9.9">terms</a> and https://example.org/map'
    assert pk_w2a._licence_url(t).group(0).endswith("open-9.9")
    assert pk_w2a._licence_name("<abstract>Street trees of an invented town.</abstract>") is None


@pytest.mark.parametrize("text,want", [
    ("This file is a bounding box extract, not a city-wide register.", True),
    ("Dieser Datensatz ist ein Ausschnitt des Gebiets.", True),
    ("Complete register of all trees maintained by the parks office.", False),
])
def test_partial_extract_words(text, want):
    assert pk_w2a._has_any(text, pk_w2a._PARTIAL_WORDS) is want
