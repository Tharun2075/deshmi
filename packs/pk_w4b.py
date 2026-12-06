# Pack: paired daily + hourly aggregate count tables (same columns; the hourly one adds an hour
# column), with an optional Readme text and a publisher metadata JSON.
# Every column is bound at run time from the data (date values, the extra hour column, the
# total = part + part identity, the 1..n index, the 1:1 year code) or from question words matched
# against the headers. Operations come from lib_ops.ops_of. Unknown input -> None.
import calendar
import csv
import datetime as dt
import json
import pathlib
import re

import pandas as pd

from packs import lib_ops, lib_schema, lib_time

_CACHE = {}
_UNIT_RX = r"(m/s|km/h|mph|knots?|celsius|fahrenheit|percent|%|\bC\b)"
_MONTHS = {}
for _i in range(1, 13):
    _MONTHS[calendar.month_name[_i].lower()] = _i
    _MONTHS[calendar.month_abbr[_i].lower()] = _i


# ----------------------------------------------------------------------------- binding
def _head(p):
    try:
        with open(p, newline="", encoding="utf-8", errors="replace") as fh:
            r = csv.reader(fh)
            return next(r), next(r)
    except Exception:
        return None, None


def _is_iso(v):
    return bool(re.fullmatch(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?", str(v)))


def _is_int(v):
    return str(v).strip().lstrip("-").isdigit()


def _pair(files):
    # (daily csv, hourly csv): hourly headers = daily headers + one integer column
    heads = {}
    for f in files:
        if str(f).lower().endswith(".csv"):
            h, row = _head(f)
            if h and row and len(h) == len(row):
                heads[f] = (h, row)
    for d, (hd, rd) in heads.items():
        if not any(_is_iso(v) for v in rd):
            continue
        for g, (hg, rg) in heads.items():
            if g == d:
                continue
            extra = [x for x in hg if x not in hd]
            if set(hd) <= set(hg) and len(extra) == 1 and _is_int(rg[hg.index(extra[0])]):
                return d, g
    return None


def match(files):
    try:
        return _pair(files) is not None
    except Exception:
        return False


def _walk_vars(o, out):
    if isinstance(o, dict):
        for v in o.values():
            _walk_vars(v, out)
    elif isinstance(o, list):
        for v in o:
            if isinstance(v, dict) and "name" in v and "description" in v:
                out[str(v["name"])] = v
            else:
                _walk_vars(v, out)


def _walk_key(o, piece):
    if isinstance(o, dict):
        for k, v in o.items():
            if piece in str(k).lower() and not isinstance(v, (dict, list)):
                return k, v
            r = _walk_key(v, piece)
            if r:
                return r
    elif isinstance(o, list):
        for v in o:
            r = _walk_key(v, piece)
            if r:
                return r
    return None


def _load(files):
    key = tuple(sorted(map(str, files)))
    if key in _CACHE:
        return _CACHE[key]
    pr = _pair(files)
    if not pr:
        return None
    dp, hp = pr
    d = pd.read_csv(dp)
    h = pd.read_csv(hp)
    datec = next(col for col in d.columns if d[col].astype(str).map(_is_iso).mean() > 0.9)
    hourc = [col for col in h.columns if col not in d.columns][0]
    d["_d"] = pd.to_datetime(d[datec].astype(str).str[:10]).dt.date
    h["_d"] = pd.to_datetime(h[datec].astype(str).str[:10]).dt.date
    meta, readme, mp, rp = {}, "", None, None
    for f in files:
        s = str(f).lower()
        if s.endswith(".json"):
            try:
                meta, mp = json.loads(pathlib.Path(f).read_text(encoding="utf-8", errors="replace")), f
            except Exception:
                pass
        elif s.endswith((".txt", ".md")):
            readme, rp = pathlib.Path(f).read_text(encoding="utf-8", errors="replace"), f
    S = dict(d=d, h=h, dp=dp, hp=hp, datec=datec, hourc=hourc, meta=meta, readme=readme, mp=mp, rp=rp)
    cols = [col for col in d.columns if col != "_d"]
    S["cols"] = cols
    ints = [col for col in cols if col != datec and pd.api.types.is_integer_dtype(d[col])]
    # total = part + part on (almost) every daily row
    S["total"], S["parts"] = None, ()
    for t in ints:
        if d[t].nunique() < 20:
            continue
        for i, a in enumerate(ints):
            for b in ints[i + 1:]:
                if t in (a, b):
                    continue
                if (d[a] + d[b] == d[t]).mean() > 0.98:
                    S["total"], S["parts"] = t, (a, b)
                    break
            if S["total"]:
                break
        if S["total"]:
            break
    if not S["total"]:
        S["total"] = lib_schema.bind(cols, "count")
    if not S["total"]:
        return None
    n = len(d)
    S["index"] = next((col for col in ints if list(d[col]) == list(range(1, n + 1))), None)
    yrs = pd.Series([x.year for x in d["_d"]])
    S["ycode"] = None
    for col in ints:
        if col in (S["total"], S["index"]) or col in S["parts"] or d[col].nunique() < 2:
            continue
        g = pd.DataFrame({"k": d[col].values, "y": yrs.values})
        if g.groupby("k")["y"].nunique().max() == 1 and g.groupby("y")["k"].nunique().max() == 1:
            S["ycode"] = col
            break
    S["flags"] = [col for col in ints if col != S["ycode"] and set(d[col].unique()) <= {0, 1} and d[col].nunique() == 2]
    S["hours"] = sorted(int(x) for x in h[hourc].unique())
    mv = {}
    _walk_vars(meta, mv)
    S["mvars"] = mv
    _CACHE[key] = S
    return S


# ----------------------------------------------------------------------------- text helpers
def _f2(x, k=2):
    return f"{x:,.{k}f}"


def _n0(x):
    return f"{int(round(x)):,}"


def _dl(x):
    return f"{x.day} {calendar.month_name[x.month]} {x.year} ({x.isoformat()}, {calendar.day_name[x.weekday()]})"


def _ev(S, which, loc, what):
    return lib_ops.lineage_ev(S[which], loc, what)


def _fname(p):
    nm = pathlib.Path(str(p)).name
    return nm.partition("__")[2] or nm


def _readme_def(S, col):
    # Readme text for field `col`: its own line plus any indented "k: label" sub-lines
    lines = S["readme"].splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^\s*[-+*]?\s*" + re.escape(col) + r"\s*:\s*(.*)$", ln)
        if m:
            out = [m.group(1).strip()]
            for nx in lines[i + 1:]:
                if re.match(r"^\s*[-+*]?\s*\d+\s*:", nx):
                    out.append(nx.strip().lstrip("-+* "))
                else:
                    break
            return " ".join(x for x in out if x)
    return None


def _meta_def(S, col):
    v = S["mvars"].get(col)
    return (v.get("description") or None, v.get("units")) if v else (None, None)


def _legend(text):
    return {int(k): lab.strip() for k, lab in re.findall(r"(\d+)\s*:\s*([^,;\d][^,;]*?)(?=\s*,?\s*\d+\s*:|\s*$|\))", text or "")}


def _num_word(tok):
    tok = str(tok).lower()
    if tok.isdigit():
        return int(tok)
    return lib_time.NUM_WORDS.get(tok)


def _is_num(tok):
    return tok.replace(".", "", 1).isdigit()


# ----------------------------------------------------------------------------- question parsing
def _dates(q):
    out = []
    for m in re.finditer(r"(\d{4})-(\d{2})-(\d{2})", q):
        out.append(dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"(\d{1,2})\s*[-–]\s*(\d{1,2})\s+([A-Za-z]+)\.?\s+(\d{4})", q):
        mo = _MONTHS.get(m.group(3).lower())
        if mo:
            for dd in range(int(m.group(1)), int(m.group(2)) + 1):
                out.append(dt.date(int(m.group(4)), mo, dd))
    for m in re.finditer(r"(\d{1,2})\s+([A-Za-z]+)\.?,?\s+(\d{4})", q):
        mo = _MONTHS.get(m.group(2).lower())
        if mo:
            out.append(dt.date(int(m.group(3)), mo, int(m.group(1))))
    for m in re.finditer(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", q):
        mo = _MONTHS.get(m.group(1).lower())
        if mo:
            out.append(dt.date(int(m.group(3)), mo, int(m.group(2))))
    if not out:
        for m in re.finditer(r"((?:[A-Z][a-z']+\s+){1,3})(?:of\s+)?(\d{4})", q):
            words = m.group(1).split()
            for i in range(len(words)):
                x = lib_time.holiday(" ".join(words[i:]), int(m.group(2)))
                if x:
                    out.append(x)
                    break
    seen = []
    for x in out:
        if x not in seen:
            seen.append(x)
    return seen


def _years(q):
    return [int(y) for y in re.findall(r"\b(\d{4})\b", q) if 1800 < int(y) < 2200]


def _hour(q):
    got = re.findall(r"\bhour\s+(\d{1,2})\b", q, re.I) or re.findall(r"\b(\d{1,2}):\d{2}\b", q)
    return int(got[0]) if got else None


def _word_hits(q, S):
    # [(header, following number or None, exact)] for question words naming a header, in order
    toks = re.findall(r"[A-Za-z_]+|\d+(?:\.\d+)?", q)
    hdr = {col: lib_schema.tokens(col) for col in S["cols"]}
    out = []
    for i, w in enumerate(toks):
        lw = lib_schema.fold(w)
        for col, ts in hdr.items():
            exact = lw == col.lower()
            fuzzy = len(lw) >= 4 and any(len(t) >= 4 and (t.startswith(lw) or lw.startswith(t)) for t in ts)
            if exact or fuzzy:
                val = None
                for nx in toks[i + 1:i + 3]:
                    if _is_num(nx):
                        val = float(nx)
                        break
                out.append((col, val, exact))
    return out


def _mentioned(q, S):
    seen, out = set(), []
    for col, _, ex in sorted(_word_hits(q, S), key=lambda t: not t[2]):
        if col not in seen:
            seen.add(col)
            out.append(col)
    return out


def _norm_cols(S):
    d = S["d"]
    return [col for col in S["cols"] if pd.api.types.is_float_dtype(d[col]) and d[col].min() >= 0 and d[col].max() <= 1]


# ----------------------------------------------------------------------------- op families
def f_coverage(S, ds):
    # lookup per date at hour grain: rows, first/last hour, absent hours
    h, hc, hset = S["h"], S["hourc"], S["hours"]
    parts, ev = [], []
    for x in ds:
        hs = sorted(int(v) for v in h.loc[h["_d"] == x, hc])
        if not hs:
            parts.append(f"{_dl(x)}: 0 hourly rows; the date is absent from the hourly file.")
        else:
            miss = [k for k in hset if k not in hs]
            ab = ", ".join(map(str, miss)) if miss else "none"
            parts.append(f"{_dl(x)}: {len(hs)} hourly rows; first hour {hs[0]}, last hour {hs[-1]}; "
                         f"absent hour labels: {ab} (of {hset[0]}-{hset[-1]}).")
        ev.append(_ev(S, "hp", f"rows with {S['datec']}={x.isoformat()}", f"{len(hs)} rows, {hc} values {hs}"))
    parts.append("Unrecorded hours are reported as absent, not filled.")
    return " ".join(parts), ev


def f_fill_mean(S, ds, col, q):
    # recorded-hours mean vs zero-filled mean over the full hour set, against the daily value
    h, d, hset = S["h"], S["d"], S["hours"]
    got = re.findall(r"(\w+)\s+decimals?", q, re.I)
    nd = _num_word(got[0]) if got else None
    nd = 6 if nd is None else nd
    x = ds[0]
    sub = h.loc[h["_d"] == x]
    hs = sorted(int(v) for v in sub[S["hourc"]])
    if not hs:
        return None
    miss = [k for k in hset if k not in hs]
    rec = sub[col].mean()
    fill = sub[col].sum() / len(hset)
    dv = d.loc[d["_d"] == x, col]
    dv = float(dv.iloc[0]) if len(dv) else None
    ans = (f"{_dl(x)}: {len(hs)} hourly rows; absent hour label(s): {', '.join(map(str, miss)) or 'none'}. "
           f"Mean {col} over the recorded hours = {rec:.{nd}f}; zero-filled mean (sum / {len(hset)}) = {fill:.{nd}f}.")
    if dv is not None:
        who = [nm for nm, v in (("recorded-hours mean", rec), ("zero-filled mean", fill)) if round(v, nd) == round(dv, nd)]
        ans += f" Daily {col} = {dv:.{nd}f}; match at {nd} decimals: {', '.join(who) or 'neither'}."
    ev = [_ev(S, "hp", f"rows with {S['datec']}={x.isoformat()}", f"{col} sum {sub[col].sum():.6f} over {len(hs)} rows"),
          _ev(S, "dp", f"row {S['datec']}={x.isoformat()}", f"{col}={dv}")]
    return ans, ev


def f_weighted(S, ds, q):
    # per-unit weighted total over dated rows + a fixed amount per qualifying date
    d, tot = S["d"], S["total"]
    rates = []
    for amt, word in re.findall(r"(\d+(?:\.\d+)?)\s+(?:[A-Za-z]+\s+){0,2}?per\s+([A-Za-z]+)", q):
        hit = _mentioned(word, S)
        if hit:
            rates.append((float(amt), hit[0]))
    if not rates:
        return None
    fixed = 0.0
    for amt, tail in re.findall(r"(\d+(?:\.\d+)?)\s+(?:[A-Za-z]+\s+){0,2}for\s+each\b([^.;]*)", q, re.I):
        unit = re.findall(r"\b(date|day)", tail, re.I)
        fixed = float(amt) if unit else fixed
    got = re.findall(r"at\s+least\s+(\w+)", q, re.I)
    thr = _num_word(got[0]) if got else None
    thr = 1 if thr is None else thr
    sub = d[d["_d"].isin(ds)]
    lines, total, ev = [], 0.0, []
    for rate, col in rates:
        s = float(sub[col].sum())
        total += rate * s
        lines.append(f"{col}: {_n0(s)} x {rate:g} = {_f2(rate * s)}")
    qual = int((sub[tot] >= thr).sum())
    total += fixed * qual
    if fixed:
        lines.append(f"{qual} of {len(ds)} dates with {tot} >= {thr}: {qual} x {fixed:g} = {_f2(fixed * qual)}")
    for _, r in sub.iterrows():
        ev.append(_ev(S, "dp", f"row {S['datec']}={r['_d'].isoformat()}",
                      ", ".join(f"{col}={int(r[col])}" for _, col in rates) + f", {tot}={int(r[tot])}"))
    ans = (f"Total = {_f2(total)} ({'; '.join(lines)}). Dates: {', '.join(x.isoformat() for x in ds)}. "
           "These are recorded rental events, not distinct customers.")
    return ans, ev


def f_row_flags(S, ds, ment):
    # lookup of the flag columns on a date, with each flag's own definition
    d = S["d"]
    x = ds[0]
    row = d.loc[d["_d"] == x]
    if row.empty:
        return f"{_dl(x)} is not in the daily file.", [_ev(S, "dp", S["datec"], "date absent")]
    r = row.iloc[0]
    wd = lib_schema.bind(S["cols"], "weekday")
    shown = list(S["flags"]) + ([wd] if wd and wd not in S["flags"] else [])
    vals = ", ".join(f"{col}={int(r[col])}" for col in shown)
    ans = f"{_dl(x)}: {vals}."
    for col in [m for m in ment if m in S["flags"]]:
        others = [o for o in S["flags"] if o != col and int(r[o]) == 1]
        ans += f" {col} is {int(r[col])}" + (f" because {', '.join(others)}=1." if others and int(r[col]) == 0 else ".")
    defs = [(col, _readme_def(S, col)) for col in shown]
    defs = [f"{col}: {t}" for col, t in defs if t]
    if defs:
        ans += " Readme: " + "; ".join(defs) + "."
    ev = [_ev(S, "dp", f"row {S['datec']}={x.isoformat()}", vals)]
    if defs:
        ev.append(_ev(S, "rp", "field list", "; ".join(defs)[:300]))
    return ans, ev


def f_scope_location(S, q):
    # spatial question on tables without any location column -> scope caveat
    cols = S["cols"] + [S["hourc"]]
    if lib_schema.bind(cols, "lat") or lib_schema.bind(cols, "lon"):
        return None
    # location concepts no column binds to, from lib_schema
    _LOC = (("lat", "latitude"), ("lon", "longitude"), ("street", "street"), ("district", "district"))
    miss = [w for k, w in _LOC if not lib_schema.bind(cols, k)]
    ans = (f"No. The two tables ({_n0(len(S['d']))} daily and {_n0(len(S['h']))} hourly rows) have the columns "
           f"{', '.join(cols)}; no column binds to {', '.join(miss)}, so no row can be placed on a map. "
           f"Still needed: a table with {' and '.join(miss[:2])} columns for the places the question asks about.")
    ev = [_ev(S, "dp", "header", ", ".join(S["cols"])), _ev(S, "hp", "header", ", ".join(cols))]
    return ans, ev


def f_sum_check(S):
    # total = part + part consistency in both files
    t, (a, b) = S["total"], S["parts"]
    out, ev, bads = [], [], []
    for which, df in (("dp", S["d"]), ("hp", S["h"])):
        bad = int((df[a] + df[b] != df[t]).sum())
        bads.append(bad)
        out.append(f"{_fname(S[which])}: {bad} of {_n0(len(df))} rows break {t} = {a} + {b}")
        ev.append(_ev(S, which, f"all rows, {t} vs {a}+{b}", f"{bad} mismatches"))
    return ("Yes, on every row. " if not any(bads) else "No. ") + "; ".join(out) + ".", ev


def f_join(S, col, k):
    # what one key value points to in each file; is that key shared?
    d, h = S["d"], S["h"]
    rd, rh = d.loc[d[col] == k], h.loc[h[col] == k]
    if not len(rd) or not len(rh):
        return None
    x, r = rd.iloc[0]["_d"], rh.iloc[0]
    ans = (f"Daily file: {col}={int(k)} is the date {x.isoformat()}; hourly file: {col}={int(k)} is "
           f"{r['_d'].isoformat()} {S['hourc']}={int(r[S['hourc']])}. ")
    ev = [_ev(S, "dp", f"row {col}={int(k)}", f"{S['datec']}={x.isoformat()}"),
          _ev(S, "hp", f"row {col}={int(k)}", f"{S['datec']}={r['_d'].isoformat()}, {S['hourc']}={int(r[S['hourc']])}")]
    if col == S["index"]:
        ans += (f"No: {col} is a row number within each file, so it pairs unrelated records. "
                f"Join on {S['datec']} instead (one daily row to many hourly rows).")
    return ans, ev


def f_catalogue(S, stated, ql):
    # stated record count vs rows actually in the file
    which = "hp" if "hour" in ql else "dp"
    n = len(S["h"] if which == "hp" else S["d"])
    fn = _fname(S[which])
    ans = f"{fn} has {_n0(n)} data rows; the stated {_n0(stated)} differs by {_n0(abs(stated - n))}."
    ev = [_ev(S, which, "data rows", f"{n} rows")]
    kv = _walk_key(S["meta"], "instance")
    if kv:
        ans += f" Metadata {kv[0]} = {kv[1]}."
        ev.append(_ev(S, "mp", kv[0], str(kv[1])))
    for ln in S["readme"].splitlines():
        got = re.findall(r"Records?\s*:\s*([\d,]+)", ln) if fn in ln else []
        if got:
            ans += f" Readme line for {fn}: {got[0]} records."
            ev.append(_ev(S, "rp", f"line naming {fn}", ln.strip()[:160]))
            break
    return ans, ev


def _conventions(text):
    out = []
    m = re.search(r"divided\s+(?:to|by)\s*([-+]?\d+(?:\.\d+)?)", text or "", re.I)
    if m:
        out.append(("x", float(m.group(1))))
    lo = re.search(r"t_min\s*=\s*([-+]?\d+(?:\.\d+)?)", text or "")
    hi = re.search(r"t_max\s*=\s*([-+]?\d+(?:\.\d+)?)", text or "")
    if lo and hi:
        out.append(("lin", float(lo.group(1)), float(hi.group(1))))
    return out


def f_convert(S, col, ql, ops):
    # undo a documented normalisation for the first/last row, under every stated convention
    which = "hp" if "hour" in ql else "dp"
    df = S["h"] if which == "hp" else S["d"]
    pos = -1 if ("last" in ops and "first" not in ops) else 0
    r = df.iloc[pos]
    v = float(r[col])
    loc = f"{'last' if pos else 'first'} data row ({r['_d'].isoformat()}"
    loc += f" {S['hourc']}={int(r[S['hourc']])})" if which == "hp" else ")"
    md, units = _meta_def(S, col)
    docs = [("Readme", _readme_def(S, col)), ("metadata", md)]
    res, ev = [], [_ev(S, which, loc, f"{col}={v}")]
    for nm, text in docs:
        for cv in _conventions(text):
            if cv[0] == "x":
                res.append((nm, v * cv[1], f"{v} x {cv[1]:g}"))
            else:
                res.append((nm, cv[1] + v * (cv[2] - cv[1]), f"{cv[1]:g} + {v} x ({cv[2]:g} - {cv[1]:g})"))
        if text:
            ev.append(_ev(S, "rp" if nm == "Readme" else "mp", f"{col} definition", text[:200]))
    if not res:
        return None
    ans = f"{loc}: {col} = {v}. " + "; ".join(f"{nm}: {how} = {val:.2f}" for nm, val, how in res) + "."
    vals = sorted({round(x[1], 6) for x in res})
    if len(vals) > 1:
        ans += f" The conventions disagree by {vals[-1] - vals[0]:.2f}."
    unit_txt = " ".join(t or "" for _, t in docs)
    um = re.findall(_UNIT_RX, unit_txt, re.I)
    ans += f" Metadata units field: {units if units else 'empty'}"
    ans += f"; text names unit: {um[0]}." if um else "; neither text names a physical unit, so the unit is not established."
    if units:
        ev.append(_ev(S, "mp", f"{col} units", str(units)))
    return ans, ev


def f_filtered(S, col, k, ql):
    # rows where a category column equals k: count, mean/min/max of the total
    which = "hp" if "hourly" in ql else "dp"
    df = S["h"] if which == "hp" else S["d"]
    tot = S["total"]
    sub = df.loc[df[col] == k]
    if sub.empty:
        return None
    lab = _legend(_readme_def(S, col)).get(int(k))
    ans = (f"{_n0(len(sub))} rows of {_fname(S[which])} have {col}={k:g}" + (f" ({lab})" if lab else "")
           + f", on {sub['_d'].nunique()} dates. Mean {tot} = {_f2(sub[tot].mean())} "
           f"(min {_n0(sub[tot].min())}, max {_n0(sub[tot].max())}). ")
    if sub[tot].min() > 0:
        ans += f"So the code does not mean zero {tot}. "
    ans += f"Limits: only {len(sub)} recorded rows, too few for a general rule." if len(sub) < 30 else ""
    ev = [_ev(S, which, f"rows with {col}={k:g}", f"n={len(sub)}, sum {tot}={int(sub[tot].sum())}")]
    return ans.strip(), ev


def f_definition(S, col, k):
    # what each document says a code means, plus where the code falls in the calendar
    rd = _readme_def(S, col)
    md, _ = _meta_def(S, col)
    if not rd and not md:
        return None
    la, lb = _legend(rd).get(int(k)), _legend(md).get(int(k))
    d = S["d"]
    mons = sorted({x.month for x in d.loc[d[col] == k, "_d"]})
    ans = f"Readme: {col} {int(k)} = {la or 'not given'}; metadata: {col} {int(k)} = {lb or 'not given'}. "
    if la and lb and la.lower() != lb.lower():
        ans += "The two documents disagree. "
    if mons:
        ans += f"In the daily rows, {col}={int(k)} falls in: {', '.join(calendar.month_abbr[m] for m in mons)}. "
    ans += "The data hold only the code; the label comes from the documents."
    ev = []
    if rd:
        ev.append(_ev(S, "rp", f"{col} field line", rd[:200]))
    if md:
        ev.append(_ev(S, "mp", f"{col} description", md[:200]))
    ev.append(_ev(S, "dp", f"rows with {col}={int(k)}", f"months {mons}"))
    return ans, ev


def f_change(S, y1, y2):
    d, tot = S["d"], S["total"]
    yr = pd.Series([x.year for x in d["_d"]], index=d.index)
    a, b = float(d.loc[yr == y1, tot].sum()), float(d.loc[yr == y2, tot].sum())
    if not a or not b:
        return None
    pct = (b - a) / a * 100
    ans = f"{y1}: {_n0(a)}; {y2}: {_n0(b)}; change {_n0(b - a)} = {pct:+.2f}% against {y1}."
    ev = [_ev(S, "dp", f"sum of {tot} for {y}", _n0(v)) for y, v in ((y1, a), (y2, b))]
    return ans, ev


def f_month_extreme(S, year, ops):
    d, tot = S["d"], S["total"]
    sub = d[[x.year == year for x in d["_d"]]]
    if sub["_d"].nunique() < 2:
        return None
    g = sub.groupby([x.month for x in sub["_d"]])[tot].sum()
    g = g.sort_values(ascending=("min" in ops and "max" not in ops))
    (m1, v1), (m2, v2) = list(g.items())[:2]
    ans = (f"{calendar.month_name[m1]} {year}: {_n0(v1)} recorded {tot}. "
           f"Next: {calendar.month_name[m2]} with {_n0(v2)}.")
    return ans, [_ev(S, "dp", f"sum of {tot} by month, {year}", ", ".join(f"{k}:{int(v)}" for k, v in sorted(g.items())))]


def f_date_extreme(S, ment, ops, ql):
    # max/min date of the daily total; optional part share and hourly coverage
    d, tot = S["d"], S["total"]
    i = d[tot].idxmin() if ("min" in ops and "max" not in ops) else d[tot].idxmax()
    r = d.loc[i]
    x = r["_d"]
    ans = f"{_dl(x)}: {tot} = {_n0(r[tot])}."
    ev = [_ev(S, "dp", f"row {S['datec']}={x.isoformat()}", f"{tot}={int(r[tot])}")]
    for col in ment:
        if col in S["parts"]:
            ans += f" {col} = {_n0(r[col])}, share {r[col] / r[tot] * 100:.2f}%."
            ev[0] += f", {col}={int(r[col])}"
    if "hour" in ql:
        hs = sorted(int(v) for v in S["h"].loc[S["h"]["_d"] == x, S["hourc"]])
        miss = [k for k in S["hours"] if k not in hs]
        ans += f" Hourly rows: {len(hs)}; absent hour labels: {', '.join(map(str, miss)) or 'none'}."
        ans += " An absent row is a missing record, not proof the service was closed."
        ev.append(_ev(S, "hp", f"rows with {S['datec']}={x.isoformat()}", f"{len(hs)} rows"))
    if "share" in ops or "count" in ops:
        ans += " These are rental events, not unique people."
    return ans, ev


def f_peak_hour(S, fl, ops):
    h, hc, tot = S["h"], S["hourc"], S["total"]
    lo = "min" in ops and "max" not in ops
    out, ev = [], []
    for fv in sorted(h[fl].unique(), reverse=True):
        g = h.loc[h[fl] == fv].groupby(hc)[tot].agg(["mean", "size"])
        k = g["mean"].idxmin() if lo else g["mean"].idxmax()
        out.append(f"{fl}={int(fv)}: hour {int(k)}, mean {tot} {_f2(g.loc[k, 'mean'])} over {int(g.loc[k, 'size'])} recorded rows")
        ev.append(_ev(S, "hp", f"rows with {fl}={int(fv)}, grouped by {hc}", f"hour {int(k)} mean {g.loc[k, 'mean']:.4f}"))
    return "; ".join(out) + ".", ev


def f_group_mean(S, fl):
    d, tot = S["d"], S["total"]
    g = d.groupby(fl)[tot].agg(["mean", "size"])
    out = [f"{fl}={int(k)}: mean {tot} {_f2(r['mean'])} over {int(r['size'])} dates"
           for k, r in g.sort_index(ascending=False).iterrows()]
    return "; ".join(out) + ".", [_ev(S, "dp", f"one row per date, grouped by {fl}", "; ".join(out))]


def f_two_denoms(S, fl, hr):
    h, d, tot, hc = S["h"], S["d"], S["total"], S["hourc"]
    sub = h.loc[(h[fl] == 1) & (h[hc] == hr)]
    nd = int((d[fl] == 1).sum())
    s = float(sub[tot].sum())
    if not len(sub) or not nd:
        return None
    ans = (f"Hour {hr}, {fl}=1: sum {tot} = {_n0(s)}. Recorded rows: {len(sub)} -> mean {_f2(s / len(sub))}. "
           f"All {fl}=1 dates: {nd} -> mean {_f2(s / nd)}, counting the {nd - len(sub)} absent hours as zero.")
    ev = [_ev(S, "hp", f"rows with {fl}=1 and {hc}={hr}", f"n={len(sub)}, sum={int(s)}"),
          _ev(S, "dp", f"dates with {fl}=1", f"n={nd}")]
    return ans, ev


def f_missing(S):
    h, d, hset = S["h"], S["d"], S["hours"]
    per = h.groupby("_d")[S["hourc"]].nunique()
    alld = list(d["_d"])
    absent = {x: len(hset) - int(per.get(x, 0)) for x in alld}
    pairs = sum(absent.values())
    hit = [x for x, v in absent.items() if v]
    blanks = int(h.drop(columns=["_d"]).isna().sum().sum())
    ans = (f"{'No' if pairs else 'Yes'}. {pairs} date-hour pairs are absent across {len(hit)} of {len(alld)} dates "
           f"(full set {hset[0]}-{hset[-1]}); blank hourly cells: {blanks}.")
    kv = _walk_key(S["meta"], "missing")
    if kv:
        ans += f" Metadata {kv[0]} = {kv[1]} describes blank cells, not absent rows."
    ev = [_ev(S, "hp", f"distinct {S['hourc']} per {S['datec']}", f"{pairs} absent pairs, {len(hit)} dates"),
          _ev(S, "hp", "all cells", f"{blanks} blank")]
    if kv:
        ev.append(_ev(S, "mp", kv[0], str(kv[1])))
    return ans, ev


def f_reconcile(S):
    d, h, tot = S["d"], S["h"], S["total"]
    hsum = h.groupby("_d")[tot].sum()
    dser = d.set_index("_d")[tot]
    bad = int(((dser - hsum.reindex(dser.index).fillna(0)).abs() > 0).sum())
    ans = (f"Daily file total {tot}: {_n0(dser.sum())}; hourly file total: {_n0(h[tot].sum())}. "
           f"Dates where the daily value differs from the summed hours: {bad} of {len(dser)}.")
    ev = [_ev(S, "dp", f"sum of {tot}", _n0(dser.sum())),
          _ev(S, "hp", f"sum of {tot}, and per date", f"{_n0(h[tot].sum())}; {bad} dates differ")]
    return ans, ev


def f_period(S):
    d, h = S["d"], S["h"]
    a, b = min(d["_d"]), max(d["_d"])
    ans = (f"{a.isoformat()} to {b.isoformat()}: {_n0(len(d))} daily rows ({d['_d'].nunique()} dates), "
           f"{_n0(len(h))} hourly rows.")
    ev = [_ev(S, "dp", S["datec"], f"min {a}, max {b}, {len(d)} rows")]
    yc = S["ycode"]
    if yc:
        mp = d.groupby(yc)["_d"].agg(lambda s: sorted({x.year for x in s}))
        ans += f" {yc} codes: " + ", ".join(f"{int(k)} = {v[0]}" for k, v in mp.items()) + "."
        ev.append(_ev(S, "dp", f"{yc} vs {S['datec']}", "; ".join(f"{int(k)}->{v}" for k, v in mp.items())))
    return ans, ev


# ----------------------------------------------------------------------------- router
def _present(S, col, v):
    return bool((S["d"][col] == v).any() or (S["h"][col] == v).any())


def _route(S, q):
    ql = q.lower()
    ops = set(lib_ops.ops_of(q))
    ds = _dates(q)
    ment = _mentioned(q, S)
    norm = [col for col in ment if col in _norm_cols(S)]
    hits = [(col, v) for col, v, _ in _word_hits(q, S) if v is not None and col not in norm and _present(S, col, v)]
    yrs = sorted(set(_years(q)))
    big = [int(x.replace(",", "")) for x in re.findall(r"(\d{1,3}(?:,\d{3})+|\d{5,})", q)]
    hr = _hour(q)
    fl = next((col for col in ment if col in S["flags"]), None)
    trio = S["parts"] and S["total"] in ment and all(p in ment for p in S["parts"])

    if ds:
        if "per" in ops:
            r = f_weighted(S, ds, q)
            if r:
                return r
        if norm and "mean" in ops:
            return f_fill_mean(S, ds, norm[0], q)
        if "hour" in ql:
            return f_coverage(S, ds)
        if fl:
            return f_row_flags(S, ds, ment)
        return None
    if "nearest" in ops or "within" in ops:
        return f_scope_location(S, q)
    if trio:
        return f_sum_check(S)
    if "join" in ops:
        for col, v in hits:
            r = f_join(S, col, v)
            if r:
                return r
        return None
    if big and "record" in ql:
        return f_catalogue(S, big[0], ql)
    if norm and ("first" in ops or "last" in ops):
        return f_convert(S, norm[0], ql, ops)
    if hr is not None and fl and "mean" in ops:
        return f_two_denoms(S, fl, hr)
    cat = [(col, v) for col, v in hits if col != S["index"] and col not in S["flags"]]
    if cat and ("mean" in ops or "count" in ops):
        return f_filtered(S, cat[0][0], cat[0][1], ql)
    if cat and ops <= {"lookup"}:
        return f_definition(S, cat[0][0], cat[0][1])
    if yrs and ("change" in ops or "difference" in ops):
        pair = yrs[:2] if len(yrs) > 1 else [yrs[0] - 1, yrs[0]]
        return f_change(S, pair[0], pair[1])
    if "max" in ops or "min" in ops:
        if len(yrs) == 1 and "month" in ql:
            return f_month_extreme(S, yrs[0], ops)
        if "hour" in ql and fl and "mean" in ops:
            return f_peak_hour(S, fl, ops)
        if "daily" in ql or "date" in ql or "day" in ql:
            return f_date_extreme(S, ment, ops, ql)
        return None
    if fl and "mean" in ops:
        return f_group_mean(S, fl)
    if "missing" in ql and "hour" in ql:
        return f_missing(S)
    if "total" in ops and "daily" in ql and "hourly" in ql:
        return f_reconcile(S)
    if "period" in ql:
        return f_period(S)
    return None


# ----------------------------------------------------------------------------- fresh-data ops (header-agnostic)
_DE_MONTHS = {"januar": 1, "februar": 2, "maerz": 3, "märz": 3, "april": 4, "mai": 5, "juni": 6, "juli": 7,
              "august": 8, "september": 9, "oktober": 10, "november": 11, "dezember": 12}
# English question word-piece -> extra header pieces in other languages
_XLAT = {"work": ("arbeit", "werk"), "holiday": ("feiertag", "ferien"), "weekend": ("wochenend",)}
_BUSY = r"\bbusiest\b|\bpeak\b"
_QUIET = r"\bquietest\b|\bslowest\b"
_CMP = [(r"\bat\s+least\b|\bor\s+more\b", ">="), (r"\bat\s+most\b|\bor\s+fewer\b|\bor\s+less\b", "<="),
        (r"\bexceed\w*\b|\bmore\s+than\b|\babove\b|\bgreater\s+than\b|\bover\b|\bhigher\s+than\b", ">"),
        (r"\bless\s+than\b|\bfewer\s+than\b|\bbelow\b|\bunder\b|\blower\s+than\b", "<")]


_MEANISH = r"averag\w*|\btypical\w*"  # inflected/loose forms of the mean op that lib_ops misses


def _xops(q):
    ops = set(lib_ops.ops_of(q))
    if re.search(_MEANISH, q, re.I):
        ops.add("mean")
    if re.search(_BUSY, q, re.I):
        ops.add("max")
    if re.search(_QUIET, q, re.I):
        ops.add("min")
    return ops


def _month_year(q):
    for m in re.finditer(r"\b([A-Za-zäÄ]+)\s+(\d{4})\b", q):
        w = lib_schema.fold(m.group(1))
        mo = _MONTHS.get(w) or _DE_MONTHS.get(w)
        if mo and not re.search(r"\d\s*" + re.escape(m.group(1)), q):
            return int(m.group(2)), mo
    return None


def _part_named(q, S):
    # question names a user-group part (by header, metadata description or translated piece) that _mentioned could not pin
    qt = [lib_schema.fold(t) for t in re.findall(r"[A-Za-zÀ-ÿ]+", q)]
    for col in S["parts"]:
        txt = col + " " + str((S["mvars"].get(col) or {}).get("description", ""))
        hs = lib_schema.fold(re.sub(r"[^A-Za-zÀ-ÿ]+", "", txt))
        for t in qt:
            if len(t) >= 5 and (t[:5] in hs or any(x in hs for k, v in _XLAT.items() if t.startswith(k) for x in v)):
                return True
    return False


def _flag_of(q, S):
    # flag column named by the question (header, metadata description or translated piece); None when 0 or 2+
    qt = [lib_schema.fold(t) for t in re.findall(r"[A-Za-zÀ-ÿ]+", q)]
    got = []
    for col in S["flags"]:
        txt = col + " " + str((S["mvars"].get(col) or {}).get("description", ""))
        hs = lib_schema.fold(re.sub(r"[^A-Za-zÀ-ÿ]+", "", txt))
        for t in qt:
            if len(t) < 4:
                continue
            pieces = [t[:4]] + [x for k, v in _XLAT.items() if t.startswith(k) for x in v]
            if any(x in hs for x in pieces[1:]) or (t[:5] in hs and len(t) >= 5):
                got.append(col)
                break
    return got[0] if len(set(got)) == 1 else None


def _neg_before(q, word_rx):
    return bool(re.search(r"\b(?:non|not|no|without)[\s-]+(?:a\s+)?" + word_rx, q, re.I))


def g_month_total(S, ym):
    d, tot = S["d"], S["total"]
    y, mo = ym
    sub = d[[x.year == y and x.month == mo for x in d["_d"]]]
    if sub.empty:
        return None
    s = sub[tot].sum()
    ans = f"{calendar.month_name[mo]} {y}: {_n0(s)} ({tot} summed over {sub['_d'].nunique()} dates)."
    return ans, [_ev(S, "dp", f"rows with {S['datec']} in {y}-{mo:02d}", f"sum {tot}={int(s)}")]


def g_hour_extreme(S, ops):
    h, hc, tot = S["h"], S["hourc"], S["total"]
    g = h.groupby(hc)[tot].mean()
    k = g.idxmin() if ("min" in ops and "max" not in ops) else g.idxmax()
    ans = f"Hour {int(k)}: mean {tot} {_f2(g.loc[k])} per recorded hourly row."
    return ans, [_ev(S, "hp", f"all rows grouped by {hc}", f"hour {int(k)} mean {g.loc[k]:.4f}")]


def g_days_threshold(S, q):
    d = S["d"]
    nums = [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.-])(\d[\d,]*(?:\.\d+)?)(?![\w-])", q)]
    nums = [x for x in nums if not (1800 < x < 2200 and x == int(x))]
    op = next((o for rx, o in _CMP if re.search(rx, q, re.I)), None)
    if len(nums) != 1 or not op:
        return None
    col = S["total"]
    ment = [c for c in _mentioned(q, S) if c in S["parts"]]
    if len(ment) == 1:
        col = ment[0]
    elif _part_named(q, S):
        return None
    x = nums[0]
    v = d[col]
    m = {">": v > x, ">=": v >= x, "<": v < x, "<=": v <= x}[op]
    n = int(m.sum())
    ans = f"{n} days have {col} {op} {_n0(x) if x == int(x) else x} (out of {len(d)} daily rows)."
    return ans, [_ev(S, "dp", f"rows with {col} {op} {x:g}", f"n={n}")]


def g_flag_mean(S, fl, q):
    d, tot = S["d"], S["total"]
    pieces = r"work\w*|holiday\w*|weekend\w*"
    k = 0 if _neg_before(q, pieces) else 1
    sub = d.loc[d[fl] == k]
    if sub.empty:
        return None
    ans = f"{fl}={k}: mean daily {tot} {_f2(sub[tot].mean())} over {len(sub)} dates."
    return ans, [_ev(S, "dp", f"rows with {fl}={k}", f"n={len(sub)}, sum {tot}={int(sub[tot].sum())}")]


def _fresh_pre(S, q):
    # asks that the classic router would misroute: target is an hour, or a count of days past a threshold
    ops = _xops(q)
    if _dates(q):
        return None
    hour_target = re.search(r"\bhour\b", q, re.I) and re.search(r"\b(?:which|what)\b", q, re.I)
    if hour_target and ({"max", "min"} & ops) and "mean" in ops:
        if not _flag_of(q, S) and _hour(q) is None:
            return g_hour_extreme(S, ops)
    if "count" in ops and re.search(r"\bdays\b", q, re.I) and "threshold" in ops:
        return g_days_threshold(S, q)
    return None


def _fresh_post(S, q):
    # fallback after the classic router declined
    ops = _xops(q)
    if _dates(q):
        return None
    ym = _month_year(q)
    if ym and ({"total", "count"} & ops) and not ({"max", "min", "mean"} & ops):
        return g_month_total(S, ym)
    fl = _flag_of(q, S)
    if fl and "mean" in ops and not ({"max", "min"} & ops):
        return g_flag_mean(S, fl, q)
    if ({"max", "min"} & ops) and re.search(r"\b(?:date|day)\b", q, re.I) and not re.search(r"\bhour", q, re.I):
        return f_date_extreme(S, [], ops, q.lower())
    return None


def answer(question, context=None, files=None):
    try:
        S = _load(files or [])
        if not S:
            return None
        q = str(question or "")
        r = _fresh_pre(S, q) or _route(S, q) or _fresh_post(S, q)
        if not r:
            return None
        ans, ev = r
        return {"answer": ans, "evidence": ev}
    except Exception:
        return None
