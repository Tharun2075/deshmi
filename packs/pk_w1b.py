"""Pack w1b: two-operator GTFS bus archives + 3DBAG CityJSON API pages.

Everything is read from the supplied files at run time; question parameters
(times, routes, stop names, thresholds, building ids, LoDs) are parsed from the
question and context text.
"""
import csv
import io
import json
import re
import zipfile
from pathlib import Path

import numpy as np

WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
           "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
           "twenty": 20, "thirty": 30}


import calendar as _cal
from packs import lib_ops, lib_schema

_DAYS = [_cal.day_name[i].lower() for i in range(7)]
K = {}
_TOP = [None]
# word pieces that name 3D-building attribute keys; bound against the keys found in the files
_KP = {"tilt": ("helling",), "azim": ("azimut",), "ground": ("maaiveld",), "ridge": ("h", "nok"),
       "nridge": ("n", "nok"), "rtype": ("dak", "type"), "rmax": ("dak", "max"), "rmin": ("dak", "min"),
       "rflat": ("opp", "plat"), "rslope": ("opp", "schuin"), "year": ("bouwjaar",)}


def _says(t, *w):
    return bool(re.search(r"\b(?:%s)" % "|".join(map(re.escape, w)), t))


def _nd(c, w):
    m = re.search(w + r"s? to (\d+)\.(\d+)", c)
    return len(m.group(2)) if m else 2


def _bag_json(files):
    for f in files:
        if _is_bag(f):
            yield json.load(open(f))


def _all_keys(files):
    ks, lods = set(), set()
    for j in _bag_json(files):
        for ft in j.get("features", []):
            for o in ft.get("CityObjects", {}).values():
                ks.update((o.get("attributes") or {}).keys())
                for g in o.get("geometry", []) or []:
                    if g.get("lod") is not None:
                        lods.add(str(g["lod"]))
                    for sf in (g.get("semantics") or {}).get("surfaces", []) or []:
                        ks.update(sf.keys())
    return sorted(ks), lods


def _bind_keys(files):
    ks, lods = _all_keys(files)
    out = {"_all": ks}
    for tag, pcs in _KP.items():
        hits = [k for k in ks if all(p in re.split(r"[_\W]+", k.lower()) or (len(p) > 3 and p in k.lower()) for p in pcs)]
        if hits:
            out[tag] = min(hits, key=len)
    _TOP[0] = max(lods, key=float) if lods else "2"
    return out


def _vk(lod):
    d = str(lod).replace(".", "")
    for k in K.get("_all", []):
        if "volume" in k.lower() and re.search(r"lod%s$" % re.escape(d), k.lower()):
            return k
    return None


def _fill(t):
    if not isinstance(t, str):
        return t
    t = t.replace("@LOD@", str(_TOP[0]))
    return re.sub(r"@(\w+)@", lambda m: str(K.get(m.group(1)) or "(not present)"), t)


def _sid(p):
    return Path(p).name.split("__")[0]


def _fn(p):
    return Path(p).name.split("__", 1)[-1]


# ---------------------------------------------------------------- match
def _is_gtfs(p):
    try:
        with zipfile.ZipFile(p) as z:
            n = set(z.namelist())
        return {"stop_times.txt", "routes.txt", "stops.txt", "trips.txt"} <= n
    except Exception:
        return False


def _is_bag(p):
    try:
        if Path(p).suffix.lower() != ".json":
            return False
        with open(p, "rb") as f:
            head = f.read(4000).decode("utf-8", "ignore")
        if '"FeatureCollection"' not in head and "features" not in head:
            return False
        j = json.load(open(p))
        return (j.get("type") == "FeatureCollection" and isinstance(j.get("metadata"), dict)
                and "transform" in j["metadata"]
                and any("CityObjects" in f for f in j.get("features", [])))
    except Exception:
        return False


def match(files):
    files = [Path(f) for f in files]
    g = [f for f in files if f.suffix.lower() == ".zip" and _is_gtfs(f)]
    b = [f for f in files if _is_bag(f)]
    return len(g) >= 2 and len(b) >= 1


# ---------------------------------------------------------------- GTFS
def _hm(s):
    s = (s or "").strip()
    if not s:
        return None
    h, m, *_ = s.split(":")
    return int(h) * 60 + int(m)


def _fill_times(stops):
    """GTFS allows blank times on untimed stops: use the other time of the same stop, else the
    previous timed stop, else the next one."""
    L = [list(x) for x in stops]
    for x in L:
        if x[2] is None:
            x[2] = x[3]
        if x[3] is None:
            x[3] = x[2]
    last = None
    for x in L:
        if x[2] is None:
            x[2] = x[3] = last
        else:
            last = x[3]
    nxt = None
    for x in reversed(L):
        if x[2] is None:
            x[2] = x[3] = nxt
        else:
            nxt = x[2]
    L = [x for x in L if x[2] is not None]
    return [tuple(x) for x in L]


def _fmt(m):
    return "%02d:%02d" % (m // 60, m % 60)


_GT = {}


def _load_gtfs(files):
    key = tuple(sorted(str(f) for f in files))
    if key in _GT:
        return _GT[key]
    feeds = []
    for f in files:
        if not (Path(f).suffix.lower() == ".zip" and _is_gtfs(f)):
            continue
        z = zipfile.ZipFile(f)
        names = set(z.namelist())

        def rd(n):
            return list(csv.DictReader(io.TextIOWrapper(z.open(n), "utf-8-sig")))
        fd = {"path": f, "names": names, "stops": rd("stops.txt"), "routes": rd("routes.txt"),
              "trips_raw": rd("trips.txt"),
              "agency": rd("agency.txt") if "agency.txt" in names else [],
              "calendar": rd("calendar.txt") if "calendar.txt" in names else [],
              "cal_dates": rd("calendar_dates.txt") if "calendar_dates.txt" in names else []}
        sname = {s["stop_id"]: s["stop_name"].strip().upper() for s in fd["stops"]}
        rinfo = {r["route_id"]: r for r in fd["routes"]}
        tinfo = {t["trip_id"]: t for t in fd["trips_raw"]}
        st = {}
        for r in rd("stop_times.txt"):
            st.setdefault(r["trip_id"], []).append(r)
        trips = []
        for tid, L in st.items():
            L.sort(key=lambda r: int(r["stop_sequence"]))
            t = tinfo.get(tid, {})
            trips.append({"trip_id": tid, "route": t.get("route_id", ""),
                          "rname": (rinfo.get(t.get("route_id"), {}).get("route_long_name")
                                    or rinfo.get(t.get("route_id"), {}).get("route_short_name") or ""),
                          "dir": t.get("direction_id", ""), "feed": f,
                          "stops": _fill_times([(r["stop_id"], sname.get(r["stop_id"], r["stop_id"]),
                                                  _hm(r.get("arrival_time")), _hm(r.get("departure_time")),
                                                  r.get("pickup_type", "0") or "0",
                                                  r.get("drop_off_type", "0") or "0",
                                                  r["stop_sequence"]) for r in L])})
        fd["trips"] = trips
        fd["sname"] = sname
        feeds.append(fd)
    _GT[key] = feeds
    return feeds


# airport stops: the word airport in common languages, or a stop whose WHOLE name is an "<x> International
# Airport" acronym (1-2 letters + "IA") plus optional terminal numbers. Place words that merely contain "IA"
# (schools, police posts, shops "near" an airport, or words like INDIA/BELIA) do not qualify.
_AIRPORT_WORDS = re.compile(r"\b(?:AIRPORT|AEROPORT|AÉROPORT|AEROPUERTO|AEROPORTO|FLUGHAFEN|LUCHTHAVEN|LOTNISKO|"
                            r"LAPANGAN TERBANG|BANDARA|HAVALIMANI)\b")
_AIRPORT_CODE = re.compile(r"^[A-Z]{1,2}IA(?:\s*(?:T|TERMINAL)?\s*\d+)*$")


def _is_airport(name):
    n = (name or "").strip().upper()
    return bool(_AIRPORT_WORDS.search(n) or _AIRPORT_CODE.match(n))


def _all_names(feeds):
    s = set()
    for fd in feeds:
        s |= set(fd["sname"].values())
    return s


def _norm(s):
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _transfer_min(text):
    m = re.search(r"at least (\w+)[ -]minutes?", text, re.I)
    if m:
        w = m.group(1).lower()
        return int(w) if w.isdigit() else WORDNUM.get(w, 0)
    return 0


def _chain(context):
    m = re.search(r"legs?:\s*(.+?→.+?)(?:\.\s|\.$)", context)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split("→")]
    return [[x.strip().upper() for x in p.split("/") if x.strip()] for p in parts]


def _names_in_text(text, feeds):
    """Stop names mentioned in free text, ordered by position (longest match wins)."""
    names = sorted(_all_names(feeds), key=len, reverse=True)
    tn = text.upper()
    found = []
    taken = []
    # allow loose forms: '<place> terminal' -> TERMINAL <PLACE>
    for n in names:
        variants = {n}
        w = n.split()
        if len(w) >= 2 and w[0] == "TERMINAL":
            variants.add(" ".join(w[1:]) + " TERMINAL")
            variants.add("THE " + " ".join(w[1:]) + " TERMINAL")
        for v in variants:
            for mm in re.finditer(r"(?<![A-Z0-9])" + re.escape(v) + r"(?![A-Z0-9])", tn):
                if any(a < mm.end() and mm.start() < b for a, b in taken):
                    continue
                taken.append((mm.start(), mm.end()))
                found.append((mm.start(), n))
    found.sort()
    out = []
    for _, n in found:
        if n not in out:
            out.append(n)
    return out


def _group_for(name, chain):
    if chain:
        for g in chain:
            if name in g:
                return g
    return [name]


def _legs_between(trips, ogrp, dgrp, t0=None, routes=None, delay=None, tmax=None):
    """All single-leg rides boarding in ogrp at/after t0 and alighting in dgrp."""
    out = []
    og, dg = set(ogrp), set(dgrp)
    for tr in trips:
        if routes and tr["route"] not in routes:
            continue
        S = tr["stops"]
        n = len(S)
        for i in range(n - 1):
            if S[i][1] not in og or S[i][4] == "1":
                continue
            dep = S[i][3]
            if t0 is not None and dep < t0:
                continue
            for j in range(i + 1, n):
                if S[j][1] in dg and S[j][5] != "1":
                    arr = S[j][2]
                    if delay and delay[0](tr, S[i]):
                        pass
                    if delay and delay[1](tr):
                        arr += delay[2]
                    if tmax is None or dep <= tmax:
                        out.append({"trip": tr, "i": i, "j": j, "dep": dep, "arr": arr})
                    break
    return out


def _plan(trips, chain, t0, xfer, delay=None, max_legs=2):
    O, X, D = chain[0], chain[1] if len(chain) > 2 else [], chain[-1]
    best = []
    for l in _legs_between(trips, O, D, t0, delay=delay):
        best.append(([l], l["arr"]))
    if len(chain) > 2 and max_legs >= 2:
        first = _legs_between(trips, O, X, t0, delay=delay)
        second = _legs_between(trips, X, D, t0, delay=delay)
        for a in first:
            for b in second:
                if b["trip"] is a["trip"]:
                    continue
                if b["dep"] - a["arr"] >= xfer:
                    best.append(([a, b], b["arr"]))
    return best


def _leg_txt(l):
    S = l["trip"]["stops"]
    return ("%s (%s, trip %s) departing %s at %s and arriving %s at %s" % (
        l["trip"]["route"], l["trip"]["rname"].title(), l["trip"]["trip_id"],
        S[l["i"]][1].title(), _fmt(l["dep"]), S[l["j"]][1].title(), _fmt(l["arr"])))


def _leg_ev(l):
    S = l["trip"]["stops"]
    f = l["trip"]["feed"]
    return "%s | %s, stop_times.txt trip_id %s (route %s) stop_sequence %s->%s | departs %s %s %s, arrives %s %s %s" % (
        _sid(f), _fn(f), l["trip"]["trip_id"], l["trip"]["route"], S[l["i"]][6], S[l["j"]][6],
        S[l["i"]][1], S[l["i"]][0], _fmt(l["dep"]), S[l["j"]][1], S[l["j"]][0], _fmt(l["arr"]))


def _times(q):
    return [(_hm(m.group(1) + ":" + m.group(2)), m.start()) for m in re.finditer(r"\b(\d{1,2})[:.](\d{2})\b", q)]


def _routes_in(q, feeds):
    rids = set()
    for fd in feeds:
        rids |= {r["route_id"] for r in fd["routes"]}
    out = []
    for m in re.finditer(r"\b([A-Z]\d+[A-Z]?)\b", q):
        if m.group(1) in rids and m.group(1) not in out:
            out.append(m.group(1))
    return out


def _cal_ev(feeds):
    ev = []
    for fd in feeds:
        for c in fd["calendar"]:
            ev.append("%s | %s, calendar.txt service_id %s | monday-sunday=%s, start_date %s, end_date %s" % (
                _sid(fd["path"]), _fn(fd["path"]), c.get("service_id"),
                "".join(c.get(d, "") for d in _DAYS),
                c.get("start_date"), c.get("end_date")))
    return ev


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]


def _ref_date(text):
    """Reference date stated in free text ('3 November 2026' or '2026-11-03'), else None."""
    import datetime
    t = text or ""
    m = re.search(r"\b(\d{1,2}) (%s) (\d{4})\b" % "|".join(_MONTHS), t, re.I)
    try:
        if m:
            return datetime.date(int(m.group(3)), _MONTHS.index(m.group(2).lower()) + 1, int(m.group(1)))
        m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
        if m:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return None


def _dstr(d):
    import datetime
    try:
        x = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
        return "%d %s %d" % (x.day, x.strftime("%B"), x.year)
    except Exception:
        return d


_ORD = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2}


def _feed_pair(ql, feeds):
    """The two feeds a comparison names, in question order: by a file-name label ("feed A" -> ..._a.zip)
    or by ordinal ("first feed" -> first supplied file). None when not exactly two distinct feeds resolve."""
    def lab(fd):
        return re.split(r"[_\W]+", Path(fd["path"]).stem.lower())[-1]
    labs = [lab(fd) for fd in feeds]
    hits = []
    for m in re.finditer(r"\b(?:feed|operator|gtfs)\s+([a-z0-9]{1,3})\b|\b(first|1st|second|2nd|third|3rd)\s+(?:feed|operator|gtfs)", ql):
        if m.group(1) is not None:
            k = [i for i, L in enumerate(labs) if L == m.group(1)]
            if len(k) != 1:
                continue
            i = k[0]
        else:
            i = _ORD[m.group(2)]
            if i >= len(feeds):
                return None
        if i not in hits:
            hits.append(i)
    if len(hits) != 2 or len(set(labs)) != len(labs):
        return None
    return feeds[hits[0]], feeds[hits[1]]


def _gtfs_answer(q, c, files):
    feeds = _load_gtfs(files)
    if not feeds:
        return None
    trips = [t for fd in feeds for t in fd["trips"]]
    ql = q.lower()
    OPS = set(lib_ops.ops_of(q))
    chain = _chain(c)
    xfer = _transfer_min(c) or _transfer_min(q)
    ev = []

    # --- fares
    if (_says(ql, "fare", "free") or lib_schema.bind(re.findall(r"[a-z]+", ql), "cost")):
        fare_files = [n for fd in feeds for n in fd["names"] if n.startswith("fare")]
        lst = "; ".join("%s contains %s" % (_fn(fd["path"]), ", ".join(sorted(fd["names"]))) for fd in feeds)
        for fd in feeds:
            miss = [n for n in ("fare_attributes.txt", "fare_rules.txt") if n not in fd["names"]]
            ev.append("%s | %s, archive file list | %s%s" % (
                _sid(fd["path"]), _fn(fd["path"]), ", ".join(sorted(fd["names"])),
                " (no %s)" % " / ".join(miss) if miss else ""))
        if fare_files:
            a = "The archives include fare files (%s), so the fare can be read from them." % ", ".join(fare_files)
        else:
            a = ("The supplied archives cannot tell you what the journey will cost: neither feed contains a fare file "
                 "(no fare_attributes.txt, fare_rules.txt or fare_products.txt; %s). The absence of fare data does not mean "
                 "the journey is free; it only means fares were not published in this GTFS extract, so the price has to "
                 "be checked with the operators (%s) or another official fare source." % (
                     lst, ", ".join(a["agency_name"] for fd in feeds for a in fd["agency"])))
        return a, ev

    # --- wheelchair
    if _says(ql, "wheelchair", "accessib"):
        cols = []
        for fd in feeds:
            sc = list(fd["stops"][0].keys()) if fd["stops"] else []
            tc = list(fd["trips_raw"][0].keys()) if fd["trips_raw"] else []
            cols.append((fd, sc, tc))
            miss = ([] if "wheelchair_boarding" in sc else ["wheelchair_boarding"]) + \
                ([] if "wheelchair_accessible" in tc else ["wheelchair_accessible"])
            ev.append("%s | %s, stops.txt and trips.txt headers | stops: %s; trips: %s%s" % (
                _sid(fd["path"]), _fn(fd["path"]), ", ".join(sc), ", ".join(tc),
                " (no %s)" % " / ".join(miss) if miss else ""))
        has = any("wheelchair_accessible" in tc or "wheelchair_boarding" in sc for _, sc, tc in cols)
        if has:
            a = "The feeds include wheelchair fields, which record accessibility per trip or stop."
        else:
            a = ("No. You cannot promise a wheelchair-accessible bus from these files. Neither feed has a "
                 "wheelchair_accessible column in trips.txt or a wheelchair_boarding column in stops.txt, so accessibility "
                 "is simply not recorded; that is unknown, not proof that the buses are inaccessible or accessible. "
                 "Confirm with the operators before promising an accessible vehicle.")
        return a, ev

    # --- calendar / tomorrow
    if (re.search(r"calendar", ql) or _says(ql, "tomorrow", "weekday flag", "other day", "next day", "another date")):
        cals = [(fd, c2) for fd in feeds for c2 in fd["calendar"]]
        ev = _cal_ev(feeds)
        for fd in feeds:
            ev.append("%s | %s, archive file list | calendar_dates.txt %s" % (
                _sid(fd["path"]), _fn(fd["path"]), "present" if "calendar_dates.txt" in fd["names"] else "absent"))
        rng = sorted({(c2.get("start_date", ""), c2.get("end_date", "")) for _, c2 in cals})
        DAYS = _DAYS
        on = lambda c2: [d for d in DAYS if str(c2.get(d, "")).strip() == "1"]
        flagsets = {tuple(on(c2)) for _, c2 in cals}
        if flagsets == {tuple(DAYS)}:
            ftxt = "all seven weekday flags (monday to sunday) are set to 1"
        else:
            ftxt = "the weekday flags are " + "; ".join(sorted({
                "service %s: %s" % (c2.get("service_id"), ", ".join(on(c2)) or "none set") for _, c2 in cals}))
        nfc = len({id(fd) for fd, _ in cals})
        where = ("in both feeds" if nfc == len(feeds) == 2 else
                 ("in all %d feeds" % nfc if nfc == len(feeds) else "in %d of the %d feeds" % (nfc, len(feeds))))
        ref = _ref_date(q) or _ref_date(c)
        tom = None
        if ref is not None and _says(ql, "tomorrow", "next day"):
            import datetime
            tom = ref + datetime.timedelta(days=1)

        def covers(day):
            k = day.strftime("%Y%m%d")
            return any(c2.get("start_date", "") <= k <= c2.get("end_date", "") and DAYS[day.weekday()] in on(c2)
                       for _, c2 in cals)
        ok = covers(tom) if tom is not None else None
        if rng and all(s == e for s, e in rng):
            ds = ", ".join(sorted({_dstr(s) for s, _ in rng}))
            lead = "Yes." if ok else "No."
            a = ("%s %s, but calendar.txt also gives start_date = end_date = %s for service %s %s, so the service is "
                 "valid on that single date only (%s). The weekday flags only apply inside that date range, so these "
                 "timetables %s%s." % (
                     lead, ftxt[0].upper() + ftxt[1:], rng[0][0],
                     ", ".join(sorted({str(c2.get("service_id")) for _, c2 in cals})), where, ds,
                     ("cover %s" % _dstr(tom.strftime("%Y%m%d"))) if ok else
                     (("do not cover %s" % _dstr(tom.strftime("%Y%m%d"))) if tom is not None else "do not cover any other date"),
                     "" if ok else "; you would need a newer feed or the operators' timetable for another date"))
        else:
            lead = "" if ok is None else ("Yes. " if ok else "No. ")
            a = ("%sThe calendar is valid from %s to %s and %s; the weekday flags apply only inside that range%s." % (
                lead, _dstr(rng[0][0]) if rng else "?", _dstr(rng[-1][1]) if rng else "?", ftxt,
                (", so %s is %scovered" % (_dstr(tom.strftime("%Y%m%d")), "" if ok else "not ")) if tom is not None else ""))
        return a, ev

    # --- route coverage
    if re.search(r"route", ql) and _says(ql, "enough", "complete", "additional", "contribut", "add"):
        rs = [(fd, [r["route_id"] for r in fd["routes"]]) for fd in feeds]
        for fd, L in rs:
            ev.append("%s | %s, routes.txt (%d rows, agency %s) | route_id %s" % (
                _sid(fd["path"]), _fn(fd["path"]), len(L), ",".join(sorted({r["agency_id"] for r in fd["routes"]})),
                ", ".join(L)))
        # first-mentioned operator in the question = base
        base = 0
        m = re.search(r"operator\s+([a-z0-9][\w-]*)", ql)
        found = False
        if m:
            tok = m.group(1).lower()
            # 1) the operator token names an agency (agency_id / agency_name words)
            for k, (fd, _) in enumerate(rs):
                ag = " ".join("%s %s" % (x.get("agency_id", ""), x.get("agency_name", "")) for x in fd["agency"]).lower()
                if len(tok) > 1 and re.search(r"\b" + re.escape(tok) + r"\b", ag):
                    base, found = k, True
                    break
            # 2) a single-letter operator label: the archive whose own label ends with that letter
            if not found:
                for k, (fd, _) in enumerate(rs):
                    if re.search(r"[_\-\s]" + re.escape(tok) + r"\.zip$", _fn(fd["path"]).lower()):
                        base, found = k, True
                        break
            # 3) letters in supplied order (a = first archive, b = second, ...)
            if not found and len(tok) == 1 and tok.isalpha() and ord(tok) - 97 < len(rs):
                base = ord(tok) - 97
        A = set(rs[base][1])
        other = [r for k, (_, L) in enumerate(rs) if k != base for r in L]
        add = sorted(set(other) - A)
        allr = A | set(other)
        agn = ", ".join(x.get("agency_name", "") for x in rs[base][0]["agency"] if x.get("agency_name"))
        lead = "No." if add else "Yes."
        why = ""
        if m and not found and len(m.group(1)) == 1:
            why = ", taken as the %s supplied archive since no agency or file label names it" % (
                ["first", "second", "third", "fourth"][base] if base < 4 else "#%d" % (base + 1))
        elif m and found and not re.search(r"\b" + re.escape(m.group(1).lower()) + r"\b",
                                           " ".join("%s %s" % (x.get("agency_id", ""), x.get("agency_name", ""))
                                                    for x in rs[base][0]["agency"]).lower()):
            why = ", matched by its file label '%s'" % m.group(1).lower()
        a = ("%s Operator %s's archive (%s%s) has %d route IDs, while the supplied package has %d distinct route IDs "
             "in total. The other archive (%s) contributes %d additional route IDs%s" % (
                 lead, (m.group(1).upper() if m else "1"), _fn(rs[base][0]["path"]) + why,
                 (", agency " + agn) if agn else "", len(A), len(allr),
                 ", ".join(_fn(fd["path"]) for k, (fd, _) in enumerate(rs) if k != base), len(add),
                 (": " + ", ".join(add) + ".") if add else "."))
        return a, ev

    # --- stop-count difference between two feeds (first named minus second named)
    if re.search(r"stop", ql) and ("difference" in OPS or _says(ql, "exceed", "more", "fewer", "less")) and len(feeds) >= 2:
        pair = _feed_pair(ql, feeds)
        if not pair:
            return None  # the two feeds cannot be told apart from the question: leave it to the model
        fa, fb = pair
        na, nb = len({s["stop_id"] for s in fa["stops"]}), len({s["stop_id"] for s in fb["stops"]})
        for fd, n in ((fa, na), (fb, nb)):
            ev.append("%s | %s, stops.txt stop_id | %d distinct stop IDs" % (_sid(fd["path"]), _fn(fd["path"]), n))
        d = na - nb
        a = ("%s has %d stops (distinct stop IDs in stops.txt) and %s has %d, so the difference is %d - %d = %d%s." % (
             _fn(fa["path"]), na, _fn(fb["path"]), nb, na, nb, d,
             (" (the first has %d fewer)" % -d) if d < 0 else ""))
        return a, ev

    # --- stop count
    if re.search(r"stop", ql) and ("count" in OPS or _says(ql, "physical", "different")):
        rows = [(fd, len(fd["stops"])) for fd in feeds]
        ids = {s["stop_id"] for fd in feeds for s in fd["stops"]}
        coords = {(s["stop_lat"].strip(), s["stop_lon"].strip()) for fd in feeds for s in fd["stops"]}
        names = {s["stop_name"].strip().upper() for fd in feeds for s in fd["stops"]}
        tot = sum(n for _, n in rows)
        dup = tot - len(ids)
        has_parent = any(s.get("parent_station") for fd in feeds for s in fd["stops"])
        for fd, n in rows:
            ev.append("%s | %s, stops.txt | %d rows" % (_sid(fd["path"]), _fn(fd["path"]), n))
        ev.append("%s | %s + %s, stops.txt stop_id / stop_lat,stop_lon | %d distinct stop_id, %d distinct coordinate pairs, %d distinct stop_name" % (
            _sid(feeds[0]["path"]), _fn(feeds[0]["path"]), _fn(feeds[-1]["path"]), len(ids), len(coords), len(names)))
        # direction/platform variants: IDs "<base>_<suffix>" whose base ID also exists at the same coordinates
        from collections import Counter
        pos = {s["stop_id"]: (s.get("stop_lat", "").strip(), s.get("stop_lon", "").strip()) for fd in feeds for s in fd["stops"]}
        suf, samepos = Counter(), 0
        for sid_ in ids:
            for L in (1, 2):
                sx_, base_ = sid_[-L:], sid_[:-L].rstrip("_-")
                if sx_.isalpha() and len(base_) >= 2 and base_ in ids:
                    suf[sx_] += 1
                    samepos += pos.get(base_) == pos.get(sid_)
                    break
        vtxt = ""
        if suf:
            sx, sn = suf.most_common(1)[0]
            vtxt = ("%d IDs are another stop ID plus a letter suffix (most often \"%s\", %d IDs), %d of them at exactly "
                    "the same coordinates as their base ID, and " % (sum(suf.values()), sx, sn, samepos))
        a = ("The %s concatenated rows (%s) contain %d different stop IDs, because %d stop IDs appear in %s. "
             "No, that is not the number of physical bus stops: a stop ID is a feed record, not a kerbside stop. "
             "%sthe %d IDs sit at only %d distinct coordinate pairs (%d distinct stop names). The feeds have %s, so the files do "
             "not define a physical-stop count; %d is the number of distinct stop IDs, and the coordinate count is a "
             "closer but still approximate proxy." % (
                 f"{tot:,}", " + ".join(f"{n:,}" for _, n in rows), len(ids), dup,
                 "both operators' files" if len(feeds) == 2 else "more than one feed's files",
                 vtxt[0].upper() + vtxt[1:] if vtxt else "", len(ids), len(coords), len(names),
                 "parent_station links" if has_parent else "no parent_station grouping", len(ids)))
        if not vtxt:
            a = a.replace("kerbside stop. the", "kerbside stop. The")
        return a, ev

    times = _times(q)
    routes = _routes_in(q, feeds)
    qnames = _names_in_text(q, feeds)

    # --- count/list departures of a route from a stop toward somewhere, in a window
    if (OPS & {"count", "first", "last"} or re.search(r"departure", ql)) and not chain:
        origin = qnames[0] if qnames else None
        if not origin or not trips:
            return None  # no stop named in the question: not a departure lookup
        dest = None
        if len(qnames) > 1:
            dest = qnames[1]
        tgt_kw = bool(_AIRPORT_WORDS.search(q.upper()))
        win = None
        m = re.search(r"from (\d{1,2}[:.]\d{2}).*?(?:up to|until|to|before)[^0-9]*(\d{1,2}[:.]\d{2})", q)
        if m:
            win = (_hm(m.group(1).replace(".", ":")), _hm(m.group(2).replace(".", ":")))
            incl = not (re.search(r"before", ql) or _says(ql, "not including", "exclusive"))
        deps = []
        for tr in trips:
            if routes and tr["route"] not in routes:
                continue
            S = tr["stops"]
            for i in range(len(S) - 1):
                if S[i][1] != origin or S[i][4] == "1":
                    continue
                later = [s[1] for s in S[i + 1:]]
                if dest and dest not in later:
                    continue
                if tgt_kw and not any(_is_airport(n) for n in later):
                    continue
                d = S[i][3]
                if win and not (win[0] <= d and (d < win[1] or (incl and d == win[1]))):
                    continue
                deps.append((d, tr, i))
                break
        deps.sort(key=lambda x: x[0])
        def dev(d, tr, i):
            S = tr["stops"]
            return "%s | %s, stop_times.txt trip_id %s (route %s, direction_id %s) | departs %s (%s) at %s, last stop %s at %s" % (
                _sid(tr["feed"]), _fn(tr["feed"]), tr["trip_id"], tr["route"], tr["dir"], S[i][1], S[i][0],
                _fmt(d), S[-1][1], _fmt(S[-1][2]))
        apn = []
        for _d, _tr, _i in deps:
            for _s in _tr["stops"][_i + 1:]:
                if _is_airport(_s[1]) and _s[1] not in apn:
                    apn.append(_s[1])
        aterm = []
        for _d, _tr, _i in deps:
            if _is_airport(_tr["stops"][-1][1]) and _tr["stops"][-1][1] not in aterm:
                aterm.append(_tr["stops"][-1][1])
        apt = ", ".join(aterm or apn)
        tgt = dest.title() if dest else (("the airport (%s)" % apt if apt else "the airport") if tgt_kw else "onward")
        if {"first", "last"} <= OPS:
            if not deps:
                return "No scheduled departures from %s to %s were found in the snapshot." % (origin, tgt), ev
            f0, fl = deps[0], deps[-1]
            ev += [dev(*f0), dev(*fl)]
            rts = sorted({tr["route"] for _, tr, _ in deps})
            a = ("In this snapshot the first scheduled departure from %s towards %s is at %s (route %s, trip %s, arriving %s), and "
                 "the last is at %s (route %s, trip %s, arriving %s). These are the %d trips that call at %s and then at %s later "
                 "in the same trip, so buses going the other way are excluded; routes serving this direction: %s." % (
                     origin.title(), tgt, _fmt(f0[0]), f0[1]["route"], f0[1]["trip_id"], _arr_at(f0[1], f0[2], dest),
                     _fmt(fl[0]), fl[1]["route"], fl[1]["trip_id"], _arr_at(fl[1], fl[2], dest), len(deps),
                     origin.title(), tgt, ", ".join(rts)))
            return a, ev
        ev += [dev(*x) for x in deps[:12]]
        tl = [_fmt(d) for d, _, _ in deps]
        if not deps:
            return ("No %s%s departures from %s%s were found in the snapshot: no trip calls there and later at %s." % (
                "airport-bound " if tgt_kw else "", "/".join(routes) or "bus", origin.title() if origin else "the named stop",
                (" between %s and %s" % (_fmt(win[0]), _fmt(win[1]))) if win else "",
                ("an airport stop" if tgt_kw else tgt)), ev)
        a = ("%d %s%s departures leave %s%s: %s. They are trips whose later stops in the same trip include %s, so departures in the other "
             "direction are not counted." % (
                 len(deps), "airport-bound " if tgt_kw else "", "/".join(routes) or "bus", origin.title() if origin else "?",
                 (" from %s up to, but not including, %s" % (_fmt(win[0]), _fmt(win[1]))) if win and not incl else
                 ((" between %s and %s" % (_fmt(win[0]), _fmt(win[1]))) if win else ""),
                 _join(tl), ("an airport stop (%s)" % apt if apt else "an airport stop") if tgt_kw else tgt))
        return a, ev

    # --- direct comparison between named routes
    if routes and len(qnames) >= 2 and (re.search(r"which departure", ql) or _says(ql, "direct", "compar")) and not chain:
        o, d = qnames[0], qnames[1]
        og = [n for n in _all_names(feeds) if n == o]
        t0 = times[0][0] if times else 0
        per = []
        for r in routes:
            L = _legs_between(trips, og, [d], t0, routes={r})
            L.sort(key=lambda l: (l["arr"], -l["dep"]))
            per.append((r, L[0] if L else None))
        ok = [p for p in per if p[1]]
        ok.sort(key=lambda p: p[1]["arr"])
        for r, l in per:
            if l:
                ev.append(_leg_ev(l))
        parts = []
        for r, l in per:
            if l:
                parts.append("the first direct %s from %s at or after %s leaves at %s and reaches %s at %s" % (
                    r, o.title(), _fmt(t0), _fmt(l["dep"]), d.title(), _fmt(l["arr"])))
            else:
                parts.append("no direct %s runs from %s to %s after %s" % (r, o.title(), d.title(), _fmt(t0)))
        b = ok[0]
        a = ("Take the %s departing %s at %s; it reaches %s earliest, at %s. For comparison, %s." % (
            b[0], o.title(), _fmt(b[1]["dep"]), d.title(), _fmt(b[1]["arr"]), "; ".join(parts)))
        return a, ev

    # --- journey planning with a chain
    if chain:
        O, D = chain[0], chain[-1]
        X = chain[1] if len(chain) > 2 else []
        # given connection check: two routes with two times
        if len(routes) >= 2 and len(times) >= 2 and (re.search(r"transfer", ql) or _says(ql, "connect", "make")) and not _says(ql, "late", "delay"):
            r1, r2 = routes[0], routes[1]
            t1, t2 = times[0][0], times[1][0]
            gap = t2 - t1
            # find the trips
            a1 = [l for l in _legs_between(trips, O, X, None, routes={r1}) if l["arr"] == t1]
            b1 = [l for l in _legs_between(trips, X, D, None, routes={r2}) if l["dep"] == t2]
            for l in a1[:1] + b1[:1]:
                ev.append(_leg_ev(l))
            ok = gap >= xfer
            plan = _plan(trips, chain, 0, xfer)
            # earliest valid onward from that arrival
            nxt = sorted([l for l in _legs_between(trips, X, D, t1 + xfer)], key=lambda l: l["arr"])
            extra = ""
            if not ok and nxt:
                ev.append(_leg_ev(nxt[0]))
                extra = (" With the %d-minute rule, the earliest onward bus after a %s arrival is %s, so that is the "
                         "connection to plan on." % (xfer, _fmt(t1), _leg_txt(nxt[0])))
            a = ("%s. The %s arrives in the interchange group (%s) at %s and the %s leaves at %s, a gap of only %d minutes, "
                 "which is %s the minimum of %d minutes the briefing requires between arrival and onward departure.%s" % (
                     "Yes" if ok else "No", r1, "/".join(x.title() for x in X), _fmt(t1), r2, _fmt(t2), gap,
                     "at least" if ok else "less than", xfer, extra))
            if not a1 or not b1:
                a += " (Note: the scheduled timetable for this date %s.)" % (
                    "does not show that exact %s arrival" % r1 if not a1 else "does not show that exact %s departure" % r2)
            return a, ev
        # delay scenario
        delay = None
        deadline = None
        dm = re.search(r"(\w+) minutes? late", ql)
        if dm and routes and times:
            dmin = int(dm.group(1)) if dm.group(1).isdigit() else WORDNUM.get(dm.group(1), 0)
            r = routes[0]
            td = times[0][0]
            delay = (None, lambda tr, r=r, td=td: tr["route"] == r and any(
                s[3] == td for s in tr["stops"][:1]) , dmin)
            if len(times) > 1:
                deadline = times[1][0]
        if delay:
            plans = _plan(trips, chain, 0, xfer, delay=(lambda tr, s: False, delay[1], delay[2]))
            ok = [p for p in plans if deadline is None or p[1] <= deadline]
            # prefer the latest departure among those that arrive by the deadline, then earliest arrival
            ok.sort(key=lambda p: (-p[0][0]["dep"], p[1]))
            delayed = [t for t in trips if delay[1](t)]
            if ok:
                legs = ok[0][0]
                for l in legs:
                    ev.append(_leg_ev(l))
                for t in delayed[:1]:
                    S = t["stops"]
                    ev.append("%s | %s, stop_times.txt trip_id %s (route %s) | scheduled %s %s, %s %s (+%d min delay per question)" % (
                        _sid(t["feed"]), _fn(t["feed"]), t["trip_id"], t["route"], S[0][1], _fmt(S[0][3]), S[-1][1], _fmt(S[-1][2]), delay[2]))
                desc = " then ".join(_leg_txt(l) for l in legs)
                used_delayed = any(delay[1](l["trip"]) for l in legs)
                d_t = delayed[0] if delayed else None
                note = ""
                if d_t:
                    # where the delayed bus ends up
                    arrX = [s[2] for s in d_t["stops"] if s[1] in X]
                    if arrX:
                        na = arrX[-1] + delay[2]
                        onward = sorted([l for l in _legs_between(trips, X, D, na + xfer)], key=lambda l: l["arr"])
                        note = (" With the delay, the %s %s bus reaches %s at %s instead of %s, so its earliest legal onward "
                                "connection (%d-minute rule) %s." % (
                                    _fmt(delay_t := times[0][0]), routes[0], "/".join(x.title() for x in X), _fmt(na),
                                    _fmt(arrX[-1]), xfer,
                                    ("is " + _leg_txt(onward[0])) if onward else "does not exist"))
                        if onward:
                            ev.append(_leg_ev(onward[0]))
                a = ("Yes, you can still reach %s by %s. Use %s.%s" % (
                    D[0].title(), _fmt(deadline) if deadline else "the deadline", desc, note))
                if not used_delayed and len(legs) > 1:
                    a += " This itinerary avoids the delayed bus and keeps the full %d-minute interchange allowance." % xfer
            else:
                a = "No. With the delay, no itinerary of at most two legs reaches %s by %s." % (D[0].title(), _fmt(deadline or 0))
            return a, ev
        # earliest arrival from a start time
        t0 = times[0][0] if times else 0
        plans = _plan(trips, chain, t0, xfer)
        if not plans:
            return "No itinerary of at most two legs is scheduled after %s." % _fmt(t0), ev
        plans.sort(key=lambda p: (p[1], len(p[0]), -p[0][0]["dep"]))
        legs, arr = plans[0]
        for l in legs:
            ev.append(_leg_ev(l))
        if len(legs) == 2:
            gap = legs[1]["dep"] - legs[0]["arr"]
            a = ("Your earliest scheduled arrival at %s is %s. Take %s, then change and take %s; the %d-minute interchange "
                 "meets the at-least-%d-minute rule." % (
                     legs[1]["trip"]["stops"][legs[1]["j"]][1].title(), _fmt(arr), _leg_txt(legs[0]), _leg_txt(legs[1]),
                     gap, xfer))
        else:
            a = "Your earliest scheduled arrival at %s is %s, on %s, with no change needed." % (
                legs[0]["trip"]["stops"][legs[0]["j"]][1].title(), _fmt(arr), _leg_txt(legs[0]))
        # tied alternatives
        ties = [p for p in plans[1:] if p[1] == arr]
        if ties:
            a += " Other itineraries tie on the same arrival time."
        return a, ev

    # no operation recognised: the row falls back to the base model
    return None


def _arr_at(tr, i, dest):
    if not dest:
        return "at the end of the trip at %s" % _fmt(tr["stops"][-1][2])
    for s in tr["stops"][i + 1:]:
        if s[1] == dest:
            return "at %s at %s" % (dest.title(), _fmt(s[2]))
    return ""


def _join(L):
    if len(L) <= 1:
        return "".join(L)
    return ", ".join(L[:-1]) + " and " + L[-1]


# ---------------------------------------------------------------- 3DBAG
def _ring_vec(P):
    P = np.asarray(P, float)
    return 0.5 * np.cross(P, np.roll(P, -1, axis=0)).sum(axis=0)


def _face_area(V, face):
    a = np.linalg.norm(_ring_vec(V[face[0]]))
    for h in face[1:]:
        a -= np.linalg.norm(_ring_vec(V[h]))
    return a


def _face_proj(V, face):
    a = abs(_ring_vec(V[face[0]])[2])
    for h in face[1:]:
        a -= abs(_ring_vec(V[h])[2])
    return a


def _shell_volume(V, shell):
    vol = 0.0
    for face in shell:
        for ring in face:
            P = V[ring]
            o = P[0]
            for i in range(1, len(P) - 1):
                vol += np.dot(o, np.cross(P[i], P[i + 1])) / 6.0
    return vol


def _load_bag(files):
    pages = []
    for f in files:
        if not _is_bag(f):
            continue
        j = json.load(open(f))
        tr = j["metadata"]["transform"]
        sc, tl = np.array(tr["scale"], float), np.array(tr["translate"], float)
        feats = []
        for k, ft in enumerate(j.get("features", [])):
            V = np.array(ft.get("vertices", []), float) * sc + tl
            feats.append({"idx": k, "id": ft.get("id"), "V": V, "co": ft["CityObjects"]})
        pages.append({"path": f, "j": j, "feats": feats})
    return pages


def _buildings(pages):
    """distinct Building id -> (page, feature, building obj, parts)"""
    out = {}
    for p in pages:
        for ft in p["feats"]:
            for cid, co in ft["co"].items():
                if co.get("type") == "Building" and cid not in out:
                    parts = {c: ft["co"][c] for c in co.get("children", []) if c in ft["co"]}
                    out[cid] = (p, ft, co, parts)
    return out


def _geoms(parts, lod):
    for pid, po in parts.items():
        for g in po.get("geometry", []):
            if str(g.get("lod")) == lod:
                yield pid, g


def _roof_faces(V, g):
    sem = g.get("semantics", {})
    surfs = sem.get("surfaces", [])
    vals = sem.get("values", [[]])
    shells = g["boundaries"] if g["type"] == "Solid" else [g["boundaries"]]
    vals = vals if g["type"] == "Solid" else [vals]
    for si, shell in enumerate(shells):
        for fi, face in enumerate(shell):
            v = vals[si][fi] if si < len(vals) and fi < len(vals[si]) else None
            if v is None:
                continue
            s = surfs[v]
            if s.get("type") == "RoofSurface":
                yield face, s, fi


def _flat_idx(b):
    """all vertex indices in a nested CityJSON boundaries array"""
    if isinstance(b, int):
        return [b]
    return [i for x in (b or []) for i in _flat_idx(x)]


def _focus_id(text, bld):
    m = re.findall(r"(\d{10,})", text)
    for x in m:
        for b in bld:
            if b.endswith(x):
                return b
    return None


def _bev(p, ft, what, extra=""):
    return "%s | %s, features[%d] id %s%s | %s" % (_sid(p["path"]), _fn(p["path"]), ft["idx"], ft["id"], extra, what)


def _lods(text):
    return re.findall(r"lod\s*([0-9]\.[0-9])", text, re.I)


def _rng(text, key):
    m = re.search(key + r"\s*(\d+(?:\.\d+)?)\s*°?\s*[–-]\s*(\d+(?:\.\d+)?)\s*°?", text)
    return (float(m.group(1)), float(m.group(2))) if m else None


def _r(x, nd):
    return f"{x:,.{nd}f}"


def _r2(x):
    try:
        return "%.2f" % float(x)
    except (TypeError, ValueError):
        return x


def _bag_answer(q, c, files):
    pages = _load_bag(files)
    bld = _buildings(pages)
    ql = q.lower()
    OPS = set(lib_ops.ops_of(q))
    ev = []
    nd_area = _nd(c, "area")
    nd_vol = _nd(c, "volume")
    nd_pct = _nd(c, "percentage")
    fid = _focus_id(q, bld) or _focus_id(c, bld)
    K.clear()
    K.update(_bind_keys(files))

    # --- solar screen
    if _says(ql, "panel", "screen", "kwp", "capacity", "generation", "electricity"):
        tilt = (_rng(c, re.escape(K["tilt"])) if K.get("tilt") else None) or _rng(q, r"tilt")
        az = (_rng(c, re.escape(K["azim"])) if K.get("azim") else None) or _rng(q, r"azimuth")
        cov = _stated(q, c, "coverage", r"(\d+(?:\.\d+)?)\s*%")
        cov = cov / 100 if cov is not None and 0 < cov <= 100 else None
        wp = _stated(q, c, None, r"(\d+(?:\.\d+)?)\s*Wp/m")
        lod = (_lods(c) or [_TOP[0]])[0]
        tot, roof_all, rows = 0.0, 0.0, []
        for bid, (p, ft, co, parts) in bld.items():
            ba = 0.0
            for pid, g in _geoms(parts, lod):
                for face, s, fi in _roof_faces(ft["V"], g):
                    a = _face_area(ft["V"], face)
                    roof_all += a
                    t_, z_ = s.get(K.get("tilt")), s.get(K.get("azim"))
                    if t_ is None or z_ is None:
                        continue
                    if tilt and not (tilt[0] <= t_ <= tilt[1]):
                        continue
                    if az and not (az[0] <= z_ <= az[1]):
                        continue
                    ba += a
            tot += ba
            rows.append((bid, ba, p, ft))
        for bid, ba, p, ft in rows:
            ev.append(_bev(p, ft, "LoD %s RoofSurface faces passing the screen: %s m2 (3D ring area from decoded vertices)" % (lod, _r(ba, 2)),
                           ", CityObjects %s-0 geometry semantics @tilt@/@azim@" % bid))
        if (re.search(r"annual|kwh", ql) or _says(ql, "generation", "electricity", "yield")):
            have_irr = any(re.search(r"irradi|ghi|kwh", json.dumps(p["j"]["metadata"]), re.I) for p in pages)
            ev.append("%s | %s, metadata / feature attributes | geometry, roof azimuth and tilt only; no irradiance, shading, losses or system data" % (
                _sid(pages[0]["path"]), _fn(pages[0]["path"])))
            kwp = tot * (cov or 0) * (wp or 0) / 1000.0
            cap = ("about %s kWp from %s m² of screened roof at %g%% coverage and %g Wp/m²" % (_r(kwp, 2), _r(tot, 2), cov * 100, wp)
                   if cov and wp else "from %s m² of screened roof" % _r(tot, 2))
            a = (("No. " if not have_irr else "Only with the packet's irradiance metadata, which this answer does not model. ")
                 + "From this packet alone you can only get a hypothetical nameplate (peak) capacity, %s. Turning that into annual electricity (kWh per year) needs solar irradiance or a yield "
                 "factor for the site, shading, system losses and inverter assumptions, none of which are in the 3DBAG "
                 "pages; they contain building geometry and roof orientation/tilt attributes only. An annual figure would "
                 "need an external solar resource dataset or tool and should be labelled as an estimate." % cap)
            if have_irr:
                a += " (The metadata mentions irradiance terms, but no usable yield series.)"
            return a, ev
        if not (cov and wp):
            return None
        panel = tot * cov
        kwp = panel * (wp or 0) / 1000.0
        scr = " and ".join(x for x in (("tilt %g°–%g°" % tilt) if tilt else "", ("azimuth %g°–%g°" % az) if az else "") if x)
        tmpl_ = ("Counting each of the %d distinct buildings once and using their LoD %s roof faces, the roof faces with recorded "
                + (scr + " (inclusive)" if scr else "tilt and azimuth (no screen range stated)").replace("%", "%%")
                + " have a combined 3D surface area of %s m². At %g%% panel coverage "
                "that is %s m² of panel, which at %g Wp/m² gives a hypothetical peak capacity of %s kWp. Per building: %s. "
             "Screened roof area: %s m²; panel area: %s m²; nameplate capacity: %s kWp.")
        a = (tmpl_ % (
                 len(bld), lod, _r(tot, 2), cov * 100, _r(panel, 2), wp,
                 _r(kwp, 2), "; ".join("%s %s m²" % (b.split(".")[-1], _r(x, 2)) for b, x, _, _ in rows),
                 _r(tot, 2), _r(panel, 2), _r(kwp, 2)))
        return a, ev

    # --- counts / inventory
    if ("count" in OPS or _says(ql, "distinct")) and not fid:
        for p in pages:
            j = p["j"]
            ids = [ft["id"] for ft in p["feats"]]
            ev.append("%s | %s, numberMatched/numberReturned/features | numberMatched %s, numberReturned %s, features array has %d: %s" % (
                _sid(p["path"]), _fn(p["path"]), j.get("numberMatched"), j.get("numberReturned"), len(ids), ", ".join(ids)))
        both = [b for b in bld if sum(any(b in ft["co"] for ft in p["feats"]) for p in pages) > 1]
        nf = sum(len(p["feats"]) for p in pages)
        nco = sum(len(ft["co"]) for p in pages for ft in p["feats"])
        nparts = len({cid for p in pages for ft in p["feats"] for cid, co in ft["co"].items()
                      if co.get("type") == "BuildingPart"})
        if nparts:
            ptxt = (", and the files also hold %d distinct BuildingPart child objects (%d CityObject records in all), so a "
                    "CityObject count is not a building count" % (nparts, nco))
        else:
            ptxt = ""
        a = ("You downloaded %d different buildings. The %s features arrays hold %d feature records (%s), and %s "
             "appear on more than one page, so the distinct Building identifiers are %s. The counters disagree because "
             "numberReturned (%s) and numberMatched (%s) are the API's page and query counters, not a count of the objects "
             "actually present in these files%s." % (
                 len(bld), "two pages'" if len(pages) == 2 else "%d pages'" % len(pages),
                 nf, " + ".join(str(len(p["feats"])) for p in pages),
                 (_join([b.split(".")[-1] for b in both]) if both else "none"), _join([b for b in bld]),
                 " and ".join(str(p["j"].get("numberReturned")) for p in pages),
                 " and ".join(str(p["j"].get("numberMatched")) for p in pages), ptxt))
        return a, ev

    if _says(ql, "complete", "inventory", "all the building", "all building", "whole area") and not (re.search(r"volume", ql) or _says(ql, "solid", "mesh", "face")):
        for p in pages:
            j = p["j"]
            ev.append("%s | %s, numberMatched/numberReturned/features/links | numberMatched %s, numberReturned %s, %d features, links: %s" % (
                _sid(p["path"]), _fn(p["path"]), j.get("numberMatched"), j.get("numberReturned"), len(p["feats"]),
                ", ".join(l.get("rel", "") for l in j.get("links", []))))
        nm = max(int(p["j"].get("numberMatched") or 0) for p in pages)
        rels = sorted({l.get("rel", "") for p in pages for l in p["j"].get("links", []) if isinstance(l, dict)})
        nxt = [r_ for r_ in rels if re.search(r"next|last", r_ or "", re.I)]
        a = ("No. These are partial extracts of a paged API response, not a complete inventory. The pages report numberMatched "
             "of %s buildings for the query, yet the features arrays contain only %d distinct buildings (%s)%s. Treat the "
             "files as a sample; to get the complete inventory you must %s until all matched features are retrieved." % (
                 " and ".join(str(p["j"].get("numberMatched")) for p in pages), len(bld), ", ".join(bld),
                 (", and the response includes paging links (%s) to further results" % ", ".join(nxt)) if nxt else "",
                 "follow the next-page links (or query again)" if nxt else "query the API again for the remaining pages"))
        if nm <= len(bld):
            a = "The pages report numberMatched %d and contain %d distinct buildings, so the extract appears complete." % (nm, len(bld))
        return a, ev

    # --- extreme roof height over all buildings: bound max-roof attribute when every building has it, else the
    # highest vertex of each building's top-LoD geometry (vertices already scaled and translated)
    ext = ("min" if (OPS & {"min"} or _says(ql, "lowest", "smallest", "minimum")) else
           "max" if (OPS & {"max"} or _says(ql, "highest", "tallest", "largest", "maximum")) else None)
    if ext and fid is None and bld and _says(ql, "roof", "height", "tall") and not _says(ql, "ridge", "volume", "area"):
        rk = K.get("rmax")
        vals = {}
        for b, (p, ft, co, parts) in bld.items():
            at = co.get("attributes", {}) or {}
            if rk and isinstance(at.get(rk), (int, float)):
                vals[b] = (float(at[rk]), "attribute %s" % rk)
                continue
            zs = [float(ft["V"][r_][2]) for _, g in list(_geoms(parts, _TOP[0])) + list(_geoms({b: co}, _TOP[0]))
                  for r_ in _flat_idx(g.get("boundaries"))]
            if zs:
                vals[b] = (max(zs), "LoD %s geometry top vertex" % _TOP[0])
        if len(vals) != len(bld):
            return None  # some buildings carry no usable height: an extreme over a partial set would mislead
        pick = (max if ext == "max" else min)(vals, key=lambda b: vals[b][0])
        v, how = vals[pick]
        srcs = sorted({h for _, h in vals.values()})
        for p in pages:
            ev.append("%s | %s, CityObjects Building roof height (%s) | %d buildings" % (
                _sid(p["path"]), _fn(p["path"]), "; ".join(srcs), len(vals)))
        a = ("The %s roof height among the %d buildings is %s m (building %s; from the %s)." % (
             "highest" if ext == "max" else "lowest", len(vals), _r2(v), pick, how))
        return a, ev

    if fid is None and bld:
        fid = next(iter(bld))
    if fid not in bld:
        return ("The supplied pages contain no Building object to answer this question about.",
                ["%s | %s, CityObjects | no Building objects found" % (_sid(files[0]), _fn(files[0]))])
    p, ft, co, parts = bld[fid]
    at = co.get("attributes", {}) or {}
    V = ft["V"]

    # --- ridge height null
    if _says(ql, "ridge", "nok", "roof height"):
        keys = [K[t] for t in ("ridge", "nridge", "rtype", "rmax", "rmin", "ground") if K.get(t) in at]
        ev.append(_bev(p, ft, "; ".join("%s=%s" % (k, json.dumps(at[k])) for k in sorted(keys)), ", CityObjects %s attributes" % fid))
        roof22 = [s for _, g in _geoms(parts, _TOP[0]) for _, s, _ in _roof_faces(V, g)]
        zs = []
        for _, g in _geoms(parts, _TOP[0]):
            for face, s, fi in _roof_faces(V, g):
                for r_ in face:
                    zs += list(V[r_][:, 2])
        nok = at.get(K.get("ridge"))
        nn = at.get(K.get("nridge"))
        noridge = (", which indicates no ridge line was detected" if str(nn) in ("0", "0.0") else "")
        if nok is not None:
            a = ("Neither is needed. This building has a ridge height @ridge@ = %s m NAP, so record that value; the "
                 "building has %d LoD @LOD@ roof faces%s, with @rmax@ = %s and @rmin@ = %s (NAP metres), "
                 "@rtype@ = %s and @nridge@ = %s. Keep the roof in the model." % (
                     _r2(nok), len(roof22),
                     (" with roof vertices between %s m and %s m NAP" % (_r(min(zs), 2), _r(max(zs), 2))) if zs else "",
                     _r2(at.get(K.get("rmax"))), _r2(at.get(K.get("rmin"))), at.get(K.get("rtype")), nn))
            return a, ev
        a = ("Neither. A missing ridge height (@ridge@ = %s) means the value was not provided, not that the roof is at "
             "height zero, so do not record 0 m. The building still has %d LoD @LOD@ roof faces in its geometry%s, and "
             "related attributes such as @rmax@ = %s and @rmin@ = %s (NAP metres) remain usable, together "
             "with @rtype@ = %s and @nridge@ = %s%s. Keep the roof in the "
             "model, store the ridge height as missing (null), and use the geometry or the other roof-height attributes "
             "for the roof." % (
                 json.dumps(nok), len(roof22),
                 (" with roof vertices between %s m and %s m NAP" % (_r(min(zs), 2), _r(max(zs), 2))) if zs else "",
                 _r2(at.get(K.get("rmax"))), _r2(at.get(K.get("rmin"))), at.get(K.get("rtype")), nn, noridge))
        return a, ev

    # --- construction year vs register dates (year key bound by word piece, date keys by value shape)
    yk = K.get("year")
    if _says(ql, "built", "construction", "date") and yk:
        by = at.get(yk)
        if by is None:
            return None
        dk = [k for k in at if k != yk and re.match(r"\d{4}-\d\d-\d\d", str(at.get(k) or ""))]
        ev.append(_bev(p, ft, "; ".join("%s=%s" % (k, at[k]) for k in [yk] + dk), ", CityObjects %s attributes" % fid))
        qy = re.findall(r"\b(\d{4})\b", q)
        asked = qy[0] if qy else None
        is_reg = bool(asked) and any(str(at.get(k)).startswith(asked) for k in dk)
        if asked and str(by) == asked:
            lead = "Yes, the construction year %s is %s, matching your date." % (yk, by)
        elif asked:
            lead = "No, it was not built in %s." % asked
        else:
            lead = "The register dates are not the construction year."
        a = (lead + (" The date in your record is an administrative register date:" if is_reg else
                     " The register dates are administrative:") +
             " in the building attributes %s, which describe when this version of the register record was documented "
             "and registered. The construction year is the separate attribute %s, which is %s, so use %s as the "
             "construction year." % ("; ".join("%s is %s" % (k, at[k]) for k in dk) or "no date fields are present",
                                     yk, by, by))
        return a, ev

    lods = _lods(q) or _lods(c)

    def vol(lod):
        v = 0.0
        for pid, g in _geoms(parts, lod):
            for shell in (g["boundaries"] if g["type"] == "Solid" else []):
                v += _shell_volume(V, shell)
        return abs(v)

    def roofs(lod=_TOP[0]):
        a3, a2, n = 0.0, 0.0, 0
        for pid, g in _geoms(parts, lod):
            for face, s, fi in _roof_faces(V, g):
                a3 += _face_area(V, face)
                a2 += _face_proj(V, face)
                n += 1
        return a3, a2, n

    # --- volume comparison
    if re.search(r"volume", ql) and (OPS & {"difference", "change"} or _says(ql, "smaller", "reduction", "compar", "than")) and len(set(lods)) >= 2:
        hi = max(lods, key=float)
        lo = [l for l in lods if l != hi][0]
        vh, vl = vol(hi), vol(lo)
        red = (vl - vh) / vl * 100
        ev.append(_bev(p, ft, "LoD %s closed solid volume %s m3; LoD %s closed solid volume %s m3 (divergence theorem on decoded vertices)" % (
            hi, _r(vh, 3), lo, _r(vl, 3)), ", CityObjects %s-0 geometry lod %s and %s" % (fid, hi, lo)))
        ev.append(_bev(p, ft, "%s=%s, %s=%s (published attributes)" % (
            _vk(hi), at.get(_vk(hi)), _vk(lo),
            at.get(_vk(lo))), ", CityObjects %s attributes" % fid))
        a = ("The focus building's LoD %s closed-solid mesh volume is %s m³ and its LoD %s mesh volume is %s m³, so the LoD %s "
             "mesh is %s m³ smaller, a reduction of %s%% relative to LoD %s." % (
                 hi, _r(vh, nd_vol), lo, _r(vl, nd_vol), hi, _r(vl - vh, nd_vol), _r(red, nd_pct), lo))
        return a, ev

    # --- single volume
    if re.search(r"volume", ql):
        lod = lods[0] if lods else _TOP[0]
        v = vol(lod)
        nf = sum(len(sh) for _, g in _geoms(parts, lod) for sh in g["boundaries"])
        pub = at.get(_vk(lod))
        ev.append(_bev(p, ft, "LoD %s Solid, %d faces (roof, wall and ground), enclosed volume %s m3 from decoded vertices" % (
            lod, nf, _r(v, 3)), ", CityObjects %s-0 geometry lod %s" % (fid, lod)))
        ev.append(_bev(p, ft, "published %s=%s" % (_vk(lod), pub), ", CityObjects %s attributes" % fid))
        a = ("Using the single closed LoD %s solid of the focus building (all %d roof, wall and ground faces, coordinates decoded "
             "with the file's scale and translate), the enclosed volume is %s m³.%s" % (
                 lod, nf, _r(v, nd_vol),
                 (" For reference, the precomputed %s field says %s m³, but the figure above is computed from the mesh." % (
                     _vk(lod), _r2(pub))) if pub is not None else ""))
        return a, ev

    a3, a2, n = roofs(_TOP[0])
    # --- top-down vs 3D
    if _says(ql, "top-down", "top down", "footprint", "plan area", "projected", "miss"):
        miss = (a3 - a2) / a3 * 100
        ev.append(_bev(p, ft, "%d LoD @LOD@ RoofSurface faces: 3D area %s m2, horizontal (top-down) projection %s m2" % (
            n, _r(a3, 3), _r(a2, 3)), ", CityObjects %s-0 geometry lod @LOD@ semantics RoofSurface" % fid))
        a = ("The focus building's LoD @LOD@ roof surfaces measure %s m² in 3D but only %s m² when projected top-down, so using "
             "the top-down area would miss %s m², which is %s%% of the true sloped roof surface (%s%% relative to the "
             "top-down area)." % (
                 _r(a3, nd_area), _r(a2, nd_area), _r(a3 - a2, nd_area), _r(miss, nd_pct), _r((a3 - a2) / a2 * 100, nd_pct)))
        return a, ev

    # --- roof area vs attributes
    if _says(ql, "roof"):
        pl, sc = at.get(K.get("rflat")), at.get(K.get("rslope"))
        ev.append(_bev(p, ft, "%d LoD @LOD@ RoofSurface faces, 3D ring area total %s m2" % (n, _r(a3, 3)),
                       ", CityObjects %s-0 geometry lod @LOD@ semantics RoofSurface" % fid))
        ev.append(_bev(p, ft, "@rflat@=%s, @rslope@=%s" % (pl, sc), ", CityObjects %s attributes" % fid))
        s = (pl or 0) + (sc or 0)
        diff = a3 - s
        agree = abs(diff) <= 0.5 * 10 ** (-nd_area) + 0.05
        a = ("The supplied LoD @LOD@ mesh has %d roof faces with a total 3D surface area of %s m². Adding the published attributes "
             "@rflat@ (%s m²) and @rslope@ (%s m²) gives %s m², so %s (difference %s m², %s%%)." % (
                 n, _r(a3, nd_area), pl, sc, _r(s, nd_area),
                 "they agree" if agree else "they do not agree exactly",
                 _r(diff, nd_area), _r(diff / s * 100 if s else 0, nd_pct)))
        if not agree:
            a += (" The attributes are 3DBAG's own precomputed roof areas (flat and sloped parts) and need not match an area "
                  "recomputed from the mesh faces, so report the mesh figure when you need coordinate-derived area.")
        return a, ev

    a = "The focus building %s has %d LoD @LOD@ roof faces with %s m² of 3D roof area." % (fid, n, _r(a3, nd_area))
    ev.append(_bev(p, ft, "LoD @LOD@ roof area %s m2" % _r(a3, 2)))
    return a, ev


# ---------------------------------------------------------------- entry
def _stated(q, c, word, pat):
    """A value the question or context states: the first match of pat in a sentence that
    contains word (any sentence when word is None); question first. None when not stated."""
    for t in (q or "", c or ""):
        for sent in re.split(r"(?<=[.;!?])\s+|\n", t):
            if word and not re.search(r"\b%s\b" % word, sent, re.I):
                continue
            m = re.search(pat, sent)
            if m:
                return float(m.group(1))
    return None


def answer(question, context, files):
    try:
        files = [Path(f) for f in files]
        question, context = question or "", context or ""
        bag = any(_is_bag(f) for f in files)
        if bag and not all(_is_bag(f) for f in files):
            # mixed file families: the CityJSON spec words in the question pick the 3D-building side
            bag = _says(question.lower(), "building", "roof", "lod")
        r = _bag_answer(question, context, files) if bag else _gtfs_answer(question, context, files)
        if not r or not r[0]:
            return None
        a, ev = r
        if bag:
            a, ev = _fill(a), [_fill(e) for e in ev]
        if not ev:
            ev = ["%s | %s, file | source file" % (_sid(files[0]), _fn(files[0]))]
        return {"answer": a, "evidence": ev}
    except Exception:
        return None
