# Pack w5b: simulation table + variable-dictionary workbook (+ optional source note).
# 
# Reusable on any CSV of simulated records whose columns are described in a workbook (name, type, label, unit,
# description). Columns are bound at run time from headers, workbook rows and values; operations come from
# lib_ops (lookup/definition, distinct count, row and group counts, group means and differences, change between
# two lines, scaling a per-area rate by a stated size, sum reconstruction, threshold screen, extreme, header
# set difference, code consistency). Every number is computed from the files; anything else returns None.
# Line numbers count the header as line 1 unless the context says otherwise.
from __future__ import annotations

import difflib
import itertools
import pathlib
import re
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache

from packs import lib_ops

NUM = r"-?\d[\d,]*(?:\.\d+)?"
CMP = {"≥": ">=", ">=": ">=", "≤": "<=", "<=": "<=", ">": ">", "<": "<", "=": "=="}
_STOPW = {"the", "and", "for", "with", "from", "per", "use", "total", "level", "type", "file"}


# ---------------------------------------------------------------- loading
def _sid(p):
    return pathlib.Path(p).name.split("__")[0]


def _fname(p):
    n = pathlib.Path(p).name
    return n.split("__", 1)[1] if "__" in n else n


def _norm(s):
    return re.sub(r"\W+", "", str(s)).lower()


@lru_cache(maxsize=8)
def _head(p):
    try:
        import pandas as pd
        return tuple(pd.read_csv(p, nrows=0, encoding="utf-8-sig").columns)
    except Exception:
        return ()


@lru_cache(maxsize=8)
def _sheet(p):
    import openpyxl
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    return ws.title, [list(r) for r in ws.iter_rows(values_only=True)]


def _dict_pos(rows, heads):
    # index of the workbook column holding the CSV header names, and how many it covers
    hs = {_norm(h) for h in heads}
    best = (-1, 0)
    for j in range(min(4, max((len(r) for r in rows), default=0))):
        n = sum(1 for r in rows if len(r) > j and r[j] is not None and _norm(r[j]) in hs)
        if n > best[1]:
            best = (j, n)
    return best


def _pick(files):
    csvs = [pathlib.Path(f) for f in files if str(f).lower().endswith(".csv")]
    books = [pathlib.Path(f) for f in files if str(f).lower().endswith((".xlsx", ".xlsm"))]
    if len(csvs) != 1:
        return None
    for c in csvs:
        heads = _head(str(c))
        if len(heads) < 8:
            continue
        for b in books:
            try:
                _, rows = _sheet(str(b))
            except Exception:
                continue
            j, n = _dict_pos(rows, heads)
            has_unit = any(re.search(r"unit", str(x), re.I) for r in rows[:3] for x in r if x)
            if j >= 0 and n >= 0.7 * len(heads) and has_unit:
                notes = [pathlib.Path(f) for f in files if str(f).lower().endswith(".txt")]
                return c, b, (notes[0] if notes else None)
    return None


def match(files):
    try:
        return _pick(files) is not None or _rec_pick(tuple(files)) is not None
    except Exception:
        return False


class Data:
    pass


@lru_cache(maxsize=2)
def _data(key):
    import pandas as pd
    D = Data()
    D.csv, D.wb, D.note = _pick(list(key))
    D.df = pd.read_csv(D.csv, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    D.cols = list(D.df.columns)
    D.n = len(D.df)
    D.num, D.isnum = {}, {}
    for c in D.cols:
        s = pd.to_numeric(D.df[c].str.replace(",", ""), errors="coerce")
        D.num[c] = s
        D.isnum[c] = s.notna().mean() >= 0.9
    D.sheet, rows = _sheet(str(D.wb))
    j, _ = _dict_pos(rows, D.cols)
    bynorm = {_norm(c): c for c in D.cols}
    D.typ, D.label, D.unit, D.desc, D.mrow, D.mnames = {}, {}, {}, {}, {}, []
    for i, r in enumerate(rows, 1):
        r = list(r) + [None] * (j + 5 - len(r)) if len(r) < j + 5 else list(r)
        if r[j] is None or _norm(r[j]) not in bynorm:
            continue
        c = bynorm[_norm(r[j])]
        g = lambda k: str(r[j + k]).strip() if r[j + k] is not None else ""
        D.typ[c], D.label[c], D.unit[c], D.desc[c], D.mrow[c] = g(1), g(2), g(3), g(4), i
    D.mnames = [str(r[j]).strip() for r in rows[1:] if len(r) > j and r[j] is not None]
    D.note_text = D.note.read_text(encoding="utf-8", errors="replace") if D.note else ""
    return D


def _get(files):
    return _data(tuple(sorted(str(f) for f in files)))


# ---------------------------------------------------------------- formatting and evidence
def f2(x):
    return f"{Decimal(repr(float(x))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,}"


def ev_csv(D, where, what):
    return f"{_sid(D.csv)} | {_fname(D.csv)}, {where} | {what}"


def ev_wb(D, c, what=None):
    return (f"{_sid(D.wb)} | {_fname(D.wb)}, sheet {D.sheet} row {D.mrow.get(c, '?')} ({c}) | "
            + (what or f"unit '{D.unit.get(c, '')}'; {D.desc.get(c, '')[:160]}"))


def ev_note(D, what):
    return f"{_sid(D.note)} | {_fname(D.note)}, note text | {what}" if D.note else None


def _sent(D, stem):
    # first sentence of the source note or workbook text holding the stem
    texts = [D.note_text] + [D.desc.get(c, "") for c in D.cols]
    for t in texts:
        for s in re.split(r"(?<=[.!?])\s+", t):
            if re.search(stem, s, re.I):
                return s.strip()
    return ""


def _ev(*xs):
    return [x for x in xs if x]


# ---------------------------------------------------------------- binding columns from the question
def _words(s):
    return re.findall(r"[^\W\d_]{3,}", s.lower())


def _htokens(c):
    return [t for t in _words(c.replace("_", " ")) if t not in _STOPW]


def _hit(w, t):
    return w == t or (len(t) >= 5 and w[:5] == t[:5])


def _mentions(q, D, among=None):
    # columns named in q (header, label or initials), in order of appearance
    taken, found = [], []
    cands = []
    for c in (among or D.cols):
        for f in {c, c.replace("_", " "), D.label.get(c, "")}:
            if len(f) >= 3:
                cands.append((len(f), re.compile(r"(?<![A-Za-z0-9_])" + re.escape(f) + r"(?![A-Za-z0-9_])", re.I), c))
        parts = [p for p in re.split(r"[_\s]+", c) if p]
        if len(parts) >= 3:
            cands.append((3, re.compile(r"\b" + "".join(p[0] for p in parts).upper() + r"\b"), c))
    for _, rx, c in sorted(cands, key=lambda t: -t[0]):
        for m in rx.finditer(q):
            if all(m.end() <= a or m.start() >= b for a, b in taken):
                taken.append((m.start(), m.end()))
                found.append((m.start(), c))
    out = []
    for _, c in sorted(found):
        if c not in out:
            out.append(c)
    return out


def _by_tokens(q, D, among):
    # best column by shared header pieces weighted by rarity; None unless clearly best
    qw = _words(q)
    df = {}
    for c in D.cols:
        for t in set(_htokens(c)):
            df[t] = df.get(t, 0) + 1
    sc = {}
    for c in among:
        s = sum(1.0 / df[t] for t in set(_htokens(c)) if any(_hit(w, t) for w in qw))
        if s > 0:
            sc[c] = s
    top = sorted(sc.items(), key=lambda kv: -kv[1])
    if top and top[0][1] >= 0.5 and (len(top) == 1 or top[0][1] > top[1][1]):
        return top[0][0]
    return None


def _small_cats(D):
    return [c for c in D.cols if not D.isnum[c] and D.df[c].nunique() <= 12]


def _values_in(q, c, D):
    out = []
    for v in D.df[c].unique():
        m = re.search(r"(?<![A-Za-z0-9])" + re.escape(v) + r"(?![A-Za-z0-9])", q, re.I) if v else None
        if m:
            out.append((m.start(), v))
    return [v for _, v in sorted(out)]


def _near(body, m, c):
    w = body[max(0, m.start() - 30):m.end() + 30].lower()
    return any(t[:5] in w for t in _htokens(c) if len(t) >= 4)


def _conds(body, D, skip=()):
    # filters stated in a text: 'Name <= 3.5' comparisons and categorical values next to their column's words
    out = []
    for c in D.cols:
        if D.isnum[c]:
            m = re.search(re.escape(c) + r"\s*(≥|>=|≤|<=|>|<|=)\s*(" + NUM + ")", body)
            if m:
                out.append((c, CMP[m.group(1)], float(m.group(2).replace(",", ""))))
    for c in _small_cats(D):
        if c in skip:
            continue
        for v in sorted(D.df[c].unique(), key=len, reverse=True):
            m = re.search(r"(?<![A-Za-z0-9])" + re.escape(v) + r"(?![A-Za-z0-9])", body, re.I) if v else None
            if m and (len(v) >= 5 or _near(body, m, c)):
                out.append((c, "==", v))
                break
    return out


def _ctx_conds(q, ctx, D):
    # conditions of a context section ('<Heading>: ...') whose heading word the question uses
    for m in re.finditer(r"(\w+):\s*(.*?)(?:\.\s|\.?$)", ctx or "", re.S):
        cs = _conds(m.group(2), D)
        if cs and m.group(1).lower() in q.lower():
            return cs
    return []


def _mask(D, conds):
    ok = D.df[D.cols[0]].notna()
    for c, op, v in conds:
        if op == "==":
            k = D.df[c].str.lower() == str(v).lower()
        else:
            s = D.num[c]
            k = {">=": s >= v, "<=": s <= v, ">": s > v, "<": s < v}[op]
        ok = ok & k
    return ok


def _cond_txt(conds):
    return ", ".join(f"{c} {op} {v}" if op != "==" else f"{c} = {v}" for c, op, v in conds)


def _hdr_line(ctx, D):
    m = re.search(r"line\s*(\d+)\s+is\s+the\s+header", ctx or "", re.I) or re.search(r"header as line\s*(\d+)", D.note_text, re.I)
    return int(m.group(1)) if m else 1


def _rows_of(q, ctx, D, ops):
    # data indexes named by 'line N' references or 'first record'
    h = _hdr_line(ctx, D)
    ls = []
    for m in re.finditer(r"\blines?\s*(\d+)(?:\s*(?:,|and|&|to|or)\s*(?:line\s*)?(\d+))?", q, re.I):
        ls += [int(g) for g in m.groups() if g]
    idx = [l - h - 1 for l in ls if 0 <= l - h - 1 < D.n]
    if not idx and "first" in ops:
        idx = [0]
    return idx, h


def _numeric_vars(q, D):
    vs = [c for c in _mentions(q, D) if D.isnum[c]]
    if not vs:
        c = _by_tokens(q, D, [c for c in D.cols if D.isnum[c]])
        vs = [c] if c else []
    return vs


def _group_col(q, D, skip=()):
    cats = [c for c in _small_cats(D) if c not in skip]
    named = [c for c in _mentions(q, D, cats)]
    if named:
        return named[0]
    for c in cats:
        if len(_values_in(q, c, D)) >= 2:
            return c
    return _by_tokens(q, D, cats)


# ---------------------------------------------------------------- operation families
def h_header_diff(q, ctx, D, idents):
    low = {c.lower(): c for c in D.cols}
    lines, ev = [], []
    for w in idents:
        near = difflib.get_close_matches(w.lower(), list(low), n=3, cutoff=0.5)
        wt = set(_words(w.replace("_", " ")))
        share = [c for c in D.cols if wt & set(_words(c.replace("_", " ")))]
        cand = [low[n] for n in near] + [c for c in share if c not in [low[n] for n in near]]
        listed = w.lower() in {x.lower() for x in D.mnames}
        lines.append(f"'{w}' is not a header of the CSV" + ("" if not listed else " but the workbook lists it")
                     + (" and the workbook does not list it either" if not listed else "")
                     + (f"; nearest CSV headers: {', '.join(cand[:4])}" if cand else ""))
    only_wb = [x for x in D.mnames if x.lower() not in low]
    only_csv = [c for c in D.cols if _norm(c) not in {_norm(x) for x in D.mnames}]
    tail = (f" Workbook names missing from the CSV: {', '.join(only_wb) or 'none'}; "
            f"CSV headers missing from the workbook: {', '.join(only_csv) or 'none'}.")
    return "; ".join(lines) + "." + tail, _ev(ev_csv(D, "header line", ", ".join(D.cols[:6]) + ", ..."),
                                               f"{_sid(D.wb)} | {_fname(D.wb)}, sheet {D.sheet} | variable names")


def h_definition(q, ctx, D, vs):
    c = vs[0]
    u = D.unit.get(c, "")
    dsc = D.desc.get(c, "").split(": ", 1)[-1]
    a = f"The workbook gives {c} the unit '{u}' (type {D.typ.get(c, '?')}) and describes it as \"{dsc}\""
    if D.isnum[c]:
        s = D.num[c].dropna()
        a += f"; the CSV values run from {f2(s.min())} to {f2(s.max())}"
    claimed = re.findall(r"\b([kMG]?(?:Wh?|J|m²))\b", q)
    if claimed:
        toks = set(re.findall(r"[A-Za-z²]+", u))
        ok = all(x in toks for x in claimed)
        a += (f". The label {'/'.join(claimed)} " + ("is supported" if ok else "is not supported") +
              f" by that unit text; use the workbook unit '{u}'")
    elif re.search(r"m²|m2|per\s*m", u):
        a += ". The unit is per area"
    return a + ".", _ev(ev_wb(D, c))


def h_distinct(q, ctx, D, vs):
    c = vs[0]
    nu = D.df[c].nunique()
    uniq = nu == D.n
    a = (f"{c} has {nu:,} distinct values across {D.n:,} data rows, so it "
         f"{'is' if uniq else 'is not'} a unique key; the workbook unit is '{D.unit.get(c, '')}' "
         f"({D.desc.get(c, '').split(': ', 1)[-1]}), a measured attribute rather than an identifier"
         if not uniq or D.isnum[c] else f"{c} has {nu:,} distinct values across {D.n:,} data rows.")
    return a, _ev(ev_csv(D, f"column {c}", f"{nu:,} distinct values in {D.n:,} rows"), ev_wb(D, c))


def h_counts(q, ctx, D, ops):
    cond = _ctx_conds(q, ctx, D)
    gc = _group_col(q, D)
    ev = []
    if gc and not cond:
        vals = _values_in(q, gc, D) or sorted(D.df[gc].unique())
        vc = D.df[gc].value_counts()
        parts = [f"{v}: {int(vc.get(v, 0)):,} rows ({f2(100 * vc.get(v, 0) / D.n)}%)" for v in vals]
        a = f"Row counts by {gc}: " + "; ".join(parts) + f"; {D.n:,} data rows in total"
        s = _sent(D, r"simulat|scenario|future|projected")
        if s:
            a += f". Source text: \"{s}\" So these are labels of simulation cases, not recorded readings"
        return a + ".", _ev(ev_csv(D, f"column {gc}", "; ".join(parts)), ev_note(D, s))
    if cond:
        n = int(_mask(D, cond).sum())
        a = (f"{n:,} rows meet the filter ({_cond_txt(cond)}) out of {D.n:,}; each row is one simulated record " +
             f"configuration, so this counts configurations rather than distinct real buildings")
        return a + ".", _ev(ev_csv(D, "all data rows", f"filter {_cond_txt(cond)} keeps {n:,}"))
    h = _hdr_line(ctx, D)
    a = f"The CSV has {D.n:,} data rows (line {h} is the header, so {D.n + h:,} lines in all)"
    cm = re.search(r"(a|one|\d[\d,.]*)\s*(thousand|million|billion)\b", q, re.I)
    if cm:
        k = 1.0 if cm.group(1).lower() in ("a", "one") else float(cm.group(1).replace(",", ""))
        lim = k * {"thousand": 1e3, "million": 1e6, "billion": 1e9}[cm.group(2).lower()]
        a += f", which is {'fewer' if D.n < lim else 'more'} than the {lim:,.0f} quoted in the question"
    s = _sent(D, r"simulat")
    if s:
        a += f". The source text says: \"{s}\" so describe the rows as simulated records, not surveyed units"
    return a + ".", _ev(ev_csv(D, "all data rows", f"{D.n:,} data rows"), ev_note(D, s))


def h_groupmean(q, ctx, D, vs, ops):
    y = vs[0]
    gc = _group_col(q, D, skip=(y,))
    if not gc:
        return None
    cond = _conds(q, D, skip=(gc,))
    cond = [x for x in cond if x[0] != y]
    msk = _mask(D, cond)
    sub = D.df[msk]
    yv = D.num[y][msk]
    vals = _values_in(q, gc, D) or sorted(D.df[gc].unique())
    means = {v: yv[sub[gc] == v].mean() for v in vals}
    cnt = {v: int((sub[gc] == v).sum()) for v in vals}
    overall = yv.mean()
    unw = sum(means.values()) / len(means)
    a = (f"Mean {y}" + (f" ({_cond_txt(cond)})" if cond else "") + " by " + gc + ": " +
         "; ".join(f"{v} = {f2(m)} ({cnt[v]:,} rows)" for v, m in means.items()) +
         f". The mean over all {len(sub):,} rows is {f2(overall)}, while the equal-weight mean of the group means is {f2(unw)}")
    if len(vals) >= 2:
        d = means[vals[1]] - means[vals[0]]
        a += f". Difference {vals[1]} minus {vals[0]}: {f2(d)}"
    a += (". These are simulated configurations compared as they stand; " +
          "the groups also differ in other inputs, " +
          "so the gap does not isolate one cause")
    return a + ".", _ev(ev_csv(D, f"columns {gc}, {y}", f"group means of {len(sub):,} rows"), ev_wb(D, y))


def h_change(q, ctx, D, vs, idx, h, ops):
    y = vs[0]
    a_i, b_i = idx[0], idx[1]
    va, vb = float(D.num[y][a_i]), float(D.num[y][b_i])
    la, lb = a_i + h + 1, b_i + h + 1
    ch = vb - va
    pct = ch / va * 100 if va else float("nan")
    diff = [c for c in D.cols if c != y and D.df[c][a_i] != D.df[c][b_i]
            and not (D.isnum[c] and D.num[c][a_i] == D.num[c][b_i])]
    a = (f"{y} is {f2(va)} on line {la} and {f2(vb)} on line {lb}: change from line {la} to line {lb} is "
         f"{f2(ch)} ({f2(pct)}%). The two rows differ in {len(diff)} columns ({', '.join(diff[:8])}"
         f"{', ...' if len(diff) > 8 else ''})")
    if len(diff) > 1:
        a += ", so the change cannot be credited to a single input"
    else:
        a += ", so only that input differs, " + "although a simulated outcome is still not proof of cause"
    return a + ".", _ev(ev_csv(D, f"lines {la} and {lb}, column {y}", f"{f2(va)} and {f2(vb)}"), ev_wb(D, y))


def _size(q):
    m = re.search(r"(" + NUM + r")\s*(?:m²|m2|sq\.?\s*m|square\s*met)", q, re.I)
    hrs = re.search(r"(" + NUM + r")\s*hours?\b", q, re.I)
    dys = re.search(r"(" + NUM + r")\s*days?\b", q, re.I)
    g = lambda x: float(x.group(1).replace(",", "")) if x else None
    return g(m), g(hrs), g(dys)


def h_scale(q, ctx, D, vs, idx, h, ops, size):
    y = vs[0]
    area, hrs, dys = size
    u = D.unit.get(y, "")
    idx = idx or [0]
    outs, vals = [], []
    for i in idx:
        v = float(D.num[y][i])
        line = i + h + 1
        t = f"line {line}: {y} = {f2(v)} {u}"
        base = v
        if re.search(r"%", u) and area is not None:
            base = v / 100 * area
            t += f"; share of {f2(area)} m² = {f2(base)} m²"
        elif re.search(r"m²|m2|/m", u) and area is not None:
            base = v * area
            t += f"; over {f2(area)} m² = {f2(base)} {u.split('/')[0]}"
            if hrs is not None and re.search(r"\bW\b|W/", u):
                t += f"; over {f2(hrs)} hours = {f2(base * hrs / 1000)} kWh"
            if re.search(r"day", u):
                t += f" per day"
                if dys is not None:
                    t += f"; over {f2(dys)} days = {f2(base * dys)} {u.split('/')[0]}"
        outs.append(t)
        vals.append(base)
    a = "; ".join(outs)
    if len(vals) >= 2:
        a += f". Change from the first to the second line: {f2(vals[1] - vals[0])}"
    return a + ".", _ev(ev_csv(D, f"column {y}", "; ".join(outs)[:200]), ev_wb(D, y))


def _signs(q, names):
    out = {}
    for m in re.finditer(r"(minus|less|subtract\w*|[-−])?\s*(?:the\s+)?(" + "|".join(map(re.escape, names)) + ")", q, re.I):
        out[m.group(2)] = -1 if m.group(1) else 1
    return out


def h_sum(q, ctx, D, vs, idx, h):
    sg = _signs(q, vs)
    if idx:
        i = idx[0]
        vals = {c: float(D.num[c][i]) for c in vs}
        ref = max(vs, key=lambda c: abs(vals[c]))
        ops_ = [c for c in vs if c != ref]
        tot = sum(sg.get(c, 1) * vals[c] for c in ops_)
        gap = vals[ref] - tot
        a = (f"On line {i + h + 1}, " + " ".join(f"{'-' if sg.get(c, 1) < 0 else '+'} {c} ({f2(vals[c])})" for c in ops_).lstrip("+ ")
             + f" = {f2(tot)}; the reported {ref} is {f2(vals[ref])}, so the gap is {f2(gap)}. ")
        a += "The workbook definitions do not say " + "the gap belongs to any single component."
        return a, _ev(ev_csv(D, f"line {i + h + 1}", ", ".join(f"{c}={f2(vals[c])}" for c in vs)), *[ev_wb(D, c) for c in vs[:3]])
    ref = max(vs, key=lambda c: D.num[c].mean())
    ops_ = [c for c in vs if c != ref]
    tot = sum(D.num[c] for c in ops_)
    good = int(((tot - D.num[ref]).abs() <= 0.01 + 1e-4 * D.num[ref].abs()).sum())
    a = (f"Adding {', '.join(ops_)} reproduces {ref} on {good:,} of {D.n:,} rows, so adding all {len(vs)} "
         f"columns would " + ("double count" if good else "not match the totals") +
         f" the part already inside {ref}. Workbook: " + " | ".join(f"{c}: {D.desc.get(c, '').split(': ', 1)[-1][:90]}" for c in vs))
    return a + ".", _ev(ev_csv(D, "all data rows", f"{good:,} of {D.n:,} rows reproduce {ref}"), *[ev_wb(D, c) for c in vs[:3]])


def h_threshold(q, ctx, D, vs, nums):
    y = vs[0]
    cond = _ctx_conds(q, ctx, D)
    msk = _mask(D, cond)
    s = D.num[y][msk].dropna()
    n = len(s)
    lo, hi = (min(nums), max(nums)) if len(nums) >= 2 else (nums[0], nums[0])
    bel, ab = int((s < lo).sum()), int((s > hi).sum())
    if len(nums) >= 2:
        a = (f"{y} in the CSV runs from {f2(s.min())} to {f2(s.max())} over {n:,} rows; against the range {f2(lo)} to "
             f"{f2(hi)}, {bel:,} rows fall below and {ab:,} above, {n - bel - ab:,} inside")
    else:
        a = (f"Of {n:,} rows" + (f" ({_cond_txt(cond)})" if cond else "") + f", {ab:,} have {y} above {f2(lo)}, "
             f"{bel:,} below it and {int((s == lo).sum()):,} equal it; an upper bound there would exclude {ab:,} and keep {n - ab:,}, "
             f"which changes the data and is not a formatting change")
    return a + ".", _ev(ev_csv(D, f"column {y}", f"min {f2(s.min())}, max {f2(s.max())}, {n:,} rows"), ev_wb(D, y))


def h_extreme(q, ctx, D, vs, ops, h):
    y = vs[0]
    cond = _ctx_conds(q, ctx, D)
    msk = _mask(D, cond)
    sub = D.num[y][msk].dropna()
    top = "max" in ops and "min" not in ops
    order = sorted(sub.index, key=lambda i: (-sub[i] if top else sub[i], i))
    i = order[0]
    a = (f"The {'highest' if top else 'lowest'} {y}" + (f" among the {len(sub):,} rows meeting ({_cond_txt(cond)})" if cond else
         f" among all {len(sub):,} rows") + f" is {f2(sub[i])} on CSV line {i + h + 1} (ties go to the earlier line)")
    return a + ".", _ev(ev_csv(D, f"line {i + h + 1}, column {y}", f"{f2(sub[i])}"), ev_wb(D, y))


def _legend(D, code_c, lab_c):
    # code -> label pairs written in the loaded note or workbook text, e.g. "A = Label" or "Label (A)"
    texts = [D.note_text] + [D.desc.get(c, "") for c in D.cols]
    codes = [c for c in D.df[code_c].unique() if c.strip()]
    labs = sorted((v for v in D.df[lab_c].unique() if v.strip()), key=len, reverse=True)
    out, src = {}, {}
    for t in texts:
        for c in codes:
            if c in out:
                continue
            for v in labs:
                m = (re.search(rf"(?<![\w-]){re.escape(c)}\s*(?:=|:|-|–|—|means|is)\s*{re.escape(v)}\b", t, re.I)
                     or re.search(rf"\b{re.escape(v)}\s*\(\s*{re.escape(c)}\s*\)", t, re.I))
                if m:
                    out[c], src[c] = v, m.group(0)
                    break
    return out, src


def h_codes(q, ctx, D, cats):
    a_c, b_c = cats[0], cats[1]
    ln = lambda c: D.df[c].str.len().mean()
    code_c, lab_c = (a_c, b_c) if ln(a_c) <= ln(b_c) else (b_c, a_c)
    leg, src = _legend(D, code_c, lab_c)
    if not leg:
        return None
    cd, lb = D.df[code_c], D.df[lab_c]
    known = cd.isin(list(leg))
    bad = int((known & (cd.map(leg).fillna("").str.lower() != lb.str.lower())).sum())
    unk = int((~known).sum())
    quote = "; ".join(f"\"{src[c]}\"" for c in list(leg)[:4])
    a = (f"Using the legend in the source text ({quote}), {bad:,} of {int(known.sum()):,} rows with a listed {code_c} "
         f"carry a {lab_c} that differs from the legend label ({f2(100 * bad / max(int(known.sum()), 1))}%)"
         + (f"; {unk:,} rows have a {code_c} the legend does not list" if unk else ""))
    return a + ".", _ev(ev_csv(D, f"columns {code_c}, {lab_c}", f"{bad:,} mismatches"), ev_note(D, quote[:200]))


def h_rank_round(q, ctx, D, vs, h):
    y = vs[0]
    m = re.search(r"(\d+)\s+(?:shortlist|record|row|config)", q) or re.search(r"(\d+)(?:st|nd|rd|th)\b", q)
    k = int(m.group(1))
    cond = _ctx_conds(q, ctx, D)
    s = D.num[y][_mask(D, cond)].dropna()
    desc = bool(re.search(r"highest|largest|top|most", q, re.I))
    full = sorted(s.index, key=lambda i: (-s[i] if desc else s[i], i))
    rnd = sorted(s.index, key=lambda i: (-float(Decimal(repr(float(s[i]))).quantize(Decimal("0.01"), ROUND_HALF_UP)) if desc
                                         else float(Decimal(repr(float(s[i]))).quantize(Decimal("0.01"), ROUND_HALF_UP)), i))
    a_i, b_i = full[k - 1], rnd[k - 1]
    la, lb = a_i + h + 1, b_i + h + 1
    same = a_i == b_i
    a = (f"Ordering {'highest' if desc else 'lowest'} {y} first, the {k}th record at full precision is CSV line {la} ({s[a_i]:.6f}); " +
         f"with {y} rounded to two decimals and ties broken by CSV line it is line {lb} ({s[b_i]:.6f}, rounded {f2(s[b_i])}). ")
    a += ("The same record is selected." if same else
          f"The selection differs: lines {la} and {lb} are the two competing records, because rounding makes their " +
          f"values tie or reorders them and the line tie-break then decides.")
    return a, _ev(ev_csv(D, f"lines {la} and {lb}, column {y}", f"{s[a_i]:.6f} and {s[b_i]:.6f}"), ev_wb(D, y))


# ---------------------------------------------------------------- router
def _route(q, ctx, D):
    ops = [o for o in lib_ops.ops_of(q) if o != "lookup"]
    ids = [w for w in dict.fromkeys(re.findall(r"\b[A-Za-z]+(?:_[A-Za-z0-9\-]+)+\b", q))
           if _norm(w) not in {_norm(c) for c in D.cols}]
    if ids:
        return lambda: h_header_diff(q, ctx, D, ids)
    named = _mentions(q, D)
    nv = [c for c in named if D.isnum[c]]
    cats = [c for c in named if not D.isnum[c]]
    idx, h = _rows_of(q, ctx, D, ops)
    size = _size(q)
    vs = _numeric_vars(q, D)
    if vs and not idx and re.search(r"\d+(?:st|nd|rd|th)", q):
        return lambda: h_rank_round(q, ctx, D, vs, h)
    if vs and any(x is not None for x in size) and (idx or "first" in ops):
        return lambda: h_scale(q, ctx, D, vs, idx, h, ops, size)
    if len(cats) >= 2 and "count" in ops:
        return lambda: h_codes(q, ctx, D, cats)
    if len(nv) >= 2 and ("total" in ops or idx or "per" not in ops):
        return lambda: h_sum(q, ctx, D, nv, idx, h)
    if len(nv) == 1 and "count" in ops and len(idx) == 0:
        rest = re.sub(r"version\s*\d+", " ", q)
        for c in _small_cats(D):
            for v in _values_in(rest, c, D):
                rest = re.sub(re.escape(v), " ", rest, flags=re.I)
        nums = [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.])" + NUM + r"(?![\w])", rest)]
        if nums:
            return lambda: h_threshold(q, ctx, D, nv, nums)
        return lambda: h_distinct(q, ctx, D, nv)
    if vs and len(idx) >= 2 and ("change" in ops or "difference" in ops):
        return lambda: h_change(q, ctx, D, vs, idx, h, ops)
    if vs and ("max" in ops or "min" in ops) and not idx:
        return lambda: h_extreme(q, ctx, D, vs, ops, h)
    if vs and any(o in ops for o in ("mean", "difference", "share")):
        return lambda: h_groupmean(q, ctx, D, vs, ops)
    if named and "count" not in ops:
        return lambda: h_definition(q, ctx, D, named)
    if "count" in ops and not named:
        return lambda: h_counts(q, ctx, D, ops)
    return None


# ---------------------------------------------------------------- record-table mode (one CSV, no dictionary)
# header word-pieces per role (EN/DE); checked in this order so the most specific role wins
_ROLES = [("intensity", r"intensit|eui|kwh_?(?:per_?)?m2|per_?m2|pro_?m2"),
          ("heat", r"heat|heiz|waerme"),
          ("elec", r"electric|elektr|strom|power"),
          ("weather", r"weather|wetter|climate|klima"),
          ("rating", r"rating|klasse|band$|grade|label"),
          ("kind", r"type$|typ$|typ_|type_|categor|kategor|nutzung"),
          ("area", r"area|flaech|floor|m2$|sqft|sq_?m"),
          ("ident", r"(?:^|_)id$|^id_|_id_|(?:^|_)ref$|^ref_|(?:^|_)code$|kennung|nummer|(?:^|_)nr$")]
# question word-pieces per quantity role
_QROLE = [("intensity", r"intensit|\beui\b|per\s+(?:square\s+met(?:re|er)|m2|m²|sq)|energy[-\s]intensive"),
          ("heat", r"\bheat|\bheiz"),
          ("elec", r"electric|\bstrom"),
          ("area", r"\barea\b|floor\s*space|\bsize\b")]


def _rk(h):
    return re.sub(r"[^a-z0-9]+", "_", _fold(h)).strip("_")


def _fold(s):
    s = str(s).replace("ß", "ss")
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "ae"), ("Ö", "oe"), ("Ü", "ue")):
        s = s.replace(a, b)
    return s.lower()


def _roles(heads):
    out = {}
    for h in heads:
        k = _rk(h)
        for role, rx in _ROLES:
            if re.search(rx, k):
                out.setdefault(role, []).append(h)
                break
    return out


@lru_cache(maxsize=8)
def _rec_pick(files):
    csvs = [pathlib.Path(f) for f in files if str(f).lower().endswith(".csv")]
    other = [f for f in files if str(f).lower().endswith((".xlsx", ".xlsm", ".xls", ".json", ".geojson"))]
    if len(csvs) != 1 or other:
        return None
    heads = _head(str(csvs[0]))
    r = _roles(heads)
    qty = [x for x in ("intensity", "heat", "elec") if len(r.get(x, ())) == 1]
    if len(r.get("ident", ())) == 1 and len(r.get("area", ())) == 1 and len(qty) >= 2:
        return csvs[0]
    return None


@lru_cache(maxsize=2)
def _rec_data(path):
    import pandas as pd
    df = pd.read_csv(path, encoding="utf-8-sig")
    R = Data()
    R.p, R.df = pathlib.Path(path), df
    R.roles = {k: v[0] for k, v in _roles(tuple(df.columns)).items() if len(v) == 1}
    idc = R.roles.get("ident")
    if not idc or df[idc].isna().any() or df[idc].nunique() != len(df):
        return None
    R.num = {c: pd.to_numeric(df[c], errors="coerce") for c in df.columns}
    R.cats = [c for c in df.columns if R.num[c].notna().mean() < 0.5 and c != idc]
    return R


def _rec_conds(q, R):
    # (column, value) for every category cell value named verbatim in the question
    out, ql = [], q.lower()
    for c in R.cats:
        vals = sorted({str(v) for v in R.df[c].dropna()}, key=len, reverse=True)
        hit = [v for v in vals if len(v) >= 3 and re.search(r"(?<![\w.])" + re.escape(v.lower()) + r"(?![\w])", ql)]
        if len(hit) == 1:
            out.append((c, hit[0]))
        elif len(hit) > 1:
            return None
    return out


def _rec_qty(q, R):
    got = [role for role, rx in _QROLE if re.search(rx, q, re.I)]
    if "intensity" in got:
        got = ["intensity"]
    if len(got) != 1 or got[0] not in R.roles:
        return None
    return R.roles[got[0]]


_SUMISH = r"\badd\w*\s+up\b|\bsummed\b"  # verb forms of the total op that lib_ops misses


def _rec_answer(q, path):
    R = _rec_data(str(path))
    if R is None:
        return None
    ops = set(lib_ops.ops_of(q))
    if re.search(_SUMISH, q, re.I):
        ops.add("total")
    conds = _rec_conds(q, R)
    if conds is None:
        return None
    m = None
    for c, v in conds:
        mm = R.df[c].astype(str) == v
        m = mm if m is None else (m & mm)
    sub = R.df if m is None else R.df[m]
    where = ", ".join(f"{c}={v}" for c, v in conds) or "all rows"
    src = R.p.name.split("__")[-1]
    ev = lambda what: [f"{_sid(R.p)} | {src}, rows where {where} | {what}"]
    col = _rec_qty(q, R)
    if sub.empty:
        return None
    if col and "mean" in ops and not ({"max", "min", "total"} & ops):
        x = R.num[col][sub.index]
        if x.isna().any():
            return None
        return f"Mean {col} = {f2(x.mean())} over {len(sub)} rows ({where}).", ev(f"mean {col} over n={len(sub)}")
    if col and ({"max", "min"} & ops) and not ({"max", "min"} <= ops) and "mean" not in ops:
        x = R.num[col][sub.index]
        if x.isna().any():
            return None
        i = x.idxmax() if "max" in ops else x.idxmin()
        word = "highest" if "max" in ops else "lowest"
        idv = R.df.loc[i, R.roles["ident"]]
        return (f"{idv}: {word} {col} = {f2(x.loc[i])} ({where}, {len(sub)} rows).",
                ev(f"{R.roles['ident']}={idv}, {col}={x.loc[i]}"))
    if col and "total" in ops and not ({"max", "min", "mean"} & ops):
        x = R.num[col][sub.index]
        if x.isna().any():
            return None
        return f"Sum of {col} = {f2(x.sum())} over {len(sub)} rows ({where}).", ev(f"sum {col} over n={len(sub)}")
    if "count" in ops and not col and not ({"max", "min", "mean"} & ops):
        return f"{len(sub)} rows ({where}).", ev(f"n={len(sub)}")
    return None


def answer(question, context, files):
    try:
        if _pick(tuple(files)) is None:
            rp = _rec_pick(tuple(files))
            res = _rec_answer(question or "", rp) if rp else None
            return {"answer": res[0], "evidence": res[1]} if res else None
        D = _get(files)
        fn = _route(question or "", context or "", D)
        res = fn() if fn else None
        if not res or not res[0]:
            return None
        return {"answer": res[0], "evidence": res[1]}
    except Exception:
        return None
