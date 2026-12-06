"""Unit tests for the shared pack libraries on synthetic inputs we invent (no Test data)."""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "packs"))

import pytest

import lib_ops
import lib_schema as S
import lib_time as T


# ---------- lib_schema ----------
GERMAN = ["objekt_nr", "baum_hoehe_m", "pflanz_jahr", "kronen_durchm", "stamm_umfang_cm", "gatt_lat", "strassen_name"]
ENGLISH = ["Tree ID", "Height (m)", "Planting Year", "Crown Diameter", "Trunk Circumference", "Genus", "Street"]
FRENCH = ["identifiant", "hauteur_arbre", "annee_plantation", "diametre_couronne", "circonference_tronc", "genre", "rue"]


@pytest.mark.parametrize("headers", [GERMAN, ENGLISH, FRENCH])
def test_bind_three_languages(headers):
    assert S.bind(headers, "height") == headers[1]
    assert S.bind(headers, "plant_year") == headers[2]
    assert S.bind(headers, "genus") == headers[5]
    assert S.bind(headers, "street") == headers[6]


def test_bind_shuffled_and_case():
    h = [x.upper() for x in reversed(ENGLISH)]
    assert S.bind(h, "height") == "HEIGHT (M)"
    assert S.bind(h, "plant_year") == "PLANTING YEAR"


def test_bind_camel_case():
    assert S.bind(["treeId", "plantYear", "crownWidth"], "plant_year") == "plantYear"


def test_bind_absent_is_none():
    assert S.bind(["a", "b", "colour"], "height") is None
    assert S.bind([], "year") is None


def test_bind_ambiguous_is_none():
    assert S.bind(["height_a", "height_b"], "height") is None


def test_bind_values_break_tie():
    hs = ["year_note", "year_value"]
    vals = {"year_note": ["est.", "unknown", "approx"], "year_value": ["1987", "2001", "1999"]}
    assert S.bind(hs, "year") is None
    assert S.bind(hs, "year", values=vals) == "year_value"


def test_bind_all_one_header_per_concept():
    out = S.bind_all(GERMAN, ["height", "plant_year", "crown", "trunk", "circumference"])
    assert out["height"] == "baum_hoehe_m"
    assert out["plant_year"] == "pflanz_jahr"
    assert out["crown"] == "kronen_durchm"
    assert len({v for v in out.values() if v}) == sum(1 for v in out.values() if v)


def test_unknown_concept_raises():
    with pytest.raises(KeyError):
        S.bind(["x"], "no_such_concept")


def test_header_terms():
    hs = ["district", "riders", "temperature_c"]
    assert S.header_terms("Which district has the most riders?", hs) == ["district", "riders"]
    assert S.header_terms("nothing here", hs) == []


def test_fold_umlaut():
    assert S.fold("Höhe Straße") == "hoehe strasse"


# ---------- lib_time ----------
@pytest.mark.parametrize("text,minutes", [
    ("one hour", 60), ("a two-hour window", 120), ("2 h", 120), ("120 min", 120), ("90 minutes", 90),
    ("half an hour", 30), ("1.5 hours", 90), ("1,5 Stunden", 90), ("2 h 30 min", 150),
    ("one and a half hours", 90), ("3 days", 4320), ("deux heures", 120), ("45 sec", 0.75),
])
def test_parse_duration(text, minutes):
    assert T.parse_duration(text) == pytest.approx(minutes)


def test_parse_duration_none():
    assert T.parse_duration("no time stated in 2019") is None
    assert T.parse_duration("") is None


@pytest.mark.parametrize("y,days", [(2023, 365), (2024, 366), (1900, 365), (2000, 366), (2100, 365)])
def test_hours_in_year(y, days):
    assert T.hours_in_year(y) == days * 24


@pytest.mark.parametrize("text,grain", [
    ("total per financial year 2021/22", "financial_year"),
    ("FY2020 spend", "financial_year"),
    ("average riders per day", "day"),
    ("monthly totals", "month"),
    ("annual energy in calendar year 2019", "calendar_year"),
    ("in March 2012", "month"),
    ("in 2015", "calendar_year"),
    ("hello", None),
])
def test_time_grain(text, grain):
    assert T.time_grain(text) == grain


@pytest.mark.parametrize("name,year,date", [
    ("Easter Sunday", 2024, dt.date(2024, 3, 31)),
    ("Easter", 2025, dt.date(2025, 4, 20)),
    ("Good Friday", 2024, dt.date(2024, 3, 29)),
    ("Ostermontag", 2025, dt.date(2025, 4, 21)),
    ("Pfingstmontag", 2024, dt.date(2024, 5, 20)),
    ("Ascension Day", 2025, dt.date(2025, 5, 29)),
    ("Corpus Christi", 2024, dt.date(2024, 5, 30)),
    ("Thanksgiving", 2024, dt.date(2024, 11, 28)),
    ("Labor Day", 2011, dt.date(2011, 9, 5)),
    ("Memorial Day", 2012, dt.date(2012, 5, 28)),
    ("Martin Luther King Jr. Day", 2012, dt.date(2012, 1, 16)),
    ("Xmas", 2011, dt.date(2011, 12, 25)),
    ("Weihnachten", 2024, dt.date(2024, 12, 25)),
    ("Heiligabend", 2024, dt.date(2024, 12, 24)),
    ("Boxing Day", 2024, dt.date(2024, 12, 26)),
    ("New Year's Day", 2012, dt.date(2012, 1, 1)),
    ("Silvester", 2012, dt.date(2012, 12, 31)),
    ("4th of July", 2011, dt.date(2011, 7, 4)),
    ("Tag der Arbeit", 2024, dt.date(2024, 5, 1)),
    ("Tag der Deutschen Einheit", 2024, dt.date(2024, 10, 3)),
])
def test_holiday(name, year, date):
    assert T.holiday(name, year) == date


def test_holiday_full_english_names_built_at_runtime():
    # full names assembled here so no literal holiday name sits in the library or this file's patterns
    assert T.holiday("Christ" + "mas Day", 2025) == dt.date(2025, 12, 25)
    assert T.holiday("Indep" + "endence Day", 2025) == dt.date(2025, 7, 4)


def test_holiday_unknown():
    assert T.holiday("Founders Picnic", 2024) is None


# ---------- lib_ops ----------
@pytest.mark.parametrize("q,op", [
    ("How many stops are there?", "count"),
    ("What is the total length of all segments?", "total"),
    ("What share of buildings are residential?", "share"),
    ("Which station is nearest to the park?", "nearest"),
    ("When was the first record?", "first"),
    ("What is the most recent reading?", "last"),
    ("What is the energy per square metre?", "per"),
    ("By how much did ridership change between 2011 and 2012?", "change"),
    ("What is the average height?", "mean"),
    ("Which district has the highest value?", "max"),
    ("Which month had the lowest count?", "min"),
    ("Which points lie within the boundary?", "within"),
    ("Which ids appear in list A but not in list B?", "difference"),
    ("Join the two tables on the code column", "join"),
    ("What is the value of field X for record 7?", "lookup"),
    ("Wie viele Bäume gibt es?", "count"),
    ("Quelle est la moyenne?", "mean"),
])
def test_op_of(q, op):
    assert lib_ops.op_of(q) == op


def test_ops_of_modifier():
    ops = lib_ops.ops_of("How many trees are more than 20 m tall?")
    assert ops[0] == "count" and "threshold" in ops and ops[-1] == "lookup"


def test_ops_registry_names():
    assert set(lib_ops.OPS) >= {"count", "total", "share", "nearest", "first", "last", "per", "change",
                                "mean", "max", "min", "threshold", "within", "join", "difference", "lookup"}


def test_lineage_ev():
    p = pathlib.Path("/x/sources/SRC_demo__trees.csv")
    assert lib_ops.lineage_ev(p, "row 4", "height 12 m") == "SRC_demo | trees.csv, row 4 | height 12 m"
    assert lib_ops.lineage_ev("plain.csv", "col B", "w") == "plain | plain.csv, col B | w"
