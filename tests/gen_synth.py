"""Synthetic test-case generator for the pack generalisation test (plan GEN-PLAN-1205, T4).

Usage: python tests/gen_synth.py --seed N --out DIR

Writes DIR/<family>/<ds>/<variant>/SRC_<id>__<file> and DIR/cases.json.
Every value is random; question wording is written from generic operations
(total, max, mean, count above, share, ...), never from the Test set.
Variants per dataset: en / de / renamed (header names), plus "mut" = the
native-header copy with one value changed (mutation test).
Each case carries OUR computed answer ("expect": list of numbers or strings).
"""
import argparse, copy, csv, datetime as dt, hashlib, io, json, math, pathlib, random, sqlite3, zipfile

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
FAM_PACK = {}          # family -> pack module the format belongs to (None = no pack reads it)
FAMILIES = {}


def family(name, pack):
    def deco(cls):
        FAMILIES[name] = cls
        FAM_PACK[name] = pack
        return cls
    return deco


def sid(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def write_csv(path, header, rows, delim=","):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, delimiter=delim)
        w.writerow(header)
        w.writerows(rows)


def rn(x, d=2):
    return round(float(x), d)


# --------------------------------------------------------------------------- bike (UCI-style)
@family("bike", "pk_w4b")
class Bike:
    COLS = ["instant", "dteday", "season", "yr", "mnth", "hr", "holiday", "weekday", "workingday",
            "weathersit", "temp", "atemp", "hum", "windspeed", "casual", "registered", "cnt"]
    HDR = {
        "de": ["index", "datum", "jahreszeit", "jahr", "monat", "stunde", "feiertag", "wochentag", "arbeitstag",
               "wetterlage", "temperatur", "gefuehlte_temperatur", "luftfeuchte", "windgeschwindigkeit",
               "gelegentlich", "registriert", "anzahl"],
        "renamed": ["row_no", "date", "season_code", "year_index", "month", "hour", "is_holiday", "day_of_week",
                    "is_working_day", "weather_code", "temp_norm", "feels_like_norm", "humidity_norm", "wind_norm",
                    "casual_users", "registered_users", "total_rentals"],
    }

    def make(self, rng):
        y0 = rng.randint(2031, 2038)
        start = dt.date(y0, rng.randint(1, 3), 1)
        ndays = rng.randint(150, 240)
        hol = {start + dt.timedelta(days=rng.randrange(ndays)) for _ in range(4)}
        hours = []
        for d in range(ndays):
            day = start + dt.timedelta(days=d)
            wd = day.weekday() < 5 and day not in hol
            base = rng.uniform(0.5, 1.5)
            for h in range(24):
                peak = 1 + (3 if wd and h in (8, 17, 18) else 0) + (1.5 if (not wd) and 11 <= h <= 16 else 0)
                c = int(rng.uniform(0, 25) * base * (0.2 if h < 6 else 1))
                r = int(rng.uniform(0, 60) * base * peak * (0.2 if h < 6 else 1))
                hours.append({"day": day, "hr": h, "holiday": int(day in hol), "weekday": (day.weekday() + 1) % 7,
                              "workingday": int(wd), "casual": c, "registered": r})
        return {"start": start, "ndays": ndays, "hours": hours, "y0": y0,
                "wx": {d: (rng.randint(1, 3), rng.random(), rng.random(), rng.random(), rng.random())
                       for d in range(ndays)}}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        days = sorted({h["day"] for h in m["hours"] if h["workingday"]})
        tgt = days[len(days) // 2]
        for h in m["hours"]:
            if h["day"] == tgt and h["hr"] == 8:
                h["casual"] += 777
        return m

    def days(self, data):
        out = {}
        for h in data["hours"]:
            o = out.setdefault(h["day"], {"cnt": 0, "workingday": h["workingday"], "holiday": h["holiday"],
                                          "weekday": h["weekday"], "casual": 0, "registered": 0})
            o["cnt"] += h["casual"] + h["registered"]
            o["casual"] += h["casual"]
            o["registered"] += h["registered"]
        return out

    def write(self, data, hdr_kind, d, tag):
        names = dict(zip(self.COLS, self.COLS if hdr_kind == "en" else self.HDR[hdr_kind]))
        days = self.days(data)
        dcols = [c for c in self.COLS if c != "hr"]
        drows, hrows = [], []
        for i, (day, o) in enumerate(sorted(days.items())):
            k = (day - data["start"]).days
            ws, t, at, hu, wi = data["wx"][k]
            season = (day.month % 12) // 3 + 1
            drows.append([i + 1, day.isoformat(), season, day.year - data["y0"], day.month, o["holiday"], o["weekday"],
                          o["workingday"], ws, rn(t, 6), rn(at, 6), rn(hu, 6), rn(wi, 6), o["casual"],
                          o["registered"], o["cnt"]])
        for i, h in enumerate(data["hours"]):
            day = h["day"]
            k = (day - data["start"]).days
            ws, t, at, hu, wi = data["wx"][k]
            hrows.append([i + 1, day.isoformat(), (day.month % 12) // 3 + 1, day.year - data["y0"], day.month, h["hr"],
                          h["holiday"], h["weekday"], h["workingday"], ws, rn(t, 4), rn(at, 4), rn(hu, 4), rn(wi, 4),
                          h["casual"], h["registered"], h["casual"] + h["registered"]])
        f1 = d / f"SRC_{sid(tag, 'day')}__day.csv"
        f2 = d / f"SRC_{sid(tag, 'hour')}__hour.csv"
        write_csv(f1, [names[c] for c in dcols], drows)
        write_csv(f2, [names[c] for c in self.COLS], hrows)
        meta = {"data": {"name": "Synthetic bike sharing counts", "variables": [
            {"name": names[c], "role": "Feature", "type": "Integer", "description": c} for c in self.COLS]}}
        f3 = d / f"SRC_{sid(tag, 'meta')}__metadata.json"
        f3.write_text(json.dumps(meta, indent=1))
        return [f1, f2, f3]

    def params(self, data, rng):
        days = self.days(data)
        ms = sorted({(k.year, k.month) for k in days})
        return {"ym": ms[len(ms) // 2], "thr": int(sorted(o["cnt"] for o in days.values())[int(len(days) * 0.8)])}

    def ops(self, data, p):
        days = self.days(data)
        y, m = p["ym"]
        mon = MONTHS[m - 1]
        tot = sum(o["cnt"] for k, o in days.items() if (k.year, k.month) == (y, m))
        best = max(days.items(), key=lambda kv: kv[1]["cnt"])
        wk = [o["cnt"] for o in days.values() if o["workingday"]]
        above = sum(1 for o in days.values() if o["cnt"] > p["thr"])
        hm = {}
        for h in data["hours"]:
            hm.setdefault(h["hr"], []).append(h["casual"] + h["registered"])
        peak = max(hm, key=lambda k: sum(hm[k]) / len(hm[k]))
        return [
            ("total", [f"How many bike rentals were recorded altogether in {mon} {y}?",
                       f"What was the combined rental count for {mon} {y}?",
                       f"Add up every rental logged during {mon} {y}: what is the total?"], [tot]),
            ("max", ["On which date did daily rentals reach their highest value?",
                     "Which single day saw the largest number of rentals in the data?",
                     "Give the date of the busiest rental day in the records."], [best[0].isoformat()]),
            ("mean", ["What is the average number of rentals per working day?",
                      "Across all working days, what is the mean daily rental count?",
                      "On a typical working day, how many rentals are there on average?"],
             [rn(sum(wk) / len(wk))]),
            ("threshold", [f"On how many days did total rentals exceed {p['thr']}?",
                           f"Count the days with more than {p['thr']} rentals.",
                           f"How many days are above {p['thr']} rentals in the daily totals?"], [above]),
            ("max_group", ["Which hour of the day has the highest average rental count over the whole period?",
                           "At what hour are rentals highest on average?",
                           "Averaged over all days, which clock hour is the busiest for rentals?"], [peak]),
        ]


# --------------------------------------------------------------------------- building energy CSV
@family("bldg_energy", "pk_w5b")
class BldgEnergy:
    COLS = ["Building_ID", "Building_Type", "Total_Building_Area", "Heating_Energy", "Total_Electricity_Energy",
            "Weather_File", "Energy_Use_Intensity", "Simple_Building_Energy_Rating"]
    HDR = {"de": ["Gebaeude_ID", "Gebaeudetyp", "Gesamtflaeche", "Heizenergie", "Stromverbrauch_gesamt",
                  "Wetterdatei", "Energieverbrauchsintensitaet", "Energieeffizienzklasse"],
           "renamed": ["bldg_ref", "bldg_category", "floor_area_m2", "space_heating_kwh", "electricity_kwh",
                       "climate_file", "eui_kwh_m2", "rating_band"]}
    TYPES = ["Office", "School", "Retail", "Apartment", "Warehouse"]

    def make(self, rng):
        wf = [f"STATION_{rng.randint(100, 999)}.epw" for _ in range(3)]
        rows = []
        for i in range(rng.randint(40, 90)):
            a = rng.uniform(300, 9000)
            he, el = rng.uniform(5e3, 4e5), rng.uniform(5e3, 4e5)
            eui = (he + el) / a
            rows.append({"Building_ID": f"B{rng.randint(10000, 99999)}{i}", "Building_Type": rng.choice(self.TYPES),
                         "Total_Building_Area": rn(a, 1), "Heating_Energy": rn(he, 1),
                         "Total_Electricity_Energy": rn(el, 1), "Weather_File": rng.choice(wf),
                         "Energy_Use_Intensity": rn(eui, 2),
                         "Simple_Building_Energy_Rating": "ABCDEFG"[min(6, int(eui // 40))]})
        return {"rows": rows}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        r = m["rows"][len(m["rows"]) // 3]
        r["Heating_Energy"] = rn(r["Heating_Energy"] + 12345.6, 1)
        r["Energy_Use_Intensity"] = rn(r["Energy_Use_Intensity"] * 0.01, 2)
        return m

    def write(self, data, hk, d, tag):
        hdr = self.COLS if hk == "en" else self.HDR[hk]
        f = d / f"SRC_{sid(tag)}__building_energy.csv"
        write_csv(f, hdr, [[r[c] for c in self.COLS] for r in data["rows"]])
        return [f]

    def params(self, data, rng):
        return {"type": data["rows"][0]["Building_Type"], "wf": data["rows"][1]["Weather_File"]}

    def ops(self, data, p):
        R = data["rows"]
        low = min(R, key=lambda r: r["Energy_Use_Intensity"])
        ty = [r["Energy_Use_Intensity"] for r in R if r["Building_Type"] == p["type"]]
        return [
            ("count", ["How many buildings are listed in the table?", "What is the number of building records?",
                       "Count the rows describing buildings."], [len(R)]),
            ("min", ["Which building has the lowest energy use intensity?",
                     "Name the building ID with the smallest energy use per square metre.",
                     "Identify the least energy-intensive building by its ID."], [low["Building_ID"]]),
            ("total", ["What is the total heating energy summed over all buildings?",
                       "Add up the heating energy of every building: what is the sum?",
                       "Give the combined heating energy across the whole table."],
             [rn(sum(r["Heating_Energy"] for r in R), 1)]),
            ("mean", [f"What is the mean energy use intensity of {p['type']} buildings?",
                      f"Average the energy use intensity over the {p['type']} buildings.",
                      f"For buildings of type {p['type']}, what is the average EUI?"], [rn(sum(ty) / len(ty))]),
            ("count_where", [f"How many buildings were simulated with the weather file {p['wf']}?",
                             f"Count the records that use climate file {p['wf']}.",
                             f"What number of buildings reference {p['wf']} as their weather data?"],
             [sum(1 for r in R if r["Weather_File"] == p["wf"])]),
        ]


# --------------------------------------------------------------------------- UCI energy-efficiency (xlsx + csv)
@family("uci_eff", "pk_w6b")
class UciEff:
    COLS = ["X1", "X2", "X3", "X4", "X5", "X6", "X7", "X8", "Y1", "Y2"]
    HDR = {"de": ["Kompaktheit", "Oberflaeche", "Wandflaeche", "Dachflaeche", "Gesamthoehe", "Ausrichtung",
                  "Verglasungsflaeche", "Verglasungsverteilung", "Heizlast", "Kuehllast"],
           "renamed": ["relative_compactness", "surface_area", "wall_area", "roof_area", "overall_height",
                       "orientation", "glazing_area", "glazing_area_distribution", "heating_load", "cooling_load"]}

    def make(self, rng):
        rows = []
        for _ in range(rng.randint(60, 140)):
            rows.append([rn(rng.uniform(0.6, 1.0), 2), rn(rng.uniform(500, 820), 1), rn(rng.uniform(240, 420), 1),
                         rn(rng.uniform(110, 220), 2), rng.choice([3.5, 7.0]), rng.randint(2, 5),
                         rng.choice([0, 0.1, 0.25, 0.4]), rng.randint(0, 5), rn(rng.uniform(6, 43), 2),
                         rn(rng.uniform(10, 48), 2)])
        return {"rows": rows}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["rows"][5][8] = rn(m["rows"][5][8] + 60, 2)
        m["rows"][5][9] = rn(m["rows"][5][9] + 70, 2)
        return m

    def write(self, data, hk, d, tag):
        import openpyxl
        hdr = self.COLS if hk == "en" else self.HDR[hk]
        f1 = d / f"SRC_{sid(tag, 'x')}__building_loads.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(hdr)
        for r in data["rows"]:
            ws.append(r)
        wb.save(f1)
        f2 = d / f"SRC_{sid(tag, 'c')}__building_loads.csv"
        write_csv(f2, hdr, data["rows"])
        return [f1, f2]

    def params(self, data, rng):
        return {"x6": data["rows"][0][5]}

    def ops(self, data, p):
        R = data["rows"]
        hl = [r[8] for r in R]
        return [
            ("mean", ["What is the average heating load across all building variants?",
                      "Give the mean heating load of the simulated buildings.",
                      "On average, how large is the heating load?"], [rn(sum(hl) / len(hl))]),
            ("max", ["What is the largest cooling load in the data?", "Give the maximum cooling load observed.",
                     "Which value is the highest cooling load recorded?"], [max(r[9] for r in R)]),
            ("count_where", [f"How many building variants have orientation code {p['x6']}?",
                             f"Count the samples whose orientation equals {p['x6']}.",
                             f"What number of rows face orientation {p['x6']}?"],
             [sum(1 for r in R if r[5] == p["x6"])]),
            ("count", ["How many building samples does the dataset contain?", "How many rows of simulations are there?",
                       "Count the building variants in the table."], [len(R)]),
        ]


# --------------------------------------------------------------------------- utility period workbook
@family("utility", "pk_w7b")
class Utility:
    HDR = {"en": ["Period", "Maximum kVA", "Units Purchased (kWh)", "Units Sold (kWh)"],
           "de": ["Zeitraum", "Hoechstlast (kVA)", "Eingekaufte Energie (kWh)", "Verkaufte Energie (kWh)"],
           "renamed": ["Financial year", "Peak load (kVA)", "Bulk supply received (kWh)", "Energy billed (kWh)"]}

    def make(self, rng):
        y = rng.randint(2031, 2036)
        rows = []
        for i in range(rng.randint(5, 9)):
            pu = rng.uniform(4e8, 9e8)
            rows.append([f"{y + i}/{str(y + i + 1)[2:]}", int(rng.uniform(9e4, 2e5)), int(pu),
                         int(pu * rng.uniform(0.78, 0.95))])
        return {"rows": rows}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["rows"][1][3] = int(m["rows"][1][3] * 0.9)
        m["rows"][1][1] = int(m["rows"][1][1] * 1.7)
        return m

    def write(self, data, hk, d, tag):
        import openpyxl
        f = d / f"SRC_{sid(tag)}__utility_statistics.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Statistics"
        ws.append(self.HDR[hk])
        for r in data["rows"]:
            ws.append(r)
        wb.save(f)
        return [f]

    def params(self, data, rng):
        return {"p": data["rows"][1][0]}

    def ops(self, data, p):
        R = data["rows"]
        r = next(x for x in R if x[0] == p["p"])
        loss = (r[2] - r[3]) / r[2] * 100
        return [
            ("share", [f"What percentage of purchased energy was lost in {p['p']}?",
                       f"For {p['p']}, what share of energy bought was not sold, in percent?",
                       f"Compute the loss rate (purchased minus sold, over purchased) for {p['p']}."], [rn(loss)]),
            ("max", ["In which period was the maximum demand highest?",
                     "Which year shows the largest peak kVA?", "Name the period with the top maximum demand."],
             [max(R, key=lambda x: x[1])[0]]),
            ("total", ["What is the total energy sold over all periods listed?",
                       "Sum the units sold across every period.", "How much energy was sold in total, all years?"],
             [sum(x[3] for x in R)]),
            ("change", [f"By how many percent did energy sold change from {R[0][0]} to {R[-1][0]}?",
                        f"What is the percentage change in units sold between {R[0][0]} and {R[-1][0]}?",
                        f"Compare sales in {R[-1][0]} with {R[0][0]}: percent change?"],
             [rn((R[-1][3] - R[0][3]) / R[0][3] * 100)]),
        ]


# --------------------------------------------------------------------------- electricity load diagrams (semicolon CSV)
@family("load", "pk_w3b")
class Load:
    PFX = {"en": ("timestamp", "MT_"), "de": ("Zeitstempel", "Kunde_"), "renamed": ("datetime", "client_")}

    def make(self, rng):
        start = dt.datetime(rng.randint(2031, 2036), rng.randint(1, 10), 1)
        n = 96 * rng.randint(40, 70)
        k = rng.randint(3, 6)
        vals = [[round(rng.uniform(0, 300) * (1.5 if 32 <= i % 96 <= 80 else 0.6), 6) for _ in range(k)]
                for i in range(n)]
        return {"start": start, "vals": vals, "k": k}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["vals"][200][0] += 5000.0
        return m

    def write(self, data, hk, d, tag):
        ts, pf = self.PFX[hk]
        f = d / f"SRC_{sid(tag)}__LD_synth.txt"
        with open(f, "w") as fh:
            fh.write(";".join([f'"{ts}"'] + [f'"{pf}{j + 1:03d}"' for j in range(data["k"])]) + "\n")
            for i, row in enumerate(data["vals"]):
                t = data["start"] + dt.timedelta(minutes=15 * (i + 1))
                fh.write(";".join([f'"{t:%Y-%m-%d %H:%M:%S}"'] + [f"{v:.6f}".replace(".", ",") for v in row]) + "\n")
        meta = {"abstract": "Synthetic 15-minute electricity readings of several clients (kW).",
                "num_instances": len(data["vals"]), "has_missing_values": "no",
                "additional_info": {"summary": "Values are in kW for each 15 minute interval; divide by 4 for kWh.",
                                    "variable_info": "Columns are clients; first column is the time stamp."}}
        f2 = d / f"SRC_{sid(tag, 'm')}__load_metadata.json"
        f2.write_text(json.dumps(meta, indent=1))
        return [f, f2]

    def params(self, data, rng):
        return {"c": 1, "day": (data["start"] + dt.timedelta(days=3)).date()}

    def ops(self, data, p):
        ts, pf = self.PFX["en"]
        c = p["c"] - 1
        col = [r[c] for r in data["vals"]]
        dayv = [r[c] for i, r in enumerate(data["vals"])
                if (data["start"] + dt.timedelta(minutes=15 * (i + 1))).date() == p["day"]]
        tot = [sum(r[j] for r in data["vals"]) for j in range(data["k"])]
        name = f"client {p['c']:03d}"
        return [
            ("max", [f"What is the highest reading recorded for {name}?", f"Give the peak value logged by {name}.",
                     f"Which maximum load value does {name} reach?"], [rn(max(col))]),
            ("total", [f"How much energy in kWh did {name} use on {p['day']}?",
                       f"Total kWh consumed by {name} during {p['day']}?",
                       f"Sum {name}'s consumption on {p['day']} in kilowatt-hours."], [rn(sum(dayv) / 4)]),
            ("max_group", ["Which client has the largest total consumption over the whole period?",
                           "Name the customer with the highest summed load.",
                           "Over all readings, which client consumed the most?"],
             [f"{tot.index(max(tot)) + 1:03d}"]),
        ]


# --------------------------------------------------------------------------- tree register CSV + GeoPackage
@family("tree", "pk_w2a")
class Tree:
    NAT = ["gisid", "baumnummer", "gattung", "art", "strasse", "pflanzjahr", "baumhoehe", "kronedurch", "stammumfg"]
    HDR = {"de": NAT,
           "en": ["tree_id", "tree_number", "genus", "species", "street", "planting_year", "height_m",
                  "crown_diameter_m", "trunk_circumference_cm"],
           "renamed": ["objectid", "asset_no", "gen", "sp", "location", "year_planted", "ht", "crown_spread",
                       "girth"]}
    GEN = ["Tilia", "Acer", "Quercus", "Platanus", "Betula", "Fraxinus"]

    def make(self, rng):
        rows = []
        for i in range(rng.randint(60, 150)):
            g = rng.choice(self.GEN)
            rows.append([f"T{rng.randint(1000, 9999)}_{i}", str(i + 1), g, g + " sp.", f"Street {rng.randint(1, 9)}",
                         rng.randint(1925, 2025), rng.randint(3, 32), rng.randint(2, 18), rng.randint(30, 420)])
        return {"rows": rows}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["rows"][3][6] += 40
        m["rows"][3][5] = 1890
        return m

    def write(self, data, hk, d, tag):
        hdr = self.HDR[hk]
        f = d / f"SRC_{sid(tag)}__street_trees.csv"
        write_csv(f, hdr, data["rows"])
        g = d / f"SRC_{sid(tag, 'g')}__street_trees.gpkg"
        _gpkg_points(g, "street_trees", hdr, data["rows"])
        return [f, g]

    def params(self, data, rng):
        return {"y": sorted(r[5] for r in data["rows"])[len(data["rows"]) // 4], "g": data["rows"][0][2]}

    def ops(self, data, p):
        R = data["rows"]
        return [
            ("count", ["How many trees does the register contain?", "What is the number of trees listed?",
                       "Count the tree records in the inventory."], [len(R)]),
            ("mean", ["What is the average tree height?", "Give the mean height of the trees in metres.",
                      "On average, how tall are the trees?"], [rn(sum(r[6] for r in R) / len(R))]),
            ("threshold", [f"How many trees were planted before {p['y']}?",
                           f"Count the trees with a planting year earlier than {p['y']}.",
                           f"What number of trees date from before {p['y']}?"], [sum(1 for r in R if r[5] < p["y"])]),
            ("count_where", [f"How many trees belong to the genus {p['g']}?", f"Count the {p['g']} trees.",
                             f"What number of trees are of genus {p['g']}?"], [sum(1 for r in R if r[2] == p["g"])]),
            ("min", ["In which year was the oldest tree planted?", "What is the earliest planting year in the register?",
                     "Give the first planting year recorded."], [min(r[5] for r in R)]),
        ]


def _gpkg_points(path, table, hdr, rows):
    """Minimal OGC GeoPackage (points, EPSG:4326), written with sqlite3 only."""
    con = sqlite3.connect(path)
    con.execute("PRAGMA application_id=1196444487")
    con.execute("PRAGMA user_version=10200")
    con.executescript("""
    CREATE TABLE gpkg_spatial_ref_sys(srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY, organization TEXT NOT NULL,
      organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT);
    CREATE TABLE gpkg_contents(table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT, description TEXT,
      last_change DATETIME, min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER);
    CREATE TABLE gpkg_geometry_columns(table_name TEXT, column_name TEXT, geometry_type_name TEXT, srs_id INTEGER,
      z TINYINT, m TINYINT);""")
    con.execute("INSERT INTO gpkg_spatial_ref_sys VALUES('WGS 84',4326,'EPSG',4326,'GEOGCS[\"WGS 84\"]',NULL)")
    con.execute("INSERT INTO gpkg_contents VALUES(?,?,?,?,?,?,?,?,?,?)",
                (table, "features", table, "", "2030-01-01T00:00:00Z", 8.0, 47.0, 9.0, 48.0, 4326))
    con.execute("INSERT INTO gpkg_geometry_columns VALUES(?,?,?,?,?,?)", (table, "geom", "POINT", 4326, 0, 0))
    cols = ", ".join(f'"{h}"' for h in hdr)
    con.execute(f'CREATE TABLE "{table}"(fid INTEGER PRIMARY KEY, geom BLOB, {cols})')
    import struct
    for i, r in enumerate(rows):
        x, y = 8.5 + (i % 50) * 0.001, 47.4 + (i // 50) * 0.001
        blob = b"GP" + bytes([0, 1]) + struct.pack("<i", 4326) + struct.pack("<BIdd", 1, 1, x, y)
        con.execute(f'INSERT INTO "{table}" VALUES(?,?,{",".join("?" * len(hdr))})', (i + 1, blob, *r))
    con.commit()
    con.close()


# --------------------------------------------------------------------------- RNB-style building registry JSON
@family("rnb", "pk_w5a")
class Rnb:
    KEYS = {"en": ("rnb_id", "shape", "addresses", "ext_ids", "status"),
            "de": ("gebaeude_id", "geometrie", "adressen", "externe_ids", "zustand"),
            "renamed": ("building_id", "footprint_wkt", "address_list", "linked_ids", "state")}

    def make(self, rng):
        B = []
        for i in range(rng.randint(20, 60)):
            na = rng.choice([0, 1, 1, 2, 3])
            x, y = 2.3 + rng.random() * 0.01, 48.8 + rng.random() * 0.01
            B.append({"id": "".join(rng.choice("ABCDEFGHJKMNPQRSTVWXYZ0123456789") for _ in range(12)),
                      "x": x, "y": y,
                      "addr": [{"id": f"{rng.randint(10000, 99999)}_{rng.randint(1000, 9999)}_{rng.randint(1, 99):05d}",
                                "street_number": str(rng.randint(1, 120)), "street": f"rue {rng.randint(1, 30)}",
                                "city_zipcode": f"{rng.randint(10, 95)}{rng.randint(100, 999)}", "city_name": "Ville"}
                               for _ in range(na)],
                      "ext": [{"id": f"bdnb-{rng.randint(1, 10**9)}", "source": rng.choice(["bdnb", "bdtopo"])}
                              for _ in range(rng.randint(0, 2))],
                      "status": rng.choice(["constructed", "constructed", "demolished"])})
        return {"b": B}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["b"].append(copy.deepcopy(m["b"][0]))
        m["b"][-1]["id"] = "MUTATED00001"
        return m

    def write(self, data, hk, d, tag):
        k = self.KEYS[hk]
        arr = []
        for b in data["b"]:
            s = 0.00005
            poly = (f"POLYGON (({b['x']} {b['y']}, {b['x'] + s} {b['y']}, {b['x'] + s} {b['y'] + s}, "
                    f"{b['x']} {b['y'] + s}, {b['x']} {b['y']}))")
            arr.append({k[0]: b["id"], k[4]: b["status"], "point": {"type": "Point", "coordinates": [b["x"], b["y"]]},
                        k[1]: poly, k[2]: b["addr"], k[3]: b["ext"], "is_active": True})
        f = d / f"SRC_{sid(tag)}__buildings.json"
        f.write_text(json.dumps(arr))
        return [f]

    def params(self, data, rng):
        return {}

    def ops(self, data, p):
        B = data["b"]
        return [
            ("count", ["How many buildings are in the registry extract?", "Count the building records.",
                       "What is the number of buildings listed?"], [len(B)]),
            ("count_where", ["How many buildings have no address attached?",
                             "Count the buildings without any linked address.",
                             "What number of buildings lack an address?"], [sum(1 for b in B if not b["addr"])]),
            ("total", ["How many addresses are linked across all buildings?",
                       "What is the total count of address links?", "Sum the addresses over every building."],
             [sum(len(b["addr"]) for b in B)]),
        ]


# --------------------------------------------------------------------------- IFC (hand-written STEP)
@family("ifc", "pk_w7a")
class Ifc:
    QN = {"en": "NetFloorArea", "de": "NettoGrundflaeche", "renamed": "UsableArea"}

    def make(self, rng):
        st = [f"Level {i}" for i in range(rng.randint(2, 5))]
        sp = [{"name": f"R{rng.randint(100, 999)}", "storey": rng.randrange(len(st)), "area": rn(rng.uniform(8, 90), 2)}
              for _ in range(rng.randint(8, 30))]
        return {"st": st, "sp": sp}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["sp"].append({"name": "R000", "storey": 0, "area": 55.5})
        return m

    def write(self, data, hk, d, tag):
        L, n = [], [0]

        def e(s):
            n[0] += 1
            L.append(f"#{n[0]}={s};")
            return n[0]

        def g():
            return "'" + hashlib.md5(f"{tag}{n[0]}".encode()).hexdigest()[:22] + "'"
        proj = e(f"IFCPROJECT({g()},$,'Synthetic project',$,$,$,$,$,$)")
        site = e(f"IFCSITE({g()},$,'Site',$,$,$,$,$,.ELEMENT.,$,$,$,$,$)")
        bld = e(f"IFCBUILDING({g()},$,'Building',$,$,$,$,$,.ELEMENT.,$,$,$)")
        e(f"IFCRELAGGREGATES({g()},$,$,$,#{proj},(#{site}))")
        e(f"IFCRELAGGREGATES({g()},$,$,$,#{site},(#{bld}))")
        sids = []
        for i, s in enumerate(data["st"]):
            sids.append(e(f"IFCBUILDINGSTOREY({g()},$,'{s}',$,$,$,$,$,.ELEMENT.,{i * 3.0:.1f})"))
        e(f"IFCRELAGGREGATES({g()},$,$,$,#{bld},({','.join('#%d' % x for x in sids)}))")
        per = {i: [] for i in range(len(sids))}
        for s in data["sp"]:
            spid = e(f"IFCSPACE({g()},$,'{s['name']}','Room',$,$,$,$,.ELEMENT.,.INTERNAL.,$)")
            q = e(f"IFCQUANTITYAREA('{self.QN[hk]}',$,$,{s['area']},$)")
            eq = e(f"IFCELEMENTQUANTITY({g()},$,'Qto_SpaceBaseQuantities',$,$,(#{q}))")
            e(f"IFCRELDEFINESBYPROPERTIES({g()},$,$,$,(#{spid}),#{eq})")
            per[s["storey"]].append(spid)
        for i, lst in per.items():
            if lst:
                e(f"IFCRELAGGREGATES({g()},$,$,$,#{sids[i]},({','.join('#%d' % x for x in lst)}))")
        txt = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
               "FILE_NAME('synthetic.ifc','2030-01-01T00:00:00',(''),(''),'gen_synth','gen_synth','');\n"
               "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n" + "\n".join(L) + "\nENDSEC;\nEND-ISO-10303-21;\n")
        f = d / f"SRC_{sid(tag)}__model.ifc"
        f.write_text(txt)
        return [f]

    def params(self, data, rng):
        return {"s": 0}

    def ops(self, data, p):
        S = data["sp"]
        sn = data["st"][p["s"]]
        return [
            ("count", ["How many spaces does the model contain?", "Count the rooms defined in the building model.",
                       "What is the number of IfcSpace objects?"], [len(S)]),
            ("count", ["How many storeys does the building have?", "Count the building levels in the model.",
                       "What is the number of floors defined?"], [len(data["st"])]),
            ("count_where", [f"How many spaces are on {sn}?", f"Count the rooms located on {sn}.",
                             f"What number of spaces belong to storey {sn}?"],
             [sum(1 for s in S if s["storey"] == p["s"])]),
            ("total", ["What is the total net floor area of all spaces?", "Sum the floor area over every space.",
                       "Give the combined floor area of the rooms in square metres."],
             [rn(sum(s["area"] for s in S))]),
        ]


# --------------------------------------------------------------------------- GTFS (loose txt tables)
@family("gtfs", "pk_w3a")
class Gtfs:
    HDR = {"en": {"stops": ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"],
                  "stop_times": ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
                  "trips": ["route_id", "service_id", "trip_id"], "routes": ["route_id", "route_short_name",
                                                                             "route_type"]},
           "de": {"stops": ["haltestelle_id", "name", "breite", "laenge", "ortstyp", "elternstation"],
                  "stop_times": ["fahrt_id", "ankunft", "abfahrt", "haltestelle_id", "reihenfolge"],
                  "trips": ["linie_id", "dienst_id", "fahrt_id"], "routes": ["linie_id", "kurzname", "typ"]},
           "renamed": {"stops": ["stopcode", "label", "latitude", "longitude", "kind", "parent"],
                       "stop_times": ["run", "arr", "dep", "stopcode", "seq"],
                       "trips": ["line", "calendar", "run"], "routes": ["line", "short", "mode"]}}

    def make(self, rng):
        stops = [(f"S{i}", f"Stop {rng.randint(1, 999)}", rn(1 + rng.random(), 6), rn(103 + rng.random(), 6),
                  0, "") for i in range(rng.randint(10, 30))]
        stops += [(f"P{i}", f"Station {i}", rn(1 + rng.random(), 6), rn(103 + rng.random(), 6), 1, "")
                  for i in range(2)]
        routes = [(f"R{i}", str(rng.randint(1, 99)), 3) for i in range(rng.randint(2, 4))]
        trips, st = [], []
        for t in range(rng.randint(10, 30)):
            r = rng.choice(routes)[0]
            tid = f"T{t}"
            trips.append((r, "WK", tid))
            seq = rng.sample([s[0] for s in stops if s[4] == 0], rng.randint(4, 8))
            h = rng.randint(5, 21) * 60 + rng.randint(0, 59)
            for k, s in enumerate(seq):
                tm = f"{(h + 4 * k) // 60:02d}:{(h + 4 * k) % 60:02d}:00"
                st.append((tid, tm, tm, s, k + 1))
        return {"stops": stops, "routes": routes, "trips": trips, "st": st}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["trips"].append((m["routes"][0][0], "WK", "TMUT"))
        m["st"] += [("TMUT", "23:00:00", "23:00:00", m["stops"][0][0], 1),
                    ("TMUT", "23:05:00", "23:05:00", m["stops"][1][0], 2)]
        m["stops"].append(("SMUT", "Stop new", 1.5, 103.5, 0, ""))
        return m

    # GTFS field names are a published, case-sensitive spec: translating them is unrealistic, so the
    # header variants here are spec-legal instead: "de" = reversed column order, "renamed" = reversed
    # order plus extra optional spec columns. (The old translated HDR["de"/"renamed"] are kept unused.)
    EXTRA = {"stops": ("wheelchair_boarding", "1"), "stop_times": ("shape_dist_traveled", ""),
             "trips": ("trip_headsign", "Centre"), "routes": ("route_color", "FF0000")}

    def write(self, data, hk, d, tag):
        H = self.HDR["en"]
        out = []
        for name, rows in (("stops", data["stops"]), ("stop_times", data["st"]), ("trips", data["trips"]),
                           ("routes", data["routes"])):
            hdr, rows = list(H[name]), [list(r) for r in rows]
            if hk in ("de", "renamed"):
                hdr, rows = hdr[::-1], [r[::-1] for r in rows]
            if hk == "renamed":
                hdr.insert(1, self.EXTRA[name][0])
                for r in rows:
                    r.insert(1, self.EXTRA[name][1])
            f = d / f"SRC_{sid(tag, name)}__{name}.txt"
            write_csv(f, hdr, rows)
            out.append(f)
        return out

    def params(self, data, rng):
        return {"r": data["routes"][0][0], "rs": data["routes"][0][1]}

    def ops(self, data, p):
        dep = {}
        for t in data["st"]:
            dep[t[3]] = dep.get(t[3], 0) + 1
        best = max(dep.values())
        return [
            ("count", ["How many boarding stops (not stations) are in the feed?",
                       "Count the stop points with location type 0.",
                       "What is the number of individual stops, excluding parent stations?"],
             [sum(1 for s in data["stops"] if s[4] == 0)]),
            ("count_where", [f"How many trips run on route {p['rs']}?", f"Count the trips of line {p['rs']}.",
                             f"What number of journeys belong to route {p['rs']}?"],
             [sum(1 for t in data["trips"] if t[0] == p["r"])]),
            ("max", ["How many departures does the busiest stop have?",
                     "What is the largest number of scheduled stop events at one stop?",
                     "Give the departure count of the stop served most often."], [best]),
        ]


# --------------------------------------------------------------------------- land-cover raster + boundary
@family("landcover", "pk_w6a")
class LandCover:
    LEG = {"en": {10: "Tree cover", 30: "Grassland", 50: "Built-up", 80: "Permanent water bodies"},
           "de": {10: "Baumbedeckung", 30: "Grasland", 50: "Bebaute Flaeche", 80: "Wasserflaechen"},
           "renamed": {10: "Woody vegetation", 30: "Herbaceous cover", 50: "Urban fabric", 80: "Open water"}}

    def make(self, rng):
        n = 60
        grid = [[rng.choice([10, 10, 30, 50, 50, 80]) for _ in range(n)] for _ in range(n)]
        return {"g": grid, "y": rng.randint(2031, 2036), "x0": 18 + rng.random(), "y0": -34 + rng.random()}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        for r in range(20, 40):
            for c in range(20, 40):
                m["g"][r][c] = 10
        return m

    def write(self, data, hk, d, tag):
        import numpy as np, rasterio
        from rasterio.transform import from_origin
        res = 0.0001
        arr = np.array(data["g"], dtype="uint8")
        f = d / f"SRC_{sid(tag)}__landcover_{data['y']}.tif"
        tr = from_origin(data["x0"], data["y0"], res, res)
        with rasterio.open(f, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1, dtype="uint8",
                           crs="EPSG:4326", transform=tr) as ds:
            ds.write(arr, 1)
            ds.update_tags(product_type="Land Cover map", title=f"Synthetic land cover {data['y']}",
                           time_start=f"{data['y']}-01-01", product_version="S1", algorithm_version="S1",
                           legend="\n".join(f"{k} {v}" for k, v in self.LEG[hk].items()))
        # boundary covers rows/cols 10..49 exactly
        x1, y1 = data["x0"] + 10 * res, data["y0"] - 10 * res
        x2, y2 = data["x0"] + 50 * res, data["y0"] - 50 * res
        gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"shapeName": "Synthville"},
              "geometry": {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}}]}
        b = d / f"SRC_{sid(tag, 'b')}__boundary.geojson"
        b.write_text(json.dumps(gj))
        return [f, b]

    def params(self, data, rng):
        return {}

    def ops(self, data, p):
        sub = [data["g"][r][c] for r in range(10, 50) for c in range(10, 50)]
        sh = lambda k: rn(100 * sum(1 for v in sub if v == k) / len(sub))
        return [
            ("share", [f"What share of the area inside the boundary is tree cover in {data['y']}, in percent?",
                       f"In {data['y']}, what percentage of the district is covered by trees?",
                       f"Give the tree-cover fraction (percent) within the boundary for {data['y']}."], [sh(10)]),
            ("share", [f"What percentage of the boundary area is built-up in {data['y']}?",
                       f"In {data['y']}, how much of the area (percent) is built-up land?",
                       f"Give the built-up share inside the boundary for {data['y']}, as a percentage."], [sh(50)]),
        ]


# --------------------------------------------------------------------------- PDF table (hand-written PDF)
@family("pdf_table", None)
class PdfTable:
    HDR = {"en": ["District", "Population", "Area km2"], "de": ["Bezirk", "Einwohner", "Flaeche km2"],
           "renamed": ["Ward", "Residents", "Size (sq km)"]}

    def make(self, rng):
        return {"rows": [[f"D{i}", rng.randint(1000, 90000), rn(rng.uniform(1, 40), 1)] for i in range(rng.randint(4, 9))]}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["rows"][0][1] += 11111
        return m

    def write(self, data, hk, d, tag):
        lines = ["   ".join(self.HDR[hk])] + ["   ".join(map(str, r)) for r in data["rows"]]
        f = d / f"SRC_{sid(tag)}__district_table.pdf"
        f.write_bytes(_mini_pdf(lines))
        return [f]

    def params(self, data, rng):
        return {}

    def ops(self, data, p):
        return [("total", ["What is the total population of all districts in the table?",
                           "Sum the population column.", "How many residents live in the listed districts together?"],
                 [sum(r[1] for r in data["rows"])])]


def _mini_pdf(lines):
    body = "BT /F1 11 Tf 50 750 Td 14 TL " + " ".join(
        "(" + l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") '" for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, o in enumerate(objs):
        offs.append(out.tell())
        out.write(f"{i + 1} 0 obj\n{o}\nendobj\n".encode())
    x = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for o in offs:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
    return out.getvalue()


# --------------------------------------------------------------------------- main
# --------------------------------------------------------------------------- tree register + inventory (two GeoJSON layers)
def _fc(path, feats):
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))


@family("tree_inv", "pk_w4a")
class TreeInv:
    # register keys: number, category, district, genus, year ; inventory keys: number, uuid, crown
    KEYS = {"de": (("baumnummer", "kategorie", "quartier", "gattung", "pflanzjahr"),
                   ("baumnummer", "uuid_tlm3d", "kronendurchmesser")),
            "en": (("tree_number", "category", "district", "genus", "planting_year"),
                   ("tree_number", "object_uuid", "crown_diameter")),
            "renamed": (("asset_ref", "class", "neighbourhood", "gen", "year_planted"),
                        ("asset_ref", "guid", "crown_spread"))}
    GEN = ["Tilia", "Acer", "Quercus", "Aesculus", "Prunus"]

    def make(self, rng):
        reg = []
        for i in range(rng.randint(40, 90)):
            reg.append({"n": f"{rng.randint(100, 999)}{i:03d}", "cat": rng.choice(["street", "park", "school"]),
                        "dist": f"D{rng.randint(1, 5)}", "gen": rng.choice(self.GEN), "y": rng.randint(1930, 2024),
                        "x": 8.5 + rng.random() * 0.02, "yy": 47.3 + rng.random() * 0.02})
        inv = [{"n": r["n"], "u": sid(r["n"], rng.random()), "c": rng.randint(2, 16)}
               for r in reg if rng.random() < 0.8]
        inv += [{"n": f"X{rng.randint(1000, 9999)}{j}", "u": sid("x", j, rng.random()), "c": rng.randint(2, 16)}
                for j in range(rng.randint(1, 6))]
        return {"reg": reg, "inv": inv}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["reg"][0]["y"] = 1899
        m["inv"] = m["inv"][1:]
        return m

    def write(self, data, hk, d, tag):
        rk, ik = self.KEYS[hk]
        rf = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["x"], r["yy"]]},
               "properties": dict(zip(rk, (r["n"], r["cat"], r["dist"], r["gen"], r["y"])))} for r in data["reg"]]
        pos = {r["n"]: (r["x"], r["yy"]) for r in data["reg"]}
        inf = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": list(pos.get(t["n"], (8.6, 47.4)))},
                "properties": dict(zip(ik, (t["n"], t["u"], t["c"])))} for t in data["inv"]]
        a = d / f"SRC_{sid(tag, 'r')}__tree_register.geojson"
        b = d / f"SRC_{sid(tag, 'i')}__tree_inventory.geojson"
        _fc(a, rf)
        _fc(b, inf)
        return [a, b]

    def params(self, data, rng):
        return {"d": data["reg"][0]["dist"], "y": sorted(r["y"] for r in data["reg"])[len(data["reg"]) // 3]}

    def ops(self, data, p):
        R, I = data["reg"], data["inv"]
        inv_n = {t["n"] for t in I}
        reg_n = {r["n"] for r in R}
        return [
            ("count", ["How many trees are in the register layer?", "Count the register records.",
                       "What is the number of trees listed in the register?"], [len(R)]),
            ("difference", ["How many register trees have no matching record in the inventory?",
                            "Count the trees present in the register but missing from the inventory.",
                            "What number of register entries are absent from the inventory layer?"],
             [len(reg_n - inv_n)]),
            ("count_where", [f"How many register trees are in district {p['d']}?",
                             f"Count the trees located in neighbourhood {p['d']}.",
                             f"What number of listed trees fall in {p['d']}?"],
             [sum(1 for r in R if r["dist"] == p["d"])]),
            ("threshold", [f"How many register trees were planted before {p['y']}?",
                           f"Count trees with a planting year earlier than {p['y']}.",
                           f"What number of trees date from before {p['y']}?"], [sum(1 for r in R if r["y"] < p["y"])]),
        ]


# --------------------------------------------------------------------------- two GTFS zips + 3D building tile (CityJSON features)
def _gtfs_zip(path, stops, trips, st, routes):
    with zipfile.ZipFile(path, "w") as z:
        for name, hdr, rows in (("stops.txt", ["stop_id", "stop_name", "stop_lat", "stop_lon"], stops),
                                ("routes.txt", ["route_id", "route_short_name", "route_type"], routes),
                                ("trips.txt", ["route_id", "service_id", "trip_id"], trips),
                                ("stop_times.txt", ["trip_id", "arrival_time", "departure_time", "stop_id",
                                                    "stop_sequence"], st)):
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(hdr)
            w.writerows(rows)
            z.writestr(name, buf.getvalue())


@family("gtfs_bag", "pk_w1b")
class GtfsBag:
    # spec formats (GTFS, CityJSON): variants change attribute key names of the building tile only
    AK = {"en": ("roof_height_max", "storeys"), "de": ("dachhoehe_max", "geschosse"),
          "renamed": ("h_top", "levels")}

    def _feed(self, rng, pre):
        stops = [(f"{pre}{i}", f"Stop {rng.randint(1, 999)}", rn(52 + rng.random() * 0.1, 6),
                  rn(4.3 + rng.random() * 0.1, 6)) for i in range(rng.randint(8, 25))]
        routes = [(f"{pre}R{i}", str(rng.randint(1, 99)), 3) for i in range(rng.randint(2, 4))]
        trips, st = [], []
        for t in range(rng.randint(8, 20)):
            tid = f"{pre}T{t}"
            trips.append((rng.choice(routes)[0], "WK", tid))
            h = rng.randint(5, 21) * 60
            for k, s in enumerate(rng.sample([s[0] for s in stops], rng.randint(3, 6))):
                tm = f"{(h + 3 * k) // 60:02d}:{(h + 3 * k) % 60:02d}:00"
                st.append((tid, tm, tm, s, k + 1))
        return {"stops": stops, "routes": routes, "trips": trips, "st": st}

    def make(self, rng):
        bl = [{"id": f"NL.IMBAG.Pand.{rng.randint(10**15, 10**16 - 1)}", "h": rn(3 + rng.random() * 30),
               "s": rng.randint(1, 9), "x": rng.randint(0, 900), "y": rng.randint(0, 900)}
              for _ in range(rng.randint(10, 40))]
        return {"a": self._feed(rng, "A"), "b": self._feed(rng, "B"), "bl": bl}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["a"]["stops"].append(("AMUT", "Stop new", 52.05, 4.35))
        m["bl"][0]["h"] = rn(m["bl"][0]["h"] + 50)
        return m

    def write(self, data, hk, d, tag):
        out = []
        for k in ("a", "b"):
            f = d / f"SRC_{sid(tag, k)}__gtfs_{k}.zip"
            F = data[k]
            _gtfs_zip(f, F["stops"], F["trips"], F["st"], F["routes"])
            out.append(f)
        hk_, sk = self.AK[hk]
        feats = []
        for b in data["bl"]:
            x, y, z = b["x"] * 1000, b["y"] * 1000, int(b["h"] * 1000)
            V = [[x, y, 0], [x + 9000, y, 0], [x + 9000, y + 9000, 0], [x, y + 9000, 0],
                 [x, y, z], [x + 9000, y, z], [x + 9000, y + 9000, z], [x, y + 9000, z]]
            feats.append({"type": "CityJSONFeature", "id": b["id"], "vertices": V, "CityObjects": {
                b["id"]: {"type": "Building", "attributes": {hk_: b["h"], sk: b["s"]}, "children": [b["id"] + "-0"]},
                b["id"] + "-0": {"type": "BuildingPart", "parents": [b["id"]], "geometry": [
                    {"type": "Solid", "lod": "2.2", "boundaries": [[[[0, 1, 2, 3]], [[4, 5, 6, 7]]]]}]}}})
        g = d / f"SRC_{sid(tag, 'bag')}__buildings_tile.json"
        g.write_text(json.dumps({"type": "FeatureCollection", "metadata": {
            "transform": {"scale": [0.001, 0.001, 0.001], "translate": [85000.0, 446000.0, 0.0]},
            "referenceSystem": "https://www.opengis.net/def/crs/EPSG/0/7415"}, "features": feats}))
        out.append(g)
        return out

    def params(self, data, rng):
        return {}

    def ops(self, data, p):
        A, B, L = data["a"], data["b"], data["bl"]
        top = max(L, key=lambda b: b["h"])
        return [
            ("difference", ["How many more stops does the first feed have than the second feed?",
                            "What is the difference in stop count between feed A and feed B?",
                            "By how many stops does feed A exceed feed B?"],
             [len(A["stops"]) - len(B["stops"])]),
            ("count", ["How many buildings are in the 3D building tile?", "Count the building objects in the tile.",
                       "What is the number of buildings in the 3D data?"], [len(L)]),
            ("max", ["What is the highest roof height among the buildings?", "Give the maximum building roof height.",
                     "Which roof height is the tallest in the tile?"], [top["h"]]),
        ]


# --------------------------------------------------------------------------- property-graph SQLite (nodes / edges / projection_metadata)
@family("graph", "pk_w2b")
class Graph:
    PK = {"en": ("height", "building_use"), "de": ("hoehe", "gebaeudenutzung"), "renamed": ("h_m", "usage")}
    USE = ["residential", "commercial", "school", "industrial"]

    def make(self, rng):
        b = [{"h": rn(3 + rng.random() * 40) if rng.random() < 0.7 else None, "u": rng.choice(self.USE)}
             for _ in range(rng.randint(20, 80))]
        roads = [rng.choice(["way", "node", "relation"]) for _ in range(rng.randint(5, 30))]
        return {"b": b, "r": roads}

    def mutate(self, data, rng):
        m = copy.deepcopy(data)
        m["b"].append({"h": 12.0, "u": "school"})
        return m

    def write(self, data, hk, d, tag):
        hkey, ukey = self.PK[hk]
        f = d / f"SRC_{sid(tag)}__city_graph.sqlite"
        c = sqlite3.connect(f)
        c.executescript("""CREATE TABLE nodes(node_id INTEGER PRIMARY KEY, original_id TEXT, labels_json TEXT,
            properties_json TEXT); CREATE TABLE edges(start_node_id INTEGER, end_node_id INTEGER,
            relationship_type TEXT, properties_json TEXT); CREATE TABLE projection_metadata(key TEXT, value_json TEXT);""")
        n = 0
        for i, b in enumerate(data["b"]):
            n += 1
            pr = {ukey: b["u"]}
            if b["h"] is not None:
                pr[hkey] = b["h"]
            c.execute("insert into nodes values(?,?,?,?)", (n, f"b{i}", json.dumps(["Entity", "Building"]), json.dumps(pr)))
        for i, t in enumerate(data["r"]):
            n += 1
            c.execute("insert into nodes values(?,?,?,?)", (n, f"{t}/{i}", json.dumps(["Entity", "OsmFeature", "OsmRoad"]),
                                                             json.dumps({"osm_type": t})))
        c.execute("insert into projection_metadata values(?,?)", ("crs", json.dumps("EPSG:4326")))
        c.commit()
        c.close()
        return [f]

    def params(self, data, rng):
        return {"u": data["b"][0]["u"]}

    def ops(self, data, p):
        B = data["b"]
        hs = [b["h"] for b in B if b["h"] is not None]
        return [
            ("count", ["How many buildings does the graph contain?", "Count the building nodes.",
                       "What is the number of building records in the database?"], [len(B)]),
            ("share", ["What percentage of buildings have a height value?",
                       "Give the share of building nodes with a recorded height, in percent.",
                       "What fraction of buildings carry a height, as a percentage?"], [rn(100 * len(hs) / len(B))]),
            ("count_where", [f"How many buildings have use {p['u']}?", f"Count the {p['u']} buildings.",
                             f"What number of building nodes are tagged {p['u']}?"],
             [sum(1 for b in B if b["u"] == p["u"])]),
        ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", required=True)
    ap.add_argument("--datasets", type=int, default=5)
    ap.add_argument("--families", default=",".join(FAMILIES))
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cases = []
    for fam in a.families.split(","):
        F = FAMILIES[fam]()
        for k in range(a.datasets):
            rng = random.Random(f"{a.seed}-{fam}-{k}")
            data = F.make(rng)
            prm = F.params(data, rng)
            mdata = F.mutate(data, rng)
            exp = F.ops(data, prm)
            mexp = F.ops(mdata, prm)
            for var in ("en", "de", "renamed", "mut"):
                d = out / fam / f"ds{k}" / var
                d.mkdir(parents=True, exist_ok=True)
                files = F.write(mdata if var == "mut" else data, "en" if var == "mut" else var, d,
                                f"{a.seed}{fam}{k}{var}")
                ops = mexp if var == "mut" else exp
                for oi, (op, qs, ans) in enumerate(ops):
                    for qi, q in enumerate(qs):
                        cases.append({"family": fam, "pack": FAM_PACK[fam], "ds": k, "variant": var, "op": op,
                                      "op_i": oi, "para": qi, "question": q, "expect": [str(x) for x in ans],
                                      "mut_changes": var == "mut" and [str(x) for x in ans] != [str(x) for x in exp[oi][2]],
                                      "files": [str(f.relative_to(out)) for f in files]})
    (out / "cases.json").write_text(json.dumps(cases, indent=0))
    print(f"cases={len(cases)} families={len(a.families.split(','))} out={out}")


if __name__ == "__main__":
    main()
