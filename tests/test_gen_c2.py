"""Fresh-data tests for packs pk_w4b (bike counts), pk_w5b (building energy records), pk_w6b (building loads).

Every table here is invented in the test (own values, own years, own header spellings in English and German),
and every question is our own wording. A pack must answer correctly or return None; never a wrong number.
"""
import csv
import datetime as dt
import json
import pathlib
import random
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest

from packs import pk_w4b, pk_w5b, pk_w6b


def _nums(ans):
    # standalone numbers only: digits glued to names ("m2", "flag=1") are labels, not values
    s = (ans or "").replace("\u202f", "")
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.=])-?\d[\d,]*(?:\.\d+)?(?![\w])", s)]


def _close(ans, want):
    return any(abs(v - want) <= max(0.006, 1e-3 * abs(want)) for v in _nums(ans))


def _write_csv(p, head, rows):
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)
    return p


def _ask(pack, q, files):
    files = [pathlib.Path(f) for f in files]
    if not pack.match(files):
        return None
    r = pack.answer(q, "", files)
    return (r or {}).get("answer")


# ---------------- bike: day + hour tables with a metadata catalogue ----------------
BIKE_HEAD = {
    "en": ["rec", "day_date", "season_no", "yr_flag", "month_no", "hour_of_day", "holiday_flag", "dow", "workday_flag",
           "sky_code", "temp_scaled", "apparent_temp_scaled", "humidity_scaled", "wind_scaled",
           "casual_riders", "registered_riders", "rentals_total"],
    "de": ["nr", "datum", "jahreszeit", "jahr", "monat", "stunde", "feiertag", "wochentag", "arbeitstag",
           "wetterlage", "temperatur", "gefuehlte_temperatur", "luftfeuchte", "windgeschwindigkeit",
           "gelegentlich", "registriert", "anzahl"],
}
BIKE_DESC = ["instant", "dteday", "season", "yr", "mnth", "hr", "holiday", "weekday", "workingday", "weathersit",
             "temp", "atemp", "hum", "windspeed", "casual", "registered", "cnt"]


def _bike(tmp_path, lang):
    rnd = random.Random(7)
    head = BIKE_HEAD[lang]
    start, days = dt.date(2041, 5, 20), 30
    hours, daily = [], []
    for i in range(days):
        d = start + dt.timedelta(days=i)
        wd = (d.weekday() + 1) % 7
        work = int(wd not in (0, 6))
        hol = int(i == 10)
        c_sum = r_sum = 0
        for h in range(24):
            peak = 40 if h in (8, 17) else (25 if 10 <= h <= 19 else 3)
            c, r = rnd.randint(0, 5) + peak // 5, rnd.randint(0, 10) + peak
            c_sum, r_sum = c_sum + c, r_sum + r
            hours.append([len(hours) + 1, d.isoformat(), 2, 0, d.month, h, hol, wd, work, 1,
                          0.5, 0.5, 0.6, 0.2, c, r, c + r])
        daily.append([i + 1, d.isoformat(), 2, 0, d.month, hol, wd, work, 1, 0.5, 0.5, 0.6, 0.2,
                      c_sum, r_sum, c_sum + r_sum])
    day_head = [h for k, h in enumerate(head) if k != 5]
    dp = _write_csv(tmp_path / "riders_daily.csv", day_head, daily)
    hp = _write_csv(tmp_path / "riders_hourly.csv", head, hours)
    meta = {"data": {"name": "Invented rider counts", "variables": [
        {"name": n, "role": "Feature", "type": "Integer", "description": dsc} for n, dsc in zip(head, BIKE_DESC)]}}
    mp = tmp_path / "riders_meta.json"
    mp.write_text(json.dumps(meta))
    return [dp, hp, mp], daily, hours


@pytest.mark.parametrize("lang", ["en", "de"])
def test_bike_month_total(tmp_path, lang):
    files, daily, _ = _bike(tmp_path, lang)
    want = sum(r[-1] for r in daily if r[1].startswith("2041-06"))
    a = _ask(pk_w4b, "Adding every rental recorded in June 2041 together, what is the total?", files)
    assert a is None or _close(a, want), a
    assert a is not None


@pytest.mark.parametrize("lang", ["en", "de"])
def test_bike_busiest_hour_on_average(tmp_path, lang):
    files, _, hours = _bike(tmp_path, lang)
    by = {}
    for r in hours:
        by.setdefault(r[5], []).append(r[-1])
    want = max(by, key=lambda h: sum(by[h]) / len(by[h]))
    a = _ask(pk_w4b, "Averaged across all days, which hour sees the most rentals?", files)
    assert a is None or re.search(rf"\b0?{want}\b", a), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_bike_days_over_threshold(tmp_path, lang):
    files, daily, _ = _bike(tmp_path, lang)
    cut = sorted(r[-1] for r in daily)[len(daily) // 2]
    want = sum(1 for r in daily if r[-1] > cut)
    a = _ask(pk_w4b, f"Count the days whose total rentals were more than {cut}.", files)
    assert a is not None and _close(a, want), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_bike_flag_mean(tmp_path, lang):
    files, daily, _ = _bike(tmp_path, lang)
    rows = [r[-1] for r in daily if r[7] == 1]
    want = sum(rows) / len(rows)
    a = _ask(pk_w4b, "What is the mean number of daily rentals on a working day?", files)
    assert a is None or _close(a, want), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_bike_peak_date(tmp_path, lang):
    files, daily, _ = _bike(tmp_path, lang)
    best = max(daily, key=lambda r: r[-1])
    a = _ask(pk_w4b, "On which date was the highest daily rental total recorded?", files)
    assert a is None or best[1] in a or dt.date.fromisoformat(best[1]).strftime("%B") in a, a


# ---------------- building energy records (one CSV, one row per building) ----------------
REC_HEAD = {
    "en": ["building_code", "use_type", "gross_area_m2", "heat_energy_kwh", "power_use_kwh", "weather_station",
           "energy_use_intensity", "label_class"],
    "de": ["gebaeude_kennung", "nutzungsart", "nutzflaeche", "heizenergie_kwh", "strombedarf", "klimadatei",
           "energieintensitaet", "effizienzklasse"],
}


def _rec(tmp_path, lang):
    rnd = random.Random(11)
    kinds = ["Office", "School", "Clinic"]
    rows = []
    for i in range(23):
        area = round(rnd.uniform(800, 9000), 1)
        heat, elec = round(area * rnd.uniform(5, 30), 1), round(area * rnd.uniform(20, 50), 1)
        rows.append([f"Q{9100 + 7 * i}", kinds[i % 3], area, heat, elec, "WX_77.epw",
                     round((heat + elec) / area, 2), "ABC"[i % 3]])
    return [_write_csv(tmp_path / "estate_energy.csv", REC_HEAD[lang], rows)], rows


@pytest.mark.parametrize("lang", ["en", "de"])
def test_rec_count(tmp_path, lang):
    files, rows = _rec(tmp_path, lang)
    a = _ask(pk_w5b, "How many buildings are listed in the file?", files)
    assert a is not None and _close(a, len(rows)), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_rec_min_id(tmp_path, lang):
    files, rows = _rec(tmp_path, lang)
    best = min(rows, key=lambda r: r[6])
    a = _ask(pk_w5b, "Which building has the lowest energy use intensity?", files)
    assert a is None or best[0] in a, a
    assert a is not None


@pytest.mark.parametrize("lang", ["en", "de"])
def test_rec_sum(tmp_path, lang):
    files, rows = _rec(tmp_path, lang)
    a = _ask(pk_w5b, "Summed up over every building, what is the heating energy total?", files)
    assert a is not None and _close(a, sum(r[3] for r in rows)), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_rec_mean_where(tmp_path, lang):
    files, rows = _rec(tmp_path, lang)
    sub = [r[2] for r in rows if r[1] == "School"]
    a = _ask(pk_w5b, "For School buildings, what is the average floor area?", files)
    assert a is None or _close(a, sum(sub) / len(sub)), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_rec_count_where(tmp_path, lang):
    files, rows = _rec(tmp_path, lang)
    a = _ask(pk_w5b, "How many Clinic buildings are there?", files)
    assert a is None or _close(a, sum(1 for r in rows if r[1] == "Clinic")), a


# ---------------- building loads (plain table of design features + two loads) ----------------
LOAD_HEAD = {
    "en": ["compactness_ratio", "envelope_surface", "wall_surface", "roof_surface", "building_height", "facing",
           "window_area", "window_area_distribution", "heat_load", "cool_load"],
    "de": ["kompaktheit", "oberflaeche", "wandflaeche", "dachflaeche", "hoehe", "ausrichtung",
           "verglasungsflaeche", "verglasungsverteilung", "heizlast", "kuehllast"],
    "coded": ["X1", "X2", "X3", "X4", "X5", "X6", "X7", "X8", "Y1", "Y2"],
}


def _loads(tmp_path, lang):
    rnd = random.Random(3)
    rows = []
    for i in range(37):
        rows.append([round(rnd.uniform(0.6, 0.98), 2), 600.0, 300.0, 150.0, rnd.choice([3.5, 7.0]), 2 + i % 4,
                     rnd.choice([0.0, 0.1, 0.25]), i % 6, round(rnd.uniform(6, 44), 2), round(rnd.uniform(10, 48), 2)])
    return [_write_csv(tmp_path / "design_loads.csv", LOAD_HEAD[lang], rows)], rows


@pytest.mark.parametrize("lang", ["en", "de"])
def test_loads_mean(tmp_path, lang):
    files, rows = _loads(tmp_path, lang)
    a = _ask(pk_w6b, "Across all variants, what is the average heating load?", files)
    assert a is not None and _close(a, sum(r[8] for r in rows) / len(rows)), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_loads_max(tmp_path, lang):
    files, rows = _loads(tmp_path, lang)
    a = _ask(pk_w6b, "What is the highest cooling load in this table?", files)
    assert a is not None and _close(a, max(r[9] for r in rows)), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_loads_count_where(tmp_path, lang):
    files, rows = _loads(tmp_path, lang)
    a = _ask(pk_w6b, "How many samples have orientation 3?", files)
    assert a is not None and _close(a, sum(1 for r in rows if r[5] == 3)), a


@pytest.mark.parametrize("lang", ["en", "de"])
def test_loads_count(tmp_path, lang):
    files, rows = _loads(tmp_path, lang)
    a = _ask(pk_w6b, "How many simulated rows does the data hold?", files)
    assert a is not None and _close(a, len(rows)), a


def test_loads_coded_headers_decline(tmp_path):
    # X1..Y2 headers carry no meaning without a catalogue: the pack must not guess
    files, _ = _loads(tmp_path, "coded")
    assert _ask(pk_w6b, "What is the average heating load?", files) is None


def test_loads_threshold_not_taken_as_equality(tmp_path):
    files, _ = _loads(tmp_path, "en")
    a = _ask(pk_w6b, "How many samples have orientation above 3?", files)
    assert a is None or not re.search(r"=\s*3\b", a), a
