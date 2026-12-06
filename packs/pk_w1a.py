"""Pack w1a: research-paper PDFs (with HTML copies) that print survey tables.

General table/percent calculators only. Every number comes from the supplied PDFs
at run time; question parameters (percentages, thresholds, units, row words) are
parsed from the question. The operation is picked with lib_ops; a table is chosen
by word overlap between the question and the table's header and row labels.
Questions no operation covers return None, so the row falls back to the base model.
"""
import math
import re
from pathlib import Path

import pdfplumber

from packs import lib_ops, lib_schema

_CACHE = {}
_FIRST = {}


def _sid(p):
    return Path(p).name.split("__")[0]


def _fn(p):
    return Path(p).name.split("__", 1)[-1]


# ---------------------------------------------------------------- text
def _first_page(p):
    p = str(p)
    if p not in _FIRST:
        try:
            with pdfplumber.open(p) as pdf:
                _FIRST[p] = pdf.pages[0].extract_text(x_tolerance=1) or ""
        except Exception:
            _FIRST[p] = ""
    return _FIRST[p]


class Doc:
    def __init__(self, path):
        self.path = path
        self.sid, self.fn = _sid(path), _fn(path)
        self.lines = []  # (page, text)
        with pdfplumber.open(str(path)) as pdf:
            for i, pg in enumerate(pdf.pages, 1):
                for ln in (pg.extract_text(x_tolerance=1) or "").splitlines():
                    self.lines.append((i, ln.strip()))
        self.text = "\n".join(t for _, t in self.lines)

    def find(self, rx, start=0, flags=re.I):
        r = re.compile(rx, flags)
        for i in range(start, len(self.lines)):
            m = r.search(self.lines[i][1])
            if m:
                return i, m
        return None, None

    def find_joined(self, rx, flags=re.I | re.S):
        """Search the running text (line breaks and hyphen splits joined); return (page, match)."""
        joined, starts = [], []
        pos = 0
        for p, t in self.lines:
            starts.append((pos, p))
            joined.append(t)
            pos += len(t) + 1
        s = " ".join(joined)
        m = re.search(rx, s, flags)
        if not m:
            return None, None
        page = 1
        for st, p in starts:
            if st <= m.start():
                page = p
            else:
                break
        return page, m

    def page(self, i):
        return self.lines[i][0]

    def table_label(self, i):
        for j in range(i, -1, -1):
            m = re.match(r"Table (\d+)\.", self.lines[j][1])
            if m:
                return "Table " + m.group(1)
        return ""

    def after(self, head_rx, row_rx, span=14, start=0):
        h, _ = self.find(head_rx, start)
        if h is None:
            return None, None
        r = re.compile(row_rx, re.I)
        for i in range(h + 1, min(h + 1 + span, len(self.lines))):
            m = r.search(self.lines[i][1])
            if m:
                return i, m
        return None, None

    def block(self, head_rx, start=0, stop_rx=r"\(n\s*=\s*\d+\)|^Table \d"):
        """Rows under a table sub-header until the next sub-header."""
        h, hm = self.find(head_rx, start)
        if h is None:
            return None, None, []
        rows = []
        for i in range(h + 1, min(h + 30, len(self.lines))):
            t = self.lines[i][1]
            if re.search(stop_rx, t):
                break
            m = re.match(r"(.+?)\s+(\d+)\s*\(([\d.]+)\)\s*$", t)
            if m:
                rows.append((i, m.group(1).strip(), int(m.group(2)), float(m.group(3))))
        return h, hm, rows

    def ev(self, i, what, table=True):
        lab = self.table_label(i) if table else ""
        loc = f"page {self.page(i)}" + (f", {lab}" if lab else "")
        return f"{self.sid} | {self.fn}, {loc} | {what}"

    def evp(self, page, what):
        return f"{self.sid} | {self.fn}, page {page} | {what}"


def _doc(p):
    k = str(p)
    if k not in _CACHE:
        _CACHE[k] = Doc(p)
    return _CACHE[k]


def _clean(s):
    """Join PDF line-break hyphenation ("passen- gers" -> "passengers") and collapse spaces."""
    return re.sub(r"\s+", " ", re.sub(r"(\w)- (?=[a-z])", r"\1", s or "")).strip()




def _n(n_raw):
    return int(str(n_raw).replace(",", ""))


def _dec(p):
    """Number of decimals a printed percentage uses."""
    s = str(p)
    return len(s.split(".", 1)[1]) if "." in s else 0


def _rnd(k, base, dec):
    return round(k / base * 100, dec)


# ---------------------------------------------------------------- match
def _is_paper_pdf(p):
    if Path(p).suffix.lower() != ".pdf":
        return False
    t = _first_page(p)
    return bool(re.search(r"\bdoi\b", t, re.I)) and bool(re.search(r"abstract|citation|keywords", t, re.I))


def match(files):
    files = [Path(f) for f in files]
    html = [f for f in files if f.suffix.lower() in (".html", ".htm")]
    if len(html) < 2:
        return False
    pdfs = [f for f in files if f.suffix.lower() == ".pdf"]
    if len(pdfs) < 2:
        return False
    return sum(1 for f in pdfs if _is_paper_pdf(f)) >= 2


# ---------------------------------------------------------------- words
_STOP = {"the", "and", "for", "are", "was", "were", "that", "this", "with", "from", "what", "which",
         "how", "many", "much", "does", "did", "can", "you", "your", "their", "they", "them", "has",
         "have", "had", "not", "but", "its", "his", "her", "who", "whom", "whose", "when", "where",
         "would", "should", "could", "into", "than", "then", "there", "these", "those", "paper", "study",
         "table", "report", "number", "count", "share", "percent", "percentage", "total"}


def _words(s):
    return {w for w in lib_schema.tokens(s or "") if len(w) > 2 and not w.isdigit() and w not in _STOP}


def _overlap(qw, s):
    tw = _words(s)
    return sum(1 for w in qw if w in tw or any(t.startswith(w[:5]) for t in tw if len(w) >= 5))


# ---------------------------------------------------------------- paper choice
def _pick(question, context, files):
    """The paper PDF whose first page shares the most words with the question and context."""
    qw = _words(context + " " + question)
    best, bs = None, -1
    for f in files:
        if not _is_paper_pdf(f):
            continue
        s = _overlap(qw, _first_page(f))
        if s > bs:
            best, bs = f, s
    return best


# ---------------------------------------------------------------- tables
_ROW = re.compile(r"^(.+?)\s+([\d,]+)\s*\(\s*(\d+(?:\.\d+)?)\s*%?\s*\)\s*$")
_BASE = re.compile(r"\b[nN]\s*=\s*([\d,]+)")


def _blocks(d):
    """Every run of 'label count (percent)' rows, with the nearest printed base (n = X) above it."""
    out, cur, base, head = [], None, None, ""
    for i, (_p, t) in enumerate(d.lines):
        mb = _BASE.search(t)
        m = _ROW.match(t)
        if m and not mb:
            if cur is None:
                cur = {"head": head, "hi": max(i - 1, 0), "base": base, "rows": []}
                out.append(cur)
            cur["rows"].append((i, m.group(1).strip(), _n(m.group(2)), m.group(3)))
            continue
        cur = None
        if mb:
            base, head = _n(mb.group(1)), t
        elif re.match(r"^table\s+\d", t, re.I):
            base, head = None, t
        elif t:
            head = t if len(t) < 2 * _HEAD else head
    return [b for b in out if len(b["rows"]) >= 2]


def _best_block(d, qw):
    best, bs = None, 0
    for b in _blocks(d):
        s = 2 * _overlap(qw, b["head"]) + max(_overlap(qw, r[1]) for r in b["rows"])
        if s > bs:
            best, bs = b, s
    return best


def _bases(b, k, p):
    """Bases near the printed one for which k/base rounds to the printed percentage p."""
    dec = _dec(p)
    tot = sum(r[2] for r in b["rows"])
    cands = {x for x in (b["base"], tot) if x}
    hi = max(cands | {k}) + 1
    return sorted(x for x in set(range(max(k, 1), hi + 1)) | cands
                  if x >= k and _rnd(k, x, dec) == float(p))


def _ev_block(d, b, extra=""):
    rows = "; ".join(f"{lab} {c} ({p})" for _i, lab, c, p in b["rows"])
    base = f" (n = {b['base']:,})" if b["base"] else ""
    return d.ev(b["hi"], f"{_clean(b['head'])[:_HEAD]}{base}: {rows}{extra}")


_HEAD = 90


# ---------------------------------------------------------------- operation families
def _op_rowsum(q, d, qw):
    """Rows of a table do not add up to the printed base: gap and the base each percentage implies."""
    b = _best_block(d, qw)
    if not b or not b["base"]:
        return None
    tot = sum(r[2] for r in b["rows"])
    i, lab, k, p = max(b["rows"], key=lambda r: (_overlap(qw, r[1]), r[2]))
    fits = _bases(b, k, p)
    if tot == b["base"]:
        ans = (f"The rows add up to the printed base: {' + '.join(str(r[2]) for r in b['rows'])} = {tot:,} = n. "
               f"Nothing is unaccounted for.")
    else:
        which = (f"{tot:,} (the sum of the rows)" if tot in fits else
                 f"{b['base']:,} (the printed base)" if b["base"] in fits else
                 (f"{fits[0]:,}" if fits else "none of the printed totals"))
        ans = (f"The table prints n = {b['base']:,} but its rows ({', '.join(f'{r[1]} {r[2]}' for r in b['rows'])}) "
               f"add to {tot:,}, so {abs(b['base'] - tot):,} responses are unaccounted for "
               f"({b['base']:,} - {tot:,}). The denominator consistent with the printed {p}% for {lab} is {which}: "
               f"{k}/{tot} = {k / tot * 100:.2f}% and {k}/{b['base']} = {k / b['base'] * 100:.2f}%.")
    return {"answer": ans, "evidence": [_ev_block(d, b, f" - rows sum {tot:,}")]}


def _op_lookup(q, d, qw):
    """Count and percentage for the table row(s) the question names."""
    b = _best_block(d, qw)
    if not b:
        return None
    sc = [(_overlap(qw, r[1]), r) for r in b["rows"]]
    top = max(s for s, _r in sc)
    if top == 0 and _overlap(qw, b["head"]) < 2:
        return None
    base = b["base"] or sum(r[2] for r in b["rows"])
    parts = [f"{lab}: {c} ({p}%)" for _i, lab, c, p in b["rows"]]
    ans = f"{_clean(b['head'])[:_HEAD]} (base n = {base:,}) - " + "; ".join(parts) + "."
    return {"answer": ans, "evidence": [_ev_block(d, b)]}


_RANGE = (
    (re.compile(r"^(?:<|less than|under|below)\s*(\d+)"), lambda m: (0, int(m.group(1)))),
    (re.compile(r"^(\d+)\s*(?:-|–|to)\s*(\d+)"), lambda m: (int(m.group(1)), int(m.group(2)) + 1)),
    (re.compile(r"^(?:>|≥|more than|over|above|at least)?\s*(\d+)\s*\+?\D*$"), lambda m: (int(m.group(1)), math.inf)),
)


def _band(lab):
    s = lab.lower().strip()
    for rx, f in _RANGE:
        m = rx.match(s)
        if m:
            return f(m)
    return None


_CMP = re.compile(r"(?:less than|under|below|within|closer than|up to|at most)\s+(\d+(?:\.\d+)?)\s*([a-zA-Z%]+)?")


def _op_bands(q, d, qw):
    """Count below a threshold from banded rows: exact when a band edge sits on it, else min/max bounds."""
    m = _CMP.search(q.lower())
    if not m:
        return None
    T = float(m.group(1))
    best, bs = None, 0
    for b in _blocks(d):
        bands = [(_band(r[1]), r) for r in b["rows"]]
        bands = [(x, r) for x, r in bands if x]
        if len(bands) < 2:
            continue
        s = 2 * _overlap(qw, b["head"]) + len(bands)
        if s > bs:
            best, bs = (b, bands), s
    if not best:
        return None
    b, bands = best
    lo = hi = 0
    straddle = []
    for (a, z), r in bands:
        if z <= T:
            lo += r[2]
            hi += r[2]
        elif a < T:
            hi += r[2]
            straddle.append(f"{r[1]} ({r[2]})")
    base = b["base"] or sum(r[2] for _x, r in bands)
    unit = m.group(2) or ""
    tv = f"{T:g} {unit}".strip()
    if straddle:
        ans = (f"No exact count: the {', '.join(straddle)} band straddles {tv}. The tightest bounds are a minimum of "
               f"{lo} (only the bands entirely below {tv}) and a maximum of {hi} (adding the straddling band), "
               f"out of {base:,}.")
    else:
        ans = f"Yes. The bands entirely below {tv} give an exact count of {lo} of {base:,}."
    return {"answer": ans, "evidence": [_ev_block(d, b)]}


_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _op_pctfit(q, d, qw):
    """Whole-number count k consistent with every percentage in the question, over bases printed in the paper."""
    ps = _PCT.findall(q)
    if not ps:
        return None
    page, m = d.find_joined(re.escape(ps[0]) + r"\s*%")
    if m is None:
        return None
    s = d.text.replace("\n", " ")
    j = s.find(m.group(0)[:len(ps[0])])
    near = s[max(0, j - _WIN): j + _WIN] if j >= 0 else ""
    bases = sorted({_n(x) for x in _BASE_RX.findall(near)
                    if not re.fullmatch(r"(?:19|20)\d\d", x) and _n(x) >= 2}, reverse=True)
    bases = [x for x in bases if x not in {int(float(p)) for p in ps}]
    found = []
    for combo in _combos(bases, len(ps)):
        ks = [k for k in range(0, min(combo) + 1)
              if all(_rnd(k, B, _dec(p)) == float(p) for B, p in zip(combo, ps))]
        if len(ks) == 1:
            found.append((combo, ks))
    if not found:
        return None
    combo, ks = found[0]
    k = ks[0]
    calc = "; ".join(f"{k}/{B} = {k / B * 100:.4f}% which rounds to {p}%" for B, p in zip(combo, ps))
    ans = f"{k}. {calc}. The denominators are {', '.join(f'{B:,}' for B in combo)}, as printed in the paper; no other whole number fits."
    return {"answer": ans, "evidence": [d.evp(page, f"{', '.join(p + '%' for p in ps)} near bases "
                                                    f"{', '.join(str(B) for B in combo)}")]}


_WIN = 900
# a printed base: "n = B", "total of B", "of (the|all) B", "remaining B"
_BASE_RX = re.compile(r"(?:\b[nN]\s*=\s*|total of\s+|\bof\s+(?:the\s+|all\s+)?|remaining\s+)(\d{1,3}(?:,\d{3})+|\d{2,6})\b")


def _combos(bases, n):
    """Ordered base tuples (largest first) to test against n percentages."""
    if n == 1:
        return [(B,) for B in bases]
    out = []
    for i, a in enumerate(bases):
        for b in bases[i + 1:] if n == 2 else []:
            out.append((a, b))
    return out


_ROWSUM = re.compile(r"add(?:s)? up|unaccounted|missing|denominator|do(?:es)? not sum|sum to", re.I)
_FIT = re.compile(r"consistent|whole[- ]number|rounds?|denominators?|single .{0,20}count", re.I)


# ---------------------------------------------------------------- answer
def answer(question, context, files):
    q = question or ""
    try:
        f = _pick(q, context or "", files)
        if f is None:
            return None
        d = _doc(f)
        qw = _words(q)
        ops = lib_ops.ops_of(q)
        plan = []
        if len(_PCT.findall(q)) >= 1 and _FIT.search(q):
            plan.append(_op_pctfit)
        if _ROWSUM.search(q):
            plan.append(_op_rowsum)
        if "threshold" in ops and ({"min", "max"} & set(ops)):
            plan.append(_op_bands)
        if "share" in ops and not _PCT.search(q):
            plan.append(_op_lookup)
        for fn in plan:
            try:
                res = fn(q, d, qw)
            except Exception:
                res = None
            if res and res.get("answer"):
                return res
        return None
    except Exception:
        return None
