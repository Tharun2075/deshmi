"""Source pack w7b: any utility workbook (period rows x demand/sold/purchased columns),
a period x claims workbook, a data-dictionary PDF and a JSON catalogue record.

All values are read from the supplied files at run time; periods, thresholds and
fields are parsed from the question text. Formula cells are evaluated here
(openpyxl keeps no cached value for them).
"""
from __future__ import annotations

import json
import os
import re

from packs import lib_ops, lib_schema, lib_time

# ----------------------------------------------------------------- files

def _fname(p):
    return os.path.basename(str(p))


def _src(p):
    b = _fname(p)
    return b.split("__")[0] if "__" in b else b


def _ev(p, where, what):
    return f"{_src(p)} | {_fname(p)}, {where} | {what}"


def _find(files, ext):
    return [str(f) for f in files or [] if str(f).lower().endswith(ext) and os.path.exists(str(f))]


def _norm_h(v):
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


_H_DEMAND = r"max(?:imum)?\.? ?(?:kva|mva|demand)|peak (?:kva|mva|demand|load)|\bkva\b|\bmva\b"
_H_SOLD = r"\bsold\b|\bsales\b|\bbilled\b|\bdelivered\b"
_H_PURCH = r"purchas|\bbought\b|bulk (?:supply|purchase)|\bimported\b|energy (?:input|received)"
_H_CLAIMS = r"\bclaims?\b"
_H_ENERGY = r"\b[kmg]w\.?h\b"
# question words naming a workbook role when the header words differ (other language, renamed header)
_Q_ROLE = (("kva", r"\bkva\b|\bmva\b|\bdemand\b|\bpeak\s+load\b"), ("sold", _H_SOLD),
           ("purch", r"purchas|\bbought\b|\breceived\b|\bimported\b"))


def _period_rows(ws, hr):
    """True when most labels in some column below the header row look like 'YYYY/YY' periods"""
    for c in range(1, min(ws.max_column, 30) + 1):
        vals = [ws.cell(r, c).value for r in range(hr + 1, min(ws.max_row, hr + 40) + 1)]
        vals = [v for v in vals if v is not None]
        if vals and sum(1 for v in vals if _PERIOD.match(str(v))) >= max(2, 0.6 * len(vals)):
            return c
    return None


def _sheet_kind(path):
    """Return ('util'|'claims'|None, ws, header_row) from header text."""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=False)
    except Exception:
        return None, None, None, None
    for ws in wb.worksheets:
        for r in range(1, 6):
            hs = [_norm_h(ws.cell(r, c).value) for c in range(1, min(ws.max_column, 30) + 1)]
            t = " | ".join(hs)
            sig = sum(1 for p in (_H_DEMAND, _H_SOLD, _H_PURCH) if re.search(p, t))
            if sig >= 2 and re.search(_H_SOLD + "|" + _H_PURCH, t):
                return "util", ws, r, wb
            # headers in another language: a demand unit plus two energy-unit columns, over period rows
            if re.search(_H_DEMAND, t) and len(re.findall(_H_ENERGY, t)) >= 2 and _period_rows(ws, r):
                return "util", ws, r, wb
            if re.search(_H_CLAIMS, t):
                return "claims", ws, r, wb
    return None, None, None, None


def match(files):
    kinds = set()
    for f in _find(files, ".xlsx"):
        k = _sheet_kind(f)[0]
        if k:
            kinds.add(k)
    return "util" in kinds or "claims" in kinds


# ------------------------------------------------------------- loading

_PERIOD = re.compile(r"^\s*(\d{2}|\d{4})\s*/\s*(\d{2}|\d{4})\s*$")
_PCT_KEYS = {"kva_g", "sold_g", "purch_g", "loss", "pf", "lf"}
_LABEL = {
    "kva": "peak kVA demand", "kva_g": "peak-kVA growth", "sold": "energy sold",
    "sold_g": "energy-sold growth", "purch": "energy purchased", "purch_g": "energy-purchased growth",
    "loss": "reported loss percentage", "pf": "power factor",
    "lf": "average monthly load factor", "cust": "number of customer accounts",
    "claims": "average claims figure",
}


def _pkey(label):
    m = _PERIOD.match(str(label))
    if not m:
        return None
    return (m.group(1)[-2:], m.group(2)[-2:])


def _col(i):
    from openpyxl.utils import get_column_letter
    return get_column_letter(i)


def _eval_formula(ws, f, depth=0):
    expr = f.lstrip("=")
    if depth > 5 or not re.fullmatch(r"[A-Z0-9+\-*/(). ]+", expr):
        return None

    def ref(m):
        v = ws[m.group(0)].value
        if isinstance(v, str) and v.startswith("="):
            v = _eval_formula(ws, v, depth + 1)
        if not isinstance(v, (int, float)):
            raise ValueError
        return repr(float(v))
    try:
        e = re.sub(r"\b[A-Z]{1,3}\d+\b", ref, expr)
        if not re.fullmatch(r"[0-9eE+\-*/(). ]+", e) or "**" in e:
            return None
        # e is digits/operators only (checked above), so eval cannot run names or calls
        return float(eval(e, {"__builtins__": {}}, {}))
    except Exception:
        return None


def _load(files):
    D = {"util": None, "claims": None, "dict": None, "dict_txt": "", "cat": None, "cat_obj": None,
         "guide": None, "guide_txt": ""}
    for f in _find(files, ".xlsx"):
        kind, ws, hr, wb = _sheet_kind(f)
        if not kind:
            continue
        cached = None
        try:
            import openpyxl
            cached = openpyxl.load_workbook(f, data_only=True)[ws.title]
        except Exception:
            pass
        heads = {c: str(ws.cell(hr, c).value or "").strip() for c in range(1, ws.max_column + 1)}
        rows = []
        if kind == "util":
            cmap = {}
            for c, h in heads.items():
                hl = h.lower()
                if re.match(r"(?:financial |fiscal )?(?:year|period)\b|fy\b", hl):
                    cmap.setdefault("year", c)
                elif "growth" in hl or "change" in hl:
                    continue
                elif re.search(_H_DEMAND, hl):
                    cmap.setdefault("kva", c)
                elif re.search(_H_SOLD, hl):
                    cmap.setdefault("sold", c)
                elif re.search(_H_PURCH, hl):
                    cmap.setdefault("purch", c)
                elif "loss" in hl:
                    cmap.setdefault("loss", c)
                elif "power factor" in hl:
                    cmap.setdefault("pf", c)
                elif "load factor" in hl:
                    cmap.setdefault("lf", c)
                elif re.search(r"customer|account|consumer|connection", hl):
                    cmap.setdefault("cust", c)
            if "year" not in cmap:
                pc = _period_rows(ws, hr)
                if pc:
                    cmap["year"] = pc
            if "sold" not in cmap and "purch" not in cmap:
                en = [c for c, h in heads.items() if c not in cmap.values() and re.search(_H_ENERGY, h.lower())]
                if len(en) == 2:
                    a, b = (_num_col(ws, hr, c) for c in en)
                    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
                    # energy sold never exceeds energy purchased (losses are not negative)
                    if pairs and all(x >= y for x, y in pairs) and any(x > y for x, y in pairs):
                        cmap["purch"], cmap["sold"] = en
                    elif pairs and all(y >= x for x, y in pairs) and any(y > x for x, y in pairs):
                        cmap["sold"], cmap["purch"] = en
            for b in ("kva", "sold", "purch"):
                if b in cmap and "growth" in heads.get(cmap[b] + 1, "").lower():
                    cmap[b + "_g"] = cmap[b] + 1
            ycol = cmap.get("year", 1)
        else:
            ycol, vcol = 1, 2
            for c, h in heads.items():
                if re.match(r"(?:financial |fiscal )?(?:year|period)\b|fy\b", h.lower()):
                    ycol = c
                elif re.search(r"claim", h.lower()):
                    vcol = c
            cmap = {"year": ycol, "claims": vcol}
        for r in range(hr + 1, ws.max_row + 1):
            lab = ws.cell(r, ycol).value
            if lab is None or not _pkey(lab):
                continue
            rec = {"label": str(lab).strip(), "row": r, "key": _pkey(lab), "formula": {}}
            for k, c in cmap.items():
                if k == "year":
                    continue
                v = ws.cell(r, c).value
                if isinstance(v, str) and v.startswith("="):
                    cv = cached.cell(r, c).value if cached is not None else None
                    rec["formula"][k] = v
                    v = cv if isinstance(cv, (int, float)) else _eval_formula(ws, v)
                elif isinstance(v, str):
                    try:
                        v = float(v.replace(",", ""))
                    except ValueError:
                        v = None
                rec[k] = float(v) if isinstance(v, (int, float)) else None
            rows.append(rec)
        if kind == "util":
            _normalise(rows, cmap, heads)
        D[kind] = {"path": f, "sheet": ws.title, "rows": rows, "cmap": cmap, "heads": heads,
                   "header_row": hr, "max_row": ws.max_row}
    for f in _find(files, ".pdf"):
        try:
            from pypdf import PdfReader
            pages = [re.sub(r"[ \t]+", " ", p.extract_text() or "") for p in PdfReader(f).pages]
        except Exception:
            pages = []
        txt = "\n".join(pages)
        if "kva" in txt.lower() or "load factor" in txt.lower():
            starts, o = [], 0
            for pg in pages:
                starts.append(o)
                o += len(pg) + 1
            D["dict"], D["dict_txt"], D["dict_starts"] = f, txt, starts
    for f in _find(files, ".json"):
        try:
            obj = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        lk = [k for k, v in obj.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)] if isinstance(obj, dict) else []
        if lk:
            D["cat"], D["cat_obj"], D["cat_key"] = f, obj, lk[0]
    for f in _find(files, ".txt"):
        try:
            D["guide"], D["guide_txt"] = f, open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            pass
    return D


def _num_col(ws, hr, c):
    out = []
    for r in range(hr + 1, ws.max_row + 1):
        v = ws.cell(r, c).value
        out.append(float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
    return out


_SI_MULT = {"k": 1e3, "m": 1e6, "g": 1e9}
_SI_UNIT = re.compile(r"\b([kmg])(?:v\.?a|w\.?h)\b")


def _normalise(rows, cmap, heads):
    """Scale energy/demand to kWh/kVA from the unit printed in the header; percent columns to fractions."""
    for k, c in cmap.items():
        h = heads.get(c, "").lower()
        mult = 1.0
        if k in ("sold", "purch", "kva"):
            m = _SI_UNIT.search(h)
            mult = _SI_MULT[m.group(1)] / 1e3 if m else 1.0
        elif k in ("loss", "pf", "lf"):
            vals = [abs(r[k]) for r in rows if r.get(k) is not None]
            mult = 0.01 if vals and max(vals) > 1.5 else 1.0
        if mult != 1.0:
            for r in rows:
                if r.get(k) is not None:
                    r[k] *= mult


# ------------------------------------------------------------- helpers

def _f2(x):
    return f"{x:,.2f}"


def _int(x):
    return f"{int(round(x)):,}" if abs(x - round(x)) < 1e-9 else _f2(x)


def _pct(x):
    return f"{x * 100:.2f}%"


def _fmt(k, v):
    if v is None:
        return "blank"
    if k == "pf":
        return f"{v:.4f} ({v * 100:.2f}%)"
    if k in _PCT_KEYS:
        return _pct(v)
    if k in ("sold", "purch"):
        return f"{_f2(v)} kWh"
    if k == "kva":
        return f"{_f2(v)} kVA"
    if k == "cust":
        return _int(v)
    return _f2(v)


def _join(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _cell(T, rec, k):
    return f"{T['sheet']}!{_col(T['cmap'][k])}{rec['row']}"


def _evc(T, rec, k, what=None):
    v = rec.get(k)
    fx = rec["formula"].get(k)
    extra = f" (formula {fx}, evaluated)" if fx else ""
    return _ev(T["path"], _cell(T, rec, k), what or f"{rec['label']} {T['heads'][T['cmap'][k]]} = {_fmt(k, v)}{extra}")


def _q_periods(q):
    """Period keys in order of mention (full and short labels)."""
    out = []
    for m in re.finditer(r"(?<![\d/])(\d{4}|\d{2})\s*/\s*(\d{4}|\d{2})(?![\d/])", q):
        a, b = m.group(1), m.group(2)
        if len(a) < len(b):
            continue
        k = (a[-2:], b[-2:])
        if k not in out:
            out.append(k)
    return out


def _rec(T, key):
    if not T:
        return None
    for r in T["rows"]:
        if r["key"] == key:
            return r
    return None


def _shared(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def _q_fields(D, q):
    """Field keys whose distinctive header word-pieces appear in the question, in question order.

    A header token counts only when it belongs to one field alone and is not an operation or
    time word (those pick the operation, not the field)."""
    own = {}
    for T in (D.get("util"), D.get("claims")):
        if not T:
            continue
        for k, c in T["cmap"].items():
            if k == "year" or k.endswith("_g"):
                continue
            h = T["heads"].get(c, "")
            for t in set(lib_schema.tokens(h)) | set(re.findall(r"[a-z0-9]+", lib_schema.fold(h))):
                if len(t) >= 3 and t not in lib_schema._STOP and lib_ops.ops_of(t) == ["lookup"] and not lib_time.time_grain(t):
                    own.setdefault(t, set()).add(k)
    own = {t: next(iter(ks)) for t, ks in own.items() if len(ks) == 1}
    words = re.findall(r"[a-z0-9]+", lib_schema.fold(q))
    out = []
    for w in words:
        # a word that fits headers of two fields (e.g. a shared compound stem) names neither
        ks = {k for t, k in own.items() if w == t or (_shared(w, t) >= 4 and _shared(w, t) >= min(len(w), len(t)) - 2)}
        if len(ks) == 1 and next(iter(ks)) not in out:
            out.append(next(iter(ks)))
    U = D.get("util")
    if U:
        fq = lib_schema.fold(q)
        hits = sorted((m.start(), k) for k, rx in _Q_ROLE if k in U["cmap"] and k not in out
                      for m in [re.search(rx, fq)] if m)
        out += [k for _, k in hits]
    return out


def _chrono(T, keys):
    recs = [r for r in (_rec(T, k) for k in keys) if r]
    return sorted(recs, key=lambda r: r["row"])


def _dict_hit(D, word):
    """(definition snippet, 1-based PDF page it starts on or None) for word in the data dictionary."""
    t = D.get("dict_txt") or ""
    idx = [mo.start() for mo in re.finditer(re.escape(word.lower()), t.lower())] if word else []
    if not idx:
        return None, None
    outs = [_dict_snip(t, i) for i in idx]
    j = max(range(len(outs)), key=lambda n: (len(outs[n]) >= 40, -n))
    starts = D.get("dict_starts") or []
    page = sum(1 for st in starts if st <= idx[j]) or None
    return outs[j], page


def _dict_line(D, word):
    return _dict_hit(D, word)[0]


def _dict_loc(page):
    return f"page {page}" if page else "data dictionary"


def _dict_snip(t, i):
    s = re.sub(r"\s+", " ", t[i:i + 400].replace("\xa0", " "))
    # table rows read "<title> <format> <short description> <long description>": keep the descriptions
    fm = re.match(r"([A-Za-z %()/-]{2,40}?) (?:numeric|text|string|integer|date|decimal) (?=[A-Z])", s)
    if fm:
        s = s[:fm.end()].strip() + ": " + s[fm.end():]
        s = s.replace(": ", " | ", 1)
        head, _, body = s.partition(" | ")
        return (head + ": " + re.sub(r"(?<=[a-z.])\s+(?=The )", " ", body))[:220].rsplit(". ", 1)[0].rstrip(".") + "."
    s = re.split(r"(?<=[a-z\)])\s+(?=[A-Z][a-z]+ [a-z(])", s)[0]
    if len(s) > 220:
        cut = max(s.rfind(". ", 0, 220), s.rfind("; ", 0, 220))
        s = s[:cut + 1] if cut > 40 else s[:s.rfind(" ", 0, 220)] + " ..."
    return s.strip()


def _hd(D, k, default):
    """The file's own header for canonical field k (used to find its data-dictionary entry)."""
    for T in (D.get("util"), D.get("claims")):
        if T and k in T["cmap"]:
            h = str(T["heads"].get(T["cmap"][k]) or "").strip()
            if h:
                return h
    return default


def _ev_dict(D, word, what):
    line, page = _dict_hit(D, word)
    if not D.get("dict") or not line:
        return None
    return _ev(D["dict"], _dict_loc(page), f"{what}: \"{line}\"")


_SNIP = 160


def _cat_res(D, pat):
    obj = D.get("cat_obj") or {}
    out = []
    for i, r in enumerate(obj.get(D.get("cat_key") or "") or []):
        t = f"{r.get('name', '')} {r.get('description', '')}"
        if re.search(pat, t, re.I):
            out.append((i, r))
    return out


def _ev_cat(D, i, r, what):
    return _ev(D["cat"], f"{D.get('cat_key')}[{i}] \"{(r.get('name') or '').strip()}\"", what)


# ------------------------------------------------------------- answers

def _a_change(D, q, keys, fields):
    """Values and change between two periods for each asked field."""
    U, F = D["util"], D["claims"]
    sents, ev = [], []
    dirs = {}
    for k in fields:
        T = F if k == "claims" else U
        if not T or k not in T["cmap"]:
            continue
        a, b = _chrono(T, keys)[:2] if len(_chrono(T, keys)) >= 2 else (None, None)
        if not a or a.get(k) is None or b.get(k) is None:
            continue
        va, vb = a[k], b[k]
        d = vb - va
        name = _LABEL[k]
        ev += [_evc(T, a, k), _evc(T, b, k)]
        if k in _PCT_KEYS:
            sents.append(f"The {name} moved from {_pct(va)} in {a['label']} to {_pct(vb)} in {b['label']}, "
                         f"a change of {d * 100:+.2f} percentage points.")
        else:
            unit = {"sold": " kWh", "purch": " kWh", "kva": " kVA"}.get(k, "")
            pc = d / va * 100 if va else None
            gwh = ""
            if k in ("sold", "purch"):
                gwh = f" ({_f2(va / 1e6)} GWh to {_f2(vb / 1e6)} GWh)"
            word = "increase" if d > 0 else "decrease" if d < 0 else "no change"
            s = (f"The {name} went from {_fmt(k, va) if k != 'claims' else _f2(va)} in {a['label']} to "
                 f"{_fmt(k, vb) if k != 'claims' else _f2(vb)} in {b['label']}{gwh}, an absolute {word} of "
                 f"{_f2(abs(d))}{unit}")
            if pc is not None:
                s += f", which is a percentage change of {pc:+.2f}% relative to {a['label']}."
            else:
                s += "."
            g = k + "_g"
            if g in T["cmap"] and b.get(g) is not None and b["row"] == a["row"] + 1:
                s += (f" The workbook stores this growth for {b['label']} as the fraction {b[g]:.4f}, "
                      f"which as an ordinary percentage is {b[g] * 100:.2f}%.")
                ev.append(_evc(T, b, g))
            sents.append(s)
            dirs[k] = d
    if not sents:
        return None
    if len(dirs) >= 2:
        sg = {k: (v > 0) - (v < 0) for k, v in dirs.items()}
        same = len(set(sg.values())) == 1
        desc = _join(f"{_LABEL[k]} {'rose' if s > 0 else 'fell' if s < 0 else 'was flat'}" for k, s in sg.items())
        sents.insert(0, f"Between the two periods the fields moved {'in the same direction' if same else 'in opposite directions'}: {desc}.")
    return " ".join(sents), ev


def _a_values(D, q, keys, fields):
    U, F = D["util"], D["claims"]
    sents, ev = [], []
    for key in keys:
        for k in fields:
            T = F if k == "claims" else U
            r = _rec(T, key)
            if not r or k not in T["cmap"]:
                continue
            ev.append(_evc(T, r, k))
            sents.append(f"For {r['label']}, the {_LABEL[k]} is {_fmt(k, r.get(k)) if k != 'claims' else _f2(r[k])}.")
    if not sents:
        return None
    return " ".join(sents), ev


def _a_revenue(D, q):
    U, F = D["util"], D["claims"]
    ev = []
    money_re = r"tariff|price|revenue|currency|cost|charge|income|amount|cents|c/kwh|[$€£]"
    heads, money = [], []
    for T in (U, F):
        if not T:
            continue
        hs = [h for h in T["heads"].values() if h]
        heads += [h for h in hs if h not in heads]
        money += [(T, h) for h in hs if re.search(money_re, str(h), re.I)]
        ev.append(_ev(T["path"], f"{T['sheet']}!row {T['header_row']}", "column headers: " + "; ".join(map(str, hs))))
    keys = _q_periods(q)
    per = keys[0] if keys else None
    rec = _rec(U, per) if (U and per) else None
    plab = f" for {rec['label']}" if rec else " for the period"
    dict_money = re.search(money_re, D.get("dict_txt") or "", re.I)
    if money:
        s = (f"Partly. The supplied tables carry {_join(chr(34) + str(h) + chr(34) for _T, h in money)}, which can feed a revenue estimate{plab}, "
             "but actual billing revenue also needs the full charge structure by customer class, so check each charge against the tariff before using it.")
    else:
        s = (f"No. The supplied files do not let us calculate actual billing revenue{plab}. "
             f"None of the {len(heads)} column headers ({_join(chr(34) + str(h) + chr(34) for h in heads)}) is a tariff, price, charge or revenue column"
             f"{', and the data dictionary defines no price field' if D.get('dict_txt') and not dict_money else ''}, "
             f"so one concrete missing input is the tariff (price per kWh and charge structure by customer class){plab}.")
    names = " ".join(_fname(f).lower() for f in [U and U["path"], D["claims"] and D["claims"]["path"], D["dict"], D["cat"], D["guide"]] if f)
    extra = []
    for i, r in _cat_res(D, r"tariff|revenue"):
        nm = (r.get("name") or "").strip()
        url = next((v for v in r.values() if isinstance(v, str) and "://" in v), "")
        if os.path.basename(url).lower() and os.path.basename(url).lower() in names:
            continue
        extra.append(f"\"{nm}\"")
        ev.append(_ev_cat(D, i, r, f"catalogue lists \"{nm}\" ({(r.get('description') or '').strip()[:90]}), not among the supplied files"))
    if extra:
        s += (f" The catalogue record lists {_join(extra)}, but those resources are not among the supplied files, "
              "and a catalogue listing is not itself the data, so no price should be invented.")
    return s, ev


def _a_calendar(D, q):
    U = D["util"] or D["claims"]
    T = U
    keys = _q_periods(q)
    r = _rec(T, keys[0]) if keys else (T["rows"][-1] if T else None)
    if not r:
        return None
    ev = [_ev(T["path"], f"{T['sheet']}!{_col(T['cmap']['year'])}{r['row']}", f"period label \"{r['label']}\"")]
    split = r["key"][0] != r["key"][1]
    yr = ("20" + r["key"][1]) if len(r["key"][1]) == 2 else r["key"][1]
    s = (f"{'No' if split else 'Possibly'}. The {'final' if not keys else 'requested'} record is labelled \"{r['label']}\", "
         + (f"a split-year period that spans two calendar years, not \"calendar year {yr}\". " if split else
            "a single-year label. "))
    mon = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    span = re.compile(r"(?:from |runs? (?:from )?|starting )?\d{0,2} ?" + mon + r"\b[^.\n]{0,30}?\b(?:to|until|through|-|–)\s*\d{0,2} ?" + mon, re.I)
    found = None
    for name, path, txt in (("data dictionary", D.get("dict"), D.get("dict_txt") or ""),
                            ("source guide", D.get("guide"), D.get("guide_txt") or ""),
                            ("catalogue notes", D.get("cat"), (D.get("cat_obj") or {}).get("notes") or "")):
        m = span.search(txt) if txt else None
        if m:
            found = (name, path, m.group(0).strip())
            break
    if found:
        s += f"The {found[0]} states the interval as \"{found[2]}\", so the period should be read that way, not as January to December."
        ev.append(_ev(found[1], found[0], f"\"{found[2]}\""))
    else:
        s += ("None of the supplied files states exact start and end dates for the period, so a January-to-December interval is not known; "
              "the label should be kept as published.")
    for i, res in _cat_res(D, r"valid (?:until|from|to)|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b \d{4}|\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"):
        m = re.search(r"valid until ([^.]+)", res.get("description") or "", re.I)
        if m:
            mm = re.search(mon, m.group(1), re.I)
            endm = mm.group(0)[:3].lower() if mm else None
            if endm and endm != "dec":
                s += (f" The catalogue entry \"{(res.get('name') or '').strip()}\" is described as valid until {m.group(1).strip()}, "
                      "a year ending mid-year, which is consistent with a split financial year rather than a calendar year, but it does not fix the interval of this data.")
            else:
                s += (f" The catalogue entry \"{(res.get('name') or '').strip()}\" is described as valid until {m.group(1).strip()}, "
                      "which does not by itself show a split financial year.")
            ev.append(_ev_cat(D, i, res, f"\"{(res.get('description') or '').strip()[:80]}\""))
            break
    if D.get("cat_obj"):
        notes = (D["cat_obj"].get("notes") or "").strip()
        m = re.search(r"available from[^.\n]*", notes, re.I)
        if m:
            ev.append(_ev(D["cat"], "notes", f"\"{m.group(0).strip()}\""))
    return s, ev


_CMP = r"(less than|below|under|up to|at most|not more than|no more than)"


def _q_qty(q):
    """(number, unit word) pairs written in the question, e.g. '350 kWh' -> (350.0, 'kwh')."""
    return [(float(n.replace(",", "")), u.lower()) for n, u in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([A-Za-z]{1,6})\b", q)]


def _cat_limit(D, q):
    """First catalogue entry stating '<comparator> <number> <unit>' in a unit the question also uses."""
    units = {u for _, u in _q_qty(q)}
    for i, r in _cat_res(D, _CMP):
        for m in re.finditer(_CMP + r"\s+(\d[\d,]*(?:\.\d+)?)\s*([A-Za-z]{1,6})\b", r.get("description") or "", re.I):
            if m.group(3).lower() in units:
                return (m.group(1).lower(), float(m.group(2).replace(",", "")), m.group(3)), (i, r)
    return None


def _a_threshold(D, q):
    got = _cat_limit(D, q)
    if not got:
        return None
    (op, t, unit), src = got
    nums = [n for n, u in _q_qty(q) if u == unit.lower()]
    strict = op in ("less than", "below", "under")
    parts = []
    for n in nums:
        ok = n < t if strict else n <= t
        parts.append(f"{_int(n)} {unit} {'satisfies' if ok else 'does not satisfy'} it")
    desc = (src[1].get("description") or "").strip()
    sents = [x.strip() for x in re.split(r"(?<=[.;])\s+", desc) if x.strip()]
    sent = next((x for x in sents if re.search(_CMP, x, re.I)), desc[:_SNIP])
    rest = [x for x in sents if x != sent]
    s = (f"The catalogue entry \"{(src[1].get('name') or '').strip()}\" says: \"{sent}\" This sets a limit of {op} {_int(t)} {unit}, "
         f"which is a strict {'below' if strict else 'up-to'} threshold. Under that test alone, {_join(parts)}"
         f"{' (exactly ' + _int(t) + ' ' + unit + ' is not ' + op + ' ' + _int(t) + ' ' + unit + ')' if strict and t in nums else ''}.")
    if rest:
        s += (f" The entry states further conditions (\"{rest[0][:_SNIP]}\"), which the figure alone does not test, "
              "and a catalogue description does not prove current entitlement.")
    else:
        s += " A catalogue description does not by itself prove current entitlement."
    return s, [_ev_cat(D, src[0], src[1], f"\"{sent}\"")]


def _a_peak_hours(D, q):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else None
    if not r:
        cands = [x for x in U["rows"] if x.get("kva") and x.get("lf")]
        r = cands[-1] if cands else None
    ev = []
    mins = lib_time.parse_duration(q)
    if mins and mins >= 24 * 60:
        hrs = mins / 60
    else:
        y = (r or {}).get("key", ("", ""))[0] or ""
        y = "20" + y if len(y) == 2 else y
        hrs = lib_time.hours_in_year(y) if y.isdigit() else 365 * 24
    kh = str(U["heads"].get(U["cmap"].get("kva"), "") or "peak kVA demand")
    lh = str(U["heads"].get(U["cmap"].get("lf"), "") or "load factor")
    kd = _dict_line(D, kh) or _dict_line(D, "kVA")
    s = ("The peak kVA demand is apparent power, not real power in kW, so multiplying kVA by hours does not give kWh "
         "without the power factor")
    if kd:
        kd2 = re.sub(r"^.*?(?:numeric|text|string|integer|decimal)?:\s*", "", kd) if ":" in kd[:60] else kd
        s += f"; the data dictionary describes the {kh} field as \"{kd2.strip()[:220].rstrip('. ')}\", so it is a single peak demand, not a constant load"
    s += (f"; and the load-factor column is headed \"{lh}\""
          + (", an average of monthly ratios" if re.search(r"average|mean|monthly", lh, re.I) else "")
          + f", so annual peak × {_int(hrs)} h × {re.sub(r'\s*\(%\)', '', lh).lower()} is only an approximation, not an exact annual kWh.")
    for w, what in ((kh, "peak kVA definition"), (lh, "load factor definition"), ("kVA", "peak kVA definition"), ("load factor", "load factor definition")):
        e = _ev_dict(D, w, what)
        if e and e not in ev and not any(what in x for x in ev):
            ev.append(e)
    if r and r.get("kva") and r.get("lf"):
        est = r["kva"] * hrs * r["lf"]
        s += (f" For {r['label']}, {_f2(r['kva'])} kVA × {_int(hrs)} h × {r['lf']:.4f} = {_f2(est)} kVA-hours ({_f2(est / 1e6)} GVAh)")
        ev += [_evc(U, r, "kva"), _evc(U, r, "lf")]
        if r.get("purch") is not None and r.get("sold") is not None:
            s += (f", which matches neither the recorded energy purchased ({_f2(r['purch'] / 1e6)} GWh) "
                  f"nor energy sold ({_f2(r['sold'] / 1e6)} GWh).")
            ev += [_evc(U, r, "purch"), _evc(U, r, "sold")]
        else:
            s += "."
    blanks = [x["label"] for x in U["rows"] if x.get("lf") is None]
    if blanks:
        s += f" The load factor is also blank for {len(blanks)} period{'s' if len(blanks) != 1 else ''} (e.g. {blanks[0]}), so it cannot be applied there at all."
    return s, ev


def _a_pkw(D, q):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else U["rows"][-1]
    if not r:
        return None
    if r.get("kva") is None or r.get("pf") is None:
        miss = _join([_LABEL[k] for k in ("kva", "pf") if r.get(k) is None])
        return (f"For {r['label']} the formula cannot be applied because the {miss} cell is blank, not zero.",
                [_evc(U, r, "kva"), _evc(U, r, "pf")])
    p = r["kva"] * r["pf"]
    s = (f"For {r['label']}, P = {_f2(r['kva'])} kVA × {r['pf']:.4f} = {_f2(p)} kW (about {_f2(p / 1000)} MW). "
         f"This is a hypothetical estimate: peak kVA demand is {_kva_kind(D)}, so it is an approximate real power, "
         "not a metered kW value.")
    ev = [_evc(U, r, "kva"), _evc(U, r, "pf")]
    pl = _dict_line(D, _hd(D, "pf", "power factor")) or _dict_line(D, "power factor")
    if pl:
        s += f" The data dictionary describes the power factor as: \"{pl}\"."
    e = _ev_dict(D, _hd(D, "pf", "power factor"), "power factor definition")
    if e:
        ev.append(e)
    return s, ev


def _a_blank(D, q):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else U["rows"][0]
    if not r:
        return None
    bl = [k for k in ("kva", "kva_g", "sold", "sold_g", "purch", "purch_g", "loss", "pf", "lf", "cust") if k in U["cmap"] and r.get(k) is None]
    ev = [_evc(U, r, k, f"{r['label']} {U['heads'][U['cmap'][k]]} cell is empty") for k in bl]
    zeros = [k for k in ("kva", "sold", "purch", "loss", "pf", "lf", "cust") if k in U["cmap"] and r.get(k) == 0]
    if bl:
        s = (f"No. For {r['label']} the {_join([_LABEL[k] for k in bl])} cell{'s are' if len(bl) != 1 else ' is'} empty in the workbook, "
             "so no value was reported; an empty cell is not a recorded zero and should not be treated as 0.")
    else:
        s = f"For {r['label']} none of the value cells is empty in the workbook, so there is no blank to interpret."
    if zeros:
        s += f" The {_join([_LABEL[k] for k in zeros])} cell{'s hold' if len(zeros) != 1 else ' holds'} an explicit 0, which is a recorded value."
    if r.get("loss") is not None:
        s += f" The loss percentage actually reported for {r['label']} is {_pct(r['loss'])} (stored as {r['loss']:.4f})."
        ev.append(_evc(U, r, "loss"))
    return s, ev


def _a_first_growth(D, q, fields):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else U["rows"][0]
    k = next((f for f in fields if f in ("kva", "sold", "purch")), "kva")
    g = k + "_g"
    if not r or g not in U["cmap"]:
        return None
    first = U["rows"][0]
    prev = [x for x in U["rows"] if x["row"] < r["row"]]
    ev = [_evc(U, r, g), _ev(U["path"], f"{U['sheet']}!row {U['header_row']}", f"header row; first filled period is {first['label']} in row {first['row']}")]
    s = f"The published {_LABEL[g]} for {r['label']} is {_pct(r[g]) if r.get(g) is not None else 'blank'}"
    if r.get(g) is not None:
        s += f" (stored as {r[g]:.4f})"
    if not prev:
        s += (f". It cannot be independently reconstructed from this workbook, because {r['label']} is the first filled period "
              "and there is no preceding peak record to compare with; the figure must be kept as published.")
    else:
        p = prev[-1]
        calc = (r[k] - p[k]) / p[k] if p.get(k) and r.get(k) is not None else None
        s += (f". It can be checked against the preceding period {p['label']}: ({_f2(r[k])} − {_f2(p[k])}) / {_f2(p[k])} = "
              f"{calc * 100:.2f}%." if calc is not None else ". The preceding value is blank, so it cannot be reconstructed.")
        ev.append(_evc(U, p, k))
    return s, ev


def _a_zero_growth(D, q, fields):
    U = D["util"]
    keys = _q_periods(q)
    k = next((f for f in fields if f in ("kva", "sold", "purch")), "kva")
    g = k + "_g"
    r = _rec(U, keys[0]) if keys else None
    if not r:
        cands = [x for x in U["rows"] if x.get(g) == 0]
        r = cands[0] if cands else None
    if not r:
        return None
    prev = [x for x in U["rows"] if x["row"] < r["row"]]
    if not prev:
        return None
    p = prev[-1]
    d = r[k] - p[k]
    pc = d / p[k] * 100
    unit = " kVA" if k == "kva" else " kWh"
    gv = r.get(g)
    s = (f"{'No' if d != 0 else 'Yes'}. The {_LABEL[k]} was {_f2(p[k])}{unit} in {p['label']} and {_f2(r[k])}{unit} in {r['label']}, "
         f"a change of {d:+,.2f}{unit} ({pc:+.4f}%, which rounds to {pc:.2f}%). "
         f"The stored growth for {r['label']} is {_pct(gv) if gv is not None else 'blank'}")
    if gv is None:
        s += ", so there is no stored growth figure to check."
    elif round(gv * 100, 2) == 0 and d != 0:
        s += ", so the 'zero growth' is a rounded figure, not an exactly unchanged value."
    elif round(gv * 100, 2) == 0:
        s += ", and the values are exactly unchanged."
    else:
        s += f", which is not zero; the recomputed change is {pc:.2f}%."
    return s, [_evc(U, p, k), _evc(U, r, k), _evc(U, r, g)]


def _a_count_util(D, q):
    U = D["util"]
    rows = U["rows"]
    s = (f"The electricity sheet has {len(rows)} filled period records, from {rows[0]['label']} (row {rows[0]['row']}) "
         f"to {rows[-1]['label']} (row {rows[-1]['row']}). The sheet's used range extends to row {U['max_row']}, "
         f"but rows after {rows[-1]['row']} hold no period records.")
    ev = [_ev(U["path"], f"{U['sheet']}!{_col(U['cmap']['year'])}{rows[0]['row']}", f"first period label \"{rows[0]['label']}\""),
          _ev(U["path"], f"{U['sheet']}!{_col(U['cmap']['year'])}{rows[-1]['row']}", f"last period label \"{rows[-1]['label']}\""),
          _ev(U["path"], f"{U['sheet']}!rows {rows[-1]['row'] + 1}-{U['max_row']}", "no period labels (sheet dimension longer than data)")]
    return s, ev


def _kva_kind(D):
    """How peak kVA demand is measured, from the data dictionary line for that column (generic wording when absent)."""
    U = D.get("util") or {}
    kh = str((U.get("heads") or {}).get((U.get("cmap") or {}).get("kva"), "") or "kVA")
    line = _dict_line(D, kh) or _dict_line(D, "kVA") or ""
    m = re.search(r"averag\w*[^.]*", line, re.I)
    if not m:
        return "a recorded peak demand"
    ph = m.group(0).strip()
    if len(ph) > 100:
        ph = ph[:100].rsplit(" ", 1)[0]
    return f"a peak demand ({ph.rstrip(',')}, per the data dictionary)"


def _claims_kind(F):
    """Short description of the claims value column, from its header words."""
    h = str(F["heads"][F["cmap"]["claims"]])
    per = re.search(r"per\s+(\w+)", h, re.I)
    if re.search(r"average|mean|avg", h, re.I):
        return f"an average of claims{' per ' + per.group(1) if per else ''} (column \"{h}\")"
    return f"the figure headed \"{h}\""


def _head_kind(h):
    """What a value column holds, read from the words of its own header."""
    h = str(h)
    per = re.search(r"per\s+(\w+)", h, re.I)
    if re.search(r"average|mean|avg", h, re.I):
        return (f"an average{' per ' + per.group(1) if per else ''} (an averaged indicator), "
                "not a count of unique households or of eligible households")
    if re.search(r"number|count|total|no\.", h, re.I):
        return "a count, as its header says"
    return f"the quantity its header names, \"{h}\", with no statement that it counts unique households"


def _a_claims_inventory(D, q):
    F = D["claims"]
    rows = F["rows"]
    h = F["heads"][F["cmap"]["claims"]]
    s = (f"The claims workbook has {len(rows)} records, with period labels {_join(r['label'] for r in rows)}. "
         f"Its value column is headed \"{h}\", so it contains {_head_kind(h)}.")
    ev = [_ev(F["path"], f"{F['sheet']}!{_col(F['cmap']['year'])}{rows[0]['row']}:{_col(F['cmap']['year'])}{rows[-1]['row']}",
              f"{len(rows)} period labels {rows[0]['label']} to {rows[-1]['label']}"),
          _ev(F["path"], f"{F['sheet']}!{_col(F['cmap']['claims'])}{F['header_row']}", f"value header \"{h}\"")]
    return s, ev


def _a_claims_frac(D, q):
    F = D["claims"]
    keys = _q_periods(q)
    r = _rec(F, keys[0]) if keys else next((x for x in F["rows"] if x["claims"] and x["claims"] != int(x["claims"])), None)
    if not r:
        return None
    h = F["heads"][F["cmap"]["claims"]]
    avg = re.search(r"average|mean|avg|per\s+\w+", str(h), re.I) is not None
    frac = r["claims"] != int(r["claims"])
    s = (f"The {r['label']} claims figure is {_f2(r['claims'])}. "
         + (f"That does not make it invalid: the column is headed \"{h}\", so it is an averaged figure, and an average can be fractional. "
            "It was never a count of unique households, so it should not be read as one." if avg else
            f"The column is headed \"{h}\", which names a count, so a {'fractional' if frac else 'whole'} value "
            f"{'is suspect as a household count and should be queried with the publisher' if frac else 'is consistent with a count'}."))
    return s, [_evc(F, r, "claims"), _ev(F["path"], f"{F['sheet']}!{_col(F['cmap']['claims'])}{F['header_row']}", f"header \"{h}\"")]


def _cust_scope(D):
    """(phrase, dictionary line) for what the customer count covers, read from the data dictionary."""
    line = _dict_line(D, _hd(D, "cust", "customer")) or _dict_line(D, "customer") or ""
    body = line.split(": ", 1)[1] if ": " in line else line
    sents = []
    for x in re.split(r"(?<=\.)\s+", body.strip()):
        if x and x not in sents:
            sents.append(x)
    line = " ".join(sents).rstrip(".")
    if re.search(r"residential|household|domestic|dwelling", line, re.I):
        return "the customer count as the data dictionary defines it (\"" + line + "\")", line
    if line:
        return ("all customer accounts as the data dictionary defines them (\"" + line + "\"), with no restriction to households, "
                "so non-residential accounts are included"), line
    return "the customer-account count, which the files do not restrict to households", line


def _a_claims_ratio(D, q):
    U, F = D["util"], D["claims"]
    keys = _q_periods(q)
    fr = ur = None
    for k in keys:
        fr = fr or _rec(F, k)
        ur = ur or _rec(U, k)
    if not fr or not ur or not ur.get("cust"):
        return None
    pc = fr["claims"] / ur["cust"] * 100
    s = (f"Matching {fr['label']} in the claims workbook to {ur['label']} in the utility series, the average claims figure of {_f2(fr['claims'])} "
         f"divided by {_int(ur['cust'])} customer accounts gives {pc:.2f}%. "
         f"That is not a proven coverage rate among eligible households: the numerator is {_claims_kind(F)}, not unique households, "
         f"and the denominator is {_cust_scope(D)[0]}; it is not a count of eligible households. "
         + ("No supplied table counts eligible households." if not any(
             re.search(r"eligib|indigent", str(h), re.I) for T in (U, F) for h in T["heads"].values()) else
            "An eligibility column exists and should be used as the denominator instead."))
    ev = [_evc(F, fr, "claims"), _evc(U, ur, "cust")]
    e = _ev_dict(D, _hd(D, "cust", "customer"), "customer definition")
    if e:
        ev.append(e)
    return s, ev


_OPS = [
    (r"strictly (?:above|greater than|more than|over)|more than|greater than|above|exceed(?:s|ing)?|over", ">"),
    (r"at least|no (?:less|fewer) than|or more|minimum of", ">="),
    (r"strictly (?:below|less than|under)|less than|fewer than|below|under", "<"),
    (r"at most|no more than|or (?:less|fewer)|maximum of|up to", "<="),
]


def _a_screen(D, q):
    U = D["util"]
    conds = []
    for cl in re.split(r"\band\b|(?<!\d),|,(?!\d)|;", q):
        cll = cl.lower()
        fs = [f for f in _q_fields(D, cl) if f != "claims"]
        m = re.search(r"(-?\d[\d,]*(?:\.\d+)?)\s*(%|percent)?", cll)
        if not fs or not m:
            continue
        # comparator: the phrase ending closest before the number, longest phrase wins ties
        best = None
        for pat, o in _OPS:
            for mo in re.finditer(pat, cll[:m.start()]):
                key = (mo.end(), mo.end() - mo.start())
                if best is None or key > best[0]:
                    best = (key, o)
        if best is None:
            for pat, o in _OPS:
                if re.search(pat, cll[m.end():]):
                    best = (None, o)
                    break
        if best is None:
            continue
        op = best[1]
        val = float(m.group(1).replace(",", ""))
        k = fs[0]
        if k in _PCT_KEYS and (m.group(2) or val > 1):
            val = val / 100.0
        conds.append((k, op, val, m.group(0).strip()))
    if not conds:
        return None
    cmp = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}
    keep = []
    for r in U["rows"]:
        if all(r.get(k) is not None and cmp[o](r[k], v) for k, o, v, _ in conds):
            keep.append(r)
    words = {">": "strictly above", ">=": "at least", "<": "strictly below", "<=": "at most"}
    rule = _join(f"{_LABEL[k]} {words[o]} {(_f2(v * 100) + '%') if k in _PCT_KEYS else _int(v)}" for k, o, v, _ in conds)
    if keep:
        det = "; ".join(f"{r['label']} ({', '.join(_fmt(k, r[k]) for k, _, _, _ in conds)})" for r in keep)
        s = f"Applying the hypothetical screen ({rule}) to all {len(U['rows'])} periods, {len(keep)} period label{'s qualify' if len(keep) != 1 else ' qualifies'}: {det}."
    else:
        s = f"Applying the hypothetical screen ({rule}) to all {len(U['rows'])} periods, no period qualifies."
    near = [r for r in U["rows"] if r not in keep and sum(r.get(k) is not None and cmp[o](r[k], v) for k, o, v, _ in conds) == len(conds) - 1]
    if near and len(near) <= 4:
        s += " Periods meeting all but one condition: " + "; ".join(f"{r['label']} ({', '.join(_fmt(k, r.get(k)) for k, _, _, _ in conds)})" for r in near) + "."
    ev = []
    for r in keep:
        for k, _, _, _ in conds:
            ev.append(_evc(U, r, k))
    if not ev:
        ev = [_ev(U["path"], f"{U['sheet']}!{_col(U['cmap'][k])}", f"{U['heads'][U['cmap'][k]]} column screened") for k, _, _, _ in conds]
    return s, ev


def _range_recs(T, keys):
    recs = _chrono(T, keys)
    if len(recs) < 2:
        return recs
    return [r for r in T["rows"] if recs[0]["row"] <= r["row"] <= recs[-1]["row"]]


def _a_pooled(D, q):
    U = D["util"]
    recs = _range_recs(U, _q_periods(q))
    recs = [r for r in recs if r.get("sold") is not None and r.get("purch") is not None]
    if len(recs) < 2:
        return None
    tp = sum(r["purch"] for r in recs)
    ts = sum(r["sold"] for r in recs)
    pooled = (tp - ts) / tp * 100
    hs = [r["loss"] for r in recs if r.get("loss") is not None]
    avg = sum(hs) / len(hs) * 100 if hs else None
    s = (f"For {recs[0]['label']} through {recs[-1]['label']} combined ({len(recs)} periods), total purchases are {_f2(tp)} kWh and total sales {_f2(ts)} kWh, "
         f"so the pooled loss is ({_f2(tp)} − {_f2(ts)}) / {_f2(tp)} = {pooled:.2f}%.")
    if avg is not None:
        s += (f" The simple average of the {len(hs)} reported loss percentages ({_join(_pct(h) for h in hs)}) is {avg:.2f}%, "
              f"so the pooled figure is {abs(pooled - avg):.2f} percentage points {'higher' if pooled > avg else 'lower' if pooled < avg else 'different'} than the simple average"
              f"{'' if abs(pooled - avg) >= 0.005 else ' (effectively equal)'}; the pooled figure weights each year by its purchases.")
    ev = []
    for r in recs:
        ev += [_evc(U, r, "purch"), _evc(U, r, "sold"), _evc(U, r, "loss")]
    return s, ev


def _a_gap(D, q):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else U["rows"][-1]
    if not r or r.get("purch") is None or r.get("sold") is None:
        return None
    g = r["purch"] - r["sold"]
    pc = g / r["purch"] * 100
    s = (f"For {r['label']}, energy purchased was {_f2(r['purch'])} kWh and energy sold {_f2(r['sold'])} kWh, "
         f"so {_f2(g)} kWh ({_f2(g / 1e6)} GWh) of purchased energy was not sold, which is {pc:.2f}% of energy purchased.")
    if r.get("loss") is not None:
        s += f" The workbook's reported loss for that period is {_pct(r['loss'])}."
    ev = [_evc(U, r, "purch"), _evc(U, r, "sold")] + ([_evc(U, r, "loss")] if r.get("loss") is not None else [])
    return s, ev


def _loss_intent(ql, words):
    """question asks for the purchased energy that was not sold (no loss column needed)"""
    seq = ql.split()
    neg = any(a == "not" and b.startswith(("sold", "bill", "deliver")) for a, b in zip(seq, seq[1:]))
    return bool(words & {"loss", "losses", "lost", "minus"}) or neg


def _a_total(D, q, k):
    U = D["util"]
    rs = [r for r in U["rows"] if r.get(k) is not None]
    if len(rs) < 2:
        return None
    t = sum(r[k] for r in rs)
    unit = "kVA" if k == "kva" else "kWh"
    s = (f"Summing {_LABEL.get(k, k)} over all {len(rs)} periods ({rs[0]['label']} to {rs[-1]['label']}) "
         f"gives {_f2(t)} {unit}.")
    return s, [_evc(U, r, k) for r in rs]


def _a_loss_check(D, q):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else None
    if not r or r.get("purch") is None or r.get("sold") is None:
        return None
    calc = (r["purch"] - r["sold"]) / r["purch"] * 100
    pub = r.get("loss")
    s = (f"For {r['label']}, the published loss percentage is {_pct(pub) if pub is not None else 'blank'}, while 100 × ({_f2(r['purch'])} − {_f2(r['sold'])}) / {_f2(r['purch'])} "
         f"gives {calc:.2f}%.")
    if pub is not None and abs(pub * 100 - calc) >= 0.005:
        s += (f" They differ by {abs(pub * 100 - calc):.2f} percentage points, so the source figure of {_pct(pub)} is retained as published "
              "and the recomputed value is shown only as a check.")
    elif pub is not None:
        s += " The two agree to two decimals."
    ev = [_evc(U, r, "loss"), _evc(U, r, "purch"), _evc(U, r, "sold")]
    e = _ev_dict(D, _hd(D, "loss", "loss"), "loss definition")
    if e:
        ev.append(e)
    return s, ev


def _a_per_account(D, q):
    U = D["util"]
    keys = _q_periods(q)
    r = _rec(U, keys[0]) if keys else U["rows"][-1]
    if not r or not r.get("cust") or r.get("sold") is None:
        return None
    v = r["sold"] / r["cust"]
    s = (f"For {r['label']}, energy sold of {_f2(r['sold'])} kWh divided by {_int(r['cust'])} customer accounts is {_f2(v)} kWh per account per year "
         f"(about {_f2(v / 12)} kWh per month). "
         + (f"It should not be presented as average household electricity use: the denominator is {_cust_scope(D)[0]}, and energy sold is "
            + ("not split by sector in the workbook" if not any(re.search(r"residential|household|domestic|commercial|industr", str(h), re.I) for h in U["heads"].values())
               else "split by sector, so only the residential part should be used")
            + ", so the ratio mixes non-residential use into a per-account average."
            if not re.search(r"residential|household|domestic|dwelling", _cust_scope(D)[1], re.I) else
            f"The denominator is {_cust_scope(D)[0]}, so check that energy sold covers the same customers before calling it household use."))
    ev = [_evc(U, r, "sold"), _evc(U, r, "cust")]
    e = _ev_dict(D, _hd(D, "cust", "customer"), "customer definition")
    if e:
        ev.append(e)
    return s, ev


def _a_extreme(D, q, fields):
    k = fields[0] if fields else "sold"
    if "claims" in fields:
        k = "claims"
    T = D["claims"] if k == "claims" else D["util"]
    if not T or k not in T["cmap"]:
        return None
    low = "min" in lib_ops.ops_of(q)
    recs = [r for r in T["rows"] if r.get(k) is not None]
    r = (min if low else max)(recs, key=lambda x: x[k])
    word = "lowest" if low else "largest" if k in ("kva", "claims") else "highest"
    if k == "claims":
        s = f"The {word} reported average claims figure is {_f2(r[k])}, for the period labelled {r['label']}."
    elif k in ("sold", "purch"):
        s = f"The {word} {_LABEL[k]} is in {r['label']}: {_f2(r[k])} kWh, which is {_f2(r[k] / 1e6)} GWh."
    elif k == "kva":
        s = (f"The {word} recorded peak kVA demand is {_f2(r[k])} kVA (about {_f2(r[k] / 1000)} MVA), in {r['label']}. "
             f"This is {_kva_kind(D)} in apparent power, not energy, so it is in kVA and must not be read as kWh like energy sold.")
    else:
        s = f"The {word} {_LABEL[k]} is {_fmt(k, r[k])}, in {r['label']}."
    ties = [x for x in recs if x is not r and x[k] == r[k]]
    if ties:
        s += f" The same value also appears in {_join(x['label'] for x in ties)}."
    return s, [_evc(T, r, k, f"{r['label']} {T['heads'][T['cmap'][k]]} = {_fmt(k, r[k]) if k != 'claims' else _f2(r[k])} ({word} of {len(recs)} periods)")]


def _a_definition(D, q, fields):
    sents, ev = [], []
    for k in fields or ["kva"]:
        word = {"kva": "kVA", "loss": "loss", "pf": "power factor", "lf": "load factor", "cust": "customer",
                "sold": "sold", "purch": "purchased"}.get(k)
        line, page = _dict_hit(D, _hd(D, k, word)) if word else (None, None)
        if not line and word:
            line, page = _dict_hit(D, word)
        if line:
            sents.append(f"The data dictionary describes {_LABEL[k]} as: \"{line}\".")
            ev.append(_ev(D["dict"], _dict_loc(page), f"definition of {_LABEL[k]}"))
    if not sents:
        return None
    return " ".join(sents), ev




def answer(question, context, files):
    try:
        out = _answer(question, context, files)
        if not out or not out.get("answer"):
            return None
        return out
    except Exception:
        return None


def _has_piece(words, pieces):
    return any(w.startswith(p) for w in words for p in pieces)


def _answer(question, context, files):
    """Route by (operation words from lib_ops) x (fields bound to the workbook headers)."""
    D = _load(files)
    q = question or ""
    ql = lib_schema.fold(q)
    words = set(re.findall(r"[a-z]+", ql))
    ops = set(lib_ops.ops_of(q)) - {"lookup"}
    keys = _q_periods(q)
    fields = _q_fields(D, q)
    fs = set(fields)
    num = any(ch.isdigit() for ch in q)
    U, F = D["util"], D["claims"]
    cost = lib_schema.CONCEPTS["cost"][0]
    res = None
    try:
        if U and _has_piece(words, cost):
            res = _a_revenue(D, q)
        elif "calendar" in words or (lib_time.time_grain(q) == "month" and not fs and not keys):
            res = _a_calendar(D, q)
        elif D.get("cat_obj") and num and not (fs - {"claims"}) and _cat_limit(D, q):
            res = _a_threshold(D, q)
        elif U and {"kva", "lf"} <= fs and words & {"hour", "hours", "kwh"}:
            res = _a_peak_hours(D, q)
        elif U and {"pf", "kva"} <= fs and "kw" in words:
            res = _a_pkw(D, q)
        elif U and words & {"blank", "empty", "missing"}:
            res = _a_blank(D, q)
        elif U and (("first" in ops and "change" in ops) or "recompute" in words) and "loss" not in fs:
            res = _a_first_growth(D, q, fields)
        elif U and "zero" in words and "change" in ops:
            res = _a_zero_growth(D, q, fields)
        elif "count" in ops and words & {"record", "records"}:
            res = _a_claims_inventory(D, q) if F and "claims" in fs else _a_count_util(D, q) if U else None
        elif F and "claims" in fs and words & {"fraction", "decimal", "integer", "invalid"}:
            res = _a_claims_frac(D, q)
        elif F and U and {"claims", "cust"} <= fs:
            res = _a_claims_ratio(D, q)
        elif U and len(keys) == 1 and "loss" not in U["cmap"] and _loss_intent(ql, words) and ops & {"share"} | (words & {"rate"}):
            res = _a_gap(D, q)
        elif U and "total" in ops and not keys and len(fs & {"sold", "purch", "kva"}) == 1 and not fs & {"loss", "claims"}:
            res = _a_total(D, q, (fs & {"sold", "purch", "kva"}).pop())
        elif U and "threshold" in ops and num and fs - {"claims"}:
            res = _a_screen(D, q)
        elif U and "loss" in fs and words & {"total", "pooled", "combined"}:
            res = _a_pooled(D, q)
        elif U and ("gap" in words or ("difference" in ops and {"purch", "sold"} <= fs)):
            res = _a_gap(D, q)
        elif U and "loss" in fs and words & {"recompute", "check", "verify", "consistent", "compare"} and len(keys) == 1:
            res = _a_loss_check(D, q)
        elif U and "per" in ops and "cust" in fs:
            res = _a_per_account(D, q)
        elif ops & {"max", "min"} and not keys:
            res = _a_extreme(D, q, fields)
        if res is None and len(keys) >= 2 and fields:
            res = _a_change(D, q, keys, fields)
        if res is None and keys and fields:
            res = _a_values(D, q, keys, fields)
        if res is None and "definition" in words and fields:
            res = _a_definition(D, q, fields)
    except Exception:
        res = None
    if res is None:
        return None
    s, ev = res
    return {"answer": s, "evidence": [e for e in ev if e][:12]}
