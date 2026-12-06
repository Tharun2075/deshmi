"""Pack w3a: metropolitan rail GTFS snapshot with pathways/levels.

Every number is computed at run time from the supplied GTFS tables; the case
parameters (trip ids, stop ids, entrances, dates, radius, buffer, departure
time) are parsed from the question and its context.
"""
from __future__ import annotations

import calendar
import datetime as dt
import heapq
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from packs import lib_ops, lib_schema, lib_time

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
WEEKDAYS = [d.lower() for d in calendar.day_name]
MODE_NAMES = {"1": "walkway", "2": "stairs", "3": "moving sidewalk/travelator", "4": "escalator",
              "5": "elevator (lift)", "6": "fare gate", "7": "exit gate"}
LT_NAMES = {"0": "stop/platform (location_type 0 or blank)", "1": "station (location_type 1)",
            "2": "entrance/exit (location_type 2)", "3": "generic node (location_type 3)",
            "4": "boarding area (location_type 4)"}
TABLES = ("agency", "stops", "routes", "trips", "stop_times", "calendar", "calendar_dates",
          "transfers", "pathways", "levels", "shapes", "feed_info", "fare_attributes",
          "fare_rules", "fare_products", "fare_leg_rules", "frequencies")
_CACHE: dict = {}


# ----------------------------------------------------------------- matching
def _head(p: Path, n: int = 300) -> str:
    try:
        with open(p, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(n)
    except Exception:
        return ""


def _table_name(p: Path):
    n = Path(p).name
    base = n.split("__", 1)[1] if "__" in n else n
    stem = base.rsplit(".", 1)[0].lower()
    return stem if stem in TABLES else None


def match(files) -> bool:
    files = [Path(f) for f in files]
    has_path = has_stops = False
    for p in files:
        h = _head(p, 300).splitlines()[0] if _head(p, 300) else ""
        if "pathway_mode" in h and "from_stop_id" in h:
            has_path = True
        if "stop_lat" in h and "location_type" in h:
            has_stops = True
    return has_path or (has_stops and any(_table_name(p) == "stop_times" for p in files))


# ----------------------------------------------------------------- loading
def _src(p) -> str:
    n = Path(p).name
    return n.split("__")[0] if "__" in n else n


def _fname(p) -> str:
    n = Path(p).name
    return n.split("__", 1)[1] if "__" in n else n


def _load(files):
    files = [Path(f) for f in files]
    key = tuple(sorted(str(f) for f in files))
    if key in _CACHE:
        return _CACHE[key]
    g = {"path": {}, "files": files}
    for p in files:
        t = _table_name(p)
        if t and t not in g["path"]:
            g["path"][t] = p
    _CACHE.clear()
    _CACHE[key] = g
    return g


def T(g, name) -> pd.DataFrame:
    if name not in g:
        p = g["path"].get(name)
        if p is None:
            g[name] = None
        else:
            cols = None
            if name == "stop_times":
                cols = ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"]
            df = pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig", usecols=cols)
            df["rown"] = df.index + 2
            g[name] = df
    return g[name]


def ev(g, table, row, what):
    p = g["path"][table]
    where = f"row {row}" if isinstance(row, (int,)) or str(row).isdigit() else str(row)
    return f"{_src(p)} | {_fname(p)}, {where} | {what}"


def stop_row(g, sid):
    st = T(g, "stops")
    r = st[st.stop_id == sid]
    return None if r.empty else r.iloc[0]


def stop_label(g, sid):
    r = stop_row(g, sid)
    if r is None:
        return sid
    extra = f" platform {r.platform_code}" if r.platform_code and r.location_type in ("", "0") else ""
    return f"{r.stop_name}{extra} ({sid})"


# ----------------------------------------------------------------- parsing
def fulltext(q, c):
    return f"{q}\n{c or ''}"


def year_of(text):
    m = re.search(r"\b(20\d\d)\b", text)
    return int(m.group(1)) if m else dt.date.today().year


def parse_date(text, prefer=None):
    """First date mentioned (question first, then context)."""
    for src in ([prefer] if prefer else []) + [text]:
        if not src:
            continue
        low = src.lower()
        y = year_of(text)
        best = None
        for rx, _ in lib_time.HOLIDAYS:  # named holidays resolved by the shared calendar rule table
            hm = re.search(rx, low.replace("’", "'"))
            hd = lib_time.holiday(hm.group(0), y) if hm else None
            if hd and (best is None or hm.start() < best[0]):
                best = (hm.start(), hd)
        m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?(?:\s+(20\d\d))?", src)
        while m and m.group(2).lower() not in MONTHS:
            m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?(?:\s+(20\d\d))?", src[m.end():]) and None
        for m in re.finditer(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?(?:,?\s+(20\d\d))?", src):
            if m.group(2).lower() in MONTHS:
                yy = int(m.group(3)) if m.group(3) else y
                d = dt.date(yy, MONTHS[m.group(2).lower()], int(m.group(1)))
                if best is None or m.start() < best[0]:
                    best = (m.start(), d)
                break
        m = re.search(r"\b(20\d\d)-?(\d\d)-?(\d\d)\b", src)
        if m and best is None:
            best = (m.start(), dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        if best:
            return best[1]
    return None


def service_day_ctx(c):
    m = re.search(r"service day\s+(?:[A-Za-z]+\s+)?(\d{1,2}\s+[A-Za-z]+\s+20\d\d)", c or "")
    return parse_date(m.group(1)) if m else None


def trip_ids(text, g=None):
    """Trip ids named in the text, validated against trips.txt (any id format): ids that follow the
    word 'trip' first, then any other token of 4+ characters with a digit that is a real trip_id."""
    text = text or ""
    known = set(T(g, "trips").trip_id) if g is not None and T(g, "trips") is not None else None
    out = []

    def add(tok):
        tok = tok.strip().rstrip(".,;:)")
        if tok and tok not in out and (known is None or tok in known):
            out.append(tok)
    for m in re.finditer(r"\btrip(?:_id)?s?\s*:?\s+([^\s,;()]+)", text, re.I):
        add(m.group(1))
    for tok in re.findall(r"[A-Za-z0-9_.:\-]{4,}", text):
        if re.search(r"\d", tok) and known is not None:
            add(tok)
    return out


def hms(s):
    h, m, sec = (int(x) for x in s.split(":"))
    return h * 3600 + m * 60 + sec


def hms_str(sec):
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def dur_str(sec):
    sec = int(sec)
    m, s = divmod(sec, 60)
    if m == 0:
        return f"{sec} seconds"
    return f"{sec} seconds ({m} min {s} s)" if s else f"{sec} seconds ({m} min)"


def fdate(d):
    return f"{calendar.day_name[d.weekday()]} {d.day} {calendar.month_name[d.month]} {d.year}"


# ----------------------------------------------------------------- calendar
def active_services(g, d, exceptions=True):
    cal = T(g, "calendar")
    ds = d.strftime("%Y%m%d")
    wd = WEEKDAYS[d.weekday()]
    act = set()
    rows = {}
    if cal is not None:
        m = (cal[wd] == "1") & (cal.start_date <= ds) & (cal.end_date >= ds)
        act = set(cal[m].service_id)
        rows = dict(zip(cal.service_id, cal.rown))
    removed, added = [], []
    cd = T(g, "calendar_dates")
    if exceptions and cd is not None:
        sub = cd[cd.date == ds]
        for _, r in sub.iterrows():
            if r.exception_type == "2" and r.service_id in act:
                act.discard(r.service_id)
                removed.append((r.service_id, int(r.rown)))
            elif r.exception_type == "1":
                act.add(r.service_id)
                added.append((r.service_id, int(r.rown)))
    return act, removed, added, rows


def active_trips(g, d, exceptions=True):
    act, rem, add, rows = active_services(g, d, exceptions)
    tr = T(g, "trips")
    return tr[tr.service_id.isin(act)], act, rem, add, rows


# ----------------------------------------------------------------- pathways
def graph(g, modes=None, bidir=True, force_bidir=False):
    pw = T(g, "pathways")
    adj = {}
    for r in pw.itertuples(index=False):
        if modes is not None and r.pathway_mode not in modes:
            continue
        t = int(float(r.traversal_time)) if r.traversal_time != "" else None
        if t is None:
            continue
        adj.setdefault(r.from_stop_id, []).append((r.to_stop_id, t, r))
        if (bidir and r.is_bidirectional == "1") or force_bidir:
            adj.setdefault(r.to_stop_id, []).append((r.from_stop_id, t, r))
    return adj


def shortest(adj, src, dst):
    dist = {src: 0}
    prev = {}
    pq = [(0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1 << 60):
            continue
        if u == dst:
            break
        for v, w, r in adj.get(u, []):
            nd = d + w
            if nd < dist.get(v, 1 << 60):
                dist[v] = nd
                prev[v] = (u, r, w)
                heapq.heappush(pq, (nd, v))
    if dst not in dist:
        return None, []
    path, n = [], dst
    while n != src:
        u, r, w = prev[n]
        path.append((u, n, r, w))
        n = u
    return dist[dst], path[::-1]


def _spec_modes(*words):
    """GTFS pathway_mode codes whose spec name contains any of the words."""
    return {k for k, v in MODE_NAMES.items() if any(w in v for w in words)}


def modes_of(text, which):
    """Mode sets parsed from the question/context; when none is stated, step-free = every GTFS
    pathway mode except those that involve steps (stairs, escalator) per the GTFS spec."""
    m = re.search(r"step[- ]free[^.]*?\bmodes?\s+(\d(?:[\d,\s]|and|or)*)", text, re.I)
    sf = set(re.findall(r"\d", m.group(1))) if m else set(MODE_NAMES) - _spec_modes("stairs", "escalator")
    if which == "unrestricted":
        return None
    if which == "nolift":
        m2 = re.search(r"(?:lifts?|elevators?)[^.]*?\bremoves?\s+modes?\s+(\d)", text, re.I)
        return sf - ({m2.group(1)} if m2 else _spec_modes("elevator"))
    return sf


def leg_text(g, path):
    pw = T(g, "pathways")
    parts = []
    for u, v, r, w in path:
        rev = " (reverse of a bidirectional link)" if r.from_stop_id != u else ""
        parts.append(f"{u} → {v} [{MODE_NAMES.get(r.pathway_mode, r.pathway_mode)}, {w} s{rev}]")
    return "; ".join(parts)


def path_ev(g, path, limit=6):
    out = []
    pw = T(g, "pathways")
    idx = dict(zip(pw.pathway_id, pw.rown))
    for u, v, r, w in path[:limit]:
        out.append(ev(g, "pathways", int(idx.get(r.pathway_id, 0)),
                      f"{r.pathway_id}: {r.from_stop_id}→{r.to_stop_id}, mode {r.pathway_mode}, "
                      f"bidirectional {r.is_bidirectional}, traversal_time {r.traversal_time}"))
    return out


def case_ids(c):
    """Entrance id, platform stop id and named entrances from the case context."""
    ent = (re.search(r"entrance\s+([A-Za-z]\w*:[\w:]+)", c or "")
           or re.search(r"entrance\s+(?:id\s+)?(\w*\d\w*)", c or ""))
    plat = re.search(r"platform\s+\w+,\s*stop\s+(\w+)", c or "")
    named = {}
    for m in re.finditer(r"([A-Z][\w']*(?:\s+[A-Z][\w']*)*\s+(?:St|Street|Rd|Road|Ave|Avenue|Lane|Place|Square))\s+"
                         r"(?:entrance\s+)?([A-Za-z]\w*:[\w:]+)", c or ""):
        named.setdefault(m.group(1), m.group(2))
    return (ent.group(1) if ent else None), (plat.group(1) if plat else None), named


def entrance_for_question(q, c):
    ent, plat, named = case_ids(c)
    for name, sid in named.items():
        if name.lower() in q.lower():
            return sid, plat
    return ent, plat


# ----------------------------------------------------------------- calculators
def a_trip_flags(q, c, g):
    ids = trip_ids(fulltext(q, c), g)
    # a question about "the selected <kind> trip" picks the context line labelled "<kind> trip: <id>"
    kind = re.search(r"\b(?:selected|this|that|the)\s+([a-z\-]+)\s+trip\b", q, re.I)
    m = re.search(re.escape(kind.group(1)) + r"\s+trip:\s*(\S+)", c or "", re.I) if kind else None
    tid = m.group(1).rstrip(".,;") if m and m.group(1).rstrip(".,;") in set(T(g, "trips").trip_id) else (ids[0] if ids else None)
    tr = T(g, "trips")
    r = tr[tr.trip_id == tid].iloc[0]
    bk = {"0": "no information", "1": "bicycles allowed", "2": "bicycles not allowed (prohibited)"}
    wc = {"0": "no information", "1": "the vehicle can accommodate at least one wheelchair rider",
          "2": "no wheelchair riders can be accommodated"}
    d = service_day_ctx(c)
    act = ""
    if d:
        svc, *_ = active_services(g, d)
        act = (f" The trip runs on service {r.service_id}, which is "
               f"{'active' if r.service_id in svc else 'not active'} on {fdate(d)}.")
    ans = (f"No bicycle: trip {tid} has bikes_allowed = {r.bikes_allowed}, which means "
           f"{bk.get(r.bikes_allowed, r.bikes_allowed)}." if r.bikes_allowed == "2" else
           f"Trip {tid} has bikes_allowed = {r.bikes_allowed} ({bk.get(r.bikes_allowed, r.bikes_allowed)}).")
    ans += (f" Its wheelchair_accessible flag is {r.wheelchair_accessible}, meaning "
            f"{wc.get(r.wheelchair_accessible, r.wheelchair_accessible)}; it describes the vehicle "
            f"only, not stop or station access.{act}")
    return ans, [ev(g, "trips", int(r.rown), f"trip_id {tid}, route {r.route_id}, service {r.service_id}, "
                    f"bikes_allowed {r.bikes_allowed}, wheelchair_accessible {r.wheelchair_accessible}")]


def _station(g, text):
    st = T(g, "stops")
    sta = st[st.location_type == "1"]
    best = None
    for r in sta.itertuples(index=False):
        base = re.sub(r"\s+(Railway\s+)?Station$", "", r.stop_name).strip()
        if base and re.search(r"\b" + re.escape(base) + r"\b", text):
            if best is None or len(base) > len(best[1]):
                best = (r, base)
    return best[0] if best else None


def a_level_diff(q, c, g):
    st, lv = T(g, "stops"), T(g, "levels")
    par = _station(g, q)
    kids = st[st.parent_station == par.stop_id]
    li = dict(zip(lv.level_id, lv.level_index))
    lrow = dict(zip(lv.level_id, lv.rown))
    pm = re.search(r"platform\s+(\w+)", q)
    plat = kids[(kids.platform_code == pm.group(1)) & (kids.location_type.isin(["", "0"]))].iloc[0]
    nm = re.search(r"([A-Z][\w']*(?:\s+[A-Z][\w']*)*\s+(?:St|Street|Rd|Road|Ave|Avenue|Lane|Place|Square))\s+entrance", q)
    ents = kids[kids.location_type == "2"]
    if nm:
        e2 = ents[ents.stop_name.str.contains(nm.group(1), regex=False)]
        ents = e2 if not e2.empty else ents
    ent = ents.iloc[0]
    a, b = float(li[ent.level_id]), float(li[plat.level_id])
    diff = abs(a - b)
    ds = f"{diff:g}"
    ans = (f"The absolute difference is {ds} level-index steps: the entrance {ent.stop_id} "
           f"({ent.stop_name}) is on {ent.level_id} with level_index {a:g}, and platform "
           f"{plat.platform_code} (stop {plat.stop_id}) is on {plat.level_id} with level_index {b:g}. "
           f"It is not a {ds}-metre drop: level_index only orders levels relative to "
           f"ground (0); it is not a height or elevation in metres, and the feed gives no vertical "
           f"distance, so the physical drop is unknown from this source.")
    return ans, [ev(g, "stops", int(ent.rown), f"{ent.stop_id} {ent.stop_name}, level_id {ent.level_id}"),
                 ev(g, "stops", int(plat.rown), f"{plat.stop_id} platform {plat.platform_code}, level_id {plat.level_id}"),
                 ev(g, "levels", int(lrow[ent.level_id]), f"{ent.level_id} level_index {a:g}"),
                 ev(g, "levels", int(lrow[plat.level_id]), f"{plat.level_id} level_index {b:g}")]


def a_stops_breakdown(q, c, g):
    st = T(g, "stops")
    lt = st.location_type.replace("", "0")
    vc = lt.value_counts()
    blank = int((st.location_type == "").sum())
    parts = [f"{int(vc.get(k, 0)):,} {LT_NAMES[k]}" for k in ["0", "1", "2", "3", "4"] if vc.get(k, 0)]
    n0 = int(vc.get("0", 0))
    # stop/platform rows whose platform_code is a description (words), not a platform number
    pc = st.platform_code[lt == "0"] if "platform_code" in st else pd.Series([], dtype=str)
    desc = pc[pc.str.contains(r"[A-Za-z]{3,}", regex=True)]
    rb, top = len(desc), (desc.value_counts().index[0] if len(desc) else "")
    others = [LT_NAMES[k].split(" (")[0] + "s" for k in ["1", "2", "3", "4"] if vc.get(k, 0)]
    ans = (f"stops.txt has {len(st):,} rows: " + "; ".join(parts) +
           f" (the {n0:,} stop/platform rows include {blank:,} with a blank location_type, counted as 0"
           + (f", and {rb:,} carry a descriptive platform_code such as '{top}' rather than a platform number" if rb else "") +
           "). " + (f"The row count is not a count of boarding platforms because the file also holds "
                    f"{', '.join(others)}" if others else "Every row is stop/platform-coded")
           + (f", and even the stop/platform-coded rows include {rb:,} '{top}'-type stops." if rb else "."))
    return ans, [ev(g, "stops", "location_type column", "counts by location_type: " +
                    ", ".join(f"{k or 'blank'}={int(v)}" for k, v in st.location_type.value_counts().items()))]


def _transfer_pair(c):
    m = re.search(r"Through pair:\s*(\S+)\s*(?:→|->)\s*(\S+)", c or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def a_through(q, c, g):
    a, b = _transfer_pair(c)
    tf, stt = T(g, "transfers"), T(g, "stop_times")
    tcols = [k for k in tf.columns if k.endswith("trip_id") and k != "trip_id"]
    if len(tcols) != 2:
        raise LookupError("transfer table has no trip-pair columns")
    fcol, tcol = sorted(tcols)  # from_* sorts before to_*
    r = tf[(tf[fcol] == a) & (tf[tcol] == b)].iloc[0]
    sa = stt[(stt.trip_id == a) & (stt.stop_id == r.from_stop_id)].iloc[-1]
    sb = stt[(stt.trip_id == b) & (stt.stop_id == r.to_stop_id)].iloc[0]
    gap = hms(sb.departure_time) - hms(sa.arrival_time)
    tt = {"0": "recommended transfer", "1": "timed transfer", "2": "minimum-time transfer",
          "3": "transfer not possible", "4": "in-seat transfer (rider stays on board)",
          "5": "in-seat transfer not allowed (must alight)"}
    yes = r.transfer_type == "4"
    ans = (f"{'Yes' if yes else 'No'}: the transfers row for {a} → {b} at {stop_label(g, r.from_stop_id)} "
           f"has transfer_type {r.transfer_type}, an {tt.get(r.transfer_type, r.transfer_type)}"
           f"{', so the rider can remain on board' if yes else ''}. The incoming trip arrives at "
           f"{sa.arrival_time} and the onward trip departs at {sb.departure_time}, a scheduled gap of "
           f"{dur_str(gap)}.")
    return ans, [ev(g, "transfers", int(r.rown), f"from_trip {a}, to_trip {b}, stop {r.from_stop_id}, "
                    f"transfer_type {r.transfer_type}, min_transfer_time '{r.min_transfer_time}'"),
                 ev(g, "stop_times", int(sa.rown), f"{a} arrives {r.from_stop_id} at {sa.arrival_time}"),
                 ev(g, "stop_times", int(sb.rown), f"{b} departs {r.to_stop_id} at {sb.departure_time}")]


def a_bikes_active(q, c, g):
    d = parse_date(q) or service_day_ctx(c) or parse_date(c)
    trips, act, rem, add, _ = active_trips(g, d)
    tr = T(g, "trips")
    n_act = int((trips.bikes_allowed == "2").sum())
    n_all = int((tr.bikes_allowed == "2").sum())
    ans = (f"On {fdate(d)}, {n_act:,} active trips have bikes_allowed = 2 (bicycles prohibited), out of "
           f"{len(trips):,} active trips. The whole trips.txt has {n_all:,} bike-prohibited records among "
           f"{len(tr):,} trips, but that table covers every service pattern in the snapshot (weekdays, "
           f"weekends, holidays and other date ranges), so most of those trips do not run on that date; "
           f"only trips whose service_id is active that day (calendar weekday flag, date range and "
           f"calendar_dates exceptions) count.")
    return ans, [ev(g, "trips", "bikes_allowed column", f"{n_all} rows with bikes_allowed 2 in the whole file"),
                 ev(g, "calendar", "service rows", f"active services on {d:%Y%m%d}: {', '.join(sorted(act))}")]


def _bon(q, c, g):
    ent, plat, _ = case_ids(c)
    return ent, plat


def a_lift_leg(q, c, g):
    ent, plat = _bon(q, c, g)
    full = fulltext(q, c)
    t, path = shortest(graph(g, modes_of(full, "stepfree")), ent, plat)
    lifts = [p for p in path if p[2].pathway_mode in _spec_modes("elevator")]
    other = [p for p in path if p[2].pathway_mode != "1"]
    leg = lifts[0] if lifts else (other[0] if other else path[0])
    u, v, r, w = leg
    mname = MODE_NAMES.get(r.pathway_mode, f"mode {r.pathway_mode}")
    verdict = (f"The {mname.split(' ')[0]} leg {u} → {v} disproves it: it is pathway {r.pathway_id}, "
               f"pathway_mode {r.pathway_mode} ({mname}), not a walkway, and the source "
               f"assigns it a traversal_time of {w} seconds." if r.pathway_mode != "1" else
               f"No leg disproves it: every leg of the modelled route is a walkway (pathway_mode 1); the first, "
               f"{u} → {v} (pathway {r.pathway_id}), has a traversal_time of {w} seconds.")
    ans = (f"{verdict} The full step-free return from {ent} to platform stop "
           f"{plat} is {dur_str(t)}: {leg_text(g, path)}.")
    return ans, path_ev(g, [leg]) + path_ev(g, [p for p in path if p is not leg], 4)


def _children(g, par):
    st = T(g, "stops")
    return st[st.parent_station == par]


def a_inherit(q, c, g):
    st = T(g, "stops")
    par = _station(g, q)
    kids = _children(g, par.stop_id)
    nm = re.search(r"\b(Lift\s*\d+|[A-Z][\w]*\s+\d+)\s+record", q)
    rec = None
    if nm:
        k2 = kids[kids.stop_name.str.contains(nm.group(1), case=False, regex=False)]
        rec = k2.iloc[0] if not k2.empty else None
    if rec is None:
        k2 = kids[kids.wheelchair_boarding.isin(["", "0"])]
        rec = k2.iloc[0] if not k2.empty else kids.iloc[0]
    wb = {"1": "some accessible path / wheelchair boarding possible", "2": "not accessible",
          "0": "no information", "": "blank (no information)"}
    own, pv = rec.wheelchair_boarding, par.wheelchair_boarding
    inherits = own in ("", "0")
    eff = pv if inherits else own
    lead = ("Label it inaccessible." if eff == "2" else
            "Do not label it inaccessible." if eff == "1" else
            "Do not label it inaccessible; the data gives no accessibility information either way.")
    why = (f"for a child record a blank or 0 value means it inherits from its parent station" if inherits else
           f"that is the record's own value ({wb.get(own, own)}), which overrides the parent")
    ans = (f"{lead} {rec.stop_name} ({rec.stop_id}) has wheelchair_boarding '{own or 'blank'}', and {why}. "
           f"Its parent_station is {par.stop_id} ({par.stop_name}), whose wheelchair_boarding is "
           f"{pv or 'blank'} ({wb.get(pv, pv)}), so the record should be treated as {wb.get(eff, eff)}"
           + (" by inheritance." if inherits else "."))
    return ans, [ev(g, "stops", int(rec.rown), f"{rec.stop_id} {rec.stop_name}, parent {rec.parent_station}, "
                    f"wheelchair_boarding '{rec.wheelchair_boarding}'"),
                 ev(g, "stops", int(par.rown), f"{par.stop_id} {par.stop_name}, wheelchair_boarding {par.wheelchair_boarding}")]


def a_agency(q, c, g):
    ag = T(g, "agency")
    r = ag.iloc[0]
    tz = r.agency_timezone
    cal = T(g, "calendar")
    dates = []
    if cal is not None and len(cal):
        dates = [min(cal.start_date), max(cal.end_date)]
    cd = T(g, "calendar_dates")
    if not dates and cd is not None and len(cd):
        dates = [min(cd.date), max(cd.date)]
    q_d = parse_date(fulltext(q, c))
    probe = [q_d] if q_d else [dt.date(int(x[:4]), int(x[4:6]), int(x[6:8])) for x in dates]
    zs = []
    try:
        zi = ZoneInfo(tz)
        for d in probe:
            t = dt.datetime(d.year, d.month, d.day, 12, tzinfo=zi)
            off = t.utcoffset()
            h, mnt = divmod(int(off.total_seconds()) // 60, 60)
            z = f"{t.tzname()} (UTC{'+' if off.total_seconds() >= 0 else '-'}{abs(h):02d}:{mnt:02d}"\
                f"{', daylight saving' if t.dst() else ', standard time'}) on {fdate(d)}"
            if z not in zs:
                zs.append(z)
    except Exception:
        zs = []
    kinds = {z.rsplit(" on ", 1)[0] for z in zs}
    if len(kinds) == 1 and len(probe) > 1:
        zt = f", which is {kinds.pop()} throughout the service dates from {fdate(probe[0])} to {fdate(probe[-1])}"
    else:
        zt = f", which is {' and '.join(zs)}" if zs else ""
    ans = (f"The feed is published by {r.agency_name} (agency.txt). Stop times should be read in the "
           f"agency time zone {tz}; GTFS times are local service-day times in that zone{zt}.")
    evs = [ev(g, "agency", int(r.rown), f"agency_name {r.agency_name}, agency_timezone {tz}")]
    if dates and cal is not None and len(cal):
        evs.append(ev(g, "calendar", "start_date/end_date columns", f"service dates {dates[0]} to {dates[1]}"))
    return ans, evs


def a_noroute(q, c, g):
    ent, plat = entrance_for_question(q, c)
    full = fulltext(q, c)
    t, path = shortest(graph(g, modes_of(full, "stepfree")), ent, plat)
    tu, pu = shortest(graph(g, None), ent, plat)
    er = stop_row(g, ent)
    wb = er.wheelchair_boarding if er is not None else ""
    if t is None:
        modes_used = sorted({p[2].pathway_mode for p in pu})
        ans = (f"No. Under the step-free rule (modes {', '.join(sorted(modes_of(full, 'stepfree')))}), the "
               f"supplied directed pathway graph has no route from {stop_label(g, ent)} to "
               f"{stop_label(g, plat)}. Its wheelchair_boarding flag is '{wb}', but that flag is a station "
               f"attribute, not a connected step-free pathway. "
               + (f"An unrestricted route does exist ({dur_str(tu)}) but it uses "
                  f"{', '.join(MODE_NAMES[m] for m in modes_used)} (modes {', '.join(modes_used)}). "
                  if tu is not None else "Even unrestricted, no route exists in the graph. ")
               + "We can only conclude the supplied graph does not model a step-free link from that "
               "entrance; it does not prove the real entrance is inaccessible (links may be missing).")
        return ans, [ev(g, "stops", int(er.rown), f"{ent} wheelchair_boarding '{wb}'")] + path_ev(g, pu, 4)
    ans = (f"Yes: a step-free route exists from {stop_label(g, ent)} to {stop_label(g, plat)} taking "
           f"{dur_str(t)}: {leg_text(g, path)}.")
    return ans, path_ev(g, path)


def _overnight(c, g):
    tid = trip_ids(c, g)[0]
    d = service_day_ctx(c)
    sm = re.search(r"stop\s+(\d+)\.?\s*$", (c or "").strip()) or re.search(r"destination[^\n]*?stop\s+(\w+)", c or "")
    return tid, d, (sm.group(1) if sm else None)


def _dest_row(g, tid, sid):
    stt = T(g, "stop_times")
    rows = stt[stt.trip_id == tid]
    rows = rows.assign(_seq=rows.stop_sequence.astype(int)).sort_values("_seq")
    if sid:
        r2 = rows[rows.stop_id == sid]
        if not r2.empty:
            return r2.iloc[-1], rows
    return rows.iloc[-1], rows


def _local(d, t):
    return dt.datetime.combine(d, dt.time(0)) + dt.timedelta(seconds=hms(t))


def a_utc(q, c, g):
    tid, d, sid = _overnight(c, g)
    r, _ = _dest_row(g, tid, sid)
    tz = ZoneInfo(T(g, "agency").iloc[0].agency_timezone)
    loc = _local(d, r.arrival_time).replace(tzinfo=tz)
    u = loc.astimezone(dt.timezone.utc)
    off = loc.utcoffset().total_seconds() / 3600
    ans = (f"The destination row gives arrival_time {r.arrival_time} on service day {fdate(d)}, which is "
           f"{loc:%H:%M:%S} local time on {fdate(loc.date())} ({loc.tzname()}, UTC+{off:g}). In UTC that is "
           f"{u:%Y-%m-%d %H:%M:%S} UTC ({fdate(u.date())}, {u:%H:%M}).")
    return ans, [ev(g, "stop_times", int(r.rown), f"{tid} at stop {r.stop_id} arrival_time {r.arrival_time}"),
                 ev(g, "agency", 2, f"agency_timezone {T(g, 'agency').iloc[0].agency_timezone}")]


def a_local(q, c, g):
    tid, d, sid = _overnight(c, g)
    r, _ = _dest_row(g, tid, sid)
    loc = _local(d, r.arrival_time)
    ans = (f"Tell them {fdate(loc.date())} at {loc:%H:%M} local time ({loc:%H:%M:%S}). The row's "
           f"arrival_time {r.arrival_time} is counted from the service day {fdate(d)}; times past 24:00 roll "
           f"into the next calendar date, so {r.arrival_time} = {loc:%H:%M:%S} on {loc:%-d %B %Y}.")
    return ans, [ev(g, "stop_times", int(r.rown), f"{tid} at stop {r.stop_id} arrival_time {r.arrival_time}")]


def a_service_day(q, c, g):
    tid, d, sid = _overnight(c, g)
    r, _ = _dest_row(g, tid, sid)
    tr = T(g, "trips")
    t = tr[tr.trip_id == tid].iloc[0]
    svc, rem, add, rows = active_services(g, d)
    loc = _local(d, r.arrival_time)
    cal = T(g, "calendar")
    cr = cal[cal.service_id == t.service_id]
    ok = t.service_id in svc
    ans = (f"They should check the service day {fdate(d)}, not {calendar.day_name[loc.weekday()]}: the arrival "
           f"{r.arrival_time} belongs to the {calendar.day_name[d.weekday()]} service day and only falls on "
           f"{fdate(loc.date())} in clock terms. The trip uses service {t.service_id}, which is "
           f"{'active' if ok else 'NOT active'} on {fdate(d)}"
           + (f" (calendar {cr.iloc[0].start_date}–{cr.iloc[0].end_date}, "
              f"{calendar.day_name[d.weekday()]} flag {cr.iloc[0][WEEKDAYS[d.weekday()]]})" if not cr.empty else "")
           + ".")
    evs = [ev(g, "trips", int(t.rown), f"{tid} service_id {t.service_id}"),
           ev(g, "stop_times", int(r.rown), f"arrival_time {r.arrival_time} at {r.stop_id}")]
    if not cr.empty:
        evs.append(ev(g, "calendar", int(cr.iloc[0].rown), f"{t.service_id} {cr.iloc[0].start_date}-{cr.iloc[0].end_date}"))
    return ans, evs


def a_duration(q, c, g):
    tid = trip_ids(c, g)[0]
    d = service_day_ctx(c)
    stt = T(g, "stop_times")
    rows = stt[stt.trip_id == tid]
    rows = rows.assign(_seq=rows.stop_sequence.astype(int)).sort_values("_seq")
    a, b = rows.iloc[0], rows.iloc[-1]
    dur = hms(b.arrival_time) - hms(a.departure_time)
    loc = _local(d, b.arrival_time)
    nxt = loc.date() > d
    ans = (f"The trip departs its first stop ({stop_label(g, a.stop_id)}, sequence {a.stop_sequence}) at "
           f"{a.departure_time} and arrives at its last stop ({stop_label(g, b.stop_id)}, sequence "
           f"{b.stop_sequence}) at {b.arrival_time}, so the scheduled end-to-end time is {dur_str(dur)}. "
           + (f"Yes, the arrival falls on the following calendar date: {b.arrival_time} on service day "
              f"{fdate(d)} is {loc:%H:%M:%S} on {fdate(loc.date())}." if nxt else
              f"No, the arrival stays on {fdate(d)} ({loc:%H:%M:%S})."))
    return ans, [ev(g, "stop_times", int(a.rown), f"{tid} stop_sequence {a.stop_sequence} departure {a.departure_time}"),
                 ev(g, "stop_times", int(b.rown), f"{tid} stop_sequence {b.stop_sequence} arrival {b.arrival_time}")]


def a_child_flags(q, c, g):
    par = _station(g, q)
    kids = _children(g, par.stop_id)
    plats = kids[kids.location_type.isin(["", "0"])]
    wb = {"1": "accessible (some wheelchair boarding possible)", "2": "not accessible",
          "0": "no information (inherit from parent)", "": "blank (inherit from parent)"}
    lines = [f"{r.stop_name} {'platform ' + r.platform_code if r.platform_code else ''} ({r.stop_id}): "
             f"wheelchair_boarding {r.wheelchair_boarding or 'blank'} = {wb.get(r.wheelchair_boarding)}"
             for r in plats.itertuples(index=False)]
    pv = par.wheelchair_boarding
    pmean = {"": "no accessibility information", "0": "no accessibility information",
             "1": "some accessible path from outside", "2": "no accessible path from outside"}.get(pv, f"value {pv}")
    own = [r for r in plats.itertuples(index=False) if r.wheelchair_boarding not in ("", "0")]
    differ = [r for r in own if r.wheelchair_boarding != pv]
    settles = pv not in ("", "0") and not differ
    ans = ((f"Yes. " if settles else "No. ") +
           f"The station record {par.stop_id} has wheelchair_boarding {pv or 'blank'}, which on a parent station "
           f"means {pmean}; its child stops carry these values: " + "; ".join(lines) + ". "
           + (f"{len(own)} of {len(plats)} child stops set their own value, so access must be judged per stop: "
              f"those child values override the parent's {pv or 'blank'}." if own else
              f"None of the {len(plats)} child stops sets its own value, so they all inherit the parent's "
              f"{pv or 'blank'}" + (", which itself gives no information." if pv in ("", "0") else ".")))
    return ans, [ev(g, "stops", int(par.rown), f"{par.stop_id} wheelchair_boarding '{par.wheelchair_boarding}'")] + \
        [ev(g, "stops", int(r.rown), f"{r.stop_id} platform_code {r.platform_code}, wheelchair_boarding "
            f"'{r.wheelchair_boarding}'") for r in plats.itertuples(index=False)]


def a_nolift(q, c, g):
    ent, plat = entrance_for_question(q, c)
    full = fulltext(q, c)
    t, path = shortest(graph(g, modes_of(full, "stepfree")), ent, plat)
    t2, p2 = shortest(graph(g, modes_of(full, "nolift")), ent, plat)
    base = (f"Under the step-free model, {stop_label(g, ent)} to {stop_label(g, plat)} takes {dur_str(t)} "
            f"({leg_text(g, path)}). " if t is not None else
            f"Under the step-free model there is already no route from {ent} to {plat}. ")
    lm = ", ".join(sorted(modes_of(full, "stepfree") - modes_of(full, "nolift"))) or "none"
    res = (f"If lift links (mode {lm}) are also excluded, no route remains: the platform becomes unreachable "
           "in the modelled graph." if t2 is None else
           f"If lift links are also excluded, the route becomes {dur_str(t2)} ({leg_text(g, p2)}).")
    ans = (base + res + " That result alone cannot establish that the real station is closed: it only "
           "says that the supplied pathway graph has no lift-free, stair-free link; the feed does not record "
           "closures, other entrances may still work, and stairs or escalators are outside the modelled rule.")
    return ans, path_ev(g, path)


def _geod():
    from pyproj import Geod
    return Geod(ellps="WGS84")


def _plat_ctx(c):
    m = re.search(r"platform\s+\w+,\s*stop\s+(\w+)", c or "") or re.search(r"stop\s+(\w+)", c or "")
    return m.group(1) if m else None


def a_nearest(q, c, g):
    plat = _plat_ctx(c)
    pr = stop_row(g, plat)
    ents = _children(g, pr.parent_station)
    ents = ents[ents.location_type == "2"]
    gd = _geod()
    res = []
    for r in ents.itertuples(index=False):
        _, _, dist = gd.inv(float(pr.stop_lon), float(pr.stop_lat), float(r.stop_lon), float(r.stop_lat))
        res.append((dist, r))
    res.sort(key=lambda x: x[0])
    d0, r0 = res[0]
    ties = [r for dd, r in res if round(dd, 2) == round(d0, 2) and r is not r0]
    nxt = res[1] if len(res) > 1 else None
    ans = (f"The closest entrance/exit to {stop_label(g, plat)} in a straight (WGS84 ellipsoidal) line is "
           f"{r0.stop_id} ({r0.stop_name}) at {d0:.2f} m"
           + (f"; tied with {', '.join(t.stop_id for t in ties)}" if ties else "")
           + (f". The next closest is {nxt[1].stop_id} ({nxt[1].stop_name}) at {nxt[0]:.2f} m" if nxt else "")
           + f", out of {len(res)} entrance/exit records of {pr.parent_station}.")
    return ans, [ev(g, "stops", int(pr.rown), f"{plat} lat {pr.stop_lat}, lon {pr.stop_lon}"),
                 ev(g, "stops", int(r0.rown), f"{r0.stop_id} {r0.stop_name} lat {r0.stop_lat}, lon {r0.stop_lon}")]


def a_fastest(q, c, g):
    plat = _plat_ctx(c)
    pr = stop_row(g, plat)
    full = fulltext(q, c)
    ents = _children(g, pr.parent_station)
    ents = ents[ents.location_type == "2"]
    adj = graph(g, modes_of(full, "stepfree"))
    res = []
    for r in ents.itertuples(index=False):
        t, path = shortest(adj, r.stop_id, plat)
        if t is not None:
            res.append((t, r, path))
    res.sort(key=lambda x: x[0])
    t0, r0, p0 = res[0]
    ties = [r.stop_id for t, r, _ in res[1:] if t == t0]
    nxt = next(((t, r) for t, r, _ in res if t > t0), None)
    ans = (f"{r0.stop_id} ({r0.stop_name}) wins: its fastest step-free modelled route to "
           f"{stop_label(g, plat)} takes {dur_str(t0)} ({leg_text(g, p0)})"
           + (f"; equally fast: {', '.join(ties)}" if ties else "")
           + (f". The next best is {nxt[1].stop_id} ({nxt[1].stop_name}) at {dur_str(nxt[0])}" if nxt else "")
           + f". {len(res)} of {len(ents)} entrance/exit records reach the platform step-free.")
    return ans, [ev(g, "stops", int(r0.rown), f"{r0.stop_id} {r0.stop_name}")] + path_ev(g, p0, 5)


def a_enddate(q, c, g):
    cal, tr = T(g, "calendar"), T(g, "trips")
    mx = cal.end_date.max()
    r = cal[cal.end_date == mx].iloc[0]
    early = cal[cal.end_date < mx]
    svc_end = dict(zip(cal.service_id, cal.end_date))
    rend = tr.assign(e=tr.service_id.map(svc_end)).groupby("route_id").e.max()
    short = int((rend < mx).sum())
    cd = T(g, "calendar_dates")
    nrem = int((cd.exception_type == "2").sum()) if cd is not None else 0
    ans = (f"The latest end_date in calendar.txt is {mx} ({fdate(dt.datetime.strptime(mx, '%Y%m%d').date())}), "
           f"on service {r.service_id}. That does not mean every route runs every date up to then: "
           f"{len(early)} of {len(cal)} services end earlier, each service runs only on its weekday flags "
           f"within its own start/end range, {nrem} calendar_dates exceptions remove service on specific "
           f"dates, and {short} of {rend.size} routes have no service extending to {mx}.")
    return ans, [ev(g, "calendar", int(r.rown), f"{r.service_id} start {r.start_date} end {r.end_date}"),
                 ev(g, "calendar", "end_date column", f"{len(early)} services end before {mx}")]


def a_fares(q, c, g):
    names = sorted(_fname(p) for p in g["files"])
    fares = [n for n in names if n.lower().startswith("fare")]
    ag = T(g, "agency").iloc[0]
    furl = next((k for k in ag.index if "fare" in k and k.endswith("_url")), None)
    link = str(ag[furl]).split("?")[0] if furl else ""
    ans = (
           ("The supplied snapshot contains no fare tables (no fare_attributes.txt, fare_rules.txt, "
            "fare_products.txt or fare_leg_rules.txt), so no price can be calculated from it. " if not fares
            else f"Fare files supplied: {', '.join(fares)}. ") +
           (f"{furl} ({link}) is only a link to the agency's fare web page; it is not a fare amount or a "
            f"pricing table." if link else ""))
    return ans, [ev(g, "agency", int(ag.rown), f"{furl} {link}" if link else f"{len(names)} files, no fare table")]


def a_zero(q, c, g):
    pw = T(g, "pathways")
    z = pw[pw.traversal_time.astype(str).str.strip().isin(["0", "0.0"])]
    rows = "; ".join(f"{r.pathway_id} ({r.from_stop_id}→{r.to_stop_id}, mode {r.pathway_mode})"
                     for r in z.head(5).itertuples(index=False))
    ans = (f"It would remove {len(z)} source link{'s' if len(z) != 1 else ''}"
           + (f": {rows}" if len(z) else "") + ". "
           + "A zero traversal_time is the value recorded in the feed, not proof of instantaneous travel; "
             "dropping these links removes edges from the pathway graph, which can break or lengthen routes "
             "that use them.")
    return ans, [ev(g, "pathways", int(r.rown), f"{r.pathway_id} traversal_time {r.traversal_time}")
                 for r in z.head(3).itertuples(index=False)] or [ev(g, "pathways", "traversal_time column", "no zero values")]


def a_shapes(q, c, g):
    sh = T(g, "shapes")
    n, k = len(sh), sh.shape_id.nunique()
    ans = (f"shapes.txt has {n:,} coordinate records (shape points) for {k:,} distinct shape_id values. "
           f"They are not station locations: they are ordered points tracing vehicle travel paths "
           f"(shape_pt_sequence) for drawing route geometry; stations and stops are in stops.txt.")
    return ans, [ev(g, "shapes", f"rows 2-{n + 1}", f"{n} shape points, {k} distinct shape_id")]


def a_buffer(q, c, g):
    ent, plat = entrance_for_question(q, c)
    full = fulltext(q, c)
    t, path = shortest(graph(g, modes_of(full, "stepfree")), ent, plat)
    dm = re.search(r"\b(\d{1,2}:\d\d(?::\d\d)?)\b", q)
    dep = dm.group(1) + (":00" if dm.group(1).count(":") == 1 else "")
    bm = re.search(r"(\d+)[-\s]*(second|sec|s\b|minute|min)", q)
    buf = int(bm.group(1)) * (60 if bm.group(2).startswith("min") else 1)
    tot = t + buf
    latest = hms(dep) - tot
    ans = (f"The step-free modelled route from {stop_label(g, ent)} to {stop_label(g, plat)} takes "
           f"{dur_str(t)}; adding the {buf}-second buffer gives a total budget of {dur_str(tot)}. For a "
           f"{dep} departure, the latest start at the entrance is {hms_str(latest)}. Route: {leg_text(g, path)}.")
    return ans, path_ev(g, path)


def a_trips_total(q, c, g):
    d = parse_date(q) or service_day_ctx(c)
    tr = T(g, "trips")
    trips, act, rem, add, _ = active_trips(g, d)
    ans = (f"trips.txt has {tr.trip_id.nunique():,} trip IDs ({len(tr):,} rows). On {fdate(d)}, "
           f"{len(trips):,} of them are active (services {', '.join(sorted(act))}). "
           + ("No, the full-file count cannot stand in for one day: the file mixes weekday, weekend and other "
              "service patterns and date ranges, so only trips whose service_id is active on that date run."
              if len(trips) != len(tr) else "Here every trip is active that day, so the two counts agree."))
    return ans, [ev(g, "trips", f"rows 2-{len(tr) + 1}", f"{len(tr)} trip rows"),
                 ev(g, "calendar", "service rows", f"active on {d:%Y%m%d}: {', '.join(sorted(act))}")]


def a_empty_transfer(q, c, g):
    a, b = _transfer_pair(c)
    tf = T(g, "transfers")
    r = tf[(tf.from_trip_id == a) & (tf.to_trip_id == b)].iloc[0]
    n_empty = int((tf.min_transfer_time == "").sum())
    tt = {"0": "recommended transfer point", "1": "timed transfer", "2": "transfer needing min_transfer_time",
          "3": "transfer not possible", "4": "in-seat transfer: the rider stays on the same vehicle",
          "5": "in-seat transfer not allowed: the rider must alight and re-board"}
    mtt = str(r.get("min_transfer_time", "") or "").strip()
    trip_specific = any(str(r.get(k, "") or "").strip() for k in tcols)
    walking = r.transfer_type not in ("3", "4", "5")
    zero = re.fullmatch(r"0+(?:\.0+)?", mtt) is not None
    yes = zero and not trip_specific and walking
    ans = (f"{'Yes' if yes else 'No'}. The selected row ({a} → {b} at {stop_label(g, r.from_stop_id)}) has transfer_type "
           f"{r.transfer_type} ({tt.get(r.transfer_type, 'unknown code')}) and "
           + (f"an empty min_transfer_time. Empty means no value is given, not 0 seconds. " if mtt == "" else
              f"min_transfer_time {mtt} seconds. ")
           + ("The row is trip-specific: it applies only to that trip pair, not to every connection at the station"
              if trip_specific else f"The row applies to the stop pair {r.from_stop_id} → {r.to_stop_id}, not to every "
              f"connection at the station")
           + (", and it declares no walking transfer. " if not walking else ". ")
           + f"({n_empty:,} of {len(tf):,} transfer rows leave min_transfer_time empty.)")
    return ans, [ev(g, "transfers", int(r.rown), f"transfer_type {r.transfer_type}, "
                    f"min_transfer_time {repr(mtt) if mtt else 'empty'}")]


def a_radius(q, c, g):
    cm = re.search(r"Radius centre:\s*stop\s+(\w+)", c or "")
    centre = cm.group(1) if cm else _plat_ctx(c)
    rm = re.search(r"(\d+(?:\.\d+)?)\s*(?:metres|meters|m)\b", q)
    if not rm:
        return None
    R = float(rm.group(1))
    st = T(g, "stops")
    cr = stop_row(g, centre)
    gd = _geod()
    n = len(st)
    _, _, dist = gd.inv([float(cr.stop_lon)] * n, [float(cr.stop_lat)] * n,
                        st.stop_lon.astype(float).tolist(), st.stop_lat.astype(float).tolist())
    inside = st[[d <= R + 1e-9 for d in dist]]
    sp = inside[inside.location_type.isin(["", "0"])]
    keys = set(p if p else s for s, p in zip(sp.stop_id, sp.parent_station))
    roles = inside.location_type.replace("", "0").value_counts().to_dict()
    ans = (f"Within {R:g} m of stop {centre} (boundary included, WGS84 ellipsoidal distances), there are "
           f"{len(inside)} location records in total ("
           + ", ".join(f"{v} {LT_NAMES[k].split(' (')[0]}" for k, v in sorted(roles.items())) +
           f"); {len(sp)} of them are stop/platform-coded (location_type 0 or blank), and collapsing those by "
           f"parent_station leaves {len(keys)} station key{'s' if len(keys) != 1 else ''} "
           f"({', '.join(sorted(keys))}).")
    return ans, [ev(g, "stops", int(cr.rown), f"centre {centre} lat {cr.stop_lat}, lon {cr.stop_lon}")] + \
        [ev(g, "stops", int(r.rown), f"{r.stop_id} {r.stop_name}, location_type '{r.location_type}', "
            f"parent {r.parent_station}") for r in sp.head(4).itertuples(index=False)]


def a_remains(q, c, g):
    d = parse_date(q) or parse_date(c)
    svc0, *_ = active_services(g, d, exceptions=False)
    svc, rem, add, rows = active_services(g, d)
    tr = T(g, "trips")
    cnt = tr.service_id.value_counts()
    keep = sorted(svc)
    ans = (f"On {fdate(d)}, the ordinary {calendar.day_name[d.weekday()]} flags would activate "
           f"{', '.join(sorted(svc0))}, but calendar_dates removes "
           f"{', '.join(s for s, _ in rem) or 'nothing'}"
           + (f" and adds {', '.join(s for s, _ in add)}" if add else "") +
           f". What remains is " + "; ".join(f"service {s} with {int(cnt.get(s, 0))} trips" for s in keep) +
           (f" ({sum(int(cnt.get(s, 0)) for s in keep)} trips in total)." if len(keep) > 1 else "."))
    evs = [ev(g, "calendar_dates", r, f"{s} {d:%Y%m%d} exception_type 2 (removed)") for s, r in rem]
    evs += [ev(g, "calendar", int(rows[s]), f"service {s} runs {calendar.day_name[d.weekday()]}s in range")
            for s in keep if s in rows]
    return ans, evs


def a_active_exc(q, c, g):
    d = parse_date(q) or parse_date(c)
    t1, svc, rem, add, rows = active_trips(g, d)
    t0, svc0, *_ = active_trips(g, d, exceptions=False)
    ans = (f"On {fdate(d)}, {len(t1):,} scheduled trip IDs are active after calendar_dates exceptions "
           f"(services {', '.join(sorted(svc)) or 'none'}). Using only the ordinary "
           f"{calendar.day_name[d.weekday()]} flags and ignoring exceptions would give {len(t0):,} trips "
           f"(services {', '.join(sorted(svc0))})"
           + (f"; the exceptions remove {', '.join(s for s, _ in rem)}" if rem else "")
           + (f" and add {', '.join(s for s, _ in add)}" if add else "") + ".")
    evs = [ev(g, "calendar_dates", r, f"{s} {d:%Y%m%d} exception_type 2") for s, r in rem]
    evs += [ev(g, "calendar_dates", r, f"{s} {d:%Y%m%d} exception_type 1") for s, r in add]
    evs.append(ev(g, "trips", "service_id column", f"{len(t1)} trips on active services"))
    return ans, evs


def a_route_type(q, c, g):
    rt = T(g, "routes")
    # the route group to remove is named in the question (e.g. "remove <kind> buses"); take the first
    # question word that marks a proper subset of route names
    names_all = (rt.route_short_name.str.cat(rt.route_long_name, sep=" ") if "route_long_name" in rt
                 else rt.route_short_name).str.lower()
    kw = next((w for w in re.findall(r"[a-z]{4,}", q.lower()) if w not in ("route", "type", "keep", "only")
               and 0 < int(names_all.str.contains(w, regex=False).sum()) < len(rt)), None)
    if kw is None:
        raise LookupError("no route-name word in the question marks a subset")
    names = rt.route_short_name.str.cat(rt.route_long_name, sep=" ") if "route_long_name" in rt else rt.route_short_name
    rep = rt[names.str.contains(kw, case=False)]
    main = rt[~rt.index.isin(rep.index)]
    tcol = next(k for k in rt.columns if k.endswith("_type"))
    vm = re.search(re.escape(tcol) + r"\s*(?:=|of|is)?\s*(\d+)", q)
    # unparsed: test the route_type the regular (non-replacement) routes mostly use
    v = vm.group(1) if vm else (main.route_type.mode().iloc[0] if len(main) else rt.route_type.mode().iloc[0])
    slip = rep[rep.route_type == v]
    types = rt.route_type.value_counts()
    tsent = ", ".join(f"{n} with route_type {t}" for t, n in types.items())
    sn = rep.route_short_name.mode().iloc[0] if len(rep) else ""
    suf = os.path.commonprefix([x[::-1] for x in rep.route_id])[::-1] if len(rep) > 1 else ""
    suf_main = sum(1 for x in main.route_id if suf and x.endswith(suf))
    marker = f"route_short_name '{sn}'" + (f", route_id ending '{suf}'" if suf and not suf_main else "")
    ans = (f"{'No' if len(slip) else 'Yes'}. routes.txt has {len(rt)} route records: {tsent}. The {len(rep)} {kw} routes ({marker}) "
           f"are coded route_type {', '.join(sorted(rep.route_type.unique())) or 'none'}. Keeping only route_type {v} would let "
           f"{len(slip)} {kw} route record{'s' if len(slip) != 1 else ''} slip through"
           + ("; filter on the route-name marker instead." if len(slip) else "."))
    return ans, [ev(g, "routes", int(r.rown), f"{r.route_id} {r.route_short_name}, route_type {r.route_type}")
                 for r in slip.head(3).itertuples(index=False)]


def a_understate(q, c, g):
    ent, plat = _bon(q, c, g)
    full = fulltext(q, c)
    modes = modes_of(full, "stepfree")
    t, path = shortest(graph(g, modes), ent, plat)
    tb, pb = shortest(graph(g, modes, force_bidir=True), ent, plat)
    nm = re.search(r"(\d+)[-\s]*second", q)
    claimed = int(nm.group(1)) if nm else tb
    ans = (f"It understates the return by {t - claimed} seconds. The correct directed step-free return from "
           f"{stop_label(g, ent)} back to platform stop {plat} is {dur_str(t)} ({leg_text(g, path)}), versus the "
           f"claimed {claimed} seconds: {t} - {claimed} = {t - claimed} s. The all-bidirectional graph ({tb} s) "
           f"wrongly lets the route use one-way links backwards"
           + "".join(f", e.g. one-way pathway {p[2].pathway_id} (is_bidirectional {p[2].is_bidirectional}) "
                     f"travelled backwards {p[0]} → {p[1]}" for p in
                     [p for p in pb if p[2].from_stop_id != p[0] and p[2].is_bidirectional != "1"][:1]) + ".")
    return ans, path_ev(g, path) + path_ev(g, [p for p in pb if p[2].from_stop_id != p[0]], 2)


def a_min_times(q, c, g):
    ent, plat = entrance_for_question(q, c)
    full = fulltext(q, c)
    tu, pu = shortest(graph(g, None), ent, plat)
    ts, ps = shortest(graph(g, modes_of(full, "stepfree")), ent, plat)
    ans = (f"From {stop_label(g, ent)} to {stop_label(g, plat)}: without mode restrictions the minimum "
           f"modelled time is {dur_str(tu)} ({leg_text(g, pu)}); with the step-free model it is "
           + (f"{dur_str(ts)} ({leg_text(g, ps)})" if ts is not None else "not possible (no route)") +
           (f", {ts - tu} seconds longer." if ts is not None else "."))
    return ans, path_ev(g, pu, 3) + path_ev(g, ps, 4)


def a_both_dirs(q, c, g):
    ent, plat = _bon(q, c, g)
    full = fulltext(q, c)
    adj = graph(g, modes_of(full, "stepfree"))
    t1, p1 = shortest(adj, plat, ent)
    t2, p2 = shortest(adj, ent, plat)
    same = t1 == t2
    ans = (("Yes, the minimum times happen to be equal in both directions, although pathways are directed. "
            if same else "No, the times differ because pathways are directed. ") + f"Step-free, platform stop {plat} out to "
           f"{ent} takes {dur_str(t1)} ({leg_text(g, p1)}); coming back from {ent} to {plat} takes "
           f"{dur_str(t2)} ({leg_text(g, p2)}). The difference is {abs(t1 - t2)} seconds.")
    return ans, path_ev(g, p1, 4) + path_ev(g, p2, 4)


def a_realtime(q, c, g):
    names = sorted(_fname(p) for p in g["files"])
    rt_files = [n for n in names if re.search(r"realtime|\.pb$|vehicle|alert", n, re.I)]
    if rt_files:
        raise LookupError("real-time files present; answer needs them")
    ans = ("This is a static GTFS schedule: stop_times gives planned arrival/departure times only, and "
           "there is no real-time data (no GTFS-Realtime trip updates, delays or vehicle positions) in the "
           "supplied files. pathways.txt only models lifts as links with a traversal time; it carries no "
           "lift operating status or outage information. So the feed cannot confirm that a train will "
           "arrive on time or that the lifts are running at that moment.")
    return ans, [ev(g, "stop_times", "arrival_time column", "scheduled times only"),
                 ev(g, "pathways", "pathway_mode column", "mode 5 = elevator links, no status field")]


def a_general(q, c, g):
    st, tr = T(g, "stops"), T(g, "trips")
    ans = (f"The supplied snapshot is a static GTFS feed from {T(g, 'agency').iloc[0].agency_name} with "
           f"{len(st):,} stops.txt location records and {len(tr):,} trips; it records scheduled service and "
           f"modelled station pathways, not real-time operations.")
    return ans, [ev(g, "stops", f"rows 2-{len(st) + 1}", f"{len(st)} location records")]


def _htoks(g):
    """folded word-pieces of every header in the loaded feed files"""
    if "htoks" not in g:
        toks = set()
        for p in g["path"].values():
            try:
                with open(p, encoding="utf-8-sig", errors="replace") as fh:
                    head = fh.readline()
            except OSError:
                continue
            for h in head.strip().split(","):
                toks.update(lib_schema.tokens(h.strip().strip('"')))
        g["htoks"] = toks
    return g["htoks"]


def _fld(s, g, *stems):
    """True when a question word names a word-piece of a loaded header (field concept)"""
    words = set(re.findall(r"[a-z]+", s))
    ht = _htoks(g) if g else None  # no feed loaded: the question word alone decides
    return any((ht is None or st in ht) and any(w.startswith(st) for w in words) for st in stems)


def _has(s, *pats):
    """True when any of the regex patterns (concept wordings) occurs in s."""
    return any(re.search(p, s) for p in pats)


_WD = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
# Each rule names a concept and accepts several wordings of it; order resolves overlaps.
RULES = [
    (lambda s: _has(s, r"walk(ing)?[- ]only", r"which (leg|link|segment|step|pathway)") or ("walking" in s and "route" in s), a_lift_leg),
    (lambda s, g, o: _fld(s, g, "bidirectional") and bool(o & {"difference", "change", "min", "total", "count"}), a_understate),
    (lambda s: _has(s, r"min_transfer_time|minimum transfer time|min(imum)? transfer"), a_empty_transfer),
    (lambda s: _has(s, r"\bon ?board\b|\baboard\b|\bin-seat\b") or ("through" in s and "transfer" in s), a_through),
    (lambda s: _has(s, r"prohibit|not allowed|banned|forbid|disallow") and _has(s, r"bike|bicycle|cycle"), a_bikes_active),
    (lambda s: _has(s, r"bike|bicycle|cycle") and "wheelchair" in s, a_trip_flags),
    (lambda s, g, o: _fld(s, g, "level") and (_fld(s, g, "index") or bool(o & {"difference", "change"})), a_level_diff),
    (lambda s: "stops.txt" in s and _has(s, r"break ?down|row count|how many rows|composition|by location_type|categor"), a_stops_breakdown),
    (lambda s: "wheelchair" in s and _has(s, r"parent|inherit"), a_inherit),
    (lambda s: _has(s, r"publish", r"time ?zone", r"who (runs|operates)"), a_agency),
    (lambda s: _has(s, r"\butc\b", r"\bgmt\b", r"coordinated universal"), a_utc),
    (lambda s: _has(s, r"flag|wheelchair|access") and (_has(s, r"station[- ]level|parent[- ]station|station record")
        or re.search(r"\bis\s+[0-2]\b", s) is not None), a_child_flags),
    (lambda s: _has(s, r"\blifts?\b|elevator") and _has(s, r"exclud|remov|out of service|drop|without"), a_nolift),
    (lambda s: _has(s, r"fastest|quickest|least time|shortest (walking )?time"), a_fastest),
    (lambda s: _has(s, r"closest|nearest|straight[- ]line|as the crow"), a_nearest),
    (lambda s: _has(s, r"ordinary|regular|normal|usual") and _has(s, r"remain|still run|is left|are left"), a_remains),
    (lambda s: "exception" in s and _has(s, r"active|run|operat"), a_active_exc),
    (lambda s: _has(s, r"end[ _]date|last service date|latest date|valid until|expir"), a_enddate),
    (lambda s: _has(s, r"ticket|fare|price"), a_fares),
    (lambda s, g, o: _fld(s, g, "traversal") and _has(s, r"\bzero\b|\b0\b"), a_zero),
    (lambda s: _has(s, r"shapes\.txt|shape[ _]ids?|shape points"), a_shapes),
    (lambda s: _has(s, r"buffer|safety margin|slack"), a_buffer),
    (lambda s: _has(s, r"trip table|trips\.txt") or ("trip ids" in s and "active" in s), a_trips_total),
    (lambda s: _has(s, r"within\s+\d+", r"\d+\s*(m|metres?|meters?)\s+(radius|of)\b"), a_radius),
    (lambda s: _has(s, r"route[_ ]type"), a_route_type),
    (lambda s: _has(s, r"service day|service date") or (re.search(_WD, s) is not None
        and _has(s, r"filter|check|instead|which service")), a_service_day),
    (lambda s: _has(s, r"without (mode )?restrictions|unrestricted|minimum (modelled |modeled )?time"), a_min_times),
    (lambda s: ("direction" in s and _has(s, r"\b(each|both|either|two)\b"))
        or ("same" in s and "time" in s and "route" in s), a_both_dirs),
    (lambda s: _has(s, r"end[- ]to[- ]end|how long is the (scheduled )?(trip|journey)|trip duration")
        or ("journey" in s and "second" in s), a_duration),
    (lambda s: re.search(r"\b\d{2}:\d{2}\b", s) is not None and _has(s, r"local|clock time|calendar date"), a_local),
    (lambda s: _has(s, r"actually|on time|real[- ]?time|running|live status|delay|outage"), a_realtime),
    (lambda s: _has(s, r"without stairs|step[- ]free|stair[- ]free|no stairs|wheelchair route"), a_noroute),
]


def _route(q, g=None):
    s, o = q.lower(), set(lib_ops.ops_of(q))
    for test, fn in RULES:
        if (test(s, g, o) if test.__code__.co_argcount == 3 else test(s)):
            return fn
    return a_general


def answer(question, context, files):
    try:
        q, c = question or "", context or ""
        g = _load(files)
        res = _route(q, g)(q, c, g)
        if not res:
            return None
        ans, evs = res
        return {"answer": ans, "evidence": evs}
    except Exception:
        return None
