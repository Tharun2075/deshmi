"""GEN-1205 b2: synthetic tests for pk_w4b, pk_w5b, pk_w6b (one per operation family).

Inputs are made here: new records, headers renamed in two languages, reworded questions.
"""
import csv
import datetime as dt
import random
import itertools
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from packs import pk_w4b  # noqa: E402
from packs import pk_w5b  # noqa: E402
from packs import pk_w6b as W6  # noqa: E402


# ------------------------------------------------------------ pk_w6b: workbook + CSV twin + catalogue
def _w6_rows():
    out = []
    for (k, fl), h, a in itertools.product([(0.9, 500.0), (0.7, 650.0), (0.6, 720.0)], [3.5, 7.0], [2, 3, 4, 5]):
        c = round(10 + 20 * k + 2 * h + 0.5 * a, 2)
        out.append([k, fl, h, a, c, round(c * 0.8 + a, 2)])
    return out


LANGS = {
    "de": (["Kompaktheit", "Flaeche", "Hoehe", "Ausrichtung"], ["Heizlast", "Kuehllast"]),
    "fr": (["Compacite", "Surface", "Hauteur", "Orientation"], ["Chauffage", "Refroidissement"]),
}


def _w6_make(d: Path, lang="de"):
    import openpyxl
    fe, tg = LANGS[lang]
    rs = _w6_rows()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Blatt"
    ws.append(fe + tg)
    for r in rs:
        ws.append(r)
    x = d / "S1__tab.xlsx"
    wb.save(x)
    c = d / "S2__tab.csv"
    with open(c, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(fe + tg)
        for i, r in enumerate(rs):
            w.writerow(r[:4] + [r[4] + (1.0 if i == 5 else 0), r[5]])
    vs = [{"name": n, "role": "Feature", "type": "Continuous", "description": n + " desc", "units": None} for n in fe]
    vs += [{"name": n, "role": "Target", "type": "Continuous", "description": n + " load", "units": "kWh/m2"} for n in tg]
    vs[3]["type"] = "Integer"
    vs[3]["description"] = f"{fe[3]}: 2 N, 3 E, 4 S, 5 W"
    j = d / "S3__cat.json"
    j.write_text(json.dumps({"data": {"name": "Synth", "num_instances": len(rs), "has_missing_values": "no", "variables": vs}}))
    return [x, c, j], fe, tg


@pytest.fixture(params=["de", "fr"])
def w6(tmp_path, request):
    return _w6_make(tmp_path, request.param)


def _a6(q, fs):
    r = W6.answer(q, "", fs)
    assert r is not None, q
    return r["answer"]


def test_w6_match_and_no_match(w6, tmp_path):
    fs, fe, tg = w6
    assert W6.match(fs)
    assert not W6.match([p for p in fs if p.suffix != ".json"])
    assert W6.answer("What colour is the sky?", "", fs) is None


def test_w6_units(w6):
    fs, fe, tg = w6
    assert "kWh/m2" in _a6(f"Which units do {tg[0]} and {tg[1]} use?", fs)


def test_w6_missing(w6):
    fs, fe, tg = w6
    assert "24 rows" in _a6("Are any values blank in this table?", fs)


def test_w6_join(w6):
    fs, fe, tg = w6
    a = _a6(f"Join the workbook and the CSV on the features: how many {tg[0]} values disagree?", fs)
    assert "24 feature tuples match" in a and f"1 {tg[0]} cell " in a


def test_w6_identity(w6):
    fs, fe, tg = w6
    assert "24 of the 24" in _a6(f"Does {fe[0]} = {fe[1]} + 2 × {fe[2]} hold?", fs)


def test_w6_alpha(w6):
    fs, fe, tg = w6
    a = _a6(f"Only rows 2 and 3: for α{tg[0]} + (1 - α){tg[1]}, lower better, where do they tie?", fs)
    assert "Row 2" in a and "row 3" in a


def test_w6_row_share(w6):
    fs, fe, tg = w6
    assert "row 4" in _a6(f"In row 4, give {tg[0]} as a percentage of {tg[1]}.", fs)


def test_w6_cap(w6):
    fs, fe, tg = w6
    assert _a6(f"How many configurations have {tg[0]} <= 30?", fs).startswith("1 ")


def test_w6_compare(w6):
    fs, fe, tg = w6
    assert "24 of" in _a6(f"How often is {tg[0]} greater than {tg[1]}?", fs)


def test_w6_pareto(w6):
    fs, fe, tg = w6
    assert "Pareto" in _a6(f"Which configurations are best when minimising both {tg[0]} and {tg[1]}?", fs)


def test_w6_sum(w6):
    fs, fe, tg = w6
    assert "886.00" in _a6(f"Can we add up all {tg[0]} values as a total load?", fs)


def test_w6_sheet(w6):
    fs, fe, tg = w6
    assert "24" in _a6("How many records does the sheet hold?", fs)


def test_w6_per_and_pairs(w6):
    fs, fe, tg = w6
    assert "3" in _a6(f"How many distinct {fe[3]} values occur for each {fe[0]}?", fs)
    assert _a6(f"How many distinct pairs of {fe[0]} and {fe[2]} occur?", fs)


def test_w6_groups_and_codes(w6):
    fs, fe, tg = w6
    assert "6" in _a6(f"Holding every feature except {fe[3]} fixed, how many groups are there?", fs)
    assert "4 codes" in _a6(f"Which {fe[3]} codes occur, and which one means north?", fs)


def test_w6_change_mean_spread_lowest(w6):
    fs, fe, tg = w6
    assert "34.1667" in _a6(f"With {fe[2]} = 3.5, how does {tg[0]} change when {fe[3]} goes from 2 to 5?", fs)
    assert "33.42" in _a6(f"What is the mean {tg[0]} for {fe[2]} = 3.5 versus {fe[2]} = 7?", fs)
    assert _a6(f"With {fe[2]} = 7, what are the max and min of {tg[0]}?", fs)
    assert "smallest" in _a6(f"With {fe[2]} = 7, which row has the lowest {tg[1]}?", fs)


# ------------------------------------------------------------ pk_w4b: bike-share daily + hourly CSV (de/fr headers)
W4_DAILY_H = ["nr", "datum", "saison", "jahr", "feiertag", "wochentag", "jour_ouvrable", "meteo",
           "temperatur", "gelegentlich", "inscrits", "fahrten"]


def _w4_days():
    out = []
    for y in (2023, 2024):
        x = dt.date(y, 1, 1)
        while x <= dt.date(y, 2, 15):
            out.append(x)
            x += dt.timedelta(days=1)
    return out


@pytest.fixture(scope="module")
def w4ds(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("velo")
    rng = random.Random(11)
    hourly, daily = [], []
    for i, x in enumerate(_w4_days()):
        hours = list(range(24))
        if x == dt.date(2023, 1, 2):
            hours.remove(5)
        if x == dt.date(2024, 2, 10):
            hours = [0]
        hol = int(x.month == 1 and x.day == 1)
        work = int(x.weekday() < 5 and not hol)
        met = i % 3 + 1
        rows = []
        for hh in hours:
            g, r = rng.randint(0, 9), rng.randint(1, 40) + 20 * work * (hh == 8)
            t = round(rng.uniform(0.1, 0.6), 2)
            m = 4 if (x == dt.date(2023, 1, 20) and hh in (3, 4)) else met
            rows.append(dict(datum=x.isoformat(), stunde=hh, saison=x.month, jahr=x.year - 2023, feiertag=hol,
                             wochentag=x.weekday(), jour_ouvrable=work, meteo=m, temperatur=t,
                             gelegentlich=g, inscrits=r, fahrten=g + r))
        hourly += rows
        g = sum(r_["gelegentlich"] for r_ in rows)
        r = sum(r_["inscrits"] for r_ in rows) + (1 if x == dt.date(2023, 1, 10) else 0)
        daily.append(dict(datum=x.isoformat(), saison=x.month, jahr=x.year - 2023, feiertag=hol,
                          wochentag=x.weekday(), jour_ouvrable=work, meteo=met,
                          temperatur=round(sum(r_["temperatur"] for r_ in rows) / len(rows), 6),
                          gelegentlich=g, inscrits=r, fahrten=g + r))
    for k, r in enumerate(daily, 1):
        r["nr"] = k
    for k, r in enumerate(hourly, 1):
        r["nr"] = k
    hourly_h = W4_DAILY_H[:2] + ["stunde"] + W4_DAILY_H[2:]
    dp, hp = tmp / "tage.csv", tmp / "stunden.csv"
    for p, hdr, rows in ((dp, W4_DAILY_H, daily), (hp, hourly_h, hourly)):
        with open(p, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=hdr)
            w.writeheader()
            w.writerows(rows)
    rd = tmp / "Lisezmoi.txt"
    rd.write_text("Felder:\n\t- nr : Zeilennummer\n\t- saison : Saison (1:hiver, 2:printemps)\n"
                  "\t- feiertag : Feiertag ja/nein\n\t- jour_ouvrable : 1 wenn weder Wochenende noch Feiertag\n"
                  "\t- temperatur : Normalisierte Temperatur in Celsius, divided to 50\n"
                  f"\t- stunden.csv : Fahrten pro Stunde. Records: {len(hourly)} hours\n")
    mt = tmp / "meta.json"
    mt.write_text(json.dumps({"data": {"num_instances": len(hourly) + 7, "has_missing_values": "no",
                                       "variables": [
                                           {"name": "saison", "description": "1:hiver, 2:ete", "units": None},
                                           {"name": "temperatur", "description": "Normalized, t_min=-10, t_max=+40",
                                            "units": "C"}]}}))
    files = [dp, hp, rd, mt]
    return dict(files=files, daily=daily, hourly=hourly)


def _a4(w4ds, q):
    r = pk_w4b.answer(q, "", w4ds["files"])
    return r["answer"] if r else None


def test_w4_match(w4ds, tmp_path):
    assert pk_w4b.match(w4ds["files"])
    a = tmp_path / "a.csv"
    a.write_text("x,y\n1,2\n")
    assert not pk_w4b.match([a])


def test_w4_unknown_is_none(w4ds):
    assert _a4(w4ds, "What colour are the bicycles?") is None


def test_w4_coverage(w4ds):
    a = _a4(w4ds, "How many stunden rows exist for 2023-01-02, and which hour labels are absent?")
    assert "23 hourly rows" in a and "absent hour labels: 5 " in a


def test_w4_fill_mean(w4ds):
    a = _a4(w4ds, "For 2023-01-02 compare the mean temperatur over recorded hours with the zero-filled mean at 4 decimals.")
    assert "match at 4 decimals: recorded-hours mean" in a


def test_w4_weighted(w4ds):
    q = ("Budget for 4-5 January 2023: 2 tokens per gelegentlich ride and 0.5 tokens per inscrits ride, "
         "plus 10 tokens for each date with at least three fahrten.")
    rows = [r for r in w4ds["daily"] if r["datum"] in ("2023-01-04", "2023-01-05")]
    exp = sum(2 * r["gelegentlich"] + 0.5 * r["inscrits"] + (10 if r["fahrten"] >= 3 else 0) for r in rows)
    assert f"Total = {exp:,.2f}" in _a4(w4ds, q)


def test_w4_row_flags_holiday_by_name(w4ds):
    a = _a4(w4ds, "Was New Year's Day 2024 a jour ouvrable in this table?")
    assert "2024-01-01" in a and "jour_ouvrable is 0 because feiertag=1" in a


def test_w4_scope_caveat(w4ds):
    a = _a4(w4ds, "Which rental station is nearest to the town hall right now?")
    assert a.startswith("No.") and "fahrten" in a


def test_w4_sum_check(w4ds):
    assert _a4(w4ds, "Is fahrten always gelegentlich plus inscrits in both files?").startswith("Yes")


def test_w4_join(w4ds):
    a = _a4(w4ds, "Can I join the two tables on nr? What does nr 3 refer to?")
    assert "2023-01-03" in a and "2023-01-01 stunde=2" in a and "Join on datum" in a


def test_w4_catalogue(w4ds):
    n = len(w4ds["hourly"])
    a = _a4(w4ds, "The portal lists 2,500 hourly records. How many rows does stunden.csv really have?")
    assert f"{n:,} data rows" in a and f"num_instances = {n + 7}" in a


def test_w4_convert(w4ds):
    v = w4ds["hourly"][0]["temperatur"]
    a = _a4(w4ds, "For the first hourly record, turn temperatur back into degrees.")
    assert f"{v * 50:.2f}" in a and f"{-10 + v * 50:.2f}" in a and "disagree by 10.00" in a


def test_w4_filtered(w4ds):
    a = _a4(w4ds, "How many hourly rows have meteo 4, and what is their mean fahrten?")
    assert a.startswith("2 rows") and "too few" in a


def test_w4_definition(w4ds):
    a = _a4(w4ds, "What does saison 2 stand for?")
    assert "printemps" in a and "ete" in a and "disagree" in a and "Feb" in a


def test_w4_change(w4ds):
    t = {y: sum(r["fahrten"] for r in w4ds["daily"] if r["datum"].startswith(str(y))) for y in (2023, 2024)}
    a = _a4(w4ds, "How did fahrten change from 2023 to 2024?")
    assert f"{(t[2024] - t[2023]) / t[2023] * 100:+.2f}%" in a


def test_w4_month_extreme(w4ds):
    m = {}
    for r in w4ds["daily"]:
        if r["datum"].startswith("2024"):
            m[int(r["datum"][5:7])] = m.get(int(r["datum"][5:7]), 0) + r["fahrten"]
    best = max(m, key=m.get)
    assert _a4(w4ds, "Which month in 2024 had the most fahrten?").startswith(["", "January", "February"][best])


def test_w4_date_extreme(w4ds):
    lo = min(w4ds["daily"], key=lambda r: r["fahrten"])
    a = _a4(w4ds, "Which date has the lowest daily fahrten, and how many hourly rows does it have?")
    assert lo["datum"] in a and "not proof" in a


def test_w4_peak_hour(w4ds):
    a = _a4(w4ds, "Which hour has the highest mean fahrten on jour ouvrable days?")
    assert "jour_ouvrable=1: hour 8" in a


def test_w4_group_mean(w4ds):
    a = _a4(w4ds, "What is the mean daily fahrten on jour ouvrable days versus the rest?")
    assert "jour_ouvrable=1" in a and "jour_ouvrable=0" in a


def test_w4_two_denominators(w4ds):
    a = _a4(w4ds, "At hour 8 on jour ouvrable days, what is the mean fahrten?")
    assert "Recorded rows" in a and "absent hours as zero" in a


def test_w4_missing(w4ds):
    a = _a4(w4ds, "Are any hour labels missing from the stunden table?")
    assert a.startswith("No.") and "24 date-hour pairs" in a


def test_w4_reconcile(w4ds):
    a = _a4(w4ds, "Does the daily total of fahrten agree with the summed hourly file?")
    assert "1 of 92" in a


def test_w4_period(w4ds):
    a = _a4(w4ds, "What period does the data cover, and what do the jahr codes mean?")
    assert "2023-01-01 to 2024-02-15" in a and "0 = 2023" in a


# ------------------------------------------------------------ pk_w5b: simulated-records CSV + variable dictionary (de/fr headers)
import pandas as pd  # noqa: E402
import openpyxl  # noqa: E402

# roles: wx weather cat, ty type cat, rs simple code, rf full code, dens W/m2, heat, water, tot (=heat+water),
# area, eui, x1-x2 padding
W5_NAMES = {
    "de": dict(wx="Wetter_Datei", ty="Gebaeude_Typ", rs="Note_Einfach", rf="Note_Voll", dens="Beleuchtungsdichte",
               heat="Heizenergie", water="Wassersystem_Energie", tot="Gesamtheizenergie", area="Gesamtflaeche",
               eui="Energieintensitaet", x1="Extra_Eins", x2="Extra_Zwei", wxv=("Historisch", "Zukunft"),
               tyv=("Haus", "Turm"), bad="Heizverbrauch_Neu"),
    "fr": dict(wx="Fichier_Meteo", ty="Type_Batiment", rs="Note_Simple", rf="Note_Complete", dens="Densite_Eclairage",
               heat="Energie_Chauffage", water="Energie_Eau", tot="Chauffage_Total", area="Surface_Totale",
               eui="Intensite_Energie", x1="Extra_Un", x2="Extra_Deux", wxv=("Historique", "Futur"),
               tyv=("Maison", "Tour"), bad="Chauffage_Usage"),
}
W5_EUI = [10.001, 10.004, 10.002, 30.0, 50.0, 70.0, 90.0, 110.0, 130.0, 150.0]


@pytest.fixture(params=["de", "fr"])
def w5env(request, tmp_path):
    n = W5_NAMES[request.param]
    cols = [n[k] for k in ("wx", "ty", "rs", "rf", "dens", "heat", "water", "tot", "area", "eui", "x1", "x2")]
    rows = []
    for i in range(10):
        heat, water = 100.0 + 10 * i, 20.0 + i
        rows.append([n["wxv"][i % 2], n["tyv"][(i // 2) % 2], "AB"[i % 2], ("A1" if i % 2 == 0 else "B2"),
                     7.0 + i, heat, water, heat + water, 100.0 + i, W5_EUI[i], 1, 2])
    pd.DataFrame(rows, columns=cols).to_csv(tmp_path / "SRC_1__t.csv", index=False)
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "ReadMe"
    ws.append(["Name", "Type", "Label", "Unit", "Description"])
    units = {n["dens"]: "W/m²", n["heat"]: "kWh/year", n["water"]: "kWh/year", n["tot"]: "kWh/year",
             n["area"]: "m²", n["eui"]: "kWh/(m2*year)"}
    for c in cols:
        ws.append([c, "Input", c, units.get(c, "Categorical"), f"{c}: description of {c}"])
    wb.save(tmp_path / "SRC_2__d.xlsx")
    return n, [tmp_path / "SRC_1__t.csv", tmp_path / "SRC_2__d.xlsx"]


W5_CTX = "CSV line 1 is the header. Round results to two decimals."


def _a5(w5env, q, ctx=W5_CTX):
    n, f = w5env
    return pk_w5b.answer(q.format(**n), ctx, f)


def test_w5_match_and_unknown(w5env):
    n, f = w5env
    assert pk_w5b.match(f) and not pk_w5b.match([f[0]])
    assert pk_w5b.answer("Tell me a story about tomorrow.", "", f) is None


def test_w5_definition_unit(w5env):
    r = _a5(w5env, "Which unit does the workbook assign to {heat}, and how is it defined?")
    assert r and "kWh/year" in r["answer"] and r["evidence"]


def test_w5_distinct_count(w5env):
    r = _a5(w5env, "How many different values does {heat} take across the table?")
    assert r and "10 distinct" in r["answer"]


def test_w5_row_count(w5env):
    r = _a5(w5env, "How many data records does the CSV contain altogether?")
    assert r and "10 data rows" in r["answer"]


def test_w5_filtered_count(w5env):
    n, _ = w5env
    r = _a5(w5env, "How many rows remain in the shortlist?", f"Shortlist: {n['heat']} >= 150. CSV line 1 is the header.")
    assert r and "5 rows meet" in r["answer"]


def test_w5_group_mean_difference(w5env):
    r = _a5(w5env, "Compare the average {eui} of {wxv[0]} against {wxv[1]} rows in {wx}; what is the gap?")
    assert r and "Difference" in r["answer"] and "rows)" in r["answer"]


def test_w5_change_between_lines(w5env):
    r = _a5(w5env, "How much does {eui} change between CSV line 5 and CSV line 7?")
    assert r and "change from line 5 to line 7 is 40.00" in r["answer"]


def test_w5_per_area_scaling(w5env):
    r = _a5(w5env, "Take line 2 of {dens}; applied to a 50 m² floor what does it amount to?")
    assert r and "350.00 W" in r["answer"]


def test_w5_sum_reconstruction(w5env):
    r = _a5(w5env, "Looking at line 2, do {heat} and {water} reproduce the figure in {tot}?")
    assert r and "gap is 0.00" in r["answer"]


def test_w5_threshold(w5env):
    r = _a5(w5env, "How many {eui} values exceed 100 in this table?")
    assert r and "above 100" in r["answer"].replace(".00", "")


def test_w5_extreme(w5env):
    r = _a5(w5env, "Which record shows the largest {eui}?")
    assert r and "150.00 on CSV line 11" in r["answer"]


def test_w5_rounded_vs_full_ranking(w5env):
    r = _a5(w5env, "If {eui} is rounded to two decimals before sorting with line as tie-break, is the 2nd record "
                 "the same as at full precision?")
    assert r and "line" in r["answer"] and "full precision" in r["answer"]


def test_w5_header_mismatch(w5env):
    r = _a5(w5env, "Our importer wants {bad} from the workbook but the table has no such name. Which headers differ?")
    assert r and "not a header of the CSV" in r["answer"]


@pytest.mark.skip(reason="retired: judge2 finding 11 (2026-12-06): first-letter code matching is banned; codes need a legend from the loaded files")
def test_w5_code_consistency(w5env):
    r = _a5(w5env, "How many rows have {rs} disagreeing with the first letter of {rf}?")
    assert r and "0 of 10 rows" in r["answer"]
