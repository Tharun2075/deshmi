"""Pack w3b: eight-client ElectricityLoadDiagrams projection + publisher metadata.

Every number is computed at run time from the supplied CSV/JSON; question
parameters (clients, dates, times, caps, tariffs, budgets) are parsed from the
question text.
"""
from __future__ import annotations

import calendar
import datetime as dt
import itertools
import json
import re
from pathlib import Path

import pandas as pd

from packs import lib_ops, lib_schema

# concept words for "energy amount" (summed readings), EN/DE
_ENERGY_WORDS = ("energy", "energie", "kwh", "consum", "verbrauch", "sum")

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_CACHE: dict = {}


# ----------------------------------------------------------------- matching
def _head(p: Path, n: int = 400) -> str:
    try:
        with open(p, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(n)
    except Exception:
        return ""


TS = "ts"  # internal key for the first (time label) column, whatever the file calls it


def _series_prefix(headers):
    """Shared <letters>[_ -]<digits> prefix of the value columns, read from the header (None when < 2 columns share one)."""
    cnt = {}
    for h in headers:
        m = re.fullmatch(r"\s*\"?([A-Za-z]+[ _-]?)\d+\"?\s*", str(h))
        if m:
            cnt[m.group(1)] = cnt.get(m.group(1), 0) + 1
    best = max(cnt.items(), key=lambda kv: kv[1], default=(None, 0))
    return best[0] if best[1] >= 2 else None


def _csv_file(files):
    """A ';'-separated table whose first column is a time label and whose other columns form one numbered series."""
    for p in files:
        p = Path(p)
        if p.suffix.lower() not in (".csv", ".txt"):
            continue
        head = _head(p, 4000).splitlines()
        if len(head) < 2:
            continue
        cols = head[0].split(";")
        first = head[1].split(";")[0].strip().strip('"')
        if len(cols) >= 3 and _series_prefix(cols[1:]) and re.match(r"\d{4}-\d{2}-\d{2}", first):
            return p
    return None


_META_KEYS = ("additional_info", "num_instances", "variable_info", "abstract", "has_missing_values", "summary")


def _meta_file(files):
    """Publisher metadata JSON beside the CSV, found by its documented metadata keys (UCI-style schema)."""
    best = (0, None)
    for p in files:
        p = Path(p)
        if p.suffix.lower() == ".json":
            h = _head(p, 20000)
            n = sum(f'"{k}"' in h for k in _META_KEYS)
            if n > best[0]:
                best = (n, p)
    return best[1]


def match(files) -> bool:
    files = [Path(f) for f in files]
    return _csv_file(files) is not None


# ----------------------------------------------------------------- loading
def _src(p: Path) -> str:
    n = Path(p).name
    return n.split("__")[0] if "__" in n else n


def _fname(p: Path) -> str:
    n = Path(p).name
    return n.split("__", 1)[1] if "__" in n else n


def _load(files):
    files = [Path(f) for f in files]
    csvp = _csv_file(files)
    key = str(csvp)
    if key in _CACHE:
        return _CACHE[key]
    df = pd.read_csv(csvp, sep=";", decimal=",", dtype={0: str})
    raw_cols = [str(c) for c in df.columns]
    df = df.rename(columns={df.columns[0]: TS})
    df[TS] = df[TS].astype(str).str.strip()
    df["date"] = df[TS].str.slice(0, 10)
    df["hhmm"] = df[TS].str.slice(11, 16)
    df["line"] = df.index + 2  # 1-based file line, header is line 1
    meta, metap = {}, _meta_file(files)
    if metap is not None:
        try:
            meta = json.load(open(metap, encoding="utf-8-sig"))
        except Exception:
            meta = {}
    data = meta.get("data", meta) if isinstance(meta, dict) else {}
    st = {
        "df": df, "csv": csvp, "meta": data, "metap": metap,
        "prefix": _series_prefix(raw_cols[1:]) or "",
        "clients": [c for c in raw_cols[1:] if _series_prefix([c, c]) == _series_prefix(raw_cols[1:])],
        "raw_cols": raw_cols,
    }
    st["step_min"] = _step_minutes(df[TS])
    st["unit"], st["unit_src"] = _value_unit(raw_cols, data)
    _CACHE[key] = st
    return st


def _step_minutes(ts):
    """Median spacing of the time labels in minutes (None when the labels do not parse or are not evenly spaced)."""
    t = pd.Series(pd.to_datetime(pd.Series(list(ts), dtype=str), errors="coerce")).dropna()
    dif = t.diff().dropna().dt.total_seconds() / 60
    dif = dif[dif > 0]
    if len(dif) < 2:
        return None
    m = float(dif.median())
    return int(m) if m >= 1 and (dif == m).mean() >= 0.9 else None


def _value_unit(raw_cols, meta):
    """('kW', where) when the header or the metadata names power in kW, ('kWh', where) when only energy, else (None, None)."""
    for txt, where in ((" ".join(raw_cols), "header"), (json.dumps(meta, ensure_ascii=False), "publisher metadata")):
        if re.search(r"\bkW\b(?!h)", txt):
            return "kW", where
        if re.search(r"\bkWh\b", txt):
            return "kWh", where
    return None, None


def _ph(st):
    """Rows per hour, from the inferred step: energy (kWh) = power (kW) / rows per hour."""
    return 60 / st["step_min"]


def _iv(st):
    return f"{st['step_min']}-minute"


# ----------------------------------------------------------------- helpers
def f2(x) -> str:
    return f"{x:,.2f}"


def ev_csv(st, where, what):
    return f"{_src(st['csv'])} | {_fname(st['csv'])}, {where} | {what}"


def ev_meta(st, field, what):
    if st["metap"] is None:
        return ev_csv(st, "header", what)
    return f"{_src(st['metap'])} | {_fname(st['metap'])}, {field} | {what}"


def summary_text(st) -> str:
    ai = st["meta"].get("additional_info") or {}
    return str(ai.get("summary") or "")


def meta_sentence(st, *keys) -> str:
    s = re.sub(r"\s+", " ", summary_text(st))
    for sent in re.split(r"(?<=\.)\s+", s):
        if all(k.lower() in sent.lower() for k in keys):
            return sent.strip()
    return ""


_ENTITY = r"(?:client|customer|consumer|meter|series|kunde|z\u00e4hler|zaehler|abnehmer)s?"


def _num_of(col, prefix):
    try:
        return int(col[len(prefix):])
    except ValueError:
        return None


def parse_clients(q, st):
    """Client columns named in the question, by full column name (prefix read from the file) or as '<client word> <number>'."""
    seen = []
    if not st.get("prefix"):
        return []
    for c in re.findall(re.escape(st["prefix"]) + r"\d+", q):
        if c in st["clients"] and c not in seen:
            seen.append(c)
    if not seen:
        by_num = {}
        for c in st["clients"]:
            n = _num_of(c, st["prefix"])
            if n is not None:
                by_num.setdefault(n, c)
        for m in re.finditer(_ENTITY + r"\s*(?:no\.?|nr\.?|number|#|id)?\s*(\d+(?:\s*(?:,|and|&|und)\s*\d+)*)", q, re.I):
            for d in re.findall(r"\d+", m.group(1)):
                c = by_num.get(int(d))
                if c is None:
                    st["_unknown_client"] = True
                elif c not in seen:
                    seen.append(c)
    return seen


def parse_dates(q):
    out = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", q):
        out.append((m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3))))
    pat = r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?(?:,?\s+(\d{4}))?\b"
    for m in re.finditer(pat, q, flags=re.I):
        out.append((m.start(), int(m.group(3)) if m.group(3) else None, MONTHS[m.group(2).lower()], int(m.group(1))))
    out.sort()
    res, nxt = [], None
    for pos, y, mo, d in reversed(out):
        if y is None:
            y = nxt
        else:
            nxt = y
        res.append((pos, y, mo, d))
    res.reverse()
    dates = []
    for _, y, mo, d in res:
        if y is None:
            continue
        try:
            s = dt.date(y, mo, d).isoformat()
        except ValueError:
            continue
        if s not in dates:
            dates.append(s)
    return dates


def nice_date(s):
    d = dt.date.fromisoformat(s)
    return f"{d.day} {calendar.month_name[d.month]} {d.year}"


def day_rows(st, date):
    df = st["df"]
    return df[df["date"] == date]


def rows_ev(st, sub, col, what):
    if len(sub) == 0:
        return ev_csv(st, f"no rows labelled {col}", what)
    return ev_csv(st, f"lines {sub['line'].iloc[0]}-{sub['line'].iloc[-1]} ({sub[TS].iloc[0]} to {sub[TS].iloc[-1]}), column {col}", what)


def kw_conv_ev(st):
    s = meta_sentence(st, "kWh") or meta_sentence(st, "kW")
    return ev_meta(st, "data.additional_info.summary", f"states '{s}'" if s else f"values are kW ({st['unit_src']}); step {st['step_min']} min from the time labels; kWh = kW / {_ph(st):g}")


def last_sunday(year, month):
    d = dt.date(year, month, calendar.monthrange(year, month)[1])
    while d.weekday() != 6:
        d -= dt.timedelta(days=1)
    return d.isoformat()


def dst_info(st):
    """Time-change rules read from the publisher summary (months, hour window, clock name); None when absent."""
    s = re.sub(r"\s+", " ", summary_text(st))
    info = {"spring": None, "autumn": None, "lo": None, "hi": None, "zone": None}
    mon = "|".join(m for m in calendar.month_name if m)
    for m in re.finditer(r"\b(" + mon + r")\b[^.]*?\([a-z ]*?(\d+) hours\)", s):
        key = "spring" if int(m.group(2)) < 24 else "autumn"
        info[key] = MONTHS[m.group(1).lower()]
    span = re.search(r"between ([^.]{0,60})", s, re.I)
    tt = re.findall(r"(\d{1,2}):(\d{2})\s*(am|pm)?", span.group(1), re.I) if span else []
    w = [x for pair in tt[:2] for x in pair] if len(tt) >= 2 else None
    if w:
        def hh(h, mm, ap):
            h = int(h) % 12 + (12 if (ap or "").lower() == "pm" else 0) if ap else int(h)
            return f"{h:02d}:{mm}"
        info["lo"], info["hi"] = hh(w[0], w[1], w[2]), hh(w[3], w[4], w[5])
    z = re.search(r"report to (\w+) (?:hour|time)", s, re.I)
    info["zone"] = z.group(1) if z else None
    return info


def per_day(st) -> int:
    """Usual number of labels per date, computed from the file."""
    return int(st["df"].groupby("date").size().mode().iloc[0])


def all_zero_labels(st, date):
    """Labels on a date where every client that is active that day reports zero (structural placeholders)."""
    sub = day_rows(st, date)
    act = [c for c in st["clients"] if sub[c].sum() > 0]
    if not act or len(sub) == 0:
        return []
    return list(sub[(sub[act] == 0).all(axis=1)]["hhmm"])


def is_change_day(st, date, which):
    info = dst_info(st)
    mo = info.get(which)
    y = int(date[:4])
    if mo:
        return date == last_sunday(y, mo)
    if which == "spring":
        return len(all_zero_labels(st, date)) >= 4
    return False


def hour_window(st, date=None):
    info = dst_info(st)
    if info["lo"] and info["hi"]:
        return info["lo"], info["hi"]
    z = all_zero_labels(st, date) if date else []
    if z:
        h = int(z[0][:2])
        return f"{h:02d}:00", f"{(h + 1) % 24:02d}:00"
    return None, None


def ctx_default_client(q, st):
    cl = parse_clients(q, st)
    return cl


def num_after(q, pattern):
    m = re.search(pattern, q, flags=re.I)
    return float(m.group(1).replace(",", "")) if m else None


# ----------------------------------------------------------------- calculators
def a_tariff(q, st):
    cl = parse_clients(q, st)[:1] or st["clients"][:1]
    c = cl[0]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    prices = re.findall(r"€\s*([\d.]+)\s*/\s*kWh|([\d.]+)\s*€\s*/\s*kWh", q)
    prices = [float(a or b) for a, b in prices]
    tm = re.search(r"before\s+(\d{1,2}):(\d{2})", q, re.I)
    if tm:
        cut = f"{int(tm.group(1)):02d}:{tm.group(2)}"
    else:  # no split time in the question: split the day's labels at their midpoint
        cut = sorted(sub["hhmm"])[len(sub) // 2] if len(sub) else "12:00"
    p1 = prices[0] if prices else 0.0
    p2 = prices[1] if len(prices) > 1 else p1
    early = sub[sub["hhmm"] < cut]
    late = sub[sub["hhmm"] >= cut]
    e1, e2 = early[c].sum() / _ph(st), late[c].sum() / _ph(st)
    cost = e1 * p1 + e2 * p2
    ans = (f"Using the literal labels for {c} on {nice_date(date)} and values in kW ({st['unit_src']}) on a {_iv(st)} step read from the time labels "
           f"(kWh = kW / {_ph(st):g}): the {len(early)} labels before {cut} hold {f2(e1)} kWh, charged at €{p1}/kWh = €{f2(e1*p1)}; "
           f"the remaining {len(late)} labels from {cut} onward hold {f2(e2)} kWh at €{p2}/kWh = €{f2(e2*p2)}. "
           f"The total charge is €{f2(cost)} (energy {f2(e1+e2)} kWh over {len(sub)} rows), with no tax, fixed charge or time shift. "
           f"Note that the 00:00 row of that date is included as labelled, and the 00:00 row of the next date is not.")
    evs = [rows_ev(st, early, c, f"{len(early)} labels before {cut}, sum {f2(early[c].sum())} kW -> {f2(e1)} kWh"),
           rows_ev(st, late, c, f"{len(late)} labels from {cut}, sum {f2(late[c].sum())} kW -> {f2(e2)} kWh"),
           kw_conv_ev(st)]
    return ans, evs


def a_coincident(q, st):
    cl = parse_clients(q, st) or st["clients"]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    tot = sub[cl].sum(axis=1)
    i = tot.idxmax()
    row = sub.loc[i]
    maxes = {c: (sub[c].max(), sub.loc[sub[c].idxmax(), TS]) for c in cl}
    smax = sum(v for v, _ in maxes.values())
    parts = "; ".join(f"{c} {f2(v)} kW at {t}" for c, (v, t) in maxes.items())
    ans = (f"On the rows labelled {nice_date(date)}, the highest simultaneous (coincident) total of {', '.join(cl)} is {f2(tot.max())} kW, "
           f"at label {row[TS]} ({' + '.join(f2(row[c]) for c in cl)} kW). "
           f"Adding the {len(cl)} separate maxima gives {f2(smax)} kW ({parts}), which is {f2(smax - tot.max())} kW higher, because the individual peaks "
           f"do not all happen at the same label. The coincident peak, not the sum of separate maxima, is the load the combined supply actually saw; values are reported power in kW.")
    evs = [ev_csv(st, f"line {row['line']}, {row[TS]}, columns {', '.join(cl)}", f"coincident total {f2(tot.max())} kW")]
    for c, (v, t) in maxes.items():
        ln = sub.loc[sub[c].idxmax(), "line"]
        evs.append(ev_csv(st, f"line {ln}, {t}, column {c}", f"{c} daily maximum {f2(v)} kW"))
    return ans, evs


def a_count(q, st):
    n = len(st["clients"])
    ni = st["meta"].get("num_instances")
    abstract = str(st["meta"].get("abstract") or "").strip()
    if not isinstance(ni, (int, float)) or isinstance(ni, bool):
        ans = f"The supplied CSV has {n} client series ({', '.join(st['clients'])}) plus the timestamp column."
        return ans, [ev_csv(st, "header row", f"{n} {st['prefix']} columns: {', '.join(st['clients'])}")]
    ans = (f"The supplied CSV has {n} client series ({', '.join(st['clients'])}) plus the timestamp column. "
           f"The original published dataset{(' ' + str(st['meta'].get('name'))) if st['meta'].get('name') else ''} describes {ni} clients (num_instances = {ni}; abstract: \"{abstract}\"). "
           f"So this teaching file is an {n}-client projection of the {ni}-client dataset, and dashboard totals from it are not totals for the whole published dataset.")
    evs = [ev_csv(st, "header row", f"{n} {st['prefix']} columns: {', '.join(st['clients'])}"),
           ev_meta(st, "data.num_instances", f"num_instances = {ni}")]
    return ans, evs


def zero_note(st):
    return " ".join(dict.fromkeys(x for x in (meta_sentence(st, "zero")) if x))


def a_first_positive(q, st):
    cl = parse_clients(q, st)[:1] or st["clients"][:1]
    c = cl[0]
    df = st["df"]
    pos = df[df[c] > 0]
    first = pos.iloc[0] if len(pos) else None
    nz_before = int((df.index < (pos.index[0] if len(pos) else len(df))).sum())
    yrs = sorted(set(re.findall(r"\b(20\d\d)\b", q)))
    zero_years = []
    for y in yrs:
        s = df[df["date"].str.startswith(y)][c]
        zero_years.append(f"{y}: {len(s)} rows, all zero = {bool((s == 0).all())}")
    note = zero_note(st)
    lead = ("No. " if (note or first is not None) else "This cannot be confirmed either way. ")
    ans = (lead + f"The zeros in {c} are not evidence that a customer was operating with zero demand. "
           + (f"The publisher states: \"{note}\" So a run of zeros before a client's first reading means the client was not yet in the "
              f"series (not yet created/connected), not an observed zero load. " if note else
              "The metadata gives no explanation of the zeros, so they may be pre-connection fill-ins rather than observed zero load. ")
           + (f"The file confirms the zero run ({'; '.join(zero_years)}). " if zero_years else "")
           + (f"The first positive {c} value is {f2(first[c])} kW at label {first[TS]} (file line {first['line']}); all {nz_before} earlier rows hold zero."
              if first is not None else f"{c} has no positive value in the file."))
    evs = [ev_meta(st, "data.additional_info.summary", f"states '{note}'")] if note else []
    if first is not None:
        evs.append(ev_csv(st, f"line {first['line']}, {first[TS]}, column {c}", f"first positive value {f2(first[c])} kW"))
        evs.append(ev_csv(st, f"lines 2-{first['line']-1}, column {c}", f"all {nz_before} earlier values are 0"))
    return ans, evs


def a_last_positive(q, st):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    df = st["df"]
    pos = df[df[c] > 0]
    last = pos.iloc[-1]
    after = df[df.index > pos.index[-1]]
    ans = (f"The last positive {c} value is {f2(last[c])} kW at label {last[TS]} (file line {last['line']}); "
           f"the {len(after)} rows after it, through {df[TS].iloc[-1]}, are all zero. "
           f"No, that cannot be called a confirmed closure date. The file has no status, contract or closure field, and the metadata only says the "
           f"dataset has no missing values, so trailing zeros could be closure, disconnection, a meter or data-feed change, or a recording artefact. "
           f"It is the last reported positive reading, nothing more; confirm closure from an external source.")
    evs = [ev_csv(st, f"line {last['line']}, {last[TS]}, column {c}", f"last positive value {f2(last[c])} kW"),
           ev_csv(st, f"lines {after['line'].iloc[0] if len(after) else '-'}-{df['line'].iloc[-1]}, column {c}", f"{len(after)} trailing zeros"),
           ev_csv(st, "header row", f"only the time label and {st['prefix']} load columns; no status or closure field")]
    return ans, evs


def a_mean_zero(q, st):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    allm = sub[c].mean()
    nz = sub[sub[c] != 0]
    nzm = nz[c].mean()
    zeros = sub[sub[c] == 0]
    info = dst_info(st)
    spring = is_change_day(st, date, "spring")
    sm = calendar.month_name[info["spring"]] if info["spring"] else ""
    note = (meta_sentence(st, sm) if spring and sm else "") or meta_sentence(st, "zero")
    why = ("placeholder zeros for the hour that does not exist on the spring time-change day" if spring
           else "zero rows, which may be fill-ins rather than observed load")
    ans = (f"For {c} on the rows labelled {nice_date(date)}, the mean of all {len(sub)} reported values is {f2(allm)} kW, while dropping the "
           f"{len(zeros)} zero rows ({', '.join(zeros['hhmm'])}) leaves {len(nz)} values with mean {f2(nzm)} kW, a difference of {f2(nzm - allm)} kW. "
           f"They do not measure the same thing. The all-{len(sub)} mean spreads the day's reported energy over {len(sub)} labelled slots, including the "
           f"{why}; the non-zero mean is the average power over the "
           f"{len(nz)} {_iv(st)} intervals that actually occurred. The publisher says: \"{note}\"")
    evs = [rows_ev(st, sub, c, f"{len(sub)} values, mean {f2(allm)} kW"),
           ev_csv(st, "lines " + ", ".join(str(x) for x in zeros['line']) + f", column {c}", f"{len(zeros)} zero values at {', '.join(zeros['hhmm'])}"),
           ev_meta(st, "data.additional_info.summary", f"states '{note}'")]
    return ans, evs


def a_peak(q, st):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    ds = parse_dates(q)
    if ds:
        date = ds[0]
        sub, span, what = day_rows(st, date), f"On the rows labelled {nice_date(date)}", "daily maximum"
    else:  # no day named: the maximum over every row in the file
        sub = st["df"]
        span, what = f"Over all {len(sub):,} rows ({sub[TS].iloc[0]} to {sub[TS].iloc[-1]})", "maximum over the file"
    i = sub[c].idxmax()
    r = sub.loc[i]
    ties = sub[sub[c] == r[c]]
    ans = (f"{span}, {c} reaches its highest reported load of {f2(r[c])} kW at the file's time label {r[TS]}"
           + (f" (also reached at {', '.join(ties[TS].iloc[1:])})" if len(ties) > 1 else "")
           + f". This is a power value in kW for the {_iv(st)} interval ending at that label (equivalent to {f2(r[c] / _ph(st))} kWh in that interval); "
           f"the label is taken literally, without time shifting.")
    evs = [ev_csv(st, f"line {r['line']}, {r[TS]}, column {c}", f"{what} {f2(r[c])} kW"), kw_conv_ev(st)]
    return ans, evs


def a_label_check(q, st):
    cl = parse_clients(q, st) or st["clients"]
    m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})", q)
    if m:
        ts = f"{m.group(1)} {int(m.group(2)):02d}:{m.group(3)}"
    else:
        date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
        tm = re.search(r"\b(\d{1,2}):(\d{2})\b", q)
        ts = f"{date} {int(tm.group(1)):02d}:{tm.group(2)}" if tm else date
    df = st["df"]
    sub = df[df[TS].str.startswith(ts)]
    info = dst_info(st)
    sm = calendar.month_name[info["spring"]] if info["spring"] else ""
    note = (meta_sentence(st, sm) if sm else "") or meta_sentence(st, "zero")
    if len(sub) == 0:
        return f"The file has no row labelled {ts}.", [ev_csv(st, "timestamp column", f"no {ts} label")]
    r = sub.iloc[0]
    vals = {c: r[c] for c in cl}
    nonzero = [c for c, v in vals.items() if v != 0]
    allc = {c: r[c] for c in st["clients"]}
    allnz = [c for c, v in allc.items() if v != 0]
    desc = "; ".join(f"{c} = {f2(v)} kW" for c, v in vals.items())
    if nonzero:
        verdict = (f"No, they do not all agree: at label {r[TS]} {desc}. {' and '.join(nonzero)} {'reports' if len(nonzero)==1 else 'report'} a non-zero value, so the blanket statement "
                   f"that all points are zero in that hour does not hold for this row.")
    else:
        verdict = (f"Yes, at label {r[TS]} both agree with the note: {desc}.")
    ans = (verdict + f" The publisher's note says: \"{note}\" Across all {len(st['clients'])} clients in the file at that label, "
           f"{len(allnz)} are non-zero ({', '.join(allnz) if allnz else 'none'})."
           + (" The zeros are placeholders for the hour that does not exist when clocks go forward, not observed zero load."
              if is_change_day(st, r["date"], "spring") and r["hhmm"] in all_zero_labels(st, r["date"]) else ""))
    evs = [ev_csv(st, f"line {r['line']}, {r[TS]}, column {c}", f"{c} = {f2(v)} kW") for c, v in vals.items()]
    evs.append(ev_meta(st, "data.additional_info.summary", f"states '{note}'"))
    return ans, evs


def energy(st, c, date):
    sub = day_rows(st, date)
    return sub, sub[c].sum() / _ph(st)


def a_energy_compare(q, st, proof=False):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    ds = parse_dates(q)
    d1, d2 = sorted(ds[:2]) if len(ds) >= 2 else (ds + ds)[:2]
    s1, e1 = energy(st, c, d1)
    s2, e2 = energy(st, c, d2)
    pct = (e2 - e1) / e1 * 100 if e1 else float("nan")
    w1, w2 = dt.date.fromisoformat(d1).strftime("%A"), dt.date.fromisoformat(d2).strftime("%A")
    base = (f"Using kWh = kW / {_ph(st):g} per {_iv(st)} row, {c} used {f2(e1)} kWh on the {len(s1)} rows labelled {nice_date(d1)} ({w1}) and "
            f"{f2(e2)} kWh on the {len(s2)} rows labelled {nice_date(d2)} ({w2}), a change of {f2(e2 - e1)} kWh, or {f2(pct)}% relative to the {d1[:4]} value.")
    if proof:
        ans = ("No. " + base + " A comparison of two single days cannot prove that a retrofit worked: the data has no record of any retrofit or its date, "
               f"and the two dates fall on different weekdays ({w1} vs {w2}), with no weather, occupancy, operating-hours or tariff information. "
               "One day per year cannot separate a retrofit effect from ordinary day-to-day variation, holidays, behaviour change or business changes. "
               "At most, it is a descriptive two-date difference; attributing it needs a documented intervention date and a longer, weather- and "
               "calendar-adjusted baseline before and after.")
    else:
        ans = base + " Both totals use the literal timestamp labels of each date."
    evs = [rows_ev(st, s1, c, f"sum {f2(s1[c].sum())} kW -> {f2(e1)} kWh"),
           rows_ev(st, s2, c, f"sum {f2(s2[c].sum())} kW -> {f2(e2)} kWh"), kw_conv_ev(st)]
    return ans, evs


def a_year_rows(q, st):
    y = (re.findall(r"\b(20\d\d)\b", q) or [st["df"]["date"].iloc[0][:4]])[0]
    df = st["df"]
    sub = df[df["date"].str.startswith(y)]
    nd = sub["date"].nunique()
    leap = calendar.isleap(int(y))
    dup = int(sub[TS].duplicated().sum())
    per = sub.groupby("date").size()
    npd = per_day(st)
    ans = (f"{len(sub):,} rows carry a {y} timestamp label. "
           f"That is {nd} dates × {npd} labels = {nd*npd:,}" + (" because " + y + " is a leap year (29 February is included)" if leap else "")
           + f", compared with 365 × {npd} = {365*npd:,} for a common year. "
           + ((f"No, the larger count is not evidence of duplicates: " if len(sub) > 365 * npd else
               f"The count is not larger than a common year's, and it shows no duplicates: ")
              + f"there are {dup} repeated timestamp labels in {y}, and every {y} date has "
              if dup == 0 else f"Partly: there are {dup} repeated timestamp labels in {y}, which are duplicates; every {y} date has ")
           + f"{per.min()}-{per.max()} rows. " + (f"The extra {npd} rows are the leap day." if leap else ""))
    evs = [rows_ev(st, sub, TS, f"{len(sub)} rows labelled {y}, {nd} distinct dates, {dup} duplicate labels")]
    if leap:
        ld = day_rows(st, f"{y}-02-29")
        evs.append(rows_ev(st, ld, TS, f"{len(ld)} rows labelled {y}-02-29"))
    return ans, evs


def a_cap(q, st, removed=False):
    cl = parse_clients(q, st) or st["clients"]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    cap = num_after(q, r"([\d,]+(?:\.\d+)?)\s*kW\b")
    sub = day_rows(st, date)
    tot = sub[cl].sum(axis=1)
    exc = (tot - cap).clip(lower=0)
    nover = int((exc > 0).sum())
    if removed:
        e = exc.sum() / _ph(st)
        ans = (f"Capping the combined reported power of {', '.join(cl)} at {cap:g} kW on the {len(sub)} rows labelled {nice_date(date)}: "
               f"{nover} labels exceed the cap, with total excess power of {f2(exc.sum())} kW across those {_iv(st)} intervals. Converting each reduction with the "
               f"{_iv(st)} step (kWh = kW / {_ph(st):g}) gives {f2(e)} kWh of energy removed, assuming no rebound.")
        if nover:
            i = exc.idxmax()
            ans += f" The largest single reduction is {f2(exc.max())} kW at {sub.loc[i, TS]} (combined {f2(tot.max())} kW)."
        evs = [rows_ev(st, sub, ", ".join(cl), f"{nover} labels above {cap:g} kW; summed excess {f2(exc.sum())} kW -> {f2(e)} kWh"), kw_conv_ev(st)]
        if nover:
            i = exc.idxmax()
            evs.insert(1, ev_csv(st, f"line {sub.loc[i, 'line']}, {sub.loc[i, TS]}", f"combined {f2(tot[i])} kW, excess {f2(exc[i])} kW"))
        return ans, evs
    if nover == 0:
        ans = (f"Yes. On the rows labelled {nice_date(date)}, the combined reported power of {', '.join(cl)} peaks at {f2(tot.max())} kW at "
               f"{sub.loc[tot.idxmax(), TS]}, which stays within the {cap:g} kW cap at every one of the {len(sub)} labels.")
        i = tot.idxmax()
    else:
        i = exc.idxmax()
        r = sub.loc[i]
        ans = (f"No. The combined reported power of {', '.join(cl)} exceeds the {cap:g} kW cap at {nover} of the {len(sub)} labels on {nice_date(date)}. "
               f"The largest excess is {f2(exc.max())} kW at label {r[TS]}, where the combined total is {f2(tot[i])} kW "
               f"({' + '.join(f'{c} {f2(r[c])}' for c in cl)} kW).")
    evs = [ev_csv(st, f"line {sub.loc[i, 'line']}, {sub.loc[i, TS]}, columns {', '.join(cl)}", f"combined {f2(tot[i])} kW vs cap {cap:g} kW"),
           rows_ev(st, sub, ", ".join(cl), f"{nover} labels above the cap")]
    return ans, evs


def a_daily_kwh(q, st):
    cl = parse_clients(q, st) or st["clients"][:1]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    parts, evs = [], []
    for c in cl:
        s = sub[c].sum()
        parts.append(f"{c}: the {len(sub)} rows labelled {nice_date(date)} sum to {f2(s)} kW of reported power, which is {f2(s / _ph(st))} kWh of energy")
        evs.append(rows_ev(st, sub, c, f"sum {f2(s)} kW -> {f2(s / _ph(st))} kWh"))
    ans = ("; ".join(parts) + f". Values are kW ({st['unit_src']}) on a {_iv(st)} step read from the time labels, so each row's energy is kW / {_ph(st):g} and the "
           f"daily energy is the power sum divided by {_ph(st):g}, not the sum of the power column.")
    evs.append(kw_conv_ev(st))
    return ans, evs


def a_zero_rows(q, st):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    z = sub[sub[c] == 0]
    tms = list(z["hhmm"])
    tm = re.findall(r"(\d{1,2}):(\d{2})", q)
    dlo, dhi = hour_window(st, date)
    if not dlo and tms:
        dlo, dhi = tms[0][:2] + ":00", f"{(int(tms[-1][:2]) + 1) % 24:02d}:00"
    dlo, dhi = dlo or "00:00", dhi or "24:00"
    lo = f"{int(tm[0][0]):02d}:{tm[0][1]}" if tm else dlo
    hi = f"{int(tm[1][0]):02d}:{tm[1][1]}" if len(tm) > 1 else dhi
    inside = all(lo <= t < hi for t in tms)
    ans = (f"{c} has {len(z)} zero rows among the {len(sub)} rows labelled {nice_date(date)}, at labels {', '.join(tms) if tms else 'none'}. "
           + (f"Yes, all of them fall from {lo} up to but not including {hi}." if inside and tms else
              f"No, not all of them fall between {lo} and before {hi}: outside that window are {', '.join(t for t in tms if not lo <= t < hi)}.")
           + (" On the spring time-change date these are the publisher's placeholder zeros for the hour that does not exist, not observed zero load."
              if is_change_day(st, date, "spring") else " These zeros are reported values; the file does not say why they are zero."))
    evs = [ev_csv(st, "lines " + ", ".join(str(x) for x in z["line"]) + f", column {c}", f"{len(z)} zero values at {', '.join(tms)}"),
           ev_meta(st, "data.additional_info.summary", f"states '{(meta_sentence(st, calendar.month_name[dst_info(st)['spring']]) if dst_info(st)['spring'] else '') or meta_sentence(st, 'zero')}'")]
    return ans, evs


def a_autumn(q, st):
    info = dst_info(st)
    am = info["autumn"]
    note = (meta_sentence(st, calendar.month_name[am]) if am else "") or meta_sentence(st, "two hours")
    y = int((re.findall(r"\b(20\d\d)\b", q) or [st["df"]["date"].iloc[len(st['df'])//2][:4]])[0])
    ds = parse_dates(q)
    d = ds[0] if ds else (last_sunday(y, am) if am else st["df"]["date"].iloc[len(st["df"]) // 2])
    sub = day_rows(st, d)
    lo, hi = hour_window(st, d)
    if not lo:  # no stated window: use the first clock hour present on that date
        h0 = sorted(sub["hhmm"])[0][:2] if len(sub) else "00"
        lo, hi = f"{h0}:00", f"{(int(h0) + 1) % 24:02d}:00"
    w = sub[(sub["hhmm"] >= lo) & (sub["hhmm"] < hi)]
    ans = (f"The publisher states: \"{note}\" So the repeated autumn hour is not given as two separate sets of rows: the day still has {len(sub)} "
           f"{_iv(st)} labels (e.g. {d}), and the {len(w)} labels from {lo} to before {hi} each carry the combined consumption of both clock hours. "
           f"No, duplicating the supplied rows cannot recover two separate observed hour profiles. It would only copy the aggregated values (and double "
           f"count the energy unless they are halved), and any split between the first and second {lo} hour would be an assumption, not an observation.")
    evs = [ev_meta(st, "data.additional_info.summary", f"states '{note}'"),
           rows_ev(st, w, f"all {st['prefix']} columns", f"{len(w)} labels {lo} to before {hi} on {d}; day has {len(sub)} rows")]
    return ans, evs


def a_dst96(q, st):
    ds = parse_dates(q)
    parts, evs, hrs_all = [], [], []
    for d in ds:
        sub = day_rows(st, d)
        y, m = int(d[:4]), int(d[5:7])
        hrs = 24
        if is_change_day(st, d, "spring"):
            hrs = 23
        elif is_change_day(st, d, "autumn"):
            hrs = 25
        hrs_all.append(hrs)
        parts.append(f"{nice_date(d)} has {len(sub)} rows {'but' if hrs != 24 else 'and'} {hrs} physical hours ({hrs * _ph(st):g} elapsed {_iv(st)} intervals)")
        evs.append(rows_ev(st, sub, TS, f"{len(sub)} rows; {'spring' if hrs == 23 else 'autumn' if hrs == 25 else 'normal'} day"))
    info = dst_info(st)
    smn = calendar.month_name[info["spring"]] if info["spring"] else ""
    amn = calendar.month_name[info["autumn"]] if info["autumn"] else ""
    zone = f"{info['zone']} " if info["zone"] else ""
    chg = any(h != 24 for h in hrs_all)
    sq = meta_sentence(st, smn) if smn else ""
    aq = meta_sentence(st, amn) if amn else ""
    pq = meta_sentence(st, str(per_day(st)))
    if chg:
        ans = ("No. " + "; ".join(parts) + f". These include {zone}daylight-saving change days: in spring the clock jumps forward, so an hour "
               f"does not exist and its labels are filled with zeros" + (f" (\"{sq}\")" if sq else "") + "; in autumn the hour repeats, and its "
               f"labels aggregate two hours" + (f" (\"{aq}\")" if aq else "") + f". The publisher keeps {per_day(st)} labels every day"
               + (f" (\"{pq}\")" if pq else "") + ", so the row count is a labelling convention, not proof of 24 physical hours or a uniform "
               f"one-to-one mapping from rows to elapsed {_iv(st)} intervals.")
    else:
        ans = ("Yes. " + "; ".join(parts) + ". Neither date is a clock-change day by the publisher's time-change notes, so here each row "
               f"maps to one elapsed {_iv(st)} interval.")
    evs.append(ev_meta(st, "data.additional_info.summary", f"time-change notes for {smn or 'spring'} and {amn or 'autumn'}"))
    return ans, evs


def a_mean_vs_kwh(q, st):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    mean = sub[c].mean()
    kwh = sub[c].sum() / _ph(st)
    dm = re.search(r"(?:divid\w*|by)\s+(?:it\s+)?(?:by\s+)?(\d+(?:\.\d+)?)", q, re.I)
    div = float(dm.group(1)) if dm else float(len(sub))
    alt = kwh / div if div else float("nan")
    ratio = mean / alt if alt else float("nan")
    same_n = abs(div - len(sub)) < 1e-9
    ans = (f"The mean of the {len(sub)} reported {c} power values on the rows labelled {nice_date(date)} is {f2(mean)} kW. "
           f"The daily energy is {f2(kwh)} kWh (power sum / {_ph(st):g}), and dividing that by {div:g} gives {f2(alt)} kWh"
           + (f" per {_iv(st)} interval, which is the mean energy per row, not the mean power" if same_n else
              " per hour, which numerically equals the mean power in kW (daily kWh over 24 hours)" if abs(div - 24) < 1e-9 else
              f", which is neither the mean power nor the energy per row (the date has {len(sub)} rows, not {div:g})")
           + f". The mean power is {f2(ratio)} times that figure ({f2(mean)} / {f2(alt)}), so the divided figure "
           + (f"understates mean power by a factor of {ratio:.4g}" if ratio > 1 + 1e-9 else
              f"overstates mean power by a factor of {1/ratio:.4g}" if ratio < 1 - 1e-9 else "equals mean power")
           + f"; to get kW from kWh per {_iv(st)} row, multiply by {_ph(st):g}.")
    evs = [rows_ev(st, sub, c, f"mean {f2(mean)} kW; sum {f2(sub[c].sum())} kW -> {f2(kwh)} kWh"), kw_conv_ev(st)]
    return ans, evs


def a_per_day(q, st):
    df = st["df"]
    per = df.groupby("date").size()
    bad = per[per != per_day(st)]
    first, last = df.iloc[0], df.iloc[-1]
    qn = re.search(r"\b(\d+)\s+(?:readings|rows|labels|values|records|samples)", q, re.I)
    npd = int(qn.group(1)) if qn else per_day(st)
    bad = per[per != npd]
    why = []
    if per.index[0] in bad.index and first["hhmm"] != "00:00":
        why.append(f"the first reading is labelled {first['hhmm']} (the 00:00 label of a day closes the previous day's last interval), "
                   f"so the first date starts {npd - int(per.iloc[0])} row{'s' if npd - int(per.iloc[0]) != 1 else ''} short")
    if per.index[-1] in bad.index and last["hhmm"] == "00:00":
        why.append(f"the final {last['hhmm']} label creates a {int(per.iloc[-1])}-row date at the end")
    inner = [d for d in bad.index if d not in (per.index[0], per.index[-1])]
    if inner:
        why.append(f"{len(inner)} interior date{'s' if len(inner) != 1 else ''} also differ")
    ans = ((f"No, not literally for every date label. " if len(bad) else f"Yes, every date label has exactly {npd} rows. ")
           + f"The supplied file has {len(df):,} rows from {first[TS]} to {last[TS]}. "
           f"Of its {len(per)} date labels, {int((per == npd).sum())} have exactly {npd} rows"
           + ("; the exceptions are " + "; ".join(f"{d} with {n} row{'s' if n != 1 else ''}" for d, n in list(bad.items())[:6])
              + (f" and {len(bad) - 6} more dates" if len(bad) > 6 else "") if len(bad) else "")
           + (". This is because " + "; ".join(why) if why else "")
           + (f". Interior dates, including the daylight-saving change days, keep {npd} labels by the publisher's convention." if not inner else "."))
    evs = [ev_csv(st, f"line {first['line']}, {first[TS]}", "first row"),
           ev_csv(st, f"line {last['line']}, {last[TS]}", "last row")]
    evs += [rows_ev(st, day_rows(st, d), TS, f"{n} rows labelled {d}") for d, n in list(bad.items())[:6]]
    evs.append(ev_meta(st, "data.additional_info.summary", f"states '{meta_sentence(st, str(per_day(st)))}'"))
    return ans, evs


def a_decimal(q, st):
    c = (parse_clients(q, st) or st["clients"][:1])[0]
    df = st["df"]
    pos = df[df[c] > 0].iloc[0]
    with open(st["csv"], encoding="utf-8-sig") as fh:
        lines = [next(fh) for _ in range(int(pos["line"]))]
    raw = lines[-1].strip().split(";")[st["clients"].index(c) + 1]
    vi = re.sub(r"\s+", " ", str((st["meta"].get("additional_info") or {}).get("variable_info") or ""))
    ans = (f"No, \"{raw}\" is not one large whole-number load. The file uses a semicolon field separator and a comma as the decimal mark, so \"{raw}\" means "
           f"{float(raw.replace(',', '.')):.6f} ≈ {f2(pos[c])} kW. The field is reported power in kW for the {_iv(st)} interval ending at the label "
           f"{pos[TS]}, not energy; the energy in that interval is {f2(pos[c])} / {_ph(st):g} = {f2(pos[c] / _ph(st))} kWh.")
    evs = [ev_csv(st, f"line {pos['line']}, {pos[TS]}, column {c}", f"raw value '{raw}' = {f2(pos[c])} kW"),
           kw_conv_ev(st),
           ev_meta(st, "data.additional_info.variable_info", f"states '{vi[:160]}'")]
    return ans, evs


_ATTR = ("district", "street", "name", "lat", "lon")


def _asked_attrs(q):
    """Location/identity concepts (lib_schema slots) that the question names; short slots must match a whole word."""
    toks = lib_schema.tokens(q)
    out = []
    for k in _ATTR:
        for slot in lib_schema.CONCEPTS[k][0]:
            if any(t == slot or (len(slot) >= 4 and t.startswith(slot)) for t in toks):
                out.append(k)
                break
    return out


def a_attribute(q, st):
    """Does the table carry the per-series attribute the question needs? Bound from the header via lib_schema."""
    cl = st["clients"]
    asked = _asked_attrs(q) or list(_ATTR)
    extra = [c for c in st.get("raw_cols", [])[1:] if c not in cl]
    bound = {k: lib_schema.bind(extra, k) for k in asked} if extra else {}
    bound = {k: h for k, h in bound.items() if h}
    ab = re.sub(r"\s+", " ", str(st["meta"].get("abstract") or "")).strip()
    head = (f"The supplied fields are a time label and {len(cl)} {st['prefix']} series columns "
            f"({', '.join(cl[:12])}{', ...' if len(cl) > 12 else ''}) holding power in kW")
    if bound:
        ans = (f"Yes. {head}; the file also has " + ", ".join(f"column {h} ({k})" for k, h in bound.items())
               + ", which can be used to group the series.")
    elif extra:
        ans = (f"Possibly. {head}, and the file also has {len(extra)} other column{'s' if len(extra) != 1 else ''} ({', '.join(extra[:6])}); "
               f"none of them names a {' / '.join(asked)} field, so check what they record before grouping the series.")
    else:
        ans = (f"No. {head}, and no other column: there is no {' / '.join(asked)} field for the series. "
               + (f"The publisher metadata describes the data as \"{ab}\". " if ab else
                  "The publisher metadata gives no per-series attributes. " if st["meta"] else "No publisher metadata is supplied. ")
               + "So the series cannot be grouped or mapped by that attribute from this data; that needs an external register, "
                 "and guessing from load shape would be speculation.")
    evs = [ev_csv(st, "header row", f"columns {', '.join(st.get('raw_cols', [TS] + cl)[:15])}")]
    if st["metap"] is not None:
        evs.append(ev_meta(st, "data.abstract", f"states '{ab[:160]}'" if ab else "no abstract"))
    return ans, evs


def a_endpoints(q, st):
    df = st["df"]
    first, last = df.iloc[0], df.iloc[-1]
    yq = re.findall(r"\b(20\d\d)\b", q)
    y = yq[0] if yq else last["date"][:4]
    ysub = df[df["date"].str.startswith(y)]
    ts = pd.to_datetime(df[TS].iloc[-2:], errors="coerce")
    step = (ts.iloc[-1] - ts.iloc[0]) if len(ts) == 2 and ts.notna().all() else pd.Timedelta(minutes=st["step_min"])
    mins = int(step.total_seconds() // 60)
    full = (366 if calendar.isleap(int(y)) else 365) * per_day(st)
    span = (f"The file runs from {first[TS]} (first row) to {last[TS]} (last row). ")
    if len(ysub) >= full:
        ans = f"Yes. {span}It has {len(ysub):,} rows labelled {y}, a full year of {per_day(st)} labels per day."
    else:
        ans = (f"No. {span}Only {len(ysub):,} row{'s' if len(ysub) != 1 else ''} carr{'ies' if len(ysub) == 1 else 'y'} a {y} label"
               + (f" ({ysub[TS].iloc[0]} to {ysub[TS].iloc[-1]})" if len(ysub) > 1 else
                  f": {ysub[TS].iloc[0]}" if len(ysub) else "") + f", against {full:,} for a full year. ")
        if len(ysub) and ysub["hhmm"].iloc[-1] == "00:00" and len(ysub) == 1:
            t1 = pd.Timestamp(ysub[TS].iloc[0])
            t0 = t1 - step
            ans += (f"Under the end-of-interval convention that label closes the final {mins}-minute interval of {nice_date(t0.date().isoformat())} "
                    f"({t0:%H:%M} to midnight), so it holds no {y} consumption, let alone a year. The year label misleads because an end-of-interval "
                    f"timestamp at midnight rolls over to the next date and year; the data covers {first['date'][:4]}-{t0.year}.")
        else:
            ans += "So the file does not hold a full year of consumption for that year."
    evs = [ev_csv(st, f"line {first['line']}, {first[TS]}", "first timestamp"),
           ev_csv(st, f"line {last['line']}, {last[TS]}", f"last timestamp; {len(ysub)} row(s) labelled {y}")]
    return ans, evs


def a_no_missing(q, st):
    df = st["df"]
    hm = st["meta"].get("has_missing_values")
    zero_meta = " ".join(dict.fromkeys(x for x in (meta_sentence(st, "zero")) if x))
    _sm = dst_info(st)["spring"]
    nm = (meta_sentence(st, calendar.month_name[_sm]) if _sm else "") or meta_sentence(st, "time change")
    lead = []
    for c in st["clients"]:
        pos = df.index[df[c] > 0]
        k = int(pos[0]) if len(pos) else len(df)
        if k > 0:
            lead.append(f"{c} ({k:,} leading zeros until {df[TS].iloc[k] if k < len(df) else 'the end'})")
    ans = (f"No. \"No missing values\" (has_missing_values = {hm}) only means every cell holds a number; it does not mean every zero is an observed zero load. "
           f"The publisher itself says \"{zero_meta}\", so zeros before a client's start are fill-ins, and \"{nm}\", so the spring time-change hour is "
           f"zero-filled for every client. In this file, leading zero runs appear for "
           + ("; ".join(lead) if lead else "no client")
           + ". Trailing zeros or other zero runs can also reflect disconnection or recording, not measured demand. Treat zeros as possibly structural "
           "unless they fall inside an active, normal period.")
    evs = [ev_meta(st, "data.has_missing_values", f"has_missing_values = {hm}"),
           ev_meta(st, "data.additional_info.summary", f"states '{zero_meta}' and '{nm}'")]
    for c in st["clients"]:
        pos = df.index[df[c] > 0]
        k = int(pos[0]) if len(pos) else len(df)
        if k > 0:
            evs.append(ev_csv(st, f"lines 2-{k+1}, column {c}", f"{k} leading zeros"))
    return ans, evs


def a_knapsack(q, st):
    date = (parse_dates(q) or [st["df"]["date"].iloc[0]])[0]
    sub = day_rows(st, date)
    projs = []
    for m in re.finditer(r"(" + re.escape(st["prefix"]) + r"\d+)[^%]*?(\d+(?:\.\d+)?)\s*%[^€\d]*(?:€\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*€)", q):
        c = m.group(1)
        if c in st["clients"]:
            pct = float(m.group(2))
            cost = float((m.group(3) or m.group(4)).replace(",", ""))
            projs.append((c, pct, cost, sub[c].sum() / _ph(st)))
    bm = re.search(r"budget[^€\d]*(?:€\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?))", q, re.I)
    budget = float((bm.group(1) or bm.group(2)).replace(",", "")) if bm else float("inf")
    best = None
    for r in range(len(projs) + 1):
        for comb in itertools.combinations(projs, r):
            cost = sum(p[2] for p in comb)
            if cost <= budget:
                sav = sum(p[3] * p[1] / 100 for p in comb)
                if best is None or sav > best[0] + 1e-9:
                    best = (sav, comb, cost)
    lines = "; ".join(f"{c} baseline {f2(e)} kWh × {pct:g}% = {f2(e*pct/100)} kWh for €{cost:,.0f}" for c, pct, cost, e in projs)
    feas = []
    for r in range(1, len(projs) + 1):
        for comb in itertools.combinations(projs, r):
            cost = sum(p[2] for p in comb)
            sav = sum(p[3] * p[1] / 100 for p in comb)
            feas.append(f"{'+'.join(p[0] for p in comb)} €{cost:,.0f} → {f2(sav)} kWh{'' if cost <= budget else ' (over budget)'}")
    ans = (f"Baselines are each client's energy on the rows labelled {nice_date(date)} (power sum / {_ph(st):g}): {lines}. "
           f"With a €{budget:,.0f} budget and indivisible projects, the options are: {'; '.join(feas)}. "
           f"The best affordable subset is {' + '.join(p[0] for p in best[1]) or 'none'}, costing €{best[2]:,.0f} and saving {f2(best[0])} kWh on that baseline day.")
    evs = [rows_ev(st, sub, c, f"sum {f2(sub[c].sum())} kW -> {f2(e)} kWh baseline") for c, _, _, e in projs]
    evs.append(kw_conv_ev(st))
    return ans, evs


def a_rank_clients(q, st):
    """Which client is largest/smallest: by summed energy (default) or by single highest reading, over a named day or the whole file."""
    ql = q.lower()
    ds = parse_dates(q)
    sub = day_rows(st, ds[0]) if ds else st["df"]
    span = f"the {len(sub):,} rows labelled {nice_date(ds[0])}" if ds else f"all {len(sub):,} rows ({sub[TS].iloc[0]} to {sub[TS].iloc[-1]})"
    by_peak = re.search(r"\b(reading|peak|spitze|single|value|wert)\b", ql) and not ("total" in lib_ops.ops_of(q) or any(w in ql for w in _ENERGY_WORDS))
    low = re.search(r"\b(lowest|least|smallest|minimum|fewest|niedrigst|geringst|kleinst|wenigst)", ql)
    cols = [c for c in st["clients"] if c in sub.columns]
    if not cols:
        return None
    vals = {c: (sub[c].max() if by_peak else sub[c].sum() / _ph(st)) for c in cols}
    order = sorted(cols, key=lambda c: vals[c], reverse=not low)
    unit = "kW (highest single reading)" if by_peak else f"kWh (power sum / {_ph(st):g})"
    best = order[0]
    ans = (f"{best} has the {'lowest' if low else 'highest'} value over {span}: {f2(vals[best])} {unit}. "
           f"Ranking: " + ", ".join(f"{c} {f2(vals[c])}" for c in order) + ".")
    evs = [rows_ev(st, sub, c, f"{'max' if by_peak else f'sum/{_ph(st):g}'} {f2(vals[c])}") for c in order[:3]]
    evs.append(kw_conv_ev(st))
    return ans, evs


def a_general(q, st):
    """Only a dated per-client energy question falls through to here; anything else is left to the fallback answer."""
    ds, cl = parse_dates(q), parse_clients(q, st)
    return a_daily_kwh(q, st) if ds and cl else None


# ----------------------------------------------------------------- dispatch
# shared synonym lists: series nouns, "leave out" verbs and positive-value words; operations come from lib_ops
_SERIES = r"(?:clients?|customers?|consumers?|meters?|series|kunden?|z\u00e4hler|abnehmer)"
_EXCLUDE = r"\b(?:drop\w*|exclud\w*|ignor\w*|without|remov\w*|skip\w*|non-?zero)\b"
_POSITIVE = r"\b(?:positive|non-?zero|above zero|reporting)\b"
_COUNT_RX = lib_ops.OPS["count"]


def _route(q):
    """Route on lib_ops operation words plus the asked concept (series, zero, row, kWh, label); order resolves overlaps."""
    ql = q.lower()
    ops = set(lib_ops.ops_of(q))
    has = lambda *ws: any(w in ql for w in ws)
    rx = lambda *ps: any(re.search(p, ql) for p in ps)
    stamps = re.findall(r"(\d{4}-\d{2}-\d{2})[ t](\d{1,2}:\d{2})", ql)
    hm = re.findall(r"(\d{1,2}):(\d{2})", ql)
    commas = re.findall(r"(\d+),(\d+)", ql)
    yrow = re.findall(r"\b(\d{4}) rows?\b", ql)
    if has("budget") and (has("%", "percent") or rx(r"\bsav(e|es|ing)\b")):
        return a_knapsack
    if has("/kwh", "per kwh", "tariff") and has("before", "after", "until", "from"):
        return a_tariff
    if rx(r"\b(cap|ceiling|limit)\b") and "kw" in ql:
        return (lambda q, st: a_cap(q, st, True)) if has("removed", "how much energy", "kwh", "curtail", "shaved") else a_cap
    if has("simultaneous", "coincident", "at the same time", "combined peak") or (has("maxima", "peaks") and has("adding", "sum of", "summing")):
        return a_coincident
    if rx(r"(?:%s)\W+(?:\w+\W+){0,2}%s" % (_COUNT_RX, _SERIES)) and not rx(r"\bkwh?\b"):
        return a_count
    if ("first" in ops and rx(_POSITIVE)) or rx(r"start(s|ed)? reporting"):
        return a_first_positive
    if ("last" in ops and rx(_POSITIVE)) or rx(r"closure|closed down|shut down"):
        return a_last_positive
    if "zero" in ql and rx(_EXCLUDE) and "count" not in ops:
        return a_mean_zero
    if stamps or (has("label", "time") and has("agree", "consistent", "match") and hm):
        return a_label_check
    if has("retrofit", "proof", "prove that", "efficiency", "attribute", "caused by", "intervention"):
        return lambda q, st: a_energy_compare(q, st, True)
    rows_q = "count" in ops and rx(r"\brows?\b")
    if rx(r"rows (carry|have|with|having) an? \d{4}") or (rows_q and (yrow or rx(r"\b\d{4}\b") or "time" in ql) and "zero" not in ql):
        return a_year_rows
    if ("change" in ops or "difference" in ops) and "share" in ops:
        return a_energy_compare
    if "count" in ops and rx(r"\bzeros?\b"):
        return a_zero_rows
    if has("autumn hour", "repeated hour", "repeated autumn", "october time", "clocks go back", "fall back", "extra hour", "duplicated hour"):
        return a_autumn
    if has("physical hours", "elapsed hours", "real hours", "actual hours") or (re.search(r"\b\d+ rows", ql) and has("prove", "proof")):
        return a_dst96
    if has("divided", "divide", "dividing") and re.search(r"by \d+", ql) and "mean" in ql:
        return a_mean_vs_kwh
    if rx(r"\b\d+ (readings|rows|labels|values|samples) (per|each|a) day", r"\b\d+ readings") or has(
            "readings per day", "rows per day", "labels per day", "endpoints"):
        return a_per_day
    if has("figure", "digit", "decimal", "looks like", "comma", "separator") and commas:
        return a_decimal
    if _asked_attrs(q):
        return a_attribute
    if yrow or rx(r"first and last (timestamp|row|label|reading|date)"):
        return a_endpoints
    if has("no missing", "missing values", "missing data"):
        return a_no_missing
    if rx(r"\b(which|what|name|welche[rsn]?|nenne)\b.{0,25}\b" + _SERIES) and ops & {"max", "min"}:
        return a_rank_clients
    if "max" in ops and "kwh" not in ql:
        return a_peak
    if "mean" in ops and "zero" in ql:
        return a_mean_zero
    if "mean" in ops:
        return a_mean_vs_kwh
    if has("energy", "kwh", "kilowatt-hour", "kilowatt hour", "consum", "verbrauch"):
        ds = parse_dates(q)
        return a_energy_compare if len(ds) >= 2 else a_daily_kwh
    return a_general


def answer(question, context, files):
    try:
        q = question or ""
        st = _load(files)
        if not st.get("step_min"):
            return None  # step not readable from the time labels: no kW/kWh claim
        if st.get("unit") != "kW":
            return None  # power unit not named in the files or metadata: no kW/kWh claim
        st.pop("_unknown_client", None)
        res = _route(q)(q, st)
        if res is None:
            return None
        ans, evs = res
        if st.pop("_unknown_client", None) and not parse_clients(q, st):
            return None  # the question names a client the file does not hold: leave it to the base model
        return {"answer": ans, "evidence": evs}
    except Exception:
        return None  # unsure: leave the question to the base model
