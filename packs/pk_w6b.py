"""Pack w6b: simulated-design table (feature and response variables named by the JSON catalogue).

Reads the workbook (physical rows/cells kept), the CSV twin and the JSON catalogue at run
time. Every parameter (feature codes, values, thresholds, worksheet rows, cells) is parsed
from the question text; every number is computed from the files.
"""
from __future__ import annotations

import csv
import json
import pathlib
import re
from functools import lru_cache

from packs import lib_ops

FEATS, RESP, COLS = [], [], []   # filled from the catalogue's variable roles at run time
NUM = r"(-?\d+(?:\.\d+)?)"
_VRX = [None]


# ---------------------------------------------------------------- files
def _sid(p: pathlib.Path) -> str:
    return p.name.split("__", 1)[0]


def _orig(p: pathlib.Path) -> str:
    return p.name.split("__", 1)[-1]


def _xlsx(files):
    return next((p for p in files if p.suffix.lower() in (".xlsx", ".xlsm")), None)


def _csv(files):
    return next((p for p in files if p.suffix.lower() == ".csv"), None)


def _catalogue(files):
    for p in files:
        if p.suffix.lower() == ".json":
            try:
                d = json.loads(p.read_text())
            except Exception:
                continue
            d = d.get("data", d)
            if isinstance(d, dict) and "variables" in d:
                return p, d
    return None, None


def _bind_meta(meta):
    """Feature/response names come from the catalogue's role field, in catalogue order."""
    vs = [v for v in (meta or {}).get("variables", []) if isinstance(v, dict) and v.get("name")]
    role = lambda v: str(v.get("role") or "").strip().lower()
    f = [str(v["name"]).strip() for v in vs if role(v).startswith("feat")]
    t = [str(v["name"]).strip() for v in vs if role(v) in ("target", "response", "outcome", "label")]
    if not f or len(t) < 2:
        return False
    FEATS[:], RESP[:], COLS[:] = f, t, f + t
    names = sorted(COLS, key=len, reverse=True)
    _VRX[0] = r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z0-9_])"
    return True


def _bind(files):
    return _bind_meta(_catalogue(files)[1])


def V():
    """Regex group matching any catalogue variable name."""
    return _VRX[0] or r"(?!x)x"


def _K(s):
    """Canonical catalogue spelling of a variable name."""
    s = str(s).strip()
    return next((c for c in COLS if c.lower() == s.lower()), s)


def _vars_in(q, among=None):
    out = list(dict.fromkeys(_K(m) for m in re.findall(V(), q, re.I)))
    return [k for k in out if among is None or k in among]


def _read(p):
    try:
        return p.read_text() if p else ""
    except Exception:
        return ""


def _sent(text, pat):
    flat = re.sub(r"\s+", " ", text or "")
    for x in re.split(r"(?<=[.;])\s*(?=[A-Z])", flat):
        if re.search(pat, x, re.I):
            return x.strip().rstrip(".;") + "."
    return ""


def _and(xs):
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else "other"


def _geom_feats(rows):
    """Longest leading run of features whose values are fixed once the first is fixed (shape fields)."""
    ks = [FEATS[0]]
    for f in FEATS[1:]:
        m = {}
        if all(m.setdefault(r[FEATS[0]], r[f]) == r[f] for r in rows):
            ks.append(f)
        else:
            break
    return ks


def _guide(files):
    return next((p for p in files if p.suffix.lower() in (".txt", ".md")), None)


def _header_ok(vals) -> bool:
    v = [_K(x) if x is not None else "" for x in vals]
    return bool(COLS) and v[:len(COLS)] == COLS


def match(files):
    x, db = _xlsx(files), _csv(files)
    if not _bind(files) and _plain_pick(files) is not None:
        return True
    if not x or not db or not _bind(files):
        return False
    try:
        with open(db, newline="") as fh:
            if not _header_ok(next(csv.reader(fh))):
                return False
        import openpyxl
        wb = openpyxl.load_workbook(x, read_only=True)
        for ws in wb.worksheets:
            first = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
            if first and _header_ok(list(first)):
                return True
    except Exception:
        return False
    return False


def _book(path: str):
    return _book_c(path, tuple(COLS))


@lru_cache(maxsize=4)
def _book_c(path: str, _cols):
    n = len(COLS)
    import openpyxl
    wb = openpyxl.load_workbook(path)
    sheets, data, ws_name, extent = [], [], None, None
    for ws in wb.worksheets:
        nonempty = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            if any(v is not None for v in row):
                nonempty += 1
        sheets.append((ws.title, ws.dimensions, ws.max_row, ws.max_column, nonempty))
        first = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
        if ws_name is None and first and _header_ok(list(first)):
            ws_name = ws.title
            extent = (ws.dimensions, ws.max_row, ws.max_column)
            blank_rows, extra_cells, missing = 0, 0, []
            for r_i, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                vals = list(row[:n]) + [None] * (n - len(row[:n]))
                if all(v is None for v in vals):
                    blank_rows += 1
                else:
                    rec = {k: vals[i] for i, k in enumerate(COLS)}
                    rec["row"] = r_i
                    data.append(rec)
                    missing += [(r_i, COLS[i]) for i, v in enumerate(vals) if v is None]
                extra_cells += sum(1 for v in row[n:] if v is not None)
            ncols = sum(1 for v in first if v is not None)
    return {"sheets": sheets, "rows": data, "ws": ws_name, "extent": extent,
            "blank_rows": blank_rows, "extra_cells": extra_cells, "missing": missing, "ncols": ncols}


@lru_cache(maxsize=4)
def _csvrows(path: str):
    return _csvrows_c(path, tuple(COLS))


@lru_cache(maxsize=4)
def _csvrows_c(path: str, _cols):
    out = []
    with open(path, newline="") as fh:
        for i, r in enumerate(csv.DictReader(fh), start=2):
            rec = {_K(k): float(v) for k, v in r.items() if k}
            rec["line"] = i
            out.append(rec)
    return out


@lru_cache(maxsize=4)
def _csvdp(path: str):
    """Decimals written in the CSV text, per column (max over records)."""
    out = {}
    with open(path, newline="") as fh:
        rd = csv.reader(fh)
        hdr = [_K(h) for h in next(rd)]
        for row in rd:
            for h, v in zip(hdr, row):
                d = len(v.strip().split(".")[1]) if "." in v else 0
                out[h] = max(out.get(h, 0), d)
    return out


# ---------------------------------------------------------------- formatting
def f2(x) -> str:
    return f"{x:,.2f}"


def nat(x) -> str:
    """Native value as stored (no padding beyond what the source has)."""
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    s = repr(float(x)) if isinstance(x, float) else str(x)
    return s


def col_letter(i: int) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(i + 1)


def cell(rec, k):
    return f"{col_letter(COLS.index(k))}{rec['row']}"


class Ctx:
    def __init__(self, files, context=""):
        self.files = files
        self.context = context or ""
        self.x = _xlsx(files)
        self.db = _csv(files)
        self.mp, self.meta = _catalogue(files)
        self.g = _guide(files)
        self.b = _book(str(self.x))
        self.rows = self.b["rows"]
        self.ev = []

    def ex(self, where, what):
        self.ev.append(f"{_sid(self.x)} | {_orig(self.x)}, sheet {self.b['ws']} {where} | {what}")

    def ec(self, where, what):
        self.ev.append(f"{_sid(self.db)} | {_orig(self.db)}, {where} | {what}")

    def em(self, where, what):
        if self.mp:
            self.ev.append(f"{_sid(self.mp)} | {_orig(self.mp)}, {where} | {what}")

    def eg(self, what):
        if self.g and what:
            self.ev.append(f"{_sid(self.g)} | {_orig(self.g)}, full text | {what}")

    def gtext(self):
        return _read(self.g) + "\n" + self.context

    def gq(self, pat):
        """First guide (or Context) sentence matching pat, cited as evidence when it comes from the guide file."""
        g = _sent(_read(self.g), pat)
        if g:
            self.eg(g.rstrip("."))
            return g
        return _sent(self.context, pat)

    def var_desc(self, k):
        for v in (self.meta or {}).get("variables", []):
            if _K(v.get("name", "")) == _K(k):
                return v
        return {}

    def name(self, k):
        d = self.var_desc(k).get("description")
        return f"{k} ({d})" if d else k

    def desc(self, k, default=None):
        return self.var_desc(k).get("description") or default or k

    def find_var(self, q, among=None):
        """Feature whose catalogue description best matches a word of the question."""
        ql = q.lower()
        best, score = None, 0
        for v in (self.meta or {}).get("variables", []):
            k, d = _K(v.get("name", "")), (v.get("description") or "").lower()
            if among and k not in among or not d:
                continue
            words = re.findall(r"[a-z]{4,}", d)
            hit = sum(1 for w in words if re.search(rf"\b{w[:-1]}" if len(w) >= 6 else rf"\b{w}s?\b", ql))
            sc = hit / len(words) if words else 0
            if hit and (sc > score or (sc == score and len(words) > len(re.findall(r"[a-z]{4,}", self.desc(best).lower() if best else "")))):
                best, score = k, sc
        return best

    def has_legend(self, k):
        v = self.var_desc(k)
        return bool(v.get("units")) or bool(re.search(r"\d+\s*[=:]\s*\w", json.dumps(v.get("description") or "")))

    def summary(self):
        return ((self.meta or {}).get("additional_info") or {}).get("summary") or ""


# ---------------------------------------------------------------- parsing
def conds(q: str):
    """All `Xk = v` equalities in order (feature, value)."""
    return [(_K(m.group(1)), float(m.group(2))) for m in re.finditer(V() + r"\s*=\s*" + NUM, q, re.I)]


def fixed_filters(q: str):
    """Equalities whose feature appears once (held fixed) and the compared feature (appears 2+ times)."""
    cs = conds(q)
    seen = {}
    for k, v in cs:
        seen.setdefault(k, []).append(v)
    fixed = {k: v[0] for k, v in seen.items() if len(v) == 1}
    varied = {k: v for k, v in seen.items() if len(v) > 1}
    m = re.search(V() + r"\s+\w+\s+from\s+" + NUM + r"\s+to\s+" + NUM, q, re.I)
    if m:
        varied[_K(m.group(1))] = [float(m.group(2)), float(m.group(3))]
        fixed.pop(_K(m.group(1)), None)
    return fixed, varied


def _vrange(q):
    return re.search(V() + r"\s*(?:to|-|–|\.\.)\s*" + V(), q, re.I)


def _cellref(q):
    """Worksheet cell reference built from the sheet's own column letters."""
    letters = "".join(col_letter(i) for i in range(len(COLS)))
    return re.search(r"\b([" + letters + r"])(\d+)\b", q) if letters else None


def sel(rows, fixed):
    return [r for r in rows if all(abs(r[k] - v) < 1e-9 for k, v in fixed.items())]


def fdesc(fixed):
    return ", ".join(f"{k} = {nat(v)}" for k, v in fixed.items())


def resp_in(q: str, default=None):
    ys = _vars_in(q, RESP)
    return ys[0] if ys else (default or RESP[0])


def rows_in(q: str):
    m = re.findall(r"\brows?\s+(\d+)(?:\s*(?:and|,|&)\s*(\d+))?", q, re.I)
    out = []
    for a, b in m:
        out += [int(a)] + ([int(b)] if b else [])
    return out


def mean(v):
    return sum(v) / len(v) if v else float("nan")


# ---------------------------------------------------------------- handlers
def h_join(db: Ctx, q):
    cr = _csvrows(str(db.db))
    key = lambda r: tuple(round(float(r[k]), 9) for k in FEATS)
    idx = {}
    for r in cr:
        idx.setdefault(key(r), []).append(r)
    m = re.search(r"more than\s*([0-9.]+(?:\s*[eE×x]\s*[−-]?\s*\d+)?)", q)
    tol = 1e-9  # generic float tolerance when the question names none
    if m:
        s = m.group(1).replace("−", "-").replace(" ", "")
        try:
            tol = float(s)
        except ValueError:
            pass
    matched, dup, d1, d2, ex = 0, 0, [], [], []
    for r in db.rows:
        hits = idx.get(key(r), [])
        if hits:
            matched += 1
            dup += len(hits) > 1
            h = hits[0]
            if abs(float(r[RESP[0]]) - h[RESP[0]]) > tol:
                d1.append((r, h))
            if abs(float(r[RESP[1]]) - h[RESP[1]]) > tol:
                d2.append((r, h))
    tl = f"{tol:g}"
    ans = (f"Joining the {len(db.rows)} workbook rows to the {len(cr)} CSV records on all {len(FEATS)} features ({FEATS[0]} to {FEATS[-1]}), "
           f"{matched} feature tuples match ({'each to exactly one CSV record' if not dup else f'{dup} of them to more than one CSV record'}). "
           f"Of the matched pairs, {len(d1)} {RESP[0]} cell{'s' * (len(d1) != 1)} and {len(d2)} {RESP[1]} cell{'s' * (len(d2) != 1)} differ by more than {tl}.")
    if d1 or d2:
        r, h = (d1 or d2)[0]
        k = RESP[0] if d1 else RESP[1]
        dp = _csvdp(str(db.db)).get(k, 2)
        ans += (f" The workbook keeps more decimals than the CSV (for example worksheet cell {cell(r, k)} holds {nat(r[k])}, "
                f"while the matching CSV record holds {h[k]:.{dp}f}), so the CSV is a rounded copy, not an exact replacement.")
        db.ex(f"{cell(r, k)}", f"{k} = {nat(r[k])} at native precision")
        db.ec(f"line {h['line']}", f"same feature tuple, {k} = {h[k]:.{dp}f}")
    else:
        ans += " On these responses the CSV reproduces the workbook exactly."
    db.ex(f"{col_letter(0)}2:{col_letter(len(COLS) - 1)}{db.rows[-1]['row']}", f"{len(db.rows)} data rows joined by {FEATS[0]} to {FEATS[-1]}")
    db.ec("all records", f"{len(cr)} records with {FEATS[0]} to {FEATS[-1]}, {RESP[0]}, {RESP[1]}")
    db.gq(r"\bjoin|\bmatch")
    return ans


def h_cell_vs_csv(db: Ctx, q):
    m = _cellref(q)
    col, rn = _K(m.group(1)), int(m.group(2))
    k = COLS[[col_letter(i) for i in range(len(COLS))].index(col)]
    r = next(x for x in db.rows if x["row"] == rn)
    cr = _csvrows(str(db.db))
    h = next((x for x in cr if all(abs(x[f] - float(r[f])) < 1e-9 for f in FEATS)), None)
    tup = ", ".join(f"{f} = {nat(r[f])}" for f in FEATS)
    if h is None:
        return f"Worksheet cell {col}{rn} holds {k} = {nat(r[k])}, but no CSV record has the same {len(FEATS)} feature values ({tup})."
    d = float(r[k]) - h[k]
    dp = _csvdp(str(db.db)).get(k, 2)
    wdp = len(repr(float(r[k])).split(".")[1]) if "." in repr(float(r[k])) else 0
    m = re.search(r"\b(one|two|three|four|five|six|\d)\s+decimals?", q, re.I)
    qd = ({"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}.get(m.group(1).lower()) or int(m.group(1))) if m else dp + 1
    ans = (f"Worksheet cell {col}{rn} on sheet {db.b['ws']} holds {k} = {float(r[k]):.{qd}f} (stored as {nat(r[k])}) for the configuration {tup}. "
           f"The CSV record with the same {len(FEATS)} feature values (data line {h['line']}) holds {k} = {h[k]:.{qd}f}. "
           f"The two files differ by {abs(d):.{qd}f} ({'workbook higher' if d > 0 else 'CSV higher' if d < 0 else 'identical'}), " +
           (f"which is a rounding difference: the CSV carries {dp} decimals while the workbook keeps {wdp} (native precision). " if wdp > dp else
            f"which is not explained by rounding, since both files carry at least {min(dp, wdp)} decimals. ") +
           f"Both values should be kept and reported with their source rather than one silently replacing the other.")
    db.ex(f"cell {col}{rn}", f"{k} = {nat(r[k])}")
    db.ec(f"line {h['line']}", f"{k} = {h[k]:.{dp}f} for the same feature tuple")
    db.gq(r"\bcells?\b|\bsheet")
    return ans


def h_matched_compare(db: Ctx, q, fixed, varied):
    k, vals = next(iter(varied.items()))
    y = resp_in(q.split("for")[0] if "mean" in q.lower() else q)
    y = resp_in(q)
    groups = [sel(db.rows, {**fixed, k: v}) for v in vals]
    parts = []
    for v, g in zip(vals, groups):
        others = {f: sorted({x[f] for x in g}) for f in FEATS if f not in fixed and f != k}
        parts.append((v, g, others))
    ans = (f"With {fdesc(fixed)}, mean {y} is {f2(mean([x[y] for x in parts[0][1]]))} for {k} = {nat(vals[0])} "
           f"({_rn(len(parts[0][1]))}) and {f2(mean([x[y] for x in parts[1][1]]))} for {k} = {nat(vals[1])} ({_rn(len(parts[1][1]))}), "
           f"a difference of {f2(mean([x[y] for x in parts[1][1]]) - mean([x[y] for x in parts[0][1]]))}.")
    diff = [f for f in parts[0][2] if set(parts[0][2][f]) != set(parts[1][2][f])]
    if diff:
        f = diff[0]
        ans += (f" This is not a matched comparison: {db.name(f)} takes only {', '.join(nat(v) for v in parts[0][2][f])} in the "
                f"{k} = {nat(vals[0])} rows but {', '.join(nat(v) for v in parts[1][2][f])} in the {k} = {nat(vals[1])} rows, "
                f"so the two groups do not share the same {f} setting and the gap mixes the {k} change with a {f} change.")
    else:
        ans += f" The other features take the same set of values in both groups, so this is a matched comparison."
    for v, g, _ in parts:
        db.ex(f"rows {', '.join(str(x['row']) for x in g[:8])}{'…' if len(g) > 8 else ''}", f"{k} = {nat(v)} group, n = {len(g)}")
    return ans


def h_change(db: Ctx, q, fixed, varied):
    k, (a, b) = next(iter(varied.items()))
    y = resp_in(q)
    ga, gb = sel(db.rows, {**fixed, k: a}), sel(db.rows, {**fixed, k: b})
    if len(ga) == 1 and len(gb) == 1:
        ya, yb = ga[0][y], gb[0][y]
        loc = f" (worksheet rows {ga[0]['row']} and {gb[0]['row']})"
        db.ex(f"{cell(ga[0], y)} and {cell(gb[0], y)}", f"{y} = {nat(ya)} and {nat(yb)}")
    else:
        ya, yb = mean([x[y] for x in ga]), mean([x[y] for x in gb])
        loc = f" (means over {len(ga)} and {len(gb)} rows across the remaining features)"
        db.ex(f"{len(ga)}+{len(gb)} matching rows", f"{y} means {f2(ya)} and {f2(yb)}")
    pct = (yb - ya) / ya * 100
    return (f"With {fdesc(fixed)}, {y} is {nat(round(ya, 4))} at {k} = {nat(a)} and {nat(round(yb, 4))} at {k} = {nat(b)}{loc}. "
            f"That is a change of {f2(yb - ya)}, or {f2(pct)}% relative to the {k} = {nat(a)} configuration.")


def _rn(n):
    return f"{n} row" + ("" if n == 1 else "s")


def _by(db, g, k):
    d = {}
    for x in g:
        d.setdefault(x[k], []).append(x)
    return d


def h_argmin_setting(db: Ctx, q, fixed, target, score=None, ylist=None):
    g = sel(db.rows, fixed)
    if score is None:
        ylist = ylist or [resp_in(q)]
    outs = []
    for y in (ylist or ["S"]):
        val = (lambda x: score(x)) if score else (lambda x: x[y])
        by = _by(db, g, target)
        vals = {k: mean([val(x) for x in v]) for k, v in by.items()}
        best = min(vals.values())
        ties = sorted(k for k, v in vals.items() if abs(v - best) < 1e-9)
        rowsb = [x for x in g if x[target] in ties]
        lab = y if not score else "score S"
        tie_txt = (f"{target} = {nat(ties[0])} gives the smallest {lab}" if len(ties) == 1
                   else f"there is a tie: {target} = {', '.join(nat(t) for t in ties)} all give the smallest {lab}")
        outs.append(f"{tie_txt}, {nat(round(best, 4)) if not score else f2(best)} (worksheet row{'s' if len(rowsb) > 1 else ''} {', '.join(str(x['row']) for x in rowsb)})")
        db.ex(f"rows {', '.join(str(x['row']) for x in g)}", f"{len(g)} rows with {fdesc(fixed)}; {lab} by {target}: " +
             "; ".join(f"{nat(k)}→{f2(v) if score else nat(round(v, 4))}" for k, v in sorted(vals.items())))
    allv = "; ".join(f"{target} = {nat(k)}: " + ", ".join(f"{y} {nat(x[y])}" for x in v for y in RESP)
                     for k, v in sorted(_by(db, g, target).items()))
    return outs, allv


def h_lowest(db: Ctx, q):
    fixed, _ = fixed_filters(q)
    target = _target_feature(q, fixed, db)
    ys = sorted(set(_vars_in(q, RESP)), key=RESP.index) or [RESP[0]]
    m = re.search(r"S\s*=\s*\(([^)]*)\)\s*/\s*(\d+)", q)
    if m:
        terms = _vars_in(m.group(1), RESP)
        dv = float(m.group(2))
        sc = lambda x: sum(x[t] for t in terms) / dv
        outs, allv = h_argmin_setting(db, q, fixed, target, score=sc)
        return (f"For {fdesc(fixed)}, with the hypothetical score S = ({' + '.join(terms)}) / {nat(dv)}, {outs[0]}. "
                f"The underlying responses are {allv}.")
    outs, allv = h_argmin_setting(db, q, fixed, target, ylist=ys)
    txt = " ".join(f"For {y}: {o}." for y, o in zip(ys, outs)) if len(ys) > 1 else outs[0][0].upper() + outs[0][1:] + "."
    codes = (f" The {target} values are reported by code because the supplied catalogue describes {target} only as '{db.desc(target)}' "
             f"with no units or code legend." if db.var_desc(target).get("type", "").lower() == "integer" and not db.has_legend(target) else "")
    return f"For {fdesc(fixed)}: {txt} The responses by {target} are {allv}.{codes}"


def _target_feature(q, fixed, db=None):
    m = re.search(r"which\s+" + V(), q, re.I)
    if m:
        return _K(m.group(1))
    free = [f for f in FEATS if f not in fixed]
    named = [f for f in _vars_in(q, FEATS) if f in free]
    if named:
        return named[0]
    if db is not None:
        k = db.find_var(q, among=free)
        if k:
            return k
    return free[0]


def h_spread(db: Ctx, q):
    fixed, _ = fixed_filters(q)
    target = _target_feature(q, fixed, db)
    y = resp_in(q)
    g = sel(db.rows, fixed)
    by = {k: mean([x[y] for x in v]) for k, v in _by(db, g, target).items()}
    hv, lv = max(by.values()), min(by.values())
    hi = (hv, " and ".join(f"{target} = {nat(k)}" for k in sorted(by) if abs(by[k] - hv) < 1e-9))
    lo = (lv, " and ".join(f"{target} = {nat(k)}" for k in sorted(by) if abs(by[k] - lv) < 1e-9))
    hi, lo = (hi[1], hi[0]), (lo[1], lo[0])
    db.ex(f"rows {', '.join(str(x['row']) for x in g)}", f"{y} by {target}: " + "; ".join(f"{nat(k)}→{nat(v)}" for k, v in sorted(by.items())))
    return (f"For {fdesc(fixed)} there are {len(g)} rows, one per {target} value ({', '.join(nat(k) for k in sorted(by))}). "
            f"The largest {y} is {nat(round(hi[1], 4))} ({hi[0]}) and the smallest is {nat(round(lo[1], 4))} ({lo[0]}), "
            f"so the spread across {db.name(target).lower() if False else target} values is {f2(hi[1] - lo[1])}.")


def h_groups_except(db: Ctx, q):
    k = (_vars_in(q, FEATS) or [None])[0]
    if k is None:
        return None
    others = [f for f in FEATS if f != k]
    grp = {}
    for x in db.rows:
        grp.setdefault(tuple(x[f] for f in others), []).append(x[k])
    levels = sorted({x[k] for x in db.rows})
    complete = sum(1 for v in grp.values() if sorted(set(v)) == levels and len(v) == len(levels))
    sizes = sorted({len(v) for v in grp.values()})
    db.ex(f"{col_letter(0)}2:{col_letter(len(COLS) - 1)}{db.rows[-1]['row']}", f"{len(grp)} groups over {', '.join(others)}; {k} levels {', '.join(nat(v) for v in levels)}")
    yes = complete == len(grp)
    return (f"Holding {', '.join(others)} fixed and letting only {k} vary gives {len(grp)} matched groups "
            f"(group size{'s' if len(sizes) > 1 else ''} {', '.join(map(str, sizes))}). "
            f"{'Yes, every' if yes else f'No, only {complete} of the'} group{'s' if not yes else ''} "
            f"contain{'s' if yes else ''} all {len(levels)} recorded {k} values ({', '.join(nat(v) for v in levels)}) exactly once.")


def h_codes(db: Ctx, q):
    k = _vars_in(q)[0]
    vals = sorted({x[k] for x in db.rows})
    cnt = {v: sum(1 for x in db.rows if x[k] == v) for v in vals}
    v = db.var_desc(k)
    db.ex(f"column {col_letter(COLS.index(k))}2:{col_letter(COLS.index(k))}{db.rows[-1]['row']}", "codes " + ", ".join(f"{nat(a)} ({_rn(cnt[a])})" for a in vals))
    db.em(f"variables[{k}]", f"description '{v.get('description')}', type {v.get('type')}, units {v.get('units')}")
    db.gq(r"legend|\bcodes?\b")
    m = re.search(r"\bmeans?\s+(?:the\s+)?([a-z-]+)", q, re.I)
    w = m.group(1).lower() if m else "which category"
    if db.has_legend(k):
        return (f"{k} ({v.get('description')}) takes {len(vals)} codes in the data: {', '.join(nat(a) for a in vals)}. "
                f"The catalogue entry for {k} reads '{v.get('description')}' with units {v.get('units')}, which is its only code information.")
    return (f"{k} ({v.get('description', 'the coded feature')}) takes {len(vals)} codes in the data: {', '.join(nat(a) for a in vals)}, "
            f"each in {', '.join(sorted({str(n) for n in cnt.values()}))} rows. "
            f"No: the supplied catalogue only describes {k} as '{v.get('description')}' of type {v.get('type')} with no units or code legend, "
            f"so it does not say which code means {w} (or what any other code stands for); the codes should be reported as codes.")


def h_pairs(db: Ctx, q):
    a, b = _vars_in(q, FEATS)[:2]
    av, bv = sorted({x[a] for x in db.rows}), sorted({x[b] for x in db.rows})
    pairs = sorted({(x[a], x[b]) for x in db.rows})
    zero_b = [v for v in bv if v == 0]
    complete = len(pairs) == len(av) * len(bv)
    ans = (f"{'Yes' if complete else 'No'}. {a} takes {len(av)} values ({', '.join(nat(v) for v in av)}) and {b} takes {len(bv)} values "
           f"({', '.join(nat(v) for v in bv)}), which would allow {len(av) * len(bv)} pairs, {'and all' if complete else 'but only'} {len(pairs)} distinct pairs occur.")
    if zero_b and not complete:
        za = sorted({x[a] for x in db.rows if x[b] == 0})
        nz = sorted({x[b] for x in db.rows if x[a] == za[0]}) if len(za) == 1 else []
        n0 = sum(1 for x in db.rows if x[b] == 0)
        ans += (f" {db.desc(b)} code {b} = 0 occurs only when {a} = {', '.join(nat(v) for v in za)} ({_rn(n0)})"
                + (f", and {a} = {nat(za[0])} occurs only with {b} = {', '.join(nat(v) for v in nz)}" if nz else "")
                + f"; every other {a} value is paired with {b} = {', '.join(nat(v) for v in bv if v != 0)}.")
    db.ex(f"columns {col_letter(COLS.index(a))} and {col_letter(COLS.index(b))}", f"{len(pairs)} distinct ({a}, {b}) pairs")
    return ans


def h_cap(db: Ctx, q):
    m = re.search(V() + r"\s*(≤|<=|<|≥|>=|>)\s*" + NUM, q, re.I)
    y, op, t = m.group(1), m.group(2), float(m.group(3))
    f = {"≤": lambda v: v <= t, "<=": lambda v: v <= t, "<": lambda v: v < t,
         "≥": lambda v: v >= t, ">=": lambda v: v >= t, ">": lambda v: v > t}[op]
    other = RESP[0] if y == RESP[1] else RESP[1]
    g = [x for x in db.rows if f(x[y])]
    best = min(x[other] for x in g)
    win = [x for x in g if x[other] == best]
    db.ex(", ".join(f"row {x['row']} ({col_letter(len(FEATS))}{x['row']}:{col_letter(len(COLS) - 1)}{x['row']})" for x in win), f"{RESP[0]} = {nat(win[0][RESP[0]])}, {RESP[1]} = {nat(win[0][RESP[1]])}")
    w = "; ".join(f"worksheet row {x['row']} with {RESP[0]} = {nat(x[RESP[0]])} and {RESP[1]} = {nat(x[RESP[1]])}" for x in win)
    return (f"{len(g)} configurations satisfy {y} {op} {nat(t)}. Among them the smallest {other} is "
            f"{'at ' if len(win) == 1 else 'tied between '}{w}.")


def h_row_geom(db: Ctx, q):
    rn = rows_in(q)[0]
    r = next(x for x in db.rows if x["row"] == rn)
    xs = _vars_in(q, FEATS)
    m = re.search(V() + r"\s+as\s+a\s+percentage\s+of\s+" + V(), q, re.I)
    num, den = (_K(m.group(1)), _K(m.group(2))) if m else (xs[0], xs[1])
    m = re.search(V() + r"\s*\+\s*" + V() + r"\s+(?:is\s+)?(?:below|less\s+than|<)\s+" + V(), q, re.I)
    a, b, t = (_K(m.group(1)), _K(m.group(2)), _K(m.group(3))) if m else (None, None, None)
    used = sorted({num, den} | ({a, b, t} if a else set()), key=COLS.index)
    db.ex(", ".join(cell(r, k) for k in used), ", ".join(f"{k} = {nat(r[k])}" for k in used))
    pct = r[num] / r[den] * 100
    ans = (f"On worksheet row {rn}, {num} ({db.desc(num)}) = {nat(r[num])} and {den} ({db.desc(den)}) = {nat(r[den])}, "
           f"so {num} is {f2(pct)}% of {den}.")
    if a:
        gap = r[t] - (r[a] + r[b])
        ans += f" {a} + {b} = {nat(r[a] + r[b])}, which is {f2(gap)} {'below' if gap >= 0 else 'above'} {t} in the native values"
        same = [k for k in (a, b) if abs(gap - r[k]) < 1e-9]
        if same:
            k = same[-1]
            hold = sum(1 for x in db.rows if abs(x[t] - (x[a] + x[b]) - x[k]) < 1e-6)
            o = b if k == a else a
            ans += (f" (equal to {k} again, i.e. {t} = {o} + 2 × {k} on this row; the same relation holds on {hold} of the "
                    f"{len(db.rows)} data rows)")
        ans += "."
    return ans


def h_identity(db: Ctx, q):
    m = re.search(V() + r"\s*=\s*" + V() + r"\s*\+\s*(\d+)\s*[×x*]\s*" + V(), q, re.I)
    a, b, k, d = m.group(1), m.group(2), float(m.group(3)), m.group(4)
    bad = [x for x in db.rows if abs(x[a] - (x[b] + k * x[d])) > 1e-6]
    cl = sorted({col_letter(COLS.index(x)) for x in (a, b, d)})
    db.ex(f"columns {', '.join(cl)}, rows {db.rows[0]['row']}-{db.rows[-1]['row']}", f"{a} − ({b} + {nat(k)}×{d}) checked on {len(db.rows)} rows; {len(bad)} non-zero")
    if not bad:
        return (f"The identity {a} = {b} + {nat(k)} × {d} holds in all {len(db.rows)} configurations of the data table "
                f"(largest absolute residual {nat(round(max(abs(x[a] - (x[b] + k * x[d])) for x in db.rows), 6))}), so no configuration violates it.")
    return (f"{len(bad)} of the {len(db.rows)} configurations violate {a} = {b} + {nat(k)} × {d}, for example worksheet row {bad[0]['row']}.")


def h_group_mean(db: Ctx, q):
    cs = conds(q)
    k = cs[0][0]
    y = resp_in(q)
    parts = []
    for kk, v in cs:
        g = [x for x in db.rows if abs(x[kk] - v) < 1e-9]
        parts.append(f"for {kk} = {nat(v)} is {f2(mean([x[y] for x in g]))} from {len(g)} configurations")
        db.ex(f"column {col_letter(COLS.index(kk))}", f"{kk} = {nat(v)}: n = {len(g)}, mean {y} = {mean([x[y] for x in g])}")
    return f"Mean {y} {parts[0]}, while mean {y} {parts[1]}." + (" The two means rest on equal sample counts." if len(set(p.split('from ')[1] for p in parts)) == 1 else "")


def h_x1_x2(db: Ctx, q):
    xs = _vars_in(q, FEATS)
    a, b = (xs + [FEATS[0], FEATS[1]])[:2] if len(xs) >= 2 else (FEATS[0], next(f for f in FEATS[1:] if f != (xs or [FEATS[0]])[0]))
    by, inv = {}, {}
    for x in db.rows:
        by.setdefault(x[a], set()).add(x[b])
        inv.setdefault(x[b], set()).add(x[a])
    one = all(len(v) == 1 for v in by.values())
    multi = {k: v for k, v in inv.items() if len(v) > 1}
    da, dsb = db.desc(a).lower(), db.desc(b).lower()
    db.ex(f"columns {col_letter(COLS.index(a))} and {col_letter(COLS.index(b))}",
         "; ".join(f"{a} {nat(k)}→{b} {', '.join(nat(v) for v in sorted(w))}" for k, w in sorted(by.items())))
    ans = (f"There are {len(by)} {da} ({a}) values and each is paired with "
           f"{'exactly one ' + b + ' value' if one else 'these numbers of ' + b + ' values: ' + ', '.join(f'{nat(k)}: {len(v)}' for k, v in sorted(by.items()))}"
           + (f" ({len(inv)} distinct {b} values in total)." if one else "."))
    if not multi:
        ans += (f" No: because no {b} value occurs with more than one {a} value, {da} cannot be varied while {b} is held fixed; "
                f"any {da} effect is confounded with {dsb} (and the other fields tied to it).")
    else:
        ans += (f" Only at {b} = {', '.join(nat(k) for k in sorted(multi))} does more than one {a} value occur, so a {da}-only "
                f"contrast at fixed {b} is possible only there, between {a} = "
                + "; ".join(', '.join(nat(v) for v in sorted(w)) for k, w in sorted(multi.items())) + ".")
    return ans


def h_missing(db: Ctx, q):
    b = db.b
    last = db.rows[-1]["row"]
    ext = b["extent"]
    db.ex(f"{col_letter(0)}2:{col_letter(len(COLS) - 1)}{last}", f"{len(db.rows)} rows × {b['ncols']} columns, {len(b['missing'])} empty cells")
    xc = f"{col_letter(len(COLS))}:{col_letter(max(ext[2], len(COLS) + 1) - 1)}"
    db.ex(f"rows {last + 1}-{ext[1]}, columns {xc}", f"formatted extent {ext[0]}: {b['blank_rows']} blank rows, {b['extra_cells']} non-empty cells in {xc}")
    db.em("has_missing_values", f"'{(db.meta or {}).get('has_missing_values')}', num_instances {(db.meta or {}).get('num_instances')}")
    md = db.meta or {}
    nm = len(b["missing"])
    hm = str(md.get("has_missing_values", "")).strip().lower()
    cat_no = hm in ("no", "false", "0", "none")
    cat_yes = hm in ("yes", "true", "1")
    ni = md.get("num_instances")
    if nm == 0:
        head = (f"There are no missing cells in the data table {col_letter(0)}2:{col_letter(len(COLS) - 1)}{last}: all {len(db.rows)} rows have all {b['ncols']} values, "
                f"{'which agrees with' if cat_no or not cat_yes else 'although'} the catalogue's has_missing_values = '{md.get('has_missing_values')}'"
                + (f" and {ni} instances" + (" (same count)" if str(ni) == str(len(db.rows)) else f" (the sheet has {len(db.rows)})") if ni is not None else "") + ". ")
    else:
        ex = ", ".join(f"{col_letter(COLS.index(k))}{r}" for r, k in b["missing"][:5])
        head = (f"Yes: there {'is' if nm == 1 else 'are'} {nm} missing cell{'s' * (nm != 1)} in the data table {col_letter(0)}2:{col_letter(len(COLS) - 1)}{last} "
                f"(for example {ex}), across {len({r for r, _ in b['missing']})} of the {len(db.rows)} rows, "
                f"{'although' if cat_no else 'and'} the catalogue says has_missing_values = '{md.get('has_missing_values')}' with {ni} instances. ")
    if ext[1] <= last and not b["extra_cells"]:
        return head + f"The sheet's formatted extent {ext[0]} ends at the last data row, so there are no trailing blank rows."
    return (head +
            f"The sheet's formatted extent is {ext[0]}, but rows {last + 1} to {ext[1]} are {b['blank_rows']} completely blank rows and "
            f"columns {xc} hold {b['extra_cells']} values; {'these are empty formatting' if not b['extra_cells'] else 'apart from those values they are formatting'}, not observations, so they should not be counted as missing observations.")


def h_compare_y(db: Ctx, q, a=None, b=None):
    a, b = a or RESP[0], b or RESP[1]
    g = [x for x in db.rows if x[a] > x[b]]
    db.ex(f"{col_letter(len(FEATS))}2:{col_letter(len(COLS) - 1)}{db.rows[-1]['row']}", f"{a} > {b} in {len(g)} of {len(db.rows)} rows")
    return (f"The tabulated {a} ({db.desc(a).lower()}) is larger than {b} ({db.desc(b).lower()}) in {len(g)} of the {len(db.rows)} supplied configurations, "
            f"which is {f2(len(g) / len(db.rows) * 100)}% of the sample table.")


def h_sheet(db: Ctx, q):
    b = db.b
    info = "; ".join(f"{t} (formatted extent {d}, {n} non-empty rows below the header)" for t, d, _, _, n in b["sheets"])
    db.ex(f"{col_letter(0)}1:{col_letter(len(COLS) - 1)}{db.rows[-1]['row']}", f"header {COLS[0]} to {COLS[-1]} and {len(db.rows)} non-empty data rows")
    for t, d, _, _, n in b["sheets"]:
        if t != b["ws"]:
            db.ev.append(f"{_sid(db.x)} | {_orig(db.x)}, sheet {t} {d} | empty sheet")
    return (f"The data are on worksheet {b['ws']}. It has {len(db.rows)} non-empty samples (rows 2 to {db.rows[-1]['row']} under a header row) "
            f"and {b['ncols']} data columns ({FEATS[0]} to {FEATS[-1]} and {RESP[0]}, {RESP[1]} in {col_letter(0)}:{col_letter(len(COLS) - 1)}). Its formatted extent is {b['extent'][0]}"
            + (f", which includes {b['blank_rows']} blank rows and {b['extent'][2] - b['ncols']} unused columns, so it should not be used as the sample count"
               if b['blank_rows'] or b['extent'][2] > b['ncols'] else ", matching the data")
            + f". The workbook's sheets are: {info}.")


def h_units(db: Ctx, q):
    y = [db.var_desc(k) for k in RESP]
    db.em(f"variables[{RESP[0]}], variables[{RESP[1]}]", f"descriptions '{y[0].get('description')}', '{y[1].get('description')}', units {y[0].get('units')} / {y[1].get('units')}")
    gl = db.gq(r"\bunits?\b")
    m = re.search(r"\bas\s+(.+?)(?:[.?]|$)", q)
    lab = m.group(1).strip() if m else "a physical unit"
    units = [v.get("units") for v in y]
    if any(units):
        return (f"The catalogue gives units {units[0]} for {RESP[0]} ('{y[0].get('description')}') and {units[1]} for {RESP[1]} "
                f"('{y[1].get('description')}'); compare those with the label '{lab}' before using it.")
    return (f"No. The catalogue defines {RESP[0]} as '{y[0].get('description')}' and {RESP[1]} as '{y[1].get('description')}' with units set to "
            f"{units[0]} for both, so no unit is stated. " + (f"The source guide says: {gl} " if gl else "") +
            f"The label '{lab}' is therefore not established by the supplied definitions; label them simply as "
            f"{y[0].get('description', RESP[0]).lower()} and {y[1].get('description', RESP[1]).lower()} (unit not stated in the supplied catalogue).")


def h_sum(db: Ctx, q):
    y = resp_in(q)
    s = sum(x[y] for x in db.rows)
    gk = _geom_feats(db.rows)
    shapes = len({tuple(x[k] for k in gk) for x in db.rows})
    varied = [k for k in FEATS if k not in gk and len({x[k] for x in db.rows}) > 1]
    per = len(db.rows) // shapes if shapes else len(db.rows)
    summ = _sent(db.summary(), r"simulat")
    gl = db.gq(r"simulat")
    m = re.search(r"\bas\s+(.+?)(?:[.?]|$)", q)
    lab = m.group(1).strip() if m else f"a total {db.desc(y).lower()}"
    db.ex(f"column {col_letter(COLS.index(y))}2:{col_letter(COLS.index(y))}{db.rows[-1]['row']}", f"sum of {y} = {f2(s)}")
    db.em("additional_info.summary", summ or "dataset summary")
    db.em(f"variables[{y}]", f"description '{db.desc(y)}', units {db.var_desc(y).get('units')}")
    sim = bool(summ or gl)
    repeated = shapes < len(db.rows)
    unit = db.var_desc(y).get("units")
    verdict = "No" if (sim or repeated) else "Only with care"
    return (f"{verdict}. Summing all {len(db.rows)} {y} values gives {f2(s)}, "
            + (f"but that number has no meaning as {lab}. " if verdict == "No" else f"but check that the rows are distinct real objects before calling it {lab}. ")
            + f"The rows are {len(db.rows)} {'simulated ' if sim else ''}configurations: {shapes} distinct building shapes (unique {', '.join(gk)} combinations)"
            + (f", each repeated about {per} times with different {_and([db.desc(k).lower() for k in varied])} settings. " if repeated else ". ")
            + (f"The catalogue summary says: {summ} " if summ else "")
            + (f"The source guide says: {gl} " if gl else "")
            + f"The catalogue gives {'no unit' if not unit else 'unit ' + str(unit)} for {y} ('{db.desc(y)}'), a value per configuration. "
            + ("Adding them sums alternative designs rather than separate buildings, so the total has no population behind it."
               if repeated else ""))


def h_alpha(db: Ctx, q):
    ra, rb = rows_in(q)[:2]
    W = next((c for c in q if c.isalpha() and not c.isascii()), "w")  # weight symbol the question uses, else w
    a = next(x for x in db.rows if x["row"] == ra)
    b = next(x for x in db.rows if x["row"] == rb)
    db.ex(f"{col_letter(len(FEATS))}{ra}:{col_letter(len(COLS) - 1)}{ra}", f"row {ra}: {RESP[0]} = {nat(a[RESP[0]])}, {RESP[1]} = {nat(a[RESP[1]])}")
    db.ex(f"{col_letter(len(FEATS))}{rb}:{col_letter(len(COLS) - 1)}{rb}", f"row {rb}: {RESP[0]} = {nat(b[RESP[0]])}, {RESP[1]} = {nat(b[RESP[1]])}")
    d1, d2 = a[RESP[0]] - b[RESP[0]], a[RESP[1]] - b[RESP[1]]
    # score_a - score_b = w*d1 + (1-w)*d2 = 0
    if abs(d1 - d2) < 1e-12:
        return f"Rows {ra} and {rb} differ by the same amount on both responses, so they never tie for 0 ≤ {W} ≤ 1."
    al = d2 / (d2 - d1)
    if not 0 <= al <= 1:
        better = ra if d1 < 0 else rb
        return (f"Row {ra} has {RESP[0]} = {nat(a[RESP[0]])}, {RESP[1]} = {nat(a[RESP[1]])} and row {rb} has {RESP[0]} = {nat(b[RESP[0]])}, {RESP[1]} = {nat(b[RESP[1]])}; "
                f"the scores would tie only at {W} = {f2(al)}, outside 0 to 1, so row {better} is preferred for every {W} in range.")
    lo_row = ra if d2 < 0 else rb  # weight below tie: score leans on RESP[1]
    high = rb if lo_row == ra else ra
    return (f"Row {ra} has {RESP[0]} = {nat(a[RESP[0]])} and {RESP[1]} = {nat(a[RESP[1]])}; row {rb} has {RESP[0]} = {nat(b[RESP[0]])} and {RESP[1]} = {nat(b[RESP[1]])}. "
            f"The scores {W}·{RESP[0]} + (1 − {W})·{RESP[1]} are equal when {W} × ({f2(d1)}) + (1 − {W}) × ({f2(d2)}) = 0, i.e. at {W} = {f2(al)} (unrounded {al:.6f}). "
            f"For {W} below {f2(al)} worksheet row {lo_row} has the lower score and is preferred; for {W} above {f2(al)} worksheet row {high} is preferred; "
            f"at the tie point both score {f2(al * a[RESP[0]] + (1 - al) * a[RESP[1]])}.")


def h_pareto(db: Ctx, q):
    pts = db.rows
    front = []
    for x in pts:
        dom = any((o[RESP[0]] <= x[RESP[0]] and o[RESP[1]] <= x[RESP[1]]) and (o[RESP[0]] < x[RESP[0]] or o[RESP[1]] < x[RESP[1]]) for o in pts)
        if not dom:
            front.append(x)
    front.sort(key=lambda x: (x[RESP[0]], x[RESP[1]]))
    lst = "; ".join(f"row {x['row']} ({RESP[0]} = {nat(x[RESP[0]])}, {RESP[1]} = {nat(x[RESP[1]])})" for x in front)
    db.ex(", ".join(f"{col_letter(len(FEATS))}{x['row']}:{col_letter(len(COLS) - 1)}{x['row']}" for x in front), "non-dominated response pairs")
    return (f"{len(front)} workbook configuration{'s are' if len(front) != 1 else ' is'} Pareto-optimal when minimising both {RESP[0]} and {RESP[1]}: {lst}. "
            f"Every other row is dominated by at least one of these.")


def h_templates(db: Ctx, q):
    m = _vrange(q)
    ks = COLS[COLS.index(_K(m.group(1))):COLS.index(_K(m.group(2))) + 1] if m else _geom_feats(db.rows)
    j = int(ks[-1][1])
    grp = {}
    for x in db.rows:
        grp.setdefault(tuple(x[k] for k in ks), []).append(x)
    sizes = sorted({len(v) for v in grp.values()})
    db.ex(f"columns A:{col_letter(j - 1)}", f"{len(grp)} distinct ({', '.join(ks)}) tuples")
    detail = "; ".join(f"{ks[0]} = {nat(k[0])}: {len(v)}" for k, v in sorted(grp.items(), reverse=True))
    return (f"Grouping by {', '.join(ks)} gives {len(grp)} distinct geometry templates, and "
            + (f"each holds {sizes[0]} configurations ({len(grp)} × {sizes[0]} = {len(db.rows)})" if len(sizes) == 1 else f"group sizes vary ({detail})")
            + f". These are the {len(grp)} distinct shapes, each repeated over the "
            + _and([db.desc(k).lower() for k in FEATS if k not in ks and len({x[k] for x in db.rows}) > 1]) + " settings.")


# ---------------------------------------------------------------- router
_MIN = r"\bmin\w*|\blowest\b|\bsmallest\b"


def _cmp_pair(q):
    """Two responses joined by a comparative (A > B, A larger than B, ...), in question order."""
    m = re.search(V() + r"[^.?;]*?(?:>|\bmore\b|\bgreater\b|\babove\b|\bexceed\w*|\b\w+er\s+than\b)[^.?;]*?" + V(), q, re.I)
    if m and _K(m.group(1)) in RESP and _K(m.group(2)) in RESP and _K(m.group(1)) != _K(m.group(2)):
        return _K(m.group(1)), _K(m.group(2))
    return None


def _route(db, q):
    ql = q.lower()
    ops = set(lib_ops.ops_of(q))
    R, F = _vars_in(q, RESP), _vars_in(q, FEATS)
    cs = conds(q)
    fixed, varied = fixed_filters(q)
    rws = rows_in(q)
    if re.search(r"\bunits?\b", ql) and R:
        return h_units(db, q)
    if re.search(r"\bmissing\b|\bnull\b|\bblank\b|\bempty\b", ql):
        return h_missing(db, q)
    if "join" in ops:
        return h_join(db, q)
    if _cellref(q) and R and not cs:
        return h_cell_vs_csv(db, q)
    if re.search(V() + r"\s*=\s*" + V() + r"\s*\+\s*\d+\s*[×x*]\s*" + V(), q, re.I):
        return h_identity(db, q)
    if len(rws) >= 2 and len(R) >= 2 and not cs:
        return h_alpha(db, q)
    if rws and "share" in ops:
        return h_row_geom(db, q)
    if re.search(V() + r"\s*(?:≤|<=|<|≥|>=|>)\s*" + NUM, q, re.I) and _vars_in(re.sub(r"\s*(?:≤|<=|<|≥|>=|>).*", "", q), RESP):
        return h_cap(db, q)
    pr = _cmp_pair(q)
    if pr and not cs:
        return h_compare_y(db, q, *pr)
    if len(R) >= 2 and not cs and not rws and re.search(_MIN, ql):
        return h_pareto(db, q)
    if "total" in ops and R and not cs:
        return h_sum(db, q)
    if "sheet" in ql and "count" in ops and not R and not F:
        return h_sheet(db, q)
    if _vrange(q) and ("count" in ops or re.search(r"\bgroup|\bdistinct\b", ql)):
        return h_templates(db, q)
    if len(F) >= 2 and "count" in ops and not cs:
        return h_x1_x2(db, q) if "per" in ops else h_pairs(db, q)
    if len(F) == 1 and not R and not cs:
        if "count" in ops and re.search(r"\bevery\b|\ball\b|\bgroup", ql):
            return h_groups_except(db, q)
        if "count" not in ops and not re.search(NUM, re.sub(V(), " ", q)):
            return h_codes(db, q)
        return None
    if varied and "change" in ops:
        return h_change(db, q, fixed, varied)
    if varied and fixed and re.search(r"\bcompare\b|\bmatch\w*", ql):
        return h_matched_compare(db, q, fixed, varied)
    if "mean" in ops and len(cs) >= 2 and len({k for k, _ in cs}) == 1:
        return h_group_mean(db, q)
    if fixed and "max" in ops and "min" in ops:
        return h_spread(db, q)
    if fixed and re.search(_MIN, ql):
        return h_lowest(db, q)
    return None


# ---------------------------------------------------------------- plain-table mode (no catalogue)
# Binds headers by EN/DE word-piece hints when no variable catalogue ships (6+ must bind, else None); coded names (X1..Y2) stay unbound -> None.
# wall/roof before surface so "wall_surface" binds to wall, not to the envelope surface
_PROLE = [("glazdist", r"distribut|verteil"), ("glaz", r"glaz|verglas|fenster|window"),
          ("heat", r"heat|heiz"), ("cool", r"cool|kueh|kuhl"),
          ("orient", r"orient|ausricht|facing|aspect"), ("compact", r"compact|kompakt"),
          ("wall", r"wall|wand"), ("roof", r"roof|dach"), ("surface", r"surface|oberfl"),
          ("height", r"height|hoehe|hohe")]


def _pfold(s):
    s = str(s or "").replace("ß", "ss")
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "ae"), ("Ö", "oe"), ("Ü", "ue")):
        s = s.replace(a, b)
    return s.lower()


def _proles(heads):
    out = {}
    for i, h in enumerate(heads):
        k = _pfold(h)
        for role, rx in _PROLE:
            if re.search(rx, k):
                out.setdefault(role, []).append(i)
                break
    return {r: v[0] for r, v in out.items() if len(v) == 1}


@lru_cache(maxsize=4)
def _plain(path: str):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    if len(rows) < 3:
        return None
    heads, body = rows[0], [r for r in rows[1:] if any(c.strip() for c in r)]
    roles = _proles(heads)
    if len(roles) < 6:  # role words are hints only; too few bound headers -> leave the file to other packs
        return None
    try:
        cols = {r: [float(b[i]) for b in body] for r, i in roles.items()}
    except (ValueError, IndexError):
        return None
    return heads, roles, cols, len(body)


def _plain_pick(files):
    if _catalogue(files)[0]:
        return None
    db = _csv(files)
    if not db or len([p for p in files if p.suffix.lower() == ".csv"]) != 1:
        return None
    try:
        return db if _plain(str(db)) else None
    except Exception:
        return None


def _plain_answer(q, db):
    heads, roles, cols, n = _plain(str(db))
    ql = _pfold(q)
    ops = set(lib_ops.ops_of(q))
    named = []
    for role, rx in _PROLE:
        if re.search(rx, ql) and role in roles:
            if role == "glaz" and "glazdist" in named:
                continue
            named.append(role)
    loads = [r for r in named if r in ("heat", "cool")]
    feats = [r for r in named if r not in ("heat", "cool")]
    nums = [float(x) for x in re.findall(r"(?<![\w.])(-?\d+(?:\.\d+)?)(?!\w|\.\d)", q)]
    src = db.name.split("__")[-1]
    ev = lambda what: [f"{_sid(db)} | {src} | {what}"]
    if "count" in ops and not loads and not ({"max", "min", "mean"} & ops):
        if not feats and not nums:
            return f"{n} rows.", ev(f"n={n}")
        if len(feats) == 1 and len(nums) == 1 and "threshold" not in ops:
            h = heads[roles[feats[0]]]
            k = sum(1 for v in cols[feats[0]] if abs(v - nums[0]) < 1e-9)
            return f"{k} rows with {h} = {nat(nums[0])}.", ev(f"count {h}=={nat(nums[0])}: {k} of {n}")
        return None
    if len(loads) != 1 or feats or nums:
        return None
    h, v = heads[roles[loads[0]]], cols[loads[0]]
    if ops & {"mean"} and not ops & {"max", "min", "total"}:
        return f"Mean {h} = {f2(sum(v) / n)} over {n} rows.", ev(f"mean {h} n={n}")
    if len(ops & {"max", "min"}) == 1 and "mean" not in ops:
        x = max(v) if "max" in ops else min(v)
        return f"{'Maximum' if 'max' in ops else 'Minimum'} {h} = {f2(x)} (row {v.index(x) + 2}).", ev(f"{h} extreme over n={n}")
    return None


def answer(question, context, files):
    """Unknown or unsupported questions return None (the row falls back to the base model)."""
    try:
        if not _bind(files):
            pdb = _plain_pick(files)
            res = _plain_answer(str(question or "").replace("−", "-"), pdb) if pdb else None
            return {"answer": res[0], "evidence": res[1]} if res else None
        return _answer(question, context or "", files)
    except Exception:
        return None


def _answer(question, context, files):
    if not _bind(files):
        return None
    db = Ctx(files, context)
    q = question.replace("−", "-")
    a = _route(db, q)
    if not a:
        return None
    if not db.ev:
        db.ex(f"{col_letter(0)}1:{col_letter(len(COLS) - 1)}{db.rows[-1]['row']}", "full data table")
    return {"answer": a, "evidence": db.ev}
