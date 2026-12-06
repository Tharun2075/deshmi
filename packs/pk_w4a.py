"""Pack: city tree register + derived tree inventory (point GeoJSONs, CAD/3D views, WFS hits XML,
publisher metadata, reading guide).

Every number is computed from the files at run time; every parameter (tree IDs, radii, years,
street names) is parsed from the question at run time. File roles are decided from content.
"""
import collections, json, math, pathlib, re

import numpy as np
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform as sh_transform
from shapely.validation import explain_validity

from packs import lib_schema, lib_ops

_CACHE = {}
_EPSG = None  # planar target CRS of the current call, set by _use_crs() from question/context/files
_T = None
_TCACHE = {}
_EPSG_RX = re.compile(r"\bEPSG\s*[:=]?\s*(\d{4,6})\b", re.I)
_GEOG = {"4326", "4258", "4979", "4269", "4171"}  # geographic (degree) CRSs, never a planar target


def _planar_codes(txt):
    return [c for c in _EPSG_RX.findall(txt or "") if c not in _GEOG]


def _crs_from(q, context, S):
    """Planar CRS: EPSG code stated in question+context, else in the reading guide / metadata, else UTM of the data."""
    for txt in (f"{q} {context or ''}", S.get("guide", ""), json.dumps(S.get("meta_reg") or {}), json.dumps(S.get("meta_inv") or {})):
        c = _planar_codes(txt)
        if c:
            return c[0]
    lon, lat = np.nanmedian(S["LON"]), np.nanmedian(S["LAT"])
    if not (np.isfinite(lon) and np.isfinite(lat)):
        return "3857"
    zone = int((lon + 180) // 6) % 60 + 1
    return f"{326 if lat >= 0 else 327}{zone:02d}"


def _use_crs(S, epsg):
    global _EPSG, _T
    if epsg not in _TCACHE:
        _TCACHE[epsg] = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    _EPSG, _T = epsg, _TCACHE[epsg]
    xy = S.setdefault("_xy", {})
    if epsg not in xy:
        xy[epsg] = _T.transform(S["LON"], S["LAT"])
    S["RX"], S["RY"] = xy[epsg]


# ---------- roles ----------
def _head(p, n=6000):
    try:
        with open(p, "r", errors="ignore") as f:
            return f.read(n)
    except Exception:
        return ""


_LC = {}


def _layer(p):
    """(property keys, geometry type, coordinate dimension) of a GeoJSON layer, read from its content."""
    p = str(p)
    if p not in _LC:
        try:
            fs = json.load(open(p)).get("features") or []
        except Exception:
            fs = []
        ks = set()
        for f in fs[:200]:
            ks |= set((f.get("properties") or {}).keys())
        g = next((f.get("geometry") for f in fs if f.get("geometry")), None) or {}
        c = g.get("coordinates")
        while isinstance(c, list) and c and isinstance(c[0], list):
            c = c[0]
        _LC[p] = (ks, str(g.get("type") or ""), len(c) if isinstance(c, list) else 0) if fs else None
    return _LC[p]


def _roles(files):
    """Roles from structure: two point layers sharing keys (one carries a street field), polygon layers keyed
    like them (3D one = parts), metadata JSONs split by which layer's own keys they mention."""
    r, pts, polys, metas = {}, [], [], []
    for p in files:
        p = pathlib.Path(p)
        s = p.suffix.lower()
        if s == ".geojson":
            L = _layer(p)
            if L:
                (pts if L[1].endswith("Point") else polys).append((p, L[0], L[2]))
        elif s == ".xml":
            if "numberOfFeatures" in _head(p, 3000):
                r["xml"] = p
        elif s == ".json":
            try:
                d = json.load(open(p))
            except Exception:
                continue
            if isinstance(d, dict) and isinstance(d.get("result"), dict):
                metas.append((p, json.dumps(d).lower()))
        elif s in (".txt", ".md"):
            r.setdefault("guide", p)
    best = None
    for a in pts:
        for b in pts:
            if a is b or not lib_schema.bind(sorted(a[1]), "street") or lib_schema.bind(sorted(b[1]), "street"):
                continue
            sh = a[1] & b[1]
            if len(sh) >= 3 and lib_schema.bind(sorted(sh), "plant_year") and (best is None or len(sh) > len(best[2])):
                best = (a, b, sh)
    if not best:
        best = _pair_by_key(pts)
    if not best:
        return r
    (r["reg"], rk, _), (r["inv"], ik, _), sh = best
    near = [x for x in polys if len(x[1] & (rk | ik)) >= 2]
    for x in near:
        if x[2] >= 3:
            r.setdefault("parts", x[0])
    flat = sorted((x for x in near if x[2] < 3), key=lambda x: -len(x[1] & sh))
    if flat:
        r["crown"] = flat[0][0]
        rest = sorted(flat[1:], key=lambda x: -len(x[1] & flat[0][1]))
        if rest:
            r["symbol"] = rest[0][0]
    own = {"meta_reg": rk - ik, "meta_inv": ik - rk}
    for p, txt in metas:
        sc = {k: sum(1 for c in v if c.lower() in txt) for k, v in own.items()}
        k = max(sc, key=sc.get) if sc["meta_reg"] != sc["meta_inv"] else ("meta_inv" if "meta_reg" in r else "meta_reg")
        r.setdefault(k, p)
    return r


def _keyvals(p, k):
    try:
        fs = json.load(open(p)).get("features") or []
    except Exception:
        return set()
    return {str(v) for v in ((f.get("properties") or {}).get(k) for f in fs) if v not in (None, "")}


def _pair_by_key(pts):
    """fallback pair: the attribute layer (binds a planting year) and a second point layer that shares an id
    key with it, the shared values overlapping for at least half of the smaller layer"""
    out = []
    for a in pts:
        if not lib_schema.bind(sorted(a[1]), "plant_year"):
            continue
        for b in pts:
            if a is b or lib_schema.bind(sorted(b[1]), "plant_year"):
                continue
            for k in sorted(a[1] & b[1]):
                va, vb = _keyvals(a[0], k), _keyvals(b[0], k)
                if va and vb and len(va & vb) >= 0.5 * min(len(va), len(vb)) and len(va) >= 0.9 * len(_keyvals(a[0], k) or [1]):
                    out.append((a, b, a[1] & b[1]))
                    break
    return out[0] if len(out) == 1 else None


_C = {}
_SS = {}


def _bind4(S):
    """Column map from structure and lib_schema concepts; nothing is named by its source header."""
    def keys(rows):
        ks = []
        for p in rows[:200]:
            ks += [k for k in p if k not in ks]
        return ks
    def vals(rows, k):
        return [p.get(k) for p in rows[:5000] if p.get(k) not in (None, "")]
    def uq(rows, k):
        v = vals(rows, k)
        return len(set(map(str, v))) / max(len(v), 1)
    def num(rows, k):
        v = vals(rows, k)
        return bool(v) and all(isinstance(x, (int, float)) for x in v[:50])
    reg, inv = S["reg"], S["inv"]
    rk, ik = keys(reg), keys(inv)
    sh = [k for k in rk if k in ik]
    C = {}
    C["id"] = max((k for k in sh if vals(reg, k) and not num(reg, k)), key=lambda k: uq(reg, k), default=None)
    C["oid"] = max((k for k in sh if num(reg, k) and all(isinstance(x, int) for x in vals(reg, k)[:50])),
                   key=lambda k: uq(reg, k), default=None)
    C["gdo"] = next((k for k in sh if not vals(reg, k)), None)
    base = {C["oid"], C["gdo"], C["id"]}
    ck = keys([f.get("properties") or {} for f in S.get("crown", [])])
    sk = keys([f.get("properties") or {} for f in S.get("symbol", [])])
    pk = keys([f.get("properties") or {} for f in S.get("parts", [])])
    C["link"] = next((k for k in ck if k in sk and k not in base), None)
    C["name"] = next((k for k in sk if k in rk and k not in base), None)
    pre = lambda a, b: len(__import__("os").path.commonprefix([a, b]))
    C["namelat"] = max((k for k in rk if C["name"] and k != C["name"] and not num(reg, k)),
                       key=lambda k: pre(k, C["name"]), default=None)
    io = [k for k in ik if k not in rk]
    C["uuid"] = next((k for k in io if any(re.fullmatch(r"\{?[0-9A-Fa-f]{8}-[0-9A-Fa-f-]{27}\}?", str(x)) for x in vals(inv, k)[:50])), None)
    for c, con in (("year", "plant_year"), ("genus", "genus"), ("street", "street"), ("district", "district"), ("crown", "crown")):
        C[c] = lib_schema.bind(rk, con)
    C["date"] = lib_schema.bind(io, "date")
    po = [k for k in pk if k not in ik]
    pparts = [S["parts"] and [f.get("properties") or {} for f in S["parts"]]][0] or []
    C["part"] = min((k for k in po if not num(pparts, k)), key=lambda k: len(set(map(str, vals(pparts, k)))), default=None)
    C["htot"] = next((k for k in po if num(pparts, k)), None)
    nio = [k for k in io if num(inv, k)]
    C["height"] = next((k for k in nio if C["htot"] and C["htot"].startswith(k)), None) or lib_schema.bind(nio, "height")
    xy = sorted(k for k in nio if k != C["height"])
    C["x"], C["y"] = (xy + [None, None])[:2]
    ro = [k for k in rk if k not in ik and not num(reg, k)]
    C["cat"] = min((k for k in ro if len(set(map(str, vals(reg, k)))) >= 2), key=lambda k: len(set(map(str, vals(reg, k)))), default=None)
    return C


def _P(k):
    return f"features[*].properties.{_C.get(k)}"


def _idset(S):
    if "_idset" not in S:
        S["_idset"] = {str(p.get(_C["id"])) for rows in (S["reg"], S["inv"]) for p in rows}
    return S["_idset"]


def _pkeys(S):
    if "_pkeys" not in S:
        S["_pkeys"] = set(_prefix_keys(S))
    return S["_pkeys"]


def match(files):
    r = _roles(files)
    return "reg" in r and "inv" in r


def _sid(p):
    return pathlib.Path(p).name.split("__")[0]


def _fn(p):
    return pathlib.Path(p).name.split("__", 1)[-1]


def _load(files):
    r = _roles(files)
    key = tuple(sorted(str(v) for v in r.values()))
    if key in _CACHE:
        return _CACHE[key]
    S = {"r": r}
    reg = json.load(open(r["reg"]))
    S["reg"] = [f.get("properties") or {} for f in reg["features"]]
    S["reg_geom"] = [f.get("geometry") for f in reg["features"]]
    lon = np.array([g["coordinates"][0] if g else np.nan for g in S["reg_geom"]], float)
    lat = np.array([g["coordinates"][1] if g else np.nan for g in S["reg_geom"]], float)
    S["LON"], S["LAT"] = lon, lat
    inv = json.load(open(r["inv"]))
    S["inv"] = [f.get("properties") or {} for f in inv["features"]]
    S["inv_geom"] = [f.get("geometry") for f in inv["features"]]
    for k in ("crown", "parts", "symbol"):
        S[k], S[k + "_bbox"] = [], None
        if k in r:
            d = json.load(open(r[k]))
            S[k] = d.get("features", [])
            S[k + "_bbox"] = d.get("bbox")
    S["xml"] = open(r["xml"], errors="ignore").read() if "xml" in r else ""
    for k in ("meta_reg", "meta_inv"):
        try:
            S[k] = json.load(open(r[k])) if k in r else {}
        except Exception:
            S[k] = {}
    S["guide"] = open(r["guide"], errors="ignore").read() if "guide" in r else ""
    S["C"] = _bind4(S)
    _CACHE[key] = S
    return S


# ---------- helpers ----------
def f2(x):
    return f"{x:,.2f}"


def n0(x):
    return f"{int(x):,}"


def _ev(S, which, where, what):
    p = S["r"].get(which)
    if not p:
        return None
    return f"{_sid(p)} | {_fn(p)}, {where} | {what}"


def _walk(o, path="result"):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _walk(v, path)
    elif isinstance(o, str):
        yield path, o


def _snip(S, which, pat, width=230):
    """First sentence in the metadata that matches pat -> (location, sentence)."""
    m = S.get(which) or {}
    root = m.get("result", m)
    for loc, s in _walk(root):
        for sent in re.split(r"(?<=[.!?])\s+|\n+", s):
            if re.search(pat, sent, re.I):
                sent = re.sub(r"<[^>]+>|\*\*|\s+", " ", sent).strip()
                return loc, sent[:width]
    return None, None


def _meta_ev(S, which, pat, ev, what_prefix=""):
    loc, sent = _snip(S, which, pat)
    if sent:
        ev.append(_ev(S, which, loc, f'{what_prefix}"{sent}"'))
    return sent


def _mkey(S, which, *pieces):
    """First metadata result key whose lower-case name contains every piece."""
    r = (S.get(which) or {}).get("result") or {}
    return next((k for k in r if all(p in k.lower() for p in pieces)), None)


def _meta_val(S, which, key):
    m = (S.get(which) or {}).get("result", {})
    v = m.get(key)
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    return v


def _guide_line(S, pat):
    for i, line in enumerate(S["guide"].splitlines(), 1):
        if re.search(pat, line, re.I):
            return i, line.strip()
    return None, None


def _guide_ev(S, pat, ev):
    i, line = _guide_line(S, pat)
    if line:
        ev.append(_ev(S, "guide", f"line {i}", f'"{line[:200]}"'))
    return line


def _ids(q):
    ids = _idset(_SS)
    return [t for t in re.findall(r"[\w.:-]*\w", q) if t in ids or _bare(t) in ids]


def _bare(i):
    pre, sep, rest = str(i).partition("_")
    return rest if sep and pre in _pkeys(_SS) else i


def _reg_idx(S, tid):
    b = _bare(tid)
    if "_reg_index" not in S:
        S["_reg_index"] = {p.get(_C["id"]): i for i, p in enumerate(S["reg"])}
    return S["_reg_index"].get(b)


def _radius(q):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:m|metres|meters|metre|meter)\b", q)
    return float(m.group(1)) if m else None


def _year(q):
    m = re.search(r"(\d{4})\s*(?:or later|or after|and later|onwards|or newer)", q, re.I)
    if not m:
        m = re.search(r"(?:since|from|after)\s+(\d{4})", q, re.I)
    return int(m.group(1)) if m else None


def _asks_concept(q, concept):
    """question has a word sharing a 3-letter stem with a lib_schema concept piece"""
    pieces = [x for grp in lib_schema.CONCEPTS.get(concept, ()) for x in grp if len(x) >= 4]
    return any(len(w) >= 4 and w[:3] == x[:3] for w in re.findall(r"[a-z]+", lib_schema.fold(q)) for x in pieces)


def _ref_year(q, S):
    """Year the question asks about; 'today/now' -> run-time date; else latest metadata update year."""
    m = re.search(r"\b(?:in|by|for|of|from)\s+((?:19|20)\d{2})\b", q) or re.search(r"\b((?:19|20)\d{2})\b", q)
    if m:
        return int(m.group(1))
    ys = [int(y) for k in ("meta_reg", "meta_inv") for y in re.findall(r"((?:19|20)\d{2})", str(_meta_val(S, k, _mkey(S, k, "date", "update")) or ""))]
    return max(ys) if ys else None


_ABBR = r"(?:excl|inkl|bzw|usw|evtl|ca|z\.B|u\.a|d\.h|resp|vgl)\."


def _quote(S, which, pat, width=300):
    """Whole metadata sentence matching pat (German abbreviations kept intact) -> (location, sentence)."""
    m = S.get(which) or {}
    root = m.get("result", m)
    for loc, s in _walk(root):
        t = re.sub(r"<[^>]+>|\*\*|&quot;|\s+", " ", s)
        t = re.sub(_ABBR, lambda x: x.group(0).replace(".", "\u2024"), t)
        for sent in re.split(r"(?<=[.!?])\s+|\s{2,}", t):
            if re.search(pat, sent, re.I):
                return loc, sent.replace("\u2024", ".").strip(" *")[:width]
    return None, None


def _qev(S, which, pat, ev):
    loc, sent = _quote(S, which, pat)
    if sent:
        ev.append(_ev(S, which, loc, f'"{sent}"'))
    return sent


def _py(v):
    try:
        return int(v) if v not in (None, "") else None
    except Exception:
        return None


def _street(q, S):
    if "_streets" not in S:
        c = collections.Counter(p.get(_C["street"]) for p in S["reg"] if p.get(_C["street"]))
        S["_streets"] = c
    c = S["_streets"]
    hits = [s for s in c if s in q]
    if hits:
        return max(hits, key=len), True
    words = [w for w in re.findall(r"[A-ZÄÖÜ][\wäöüß-]{3,}", q) if w not in ("Could", "Which", "Among")]
    best = None
    for w in words:
        cand = [s for s in c if w in s]
        if cand:
            s = max(cand, key=lambda k: c[k])
            if best is None or c[s] > c[best]:
                best = s
    return best, False


def _geomp(g):
    return sh_transform(lambda x, y, z=None: _T.transform(x, y), shape(g))


def _crown_by_id(S, tid):
    b = _bare(tid)
    for i, f in enumerate(S.get("crown", [])):
        if (f.get("properties") or {}).get(_C["id"]) == b:
            return i, f
    return None, None


def _within(S, i, r):
    d = np.hypot(S["RX"] - S["RX"][i], S["RY"] - S["RY"][i])
    return d, np.where(d <= r)[0]


def _anchor(q, S, ev):
    for tid in _ids(q):
        i = _reg_idx(S, tid)
        if i is not None:
            ev.append(_ev(S, "reg", f"features[{_C['id']}={S['reg'][i][_C['id']]}].geometry",
                          f"anchor point {S['reg_geom'][i]['coordinates']} (EPSG:4326), "
                          f"{f2(S['RX'][i])} E / {f2(S['RY'][i])} N in EPSG:{_EPSG}"))
            return i
    return None


def _ctx_ev(S, ev):
    _guide_ev(S, rf"EPSG:{_EPSG}|projected|planar", ev)


def _crs_name(e):
    try:
        from pyproj import CRS
        return CRS.from_epsg(int(e)).name
    except Exception:
        return f"EPSG:{e}"


def _dmy(v):
    s = str(v or "")
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m:
        return int(m.group(3)), int(m.group(2)), int(m.group(1))
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    return tuple(int(x) for x in m.groups()) if m else None


def _freshness(S):
    """(sentence, which-is-older) from the two metadata files' updateInterval and dateLastUpdated."""
    ri, ii = _meta_val(S, "meta_reg", _mkey(S, "meta_reg", "interval")), _meta_val(S, "meta_inv", _mkey(S, "meta_inv", "interval"))
    rd, idt = _meta_val(S, "meta_reg", _mkey(S, "meta_reg", "date", "update")), _meta_val(S, "meta_inv", _mkey(S, "meta_inv", "date", "update"))
    parts = []
    if ri or rd:
        parts.append(f"the register metadata gives updateInterval \"{ri or 'not stated'}\" and dateLastUpdated {rd or 'not stated'}")
    if ii or idt:
        parts.append(f"the inventory metadata gives updateInterval \"{ii or 'not stated'}\" and dateLastUpdated {idt or 'not stated'}")
    a, b = _dmy(rd), _dmy(idt)
    older = None if not (a and b) else ("inv" if b < a else "reg" if a < b else "same")
    return "; ".join(parts), older


_OLDER = {"inv": "so the inventory is the older of the two", "reg": "so the register is the older of the two",
          "same": "so both carry the same last-update date", None: "so the metadata does not date them against each other"}


def _prefix_keys(S):
    by = collections.defaultdict(set)
    for p in S["inv"]:
        m = re.match(r"([A-Za-z0-9]+)_(.+)", str(p.get(_C["id"]) or ""))
        if m:
            by[m.group(1)].add(m.group(2))
    return by


def _origins(S):
    """Per inventory ID prefix: share of its stripped keys that are also register id values."""
    if "_orig" not in S:
        reg = {p.get(_C["id"]) for p in S["reg"] if p.get(_C["id"])}
        S["_orig"] = {k: (len(v & reg) / len(v) if v else 0.0) for k, v in _prefix_keys(S).items()}
    return S["_orig"]


def _reg_prefix(S):
    o = _origins(S)
    return max(o, key=o.get) if o else ""


def _origin_text(S, ev):
    """One sentence per prefix saying where it comes from, measured against the register or quoted from metadata."""
    title = _meta_val(S, "meta_reg", "title") or "the register"
    out = []
    for k, sh in sorted(_origins(S).items(), key=lambda t: -t[1]):
        if sh >= 0.5:
            out.append(f"{f2(100 * sh)}% of the {k}_ keys (prefix stripped) are also register {_C['id']} values, so "
                       f"{k}_ rows come from the register ({title})")
        else:
            q = _quote(S, "meta_inv", rf"\b{re.escape(k)}\b")[1]
            out.append(f"only {f2(100 * sh)}% of the {k}_ keys match the register, so {k}_ rows come from another input"
                       + (f", which the inventory metadata names: \"{q}\"" if q else ""))
            _qev(S, "meta_inv", rf"\b{re.escape(k)}\b", ev)
    return "; ".join(out)


def _ref_txt(S, which, pat):
    s = _quote(S, which, pat)[1]
    return f"\"{s}\"" if s else ""


# ---------- handlers ----------
def h_circle(q, S):
    ev = []
    i = _anchor(q, S, ev)
    r = _radius(q)
    if i is None or r is None:
        return None, []
    d, sel = _within(S, i, r)
    n = len(sel)
    tid = S["reg"][i][_C["id"]]
    yr = _year(q)
    a = (f"Using planar EPSG:{_EPSG} distances from {tid} (register point reprojected from WGS84) with the "
         f"{f2(r)} m boundary included, the circle holds {n0(n)} register records, the anchor included.")
    ev.append(_ev(S, "reg", f"features[*].geometry ({n0(len(S['reg']))} points reprojected to EPSG:{_EPSG})",
                  f"{n0(n)} records with distance <= {f2(r)} m from {tid}"))
    if yr is not None:
        ys = [_py(S["reg"][j].get(_C["year"])) for j in sel]
        k = sum(1 for y in ys if y is not None and y >= yr)
        unk = sum(1 for y in ys if y is None)
        known = n - unk
        pct = 100.0 * k / n if n else 0.0
        a = (f"Of the {n0(n)} register records within {f2(r)} m of {tid} (EPSG:{_EPSG} metres, boundary and anchor "
             f"included), {n0(k)} have a planting year ({_C['year']}) of {yr} or later, which is {f2(pct)}% of all "
             f"selected entries ({n0(k)}/{n0(n)}). {n0(unk)} of the selected records have no planting year and are "
             f"counted in the denominator but not as {yr}-or-later"
             + (f"; as a share of the {n0(known)} with a known year it would be {f2(100.0 * k / known)}%." if known else "."))
        ev.append(_ev(S, "reg", f"features[in circle].properties.{_C['year']}",
                      f"{n0(k)} with {_C['year']} >= {yr}, {n0(unk)} null, of {n0(n)}"))
    else:
        far = float(d[sel].max()) if n else 0.0
        a += f" The farthest selected record lies {f2(far)} m from the anchor."
    _ctx_ev(S, ev)
    return a, [e for e in ev if e]


def h_nearest(q, S):
    ev = []
    i = _anchor(q, S, ev)
    if i is None:
        return None, []
    d = np.hypot(S["RX"] - S["RX"][i], S["RY"] - S["RY"][i])
    d[i] = np.inf
    j = int(np.nanargmin(d))
    dm = float(d[j])
    ties = [int(k) for k in np.where(np.isclose(d, dm, atol=1e-6))[0]]
    tid, oid = S["reg"][i][_C["id"]], S["reg"][j][_C["id"]]
    pj = S["reg"][j]
    a = (f"The nearest other register entry to {tid} is {oid} ({pj.get(_C['name']) or pj.get(_C['namelat'])}, "
         f"{pj.get(_C['street'])}), {f2(dm)} m away in planar EPSG:{_EPSG} metres (both WGS84 points reprojected; "
         f"the anchor itself is excluded).")
    if len(ties) > 1:
        a += " Tied at the same distance: " + ", ".join(S["reg"][k][_C["id"]] for k in ties) + "."
    ev.append(_ev(S, "reg", f"features[{_C['id']}={oid}].geometry",
                  f"{pj[_C['id']]} at {S['reg_geom'][j]['coordinates']}; distance {f2(dm)} m from {tid}"))
    _ctx_ev(S, ev)
    return a, [e for e in ev if e]


def _street_rows(q, S):
    st, exact = _street(q, S)
    rows = [p for p in S["reg"] if p.get(_C["street"]) == st] if st else []
    return st, exact, rows


def h_street(q, S):
    st, exact, rows = _street_rows(q, S)
    if not rows:
        return None, []
    ev = []
    n = len(rows)
    ys = [_py(p.get(_C["year"])) for p in rows]
    unk = sum(1 for y in ys if y is None)
    known = n - unk
    ql = q.lower()
    ev.append(_ev(S, "reg", f'features[{_C['street']}="{st}"].properties', f"{n0(n)} records with exactly this {_C['street']}"))
    if _asks_concept(q, "genus"):
        c = collections.Counter(p.get(_C["genus"]) for p in rows if p.get(_C["genus"]))
        (g, k), *rest = c.most_common()
        second = f" The next is {rest[0][0]} with {n0(rest[0][1])}." if rest else ""
        a = (f"Among the {n0(n)} register entries whose {_C['street']} is exactly \"{st}\", the most common genus "
             f"({_C['genus']}) is {g}, with {n0(k)} entries.{second}")
        ev.append(_ev(S, "reg", f'features[{_C['street']}="{st}"].properties.{_C["genus"]}', f"{g}: {n0(k)}"))
        return a, [e for e in ev if e]
    if _asks_concept(q, "plant_year"):
        yk = [y for y in ys if y is not None]
        rng = f" Known years run from {min(yk)} to {max(yk)}." if yk else ""
        ry = _ref_year(q, S)
        a = (f"{_C['year']} is the planting year, not a germination or birth year: trees are planted as nursery "
             f"stock that is already years old, so {ry if ry else 'the reference year'} minus {_C['year']} is only the time since planting, a lower "
             f"bound on biological age. For \"{st}\" there are {n0(n)} register records; {n0(known)} have a planting "
             f"year and {n0(unk)} have none.{rng} Missing years must stay missing (unknown); filling them with zero "
             f"would invent ages of about two thousand years, and filling with the current year would claim they "
             f"were planted now.")
        ev.append(_ev(S, "reg", f'features[{_C['street']}="{st}"].properties.{_C["year"]}', f"{n0(known)} known, {n0(unk)} null"))
        return a, [e for e in ev if e]
    yr = _year(q)
    if yr is not None and re.search(r"share|percent|proportion|fraction|%", ql):
        k = sum(1 for y in ys if y is not None and y >= yr)
        pct = 100.0 * k / known if known else 0.0
        a = (f"For {_C['street']} exactly \"{st}\", {n0(known)} of the {n0(n)} register entries have a known planting year; "
             f"{n0(k)} of those were planted in {yr} or later, a share of {f2(pct)}% (numerator {n0(k)}, "
             f"denominator {n0(known)}). The {n0(unk)} entries without a planting year are left out of the "
             f"denominator, as asked.")
        ev.append(_ev(S, "reg", f'features[{_C['street']}="{st}"].properties.{_C["year"]}',
                      f"{n0(k)} with {_C['year']} >= {yr} of {n0(known)} known ({n0(unk)} null)"))
        return a, [e for e in ev if e]
    a = (f"For {_C['street']} exactly \"{st}\" the register has {n0(n)} records; {n0(unk)} of them have no planting year "
         f"({_C['year']} empty) and {n0(known)} have one.")
    ev.append(_ev(S, "reg", f'features[{_C['street']}="{st}"].properties.{_C["year"]}', f"{n0(unk)} null, {n0(known)} known"))
    return a, [e for e in ev if e]


def _ns(S):
    c = collections.Counter()
    for p in S["inv"]:
        m = re.match(r"([A-Za-z0-9]+)_", str(p.get(_C["id"]) or ""))
        c[m.group(1) if m else "(none)"] += 1
    return c


def h_uuid(q, S):
    ev = []
    def pre(p):
        return str(p.get(_C["id"]) or "").split("_")[0] if "_" in str(p.get(_C["id"]) or "") else "(none)"
    empty = [p for p in S["inv"] if not str(p.get(_C["uuid"]) or "").strip()]
    ns = collections.Counter(pre(p) for p in empty)
    tot_ns = _ns(S)
    full = [k for k in ns if ns[k] == tot_ns.get(k)]
    clean = bool(empty) and len(full) == len(ns)
    groups = ", ".join(f"{n0(v)} with {k}_ IDs (of {n0(tot_ns.get(k, 0))})" for k, v in ns.most_common())
    if not empty:
        a = f"No inventory row has an empty {_C['uuid']} ({n0(len(S['inv']))} rows checked), so nothing is flagged by that field."
    elif clean:
        filled = [k for k in tot_ns if k not in ns]
        a = (f"No. {n0(len(empty))} of {n0(len(S['inv']))} inventory rows have an empty {_C['uuid']}: {groups}. "
             f"The empty values are exactly the whole {', '.join(k + '_' for k in full)} group"
             + (f", while every {', '.join(k + '_' for k in filled)} row has one" if filled else "")
             + f", so the empty field follows the input source of the row, not its validity. {_origin_text(S, ev)}. "
             f"An empty {_C['uuid']} marks a row that has no key in that source, so these rows must not be removed.")
    else:
        a = (f"Not on that evidence alone. {n0(len(empty))} of {n0(len(S['inv']))} inventory rows have an empty "
             f"{_C['uuid']} ({groups}), and the empty values do not line up with one ID source, so each must be checked "
             f"before any is removed; an empty identifier by itself does not make a tree invalid.")
    ev.append(_ev(S, "inv", f"features[*].properties.{_C['uuid']}", f"{n0(len(empty))} empty; {groups}"))
    ev.append(_ev(S, "inv", f"features[*].properties.{_C['id']}", ", ".join(f"{k}_: {n0(v)}" for k, v in tot_ns.most_common())))
    return a, [e for e in ev if e]


def _keysets(S, bp=None):
    bp = bp or _reg_prefix(S)
    inv = _prefix_keys(S).get(bp, set())
    reg = {p.get(_C["id"]) for p in S["reg"] if p.get(_C["id"])}
    return reg, inv


def h_totals(q, S):
    ev = []
    nr, ni = len(S["reg"]), len(S["inv"])
    c = _ns(S)
    o = _origins(S)
    bp = _reg_prefix(S)
    other = {k: v for k, v in c.items() if k != bp and o.get(k, 0) < 0.5}
    fr, older = _freshness(S)
    big = "inventory" if ni > nr else "register" if nr > ni else None
    a = (f"The register has {n0(nr)} point records and the inventory {n0(ni)}, a difference of {n0(abs(ni - nr))}. ")
    if big == "inventory" and other:
        a += (f"That gap cannot be read as trees planted since the older dataset: the inventory mixes "
              f"{n0(c.get(bp, 0))} {bp}_ rows that come from the register with "
              + ", ".join(f"{n0(v)} {k}_ rows from another input" for k, v in other.items())
              + ", so the difference measures different coverage, not new planting. ")
    else:
        a += ("Without a common source split, the gap alone cannot say whether trees were planted; a difference in "
              "record counts is not a count of new trees. ")
    if fr:
        a += f"On dates, {fr}, {_OLDER[older]}. "
    s1, s2 = None, None
    if s1:
        a += f"The register metadata defines its scope as: \"{s1}\" "
    if s2:
        a += f"The inventory metadata describes its added input as: \"{s2}\""
    ev.append(_ev(S, "reg", "features (count)", f"{n0(nr)} features"))
    ev.append(_ev(S, "inv", "features (count)", f"{n0(ni)} features; " + ", ".join(f"{k}_ {n0(v)}" for k, v in c.most_common())))
    for k in ("meta_reg", "meta_inv"):
        v = _meta_val(S, k, _mkey(S, k, "date", "update"))
        if v:
            ev.append(_ev(S, k, "result.dateLastUpdated", str(v)))
    _qev(S, "meta_reg", r"erfasst", ev)
    _qev(S, "meta_inv", r"Laser.*(?:abgeleitet|automatisch)|automatisch.*abgeleitet", ev)
    return a.strip(), [e for e in ev if e]


def _hits(S):
    m = re.search(r'numberOfFeatures="(\d+)"', S["xml"])
    return int(m.group(1)) if m else None


def h_3dcount(q, S):
    ev = []
    hits, ni = _hits(S), len(S["inv"])
    if hits is None or not ni:
        return None, []
    ratio = hits / ni
    k = round(ratio)
    parts = collections.Counter((f.get("properties") or {}).get(_C["part"]) for f in S.get("parts", []))
    split = None
    if k >= 2 and abs(ratio - k) < 0.05:
        a = (f"The WFS hits response reports {n0(hits)} features in the 3D layer against {n0(ni)} inventory points, "
             f"a ratio of {f2(ratio)}, i.e. {k} 3D features per inventory point. The 3D layer stores tree parts, not "
             f"whole trees" + (f" (the supplied 3D file has a {_C['part']} field with values {', '.join(str(x) for x in parts)})" if parts else "")
             + (f", and the inventory metadata says: \"{split}\"" if split else "")
             + ". The XML is only a count (hits) response, not a census of extra trees.")
    else:
        a = (f"The WFS hits response reports {n0(hits)} 3D features against {n0(ni)} inventory "
             f"points, a ratio of {f2(ratio)}. A hits response is only a feature count, and 3D features need not be one "
             f"per tree" + (f" (the 3D file splits trees by {_C['part']}: {', '.join(str(x) for x in parts)})" if parts else "")
             + (f"; the inventory metadata says: \"{split}\"" if split else "") + ".")
    ev.append(_ev(S, "xml", "wfs:FeatureCollection@numberOfFeatures", f"numberOfFeatures={hits}"))
    ev.append(_ev(S, "inv", "features (count)", f"{n0(ni)} features"))
    if parts:
        ev.append(_ev(S, "parts", f"features[*].properties.{_C['part']}", ", ".join(f"{k}: {n0(v)}" for k, v in parts.items())))
    _guide_ev(S, r"hits|count only|numberOfFeatures", ev)
    return a, [e for e in ev if e]


def h_zspan(q, S):
    ev = []
    fs = S.get("parts", [])
    want = None
    for tid in _ids(q):
        for f in fs:
            b = (f.get("properties") or {}).get(_C["id"])
            if b == tid or _bare(str(b)) == _bare(tid):
                want = f
                break
        if want:
            break
    if want is None:
        return None, []
    p = want["properties"]
    zs = []

    def walk(c):
        if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
            if len(c) >= 3:
                zs.append(float(c[2]))
        elif isinstance(c, (list, tuple)):
            for x in c:
                walk(x)

    walk(want["geometry"]["coordinates"])
    span = max(zs) - min(zs)
    ht = p.get(_C["htot"])
    part = p.get(_C["part"])
    a = f"The supplied {part} geometry for {p.get(_C['id'])} spans {f2(span)} m vertically (max Z {f2(max(zs))} minus min Z {f2(min(zs))})."
    if ht not in (None, ""):
        ht = float(ht)
        a += (f" The whole-tree height attribute {_C['htot']} is {f2(ht)} m, so the {part} covers "
              f"{f2(100.0 * span / ht)}% of it and is {f2(ht - span)} m shorter. The {part} is one part of the "
              f"tree; the rest of the height belongs to the crown part, so the two numbers measure different things.")
    ev.append(_ev(S, "parts", f"features[{_C['id']}={p.get(_C['id'])},{_C['part']}={part}].geometry",
                  f"Z min {f2(min(zs))}, Z max {f2(max(zs))}, span {f2(span)} m"))
    if ht not in (None, ""):
        ev.append(_ev(S, "parts", f"features[{_C['id']}={p.get(_C['id'])}].properties.{_C['htot']}", f"{f2(ht)}"))
    return a, [e for e in ev if e]


def _crown_areas(S):
    ca = S.setdefault("_carea", {})
    if _EPSG not in ca:
        ca[_EPSG] = {}
        for f in S.get("crown", []):
            b = (f.get("properties") or {}).get(_C["id"])
            g = _geomp(f["geometry"])
            ca[_EPSG].setdefault(b, 0.0)
            ca[_EPSG][b] += g.area
    return ca[_EPSG]


def h_crown_cmp(q, S):
    ev = []
    ar = _crown_areas(S)
    ids = [_bare(i) for i in _ids(q)]
    have = [(i, ar[i]) for i in ids if i in ar]
    if not have:
        return None, []
    for i, v in have:
        ev.append(_ev(S, "crown", f"features[{_C['id']}={i}].geometry", f"planar area {f2(v)} m² in EPSG:{_EPSG}"))
    miss = [i for i in ids if i not in ar]
    ms = f" Not found in the crown drawing: {', '.join(miss)}." if miss else ""
    if re.search(r"\b(?:more|less|greater|difference|compare|compared|versus)\b", q, re.I) and len(have) >= 2:
        (a1, v1), (a2, v2) = have[0], have[1]
        d = v1 - v2
        a = (f"{a1}'s supplied crown footprint is {f2(v1)} m² and {a2}'s is {f2(v2)} m² (planar EPSG:{_EPSG}, "
             f"geometry unchanged), so {a1}'s is {f2(d)} m² {'larger' if d >= 0 else 'smaller'}, computed from the "
             f"unrounded areas ({f2(v1)} − {f2(v2)}).{ms}")
        return a, [e for e in ev if e]
    best = max(have, key=lambda t: t[1])
    lst = "; ".join(f"{i} {f2(v)} m²" for i, v in have)
    a = (f"Of the supplied crown footprints ({lst}; planar EPSG:{_EPSG} areas of the unchanged geometry), {best[0]} has "
         f"the largest planar area, {f2(best[1])} m².{ms}")
    return a, [e for e in ev if e]


def h_validity(q, S):
    ev = []
    bad = []
    for k, f in enumerate(S.get("crown", [])):
        g = _geomp(f["geometry"])
        if not g.is_valid:
            bad.append(((f.get("properties") or {}).get(_C["id"]), explain_validity(g), k, g.area))
    n = len(S.get("crown", []))
    if not bad:
        a = f"All {n0(n)} crown polygons are valid in EPSG:{_EPSG}; none fails."
        ev.append(_ev(S, "crown", "features[*].geometry", f"{n0(n)} valid"))
        return a, [e for e in ev if e]
    names = ", ".join(f"{b} ({why})" for b, why, _, _ in bad)
    a = (f"After reprojecting the {n0(n)} crown polygons to EPSG:{_EPSG} without changing them, {n0(len(bad))} fail "
         f"validation: {names}. We should not quietly drop that row: removing it silently understates the union and "
         f"its area. Report the invalid geometry, keep it flagged, and either state the area with that tree excluded "
         f"(saying so) or repair it as an explicit, documented step; the supplied geometry itself stays unchanged.")
    for b, why, k, ar in bad:
        ev.append(_ev(S, "crown", f"features[{k}] ({_C['id']}={b}).geometry", f"is_valid=False: {why}"))
    return a, [e for e in ev if e]


def h_canopy(q, S):
    ev = []
    ar = _crown_areas(S)
    tot = sum(ar.values())
    n = len(S.get("crown", []))
    bb = S.get("crown_bbox")
    gl = _guide_line(S, r"subset|bounded")[1]
    if gl:
        gl = next((x for x in re.split(r"(?<=[.!?])\s+", gl) if re.search(r"subset|bounded", x, re.I)), gl)
    fb = None
    if bb and S.get("crown"):
        from shapely.geometry import box
        try:
            fb = box(*shape({"type": "GeometryCollection", "geometries": [f["geometry"] for f in S["crown"]]}).bounds)
        except Exception:
            fb = None
    bbtxt = (f"The header bbox {bb} is wider than the extent of these features ({', '.join(f'{x:.4f}' for x in fb.bounds)}), "
             if fb is not None and bb and not fb.buffer(1e-9).covers(box(*bb[:4])) else "")
    a = (f"No. The crown drawing holds only {n0(n)} features whose planar areas sum to {f2(tot)} m² (EPSG:{_EPSG}). "
         + bbtxt + (f"and the reading guide says: \"{gl[:240]}\" " if gl and bbtxt else f"The reading guide says: \"{gl[:240]}\" " if gl else "")
         + f"So this sum is the canopy of these {n0(n)} drawn crowns only. It is not the city's "
         f"total canopy cover; that would need the complete layer (or a canopy raster), and overlapping crowns "
         f"would have to be unioned rather than summed.")
    ev.append(_ev(S, "crown", "features[*].geometry", f"{n0(n)} features, summed planar area {f2(tot)} m²"))
    if bb:
        ev.append(_ev(S, "crown", "bbox", str(bb)))
    _guide_ev(S, r"subset|bounded", ev)
    return a, [e for e in ev if e]


def _decimals(fs):
    try:
        c = fs[0]["geometry"]["coordinates"]
        while isinstance(c[0], list):
            c = c[0]
        return max(len(repr(float(v)).split(".")[1]) for v in c[:2])
    except Exception:
        return "few"



def h_crowndiam(q, S):
    ev = []
    vals = [p.get(_C["crown"]) for p in S["reg"]]
    num = []
    for v in vals:
        try:
            num.append(float(v))
        except Exception:
            num.append(None)
    d = _radius(q)
    if d is None:
        m = re.search(r"\b(eight|seven|six|five|ten|nine)\b", q, re.I)
        d = {"five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}.get(m.group(1).lower()) if m else None
    k = sum(1 for v in num if v is not None and d is not None and abs(v - d) < 1e-9)
    nn = sum(1 for v in num if v is None)
    s1 = None
    s2 = None
    dm = re.search(r"(\d+(?:[.,]\d+)?)\s*m\b", s2 or "")
    dflt = float(dm.group(1).replace(",", ".")) if dm else None
    is_dflt = dflt is not None and d is not None and abs(dflt - d) < 1e-9
    a = ("No. " + (f"The publisher metadata says: \"{s1}\" " if s1 else "")
         + (f"It also says: \"{s2}\" " if s2 else "")
         + (f"So a crown diameter of {f2(d)} m in an export is exactly the documented default for trees without a recorded "
            f"diameter, and otherwise only an estimate; it is not a measurement. " if is_dflt else
            f"So a crown diameter of {f2(d) if d is not None else 'that size'} m in an export is at best an estimate "
            f"(or the default), not a measurement. ")
         + f"In the register {n0(k)} of {n0(len(num))} records carry "
         f"{_C['crown']} = {f2(d) if d is not None else '?'} and {n0(nn)} have no value.")
    ev.append(_ev(S, "reg", f"features[*].properties.{_C['crown']}", f"{n0(k)} equal to {d}; {n0(nn)} empty"))
    return a, [e for e in ev if e]


def h_crs(q, S):
    ev = []
    diffs, lonlat = [], True
    for p, g in list(zip(S["inv"], S["inv_geom"]))[:: max(1, len(S["inv"]) // 2000)]:
        try:
            lo, la = g["coordinates"][:2]
            lonlat = lonlat and abs(lo) <= 180 and abs(la) <= 90
            X, Y = _T.transform(lo, la)
            diffs.append(math.hypot(X - float(p[_C["x"]]), Y - float(p[_C["y"]])))
        except Exception:
            pass
    mx = max(diffs) if diffs else float("nan")
    nm = _crs_name(_EPSG)
    if diffs and mx < 5:
        xy = (f"The x and y attributes are planar coordinates in EPSG:{_EPSG} ({nm}, metres): the geometry reprojected "
              f"to that system matches them to within {f2(mx)} m over {n0(len(diffs))} sampled rows")
    else:
        xy = (f"The x and y attributes do not match the geometry reprojected to EPSG:{_EPSG} ({nm})"
              + (f"; the largest offset over {n0(len(diffs))} sampled rows is {f2(mx)} m" if diffs else "")
              + ", so their system must be confirmed before use")
    a = (f"No. {xy}, while the GeoJSON geometry is "
         + ("WGS84 longitude/latitude in degrees (EPSG:4326). " if lonlat else "in another unit. ")
         + f"Mixing degrees and metres in one distance gives meaningless numbers. Use one system: reproject the geometry "
           f"to EPSG:{_EPSG} (or use x/y throughout) before applying a {f2(_radius(q) or 0)} m threshold.")
    ev.append(_ev(S, "inv", "features[*].properties.x/y vs geometry.coordinates",
                  f"{n0(len(diffs))} sampled rows, max offset {f2(mx)} m after EPSG:4326->{_EPSG}"))
    _guide_ev(S, rf"EPSG:{_EPSG}|projected|planar", ev)
    return a, [e for e in ev if e]


def h_years(q, S):
    ev = []
    ds = collections.Counter(p.get(_C["date"]) for p in S["inv"])
    d0 = ds.most_common(1)[0][0] if ds else None
    dtxt = f"{d0[:4]}-{d0[4:6]}-{d0[6:8]}" if d0 and re.fullmatch(r"\d{8,}", str(d0)) else str(d0)
    years = []
    loc, txt = None, ""
    m = (S.get("meta_inv") or {}).get("result", {})
    for lc, s in _walk(m):
        for mm in re.finditer(r"([A-Za-zÄÖÜäöü0-9 -]{0,40}?)" + re.escape(_C.get("date") or "\0") + r"\s*(\d{4})", s, re.I):
            years.append((mm.group(1).strip(" -:"), int(mm.group(2))))
            loc = loc or lc
    yl = sorted({y for _, y in years})
    ry = _ref_year(q, S)
    a = (f"No. Downloading in {ry} does not make the inventory's positions and heights {ry} observations. The "
         f"inventory rows carry {_C['date']} {d0} ({dtxt}), and the metadata gives the input states as "
         + (", ".join(f"{(s or 'input')} {y}" for s, y in years) if years else "earlier years")
         + f". Mention the input years {', '.join(str(y) for y in yl)} and the {dtxt[:4]} compilation date rather than {ry}.")
    ev.append(_ev(S, "inv", f"features[*].properties.{_C['date']}", ", ".join(f"{k}: {n0(v)}" for k, v in ds.most_common(3))))
    if loc:
        ev.append(_ev(S, "meta_inv", loc, "; ".join(f"{s} {_C['date']} {y}" for s, y in years)[:220]))
    v = _meta_val(S, "meta_inv", _mkey(S, "meta_inv", "date", "update"))
    if v:
        ev.append(_ev(S, "meta_inv", "result.dateLastUpdated", str(v)))
    return a, [e for e in ev if e]


def h_recent(q, S):
    ev = []
    ri, ii = _meta_val(S, "meta_reg", _mkey(S, "meta_reg", "interval")), _meta_val(S, "meta_inv", _mkey(S, "meta_inv", "interval"))
    rd, idt = _meta_val(S, "meta_reg", _mkey(S, "meta_reg", "date", "update")), _meta_val(S, "meta_inv", _mkey(S, "meta_inv", "date", "update"))
    fr, older = _freshness(S)
    c, o, bp = _ns(S), _origins(S), _reg_prefix(S)
    other = {k: v for k, v in c.items() if k != bp and o.get(k, 0) < 0.5}
    start = {"inv": "Start with the register: it is the more recently updated source",
             "reg": "Start with the inventory: it is the more recently updated source",
             "same": "Both sources carry the same last-update date, so neither is newer by the metadata",
             None: "The metadata does not date the two sources against each other"}[older]
    ni, nr = len(S["inv"]), len(S["reg"])
    size = (f"The inventory is bigger ({n0(ni)} vs {n0(nr)} records) because it adds "
            + ", ".join(f"{n0(v)} {k}_ rows from another input" for k, v in other.items())
            + ", not because it is newer; size says nothing about recency." if ni > nr and other else
            f"The record counts ({n0(ni)} inventory vs {n0(nr)} register) say nothing about which is more recent.")
    a = f"{start} ({fr}). {size}" if fr else f"{start}. {size}"
    for k, v, w in (("meta_reg", ri, _mkey(S, "meta_reg", "interval")), ("meta_reg", rd, _mkey(S, "meta_reg", "date", "update")),
                    ("meta_inv", ii, _mkey(S, "meta_inv", "interval")), ("meta_inv", idt, _mkey(S, "meta_inv", "date", "update"))):
        if v:
            ev.append(_ev(S, k, f"result.{w}", str(v)))
    return a, [e for e in ev if e]



def _r_uuid(q, S):
    """the question names the inventory's identifier field by its own header"""
    col = S["C"].get("uuid")
    if not col:
        return False
    return bool(lib_schema.header_terms(q, [col]))


def _r_hits(q, S):
    """a WFS hits count is supplied and the question states that count, or asks a count of the
    parts layer it names by its file name"""
    h = _hits(S)
    if h is None:
        return False
    nums = {int(x.replace(",", "")) for x in re.findall(r"\b\d{1,3}(?:,\d{3})+\b|\b\d+\b", q)}
    return h in nums or ("count" in lib_ops.ops_of(q) and bool(S["r"].get("parts")) and _names_layer(q, "parts", S))


ROUTES = [
    (_r_uuid, h_uuid),
    (r"\beasting|\bnorthing|\bdegrees\b|\bx\b.{0,12}\by\b", h_crs),
    (r"nearest|closest", h_nearest),
    (_r_hits, h_3dcount),
    (r"vertical (?:extent|span|range)|\bheight range\b|\brange of (?:the )?heights?\b", h_zspan),
    (r"invalid|validat", h_validity),
    (r"\bsum\w*\b.*\bareas?\b|total area", h_canopy),
    (r"larger than|smaller than|largest|smallest", h_crown_cmp),
    (r"diameter", h_crowndiam),
    (r"within\s+[\d.]+\s*m|radius", h_circle),
    (r"\b(?:recent|newer|newest|latest)\b", h_recent),
    (r"\byears\b|observations?", h_years),
    (r"totals|record counts", h_totals),
]


# ---------------------------------------------------------------- simple register family (count / difference / category / year threshold)
_CMP = {"before": "<", "earlier": "<", "prior": "<", "after": ">", "later": ">", "since": ">=", "from": ">="}


def _year_cmp(q):
    m = re.search(r"\b(\w+)\s+(?:than\s+)?(1[5-9]\d\d|20\d\d)\b", q, re.I)
    w = m.group(1).lower() if m else None
    return (_CMP[w], int(m.group(2))) if w in _CMP else None


def _cat_value(q, S):
    """(column, value) when a question token equals a value of exactly one repeated text column of the register"""
    rows = S["reg"]
    toks = set(re.findall(r"[\w-]+", q))
    hits = set()
    for k in {k for p in rows[:200] for k in p}:
        if k == _C.get("id"):
            continue
        vals = [str(p.get(k)) for p in rows if isinstance(p.get(k), str) and p.get(k).strip()]
        if not vals or len(set(vals)) > len(vals) // 2:
            continue
        hits |= {(k, t) for t in toks if t in set(vals) and len(t) >= 2}
    return hits.pop() if len(hits) == 1 else None


def _names_layer(q, which, S):
    """the question names this layer by a word of its file name"""
    st = [t for t in lib_schema.tokens(pathlib.Path(S["r"][which]).stem) if len(t) >= 4 and t.isalpha()]
    return any(w[:5] == t[:5] for w in lib_schema.tokens(q) if len(w) >= 5 for t in st)


def h_simple(q, S):
    ops = set(lib_ops.ops_of(q))
    if "count" not in ops or ops & {"share", "nearest", "within", "per", "mean", "total"}:
        return None, []
    rows, n = S["reg"], len(S["reg"])
    yc = _year_cmp(q)
    if yc:
        col = _C.get("year")
        if not col:
            return None, []
        op, y = yc
        f = {"<": lambda v: v < y, ">": lambda v: v > y, ">=": lambda v: v >= y}[op]
        k = sum(1 for p in rows if _py(p.get(col)) is not None and f(_py(p.get(col))))
        return (f"{n0(k)} register trees have {col} {op} {y} (of {n0(n)}).",
                [_ev(S, "reg", _P("year"), f"{col} {op} {y}: {n0(k)} features")])
    if "difference" in ops or re.search(r"\bno\s+match", q, re.I):
        key = _C.get("id")
        if not key or not _names_layer(q, "inv", S):
            return None, []
        reg = {str(p.get(key)) for p in rows if p.get(key) not in (None, "")}
        inv = {str(p.get(key)) for p in S["inv"] if p.get(key) not in (None, "")}
        k = len(reg - inv)
        return (f"{n0(k)} register trees have no {key} match in the inventory (register {n0(len(reg))}, "
                f"inventory {n0(len(inv))} distinct keys).",
                [_ev(S, "reg", _P("id"), f"{n0(len(reg))} distinct keys"),
                 _ev(S, "inv", _P("id"), f"{n0(len(inv))} distinct keys; {n0(k)} register keys absent")])
    cv = _cat_value(q, S)
    if cv:
        col, v = cv
        k = sum(1 for p in rows if str(p.get(col)) == v)
        return (f"{n0(k)} register trees have {col} = {v}.",
                [_ev(S, "reg", f"features[*].properties.{col}", f"{col} = {v}: {n0(k)} features")])
    if re.findall(r"\b([A-Z][A-Za-z]*\d\w*)", q) or ops & {"threshold", "max", "min", "first", "last"}:
        return None, []
    named = lib_schema.header_terms(q, [k for p in rows[:50] for k in p])
    if _names_layer(q, "inv", S) and not _names_layer(q, "reg", S) and not named:
        return (f"The inventory layer has {n0(len(S['inv']))} records.",
                [_ev(S, "inv", "features (count)", f"{n0(len(S['inv']))} features")])
    if _names_layer(q, "reg", S) and not _names_layer(q, "inv", S) and not named:
        return (f"The register layer has {n0(n)} records.", [_ev(S, "reg", "features (count)", f"{n0(n)} features")])
    return None, []


def _tidy(a):
    return re.sub(r'([.!?])"\.', r'\1"', a)


def answer(question, context, files):
    try:
        global _C, _SS
        S = _load(files)
        _C, _SS = S["C"], S
        q = question or ""
        _use_crs(S, _crs_from(q, context, S))
        st, exact = _street(q, S)
        if exact or (st and _asks_concept(q, "plant_year")):
            a, ev = h_street(q, S)
            if not a:
                return None
            return {"answer": _tidy(a), "evidence": ev}
        for pat, fn in ROUTES:
            if (pat(q, S) if callable(pat) else re.search(pat, q, re.I)):
                a, ev = fn(q, S)
                if not a:
                    return None
                return {"answer": _tidy(a), "evidence": ev}
        a, ev = h_simple(q, S)
        return {"answer": _tidy(a), "evidence": [e for e in ev if e]} if a else None
    except Exception:
        return None
