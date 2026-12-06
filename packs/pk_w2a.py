"""Source pack: WFS tree-register extracts (one or more point layers) as GeoJSON / GML / GeoPackage,
with XSD field documentation, CSW publisher metadata, WFS capabilities and a source guide.

Columns are bound at run time through lib_schema concepts (crown, trunk, height, plant_year, age,
genus, species, street, district); ids, layer names and prefixes are read from the loaded files.
Every number is read from the files at run time; every parameter is parsed from the question/context.
"""
import json, math, re, sqlite3, collections, pathlib, datetime
from packs import lib_ops, lib_schema

_CACHE = {}


class _Cols(dict):
    """concept -> bound header; an unbound concept maps to a key no record carries, so r.get() is None"""
    def __missing__(self, k):
        return "\0" + k


_C = _Cols()
_IDX = {}


def _keys_of(head):
    """property keys found in a file head (JSON keys or XML element names)"""
    s = head.decode("utf-8", "replace") if isinstance(head, (bytes, bytearray)) else str(head)
    ks = set(re.findall(r'"([A-Za-z_][\w]{1,40})"\s*:', s))
    ks |= {k.split(":")[-1] for k in re.findall(r"<([A-Za-z_][\w:]{1,60})[\s>]", s)}
    return ks


def _top(hs, concept, floor=0.9, skip=()):
    for s, h in lib_schema.scores(list(hs), concept):
        if s >= floor and h not in skip:
            return h
    return None


def _is_tree_cols(cols):
    """a tree register carries a crown and a trunk measure (trunk or its girth; bound by concept, any language)"""
    return bool(_top(cols, "crown") and (_top(cols, "trunk") or _top(cols, "circumference")))


def _head(p, n=400000):
    try:
        with open(p, "rb") as fh:
            return fh.read(n)
    except Exception:
        return b""


def _is_sqlite(p):
    return _head(p, 16).startswith(b"SQLite format 3")


def _gpkg_tables(p):
    try:
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        out = {}
        for (t,) in c.execute("select name from sqlite_master where type='table'"):
            cols = [r[1] for r in c.execute(f'pragma table_info("{t}")')]
            if _is_tree_cols(cols):
                out[t] = cols
        c.close()
        return out
    except Exception:
        return {}


def _is_tree_file(p):
    if _is_sqlite(p):
        return bool(_gpkg_tables(p))
    return _is_tree_cols(_keys_of(_head(p)))


def match(files):
    return any(_is_tree_file(pathlib.Path(f)) for f in files)


# ---------------------------------------------------------------- loading
def _sid(p):
    n = pathlib.Path(p).name
    return (n.split("__", 1)[0], n) if "__" in n else ("SRC", n)


def ev(p, loc, what):
    s, n = _sid(p)
    return f"{s} | {n}, {loc} | {what}"


def _layer_kind(name):
    """'street' when the layer name carries a street word-piece (lib_schema), else 'park'"""
    f = lib_schema.fold(name)
    pieces = [p for slot in lib_schema.CONCEPTS["street"] for p in slot]
    return "street" if any(p in f for p in pieces if len(p) >= 3) else "park"


def _idcol(recs):
    """first property whose values are present and unique on every record"""
    if not recs:
        return "\0id"
    for k in recs[0]:
        if k.startswith("_"):
            continue
        vs = [r.get(k) for r in recs]
        if all(v not in (None, "") for v in vs) and len(set(map(str, vs))) == len(vs):
            return k
    return "\0id"


def _bind_cols(recs):
    """concept -> header map for the loaded records"""
    C = _Cols()
    if not recs:
        return C
    hs = list(dict.fromkeys(k for r in recs for k in r if not k.startswith("_")))  # union: layers may differ in columns
    for con in ("crown", "trunk", "height", "plant_year", "age", "street", "district"):
        h = _top(hs, con)
        if h:
            C[con] = h
    used = set(C.values())
    C["id"] = _idcol(recs)
    gs = [h for s, h in lib_schema.scores(hs, "genus") if s >= 0.8 and h not in used]  # best fit is genus, the next is the local-label genus
    ss = [h for s, h in lib_schema.scores(hs, "species") if s >= 0.9 and h not in used | set(gs)]

    def first(v):
        return str(v).split()[0] if v not in (None, "") and str(v).split() else None

    def fit(g, s, how):
        n = 0
        for r in recs:
            a, b = r.get(g), r.get(s)
            if a in (None, "") or b in (None, ""):
                continue
            n += (first(b) == str(a)) if how == "lead" else (str(a).lower() in str(b).lower() and first(b) != str(a))
        return n
    if gs:
        pairs = sorted(((fit(g, s, "lead"), g, s) for g in gs for s in ss), reverse=True)
        if pairs and pairs[0][0] > 0:
            C["genus"], C["species"] = pairs[0][1], pairs[0][2]
        else:
            C["genus"] = gs[0]
        rest = [g for g in gs if g != C["genus"]]
        if rest:
            C["genus_local"] = rest[0]
            loc = sorted(((fit(rest[0], s, "in"), s) for s in ss if s != C.get("species")), reverse=True)
            if loc and loc[0][0] > 0:
                C["species_local"] = loc[0][1]
    return C


class D:
    pass


def _txt(p):
    try:
        return open(p, encoding="utf-8", errors="replace").read()
    except Exception:
        return ""


def _add_layer(d, kind, lay):
    """Keep every layer: same-kind files with the same trees keep the larger copy, different trees are merged."""
    old = d.layers.get(kind)
    if not old:
        d.layers[kind] = lay
        return
    ik = _idcol(old["recs"])
    a = {r.get(ik) for r in old["recs"]}
    b = {r.get(ik) for r in lay["recs"]}
    if b <= a:
        return
    if a <= b:
        d.layers[kind] = lay
        return
    seen = set(a)
    for r in lay["recs"]:
        if r.get(ik) not in seen:
            r["_i"] = len(old["recs"])
            old["recs"].append(r)
            seen.add(r.get(ik))


def _geom_col(c, t):
    try:
        row = c.execute("select column_name from gpkg_geometry_columns where table_name = ?", (t,)).fetchone()
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    cols = [(r[1], str(r[2] or "").upper()) for r in c.execute(f'pragma table_info("{t}")')]
    return next((x for x, ty in cols if any(k in ty for k in ("POINT", "GEOMETRY", "BLOB"))), None)


def _load(files):
    key = tuple(sorted(str(f) for f in files))
    if key in _CACHE:
        _C.clear()
        _C.update(_CACHE[key].c)
        _IDX.clear()
        _IDX.update(_CACHE[key].by_gisid)
        return _CACHE[key]
    d = D()
    d.layers = {}        # kind -> dict(name, recs=[props+x,y], path, root)
    d.gml = {}           # kind -> (path, text head)
    d.gpkg = {}          # kind -> (path, table)
    d.xsd = {}           # kind -> path
    d.meta = []          # other text files
    d.files = [str(f) for f in files]
    for f in files:
        p = pathlib.Path(f)
        nm = p.name.lower()
        if _is_sqlite(p):
            for t in _gpkg_tables(p):
                d.gpkg[_layer_kind(t)] = (p, t)
            continue
        h = _head(p, 4000)
        hs = h.decode("utf-8", "replace")
        if hs.lstrip().startswith("{") and b"FeatureCollection" in _head(p):
            try:
                j = json.load(open(p, encoding="utf-8"))
            except Exception:
                continue
            feats = j.get("features") or []
            if not feats or not _is_tree_cols(list((feats[0].get("properties") or {}).keys())):
                continue
            fid0 = str(feats[0].get("id", ""))
            lname = fid0.split(".")[0] if "." in fid0 else p.stem.split("__")[-1]
            recs = []
            for i, ft in enumerate(feats):
                pr = dict(ft.get("properties") or {})
                g = ft.get("geometry") or {}
                c = g.get("coordinates") or [None, None]
                while c and isinstance(c[0], list):
                    c = c[0]
                pr["_x"], pr["_y"], pr["_i"], pr["_gtype"] = c[0], c[1], i, g.get("type")
                recs.append(pr)
            _add_layer(d, _layer_kind(lname), dict(name=lname, recs=recs, path=p, root=j))
        elif "xsd" in nm or "<xs:schema" in hs or "<xsd:schema" in hs:
            d.xsd[_layer_kind(p.name)] = p
        elif "featurecollection" in hs.lower() and _is_tree_cols(_keys_of(_head(p))):
            d.gml[_layer_kind(p.name)] = p
        else:
            d.meta.append(p)
    # fallback: records from GeoPackage when GeoJSON missing
    for kind, (p, t) in d.gpkg.items():
        if kind in d.layers:
            continue
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        gcol = _geom_col(c, t)
        c.row_factory = sqlite3.Row
        recs = []
        for i, r in enumerate(c.execute(f'select * from "{t}"')):
            pr = {k: r[k] for k in r.keys() if k != gcol}
            x = y = None
            b = r[gcol] if gcol and gcol in r.keys() else None
            if isinstance(b, (bytes, bytearray)) and len(b) > 8 and b[:2] == b"GP":
                import struct
                try:
                    flags = b[3]
                    env = (flags >> 1) & 7
                    off = 8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(env, 0)
                    bo = "<" if b[off] == 1 else ">"
                    x, y = struct.unpack(bo + "dd", b[off + 5:off + 21])
                except Exception:
                    x = y = None
            pr["_x"], pr["_y"], pr["_i"], pr["_gtype"] = x, y, i, "Point"
            recs.append(pr)
        d.layers[kind] = dict(name=t, recs=recs, path=p, root={})
    d.all = []
    for kind in sorted(d.layers):
        for r in d.layers.get(kind, {}).get("recs", []):
            r["_kind"] = kind
            d.all.append(r)
    d.c = _bind_cols(d.all)
    _C.clear()
    _C.update(d.c)
    d.by_gisid = {str(r.get(_C["id"])): r for r in d.all if r.get(_C["id"]) is not None}
    _IDX.clear()
    _IDX.update(d.by_gisid)
    d.crs = _detect_crs(d)
    _CACHE[key] = d
    return d


def _detect_crs(d):
    """EPSG code of the native coordinates, read from GeoJSON crs, GML srsName or the GeoPackage srs tables."""
    for k in sorted(d.layers):
        m = re.search(r"EPSG:+(\d+)", json.dumps(((d.layers.get(k) or {}).get("root") or {}).get("crs") or {}))
        if m:
            return f"EPSG:{m.group(1)}"
    for p in d.gml.values():
        m = re.search(r'srsName="[^"]*?EPSG[^0-9"]*(\d+)"', _head(p, 50000).decode("utf-8", "replace"))
        if m:
            return f"EPSG:{m.group(1)}"
    for p, t in d.gpkg.values():
        try:
            cn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            row = cn.execute("select s.organization, s.organization_coordsys_id from gpkg_geometry_columns g "
                             "join gpkg_spatial_ref_sys s on s.srs_id = g.srs_id where g.table_name = ?", (t,)).fetchone()
            cn.close()
            if row and row[1] and int(row[1]) > 0:
                return f"{row[0]}:{row[1]}".upper()
        except Exception:
            pass
    return "the native projected CRS"


def _crs_name(code):
    try:
        from pyproj import CRS
        return CRS.from_user_input(code).name
    except Exception:
        return code


def L(d, kind):
    return d.layers.get(kind, {}).get("recs", [])


def P(d, kind):
    return d.layers.get(kind, {}).get("path")


def LN(d, kind):
    return f"{kind} ({d.layers.get(kind, {}).get('name', kind)})"


def f2(x):
    return f"{x:,.2f}"


def _null(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def _num(v):
    try:
        return float(v)
    except Exception:
        return None


# ---------------------------------------------------------------- metadata helpers
def _meta_find(d, pat, flags=re.I):
    for p in d.meta + list(d.xsd.values()):
        t = _txt(p)
        m = re.search(pat, t, flags)
        if m:
            return p, m
    return None, None


def _xsd_doc(d, field):
    for kind, p in d.xsd.items():
        t = _txt(p)
        m = re.search(r'name="%s"[^>]*>.*?<(?:xs|xsd):documentation[^>]*>(.*?)</' % re.escape(field), t, re.S)
        if m:
            return p, m.group(1).strip()
    for kind, p in d.xsd.items():
        t = _txt(p)
        i = t.find(f'name="{field}"')
        if i >= 0:
            m = re.search(r"documentation[^>]*>([^<]+)<", t[i:i + 800])
            if m:
                return p, m.group(1).strip()
    return None, None


# concept words: a note file that explains how the extract was cut, and words saying it is partial
_GUIDE_WORDS = ("representation", "guide", "readme", "hinweis")
_PARTIAL_WORDS = ("bbox", "bounding box", "partial", "subset", "extract", "not complete", "not citywide",
                  "not whole", "not full", "ausschnitt", "teilmenge", "nicht vollstaendig")


def _has_any(t, words):
    """True when the folded, space-normalised text holds any concept word ('not a city-wide' -> 'not citywide')."""
    f = " " + re.sub(r"\s+", " ", lib_schema.fold(t).replace("-", "")) + " "
    f = f.replace(" not a ", " not ").replace(" nicht ganz ", " nicht ")
    return any(w in f for w in words)


def _guide(d):
    for p in d.meta:
        t = _txt(p)
        if _has_any(t, _GUIDE_WORDS + _PARTIAL_WORDS) and not t.lstrip().startswith("<"):
            return p, t
    return None, ""


def _scope(d):
    p, m = _meta_find(d, r"<(?:ows:|gmd:)?Abstract>\s*(?:<gco:CharacterString>)?([^<]{20,})<")
    return p, (m.group(1).strip() if m else "")


def _guide_bbox(d):
    p, t = _guide(d)
    m = re.search(r"bbox\D{0,10}(\d{6,7}(?:\.\d+)?)\s*,\s*(\d{6,8}(?:\.\d+)?)\s*,\s*(\d{6,7}(?:\.\d+)?)\s*,\s*(\d{6,8}(?:\.\d+)?)", t)
    if m:
        return p, tuple(float(x) for x in m.groups())
    return None, None


def _fields(d):
    return sorted({k for r in d.all for k in r if not str(k).startswith("_")})


def _limited(d):
    """(bbox, guide path, True) when the files say the extract is a box query or a partial extract."""
    gp, gt = _guide(d)
    _, bb = _guide_bbox(d)
    note = bool(gt and _has_any(gt, _PARTIAL_WORDS))
    return bb, gp, bool(bb) or note


# ---------------------------------------------------------------- question parsing
_W = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                 "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_W.update({"thirty": 30, "forty": 40, "fifty": 50, "hundred": 100})


def _gisids(q):
    """Record ids named in the question: tokens that equal an id value of the loaded register."""
    return [t for t in (x.strip(".:-") for x in re.findall(r"[\w.:-]+", q)) if t in _IDX]


def _asks(q, concept):
    """True when a question token is (or starts with) a lib_schema word-piece of the concept."""
    toks = lib_schema.tokens(q)
    return all(any(t == w or (len(w) >= 4 and t.startswith(w)) for t in toks for w in slot) for slot in lib_schema.CONCEPTS[concept])


def _layer_in(q, d=None):
    ql = lib_schema.fold(q)
    kinds = list(d.layers) if d is not None else []
    hit = [k for k in kinds if k in ql or (k in lib_schema.CONCEPTS and _asks(q, k))]
    return hit[0] if len(hit) == 1 else None


def _genus(d, q, default=None):
    gs = {r.get(_C["genus"]) for r in d.all if r.get(_C["genus"])}
    for w in re.findall(r"[A-Z][a-z]+", q):
        if w in gs:
            return w
    gd = {}
    for r in d.all:
        if r.get(_C["genus_local"]) and r.get(_C["genus"]):
            gd[r[_C["genus_local"]].lower()] = r[_C["genus"]]
    for w in re.findall(r"\w+", q.lower()):
        if w in gd:
            return gd[w]
    return default


def _top_genus(d):
    c = collections.Counter(r.get(_C["genus"]) for r in d.all if r.get(_C["genus"]))
    return c.most_common(1)[0][0] if c else None


def _rec(d, g):
    return d.by_gisid.get(g)


def _rec_ev(d, r, what):
    k = r["_kind"]
    return ev(P(d, k), f"feature {d.layers[k]['name']}.{r[_C["id"]]} (feature #{r['_i'] + 1})", what)


def _dist(a, b):
    return math.hypot(a["_x"] - b["_x"], a["_y"] - b["_y"])


def _year_range(q):
    ys = [int(y) for y in re.findall(r"\b(1[89]\d\d|20\d\d)\b", q)]
    return ys


# ---------------------------------------------------------------- handlers
def h_top_genus(d, q, c):
    cnt = collections.Counter(r.get(_C["genus"]) for r in d.all if not _null(r.get(_C["genus"])))
    n = len(d.all)
    g, k = cnt.most_common(1)[0]
    ties = [x for x, v in cnt.items() if v == k]
    second = cnt.most_common(2)[1] if len(cnt) > 1 else None
    kp = sum(1 for r in L(d, "park") if r.get(_C["genus"]) == g)
    ks = sum(1 for r in L(d, "street") if r.get(_C["genus"]) == g)
    a = (f"The most common Latin genus ({_C['genus']}) across both returned layers is {g if len(ties) == 1 else ', '.join(ties)}, "
         f"with {k} of {n} records, a share of {f2(100 * k / n)}% of all returned trees "
         f"({kp} of {len(L(d, 'park'))} park records and {ks} of {len(L(d, 'street'))} street records).")
    if second:
        a += f" The next genus is {second[0]} with {second[1]} records ({f2(100 * second[1] / n)}%)."
    e = [ev(P(d, k2), f"FeatureCollection {d.layers[k2]['name']}, property {_C['genus']} over {len(L(d, k2))} features",
            f"{sum(1 for r in L(d, k2) if r.get(_C["genus"]) == g)} records with {_C['genus']}={g}") for k2 in d.layers]
    return a, e


def _layer_share(d, kind, g):
    R = L(d, kind)
    k = sum(1 for r in R if r.get(_C["genus"]) == g)
    return k, len(R)


def h_genus_layers(d, q, c):
    g = _genus(d, q, _top_genus(d))
    kp, np_ = _layer_share(d, "park", g)
    ks, ns = _layer_share(d, "street", g)
    pp, ps = 100 * kp / np_, 100 * ks / ns
    same = abs(pp - ps) < 0.005
    a = (f"{'Yes' if same else 'No'}, {g} is {'equally' if same else 'not equally'} common in the two layers. "
         f"In the park layer {kp} of {np_} records are {g}, which is {f2(pp)}%; in the street layer {ks} of {ns} records are {g}, "
         f"which is {f2(ps)}%. The difference is {f2(abs(ps - pp))} percentage points, "
         f"{'higher in the street layer' if ps > pp else 'higher in the park layer'}.")
    e = [ev(P(d, k), f"FeatureCollection {d.layers[k]['name']}, property {_C['genus']}", f"{x} of {n} records {_C['genus']}={g}")
         for k, x, n in (("park", kp, np_), ("street", ks, ns))]
    return a, e


def h_pooled(d, q, c):
    g = _genus(d, q, _top_genus(d))
    kp, np_ = _layer_share(d, "park", g)
    ks, ns = _layer_share(d, "street", g)
    pp, ps = 100 * kp / np_, 100 * ks / ns
    avg = (pp + ps) / 2
    pool = 100 * (kp + ks) / (np_ + ns)
    same = abs(avg - pool) < 0.005
    a = ((f"Yes, here the simple average happens to equal the pooled share, because the two layers give the same result. " if same else
          f"No, averaging the two layer percentages is not the correct overall share. ") +
         f"The park share is {f2(pp)}% ({kp} of {np_}) "
         f"and the street share is {f2(ps)}% ({ks} of {ns}); their simple average is {f2(avg)}%. "
         f"The pooled share over all returned trees is ({kp} + {ks}) / ({np_} + {ns}) = {kp + ks} / {np_ + ns} = {f2(pool)}%. "
         + (f"The pooled figure weights each layer by its number of records ({np_} park vs {ns} street), whereas the simple average gives "
            f"both layers equal weight and so over-weights the smaller {'street' if ns < np_ else 'park'} layer; "
            f"the difference is {f2(abs(avg - pool))} percentage points." if not same else
            "The pooled figure is still the correct method, because it weights each layer by its number of records."))
    e = [ev(P(d, k), f"FeatureCollection {d.layers[k]['name']}, property {_C['genus']}", f"{x} of {n} records {_C['genus']}={g}")
         for k, x, n in (("park", kp, np_), ("street", ks, ns))]
    return a, e


def _parse_count(q):
    m = re.search(r"at least\s+(\d+|[a-z]+)", q, re.I)
    if m:
        v = m.group(1).lower()
        return int(v) if v.isdigit() else _W.get(v)
    m = re.search(r"(?:more than|over)\s+(\d+|[a-z]+)", q, re.I)
    if m:
        v = m.group(1).lower()
        v = int(v) if v.isdigit() else _W.get(v)
        return None if v is None else v + 1
    return None


def h_street_share(d, q, c):
    g = _genus(d, q, _top_genus(d))
    mn = _parse_count(q) or 1
    m = re.search(r"(no higher than|at most|not (?:more|higher) than|no more than|below|under|less than|lower than|"
                  r"at least|above|over|more than|higher than)\s+(\d+(?:\.\d+)?)\s*%", q, re.I)
    op, lim = (m.group(1).lower(), float(m.group(2))) if m else (None, None)

    def ok(s):
        if op is None:
            return True
        if op in ("below", "under", "less than", "lower than"):
            return s < lim
        if op in ("above", "over", "more than", "higher than"):
            return s > lim
        if op == "at least":
            return s >= lim
        return s <= lim + 1e-9
    R, sp, sname = _street_layer(d)
    tot = collections.Counter(r.get(_C["street"]) for r in R if not _null(r.get(_C["street"])))
    gc = collections.Counter(r.get(_C["street"]) for r in R if not _null(r.get(_C["street"])) and r.get(_C["genus"]) == g)
    elig = {s: (gc[s], n, 100 * gc[s] / n) for s, n in tot.items() if n >= mn and ok(100 * gc[s] / n)}
    big = {s: n for s, n in tot.items() if n >= mn}
    if not elig:
        a = (f"No street meets both rules: {len(big)} streets have at least {mn} street-tree records, but none has a {g} share "
             f"{op or 'within'} {lim}%.")
        return a, [ev(sp, f"properties {_C['street']}, {_C['genus']}", "per-street counts")]
    best = max(v[2] for v in elig.values())
    win = sorted(s for s, v in elig.items() if abs(v[2] - best) < 1e-9)
    parts = [f"{s} with {elig[s][0]} {g} records out of {elig[s][1]} street-tree records ({f2(elig[s][2])}%)" for s in win]
    a = (f"{len(big)} streets have at least {mn} returned street-tree records, and {len(elig)} of them have a {g} share "
         f"{op or ''} {N(lim)}%. The eligible street with the highest {g} share is "
         + (parts[0] if len(win) == 1 else "a tie between " + "; ".join(parts)) + "."
         + (" There is no tie." if len(win) == 1 else f" These {len(win)} streets tie."))
    excl = sorted(((s, gc[s], n) for s, n in big.items() if s not in elig), key=lambda x: -x[1] / x[2])
    if excl:
        a += " Excluded for exceeding the share limit: " + ", ".join(f"{s} ({k}/{n} = {f2(100 * k / n)}%)" for s, k, n in excl[:4]) + "."
    others = sorted(elig.items(), key=lambda kv: -kv[1][2])[len(win):len(win) + 3]
    if others:
        a += " Next eligible: " + ", ".join(f"{s} ({v[0]}/{v[1]} = {f2(v[2])}%)" for s, v in others) + "."
    e = [ev(sp, f"FeatureCollection {sname}, properties {_C['street']} + {_C['genus']}, {_C['street']}='{s}'",
            f"{elig[s][0]} of {elig[s][1]} records {_C['genus']}={g}") for s in win]
    return a, e


def _circ(d, q):
    ids = _gisids(q)
    rs = [_rec(d, i) for i in ids]
    return ids, rs


def _lens(r1, r2, dd):
    if dd >= r1 + r2:
        return 0.0
    if dd <= abs(r1 - r2):
        return math.pi * min(r1, r2) ** 2
    a1 = r1 * r1 * math.acos((dd * dd + r1 * r1 - r2 * r2) / (2 * dd * r1))
    a2 = r2 * r2 * math.acos((dd * dd + r2 * r2 - r1 * r1) / (2 * dd * r2))
    a3 = 0.5 * math.sqrt(max(0.0, (-dd + r1 + r2) * (dd + r1 - r2) * (dd - r1 + r2) * (dd + r1 + r2)))
    return a1 + a2 - a3


def _two(d, q):
    ids, rs = _circ(d, q)
    if len(rs) < 2 or None in rs[:2]:
        raise ValueError("ids")
    a, b = rs[:2]
    ra, rb = float(a[_C["crown"]]) / 2, float(b[_C["crown"]]) / 2
    dd = _dist(a, b)
    return a, b, ra, rb, dd


def _two_ev(d, a, b):
    return [_rec_ev(d, r, f"point ({r['_x']:.2f}, {r['_y']:.2f}) {d.crs}, {_C['crown']}={r[_C["crown"]]} m") for r in (a, b)]


def h_intersection(d, q, c):
    a, b, ra, rb, dd = _two(d, q)
    i = _lens(ra, rb, dd)
    s = (f"The two crown circles (radii {f2(ra)} m and {f2(rb)} m from recorded diameters {a[_C["crown"]]} m and {b[_C["crown"]]} m) "
         f"have centres {f2(dd)} m apart. The area covered by both circles (their intersection) is {f2(i)} square metres. "
         f"This is a planning approximation from assumed circular crowns, not a measured canopy.")
    if i == 0:
        s = s.replace("is 0.00", "is 0.00 because the circles do not overlap; it")
    return s, _two_ev(d, a, b)


def h_union(d, q, c):
    a, b, ra, rb, dd = _two(d, q)
    i = _lens(ra, rb, dd)
    A, B = math.pi * ra * ra, math.pi * rb * rb
    s = (f"Using circles of radius {f2(ra)} m and {f2(rb)} m centred {f2(dd)} m apart, the individual disc areas are {f2(A)} m² and "
         f"{f2(B)} m², and the shared (overlap) area is {f2(i)} m². The ground covered by at least one circle is "
         f"{f2(A)} + {f2(B)} − {f2(i)} = {f2(A + B - i)} square metres, counting the shared area only once. "
         f"This is a hypothetical circle model, not a measured canopy.")
    return s, _two_ev(d, a, b)


def h_gap(d, q, c):
    a, b, ra, rb, dd = _two(d, q)
    gap = dd - ra - rb
    if gap > 0:
        s = (f"No, the circles do not overlap. The centres are {f2(dd)} m apart and the radii are {f2(ra)} m and {f2(rb)} m "
             f"(sum {f2(ra + rb)} m), so the gap between their nearest edges is {f2(gap)} metres.")
    elif gap == 0:
        s = f"The circles just touch: the centre distance {f2(dd)} m equals the sum of radii, so the gap is 0.00 metres."
    else:
        s = (f"Yes, the circles overlap. The centres are {f2(dd)} m apart, less than the sum of radii {f2(ra + rb)} m, "
             f"so there is no gap; they overlap by {f2(-gap)} m along the centre line (overlap area {f2(_lens(ra, rb, dd))} m²).")
    s += " This is a rough sketch from recorded crown diameters, not measured canopy outlines."
    return s, _two_ev(d, a, b)


def h_radius(d, q, c):
    ids = _gisids(q)
    r0 = _rec(d, ids[0])
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:m\b|metres|meters|metre|meter)", q)
    if m:
        R, rnote = float(m.group(1)), ""
    else:
        cd = _num(r0.get(_C["crown"])) or 0
        if cd <= 0:
            v = sorted(x for x in (_num(r.get(_C["crown"])) for r in d.all) if x and x > 0)
            cd = v[len(v) // 2] if v else 1.0
        R, rnote = cd, f"No distance is given, so the radius is set to the recorded crown diameter, {N(cd)} m. "
    lay = None
    if re.search(r"\bonly\b", q, re.I):
        lay = _layer_in(q, d)
    pool = [r for r in d.all if lay is None or r["_kind"] == lay]
    hit = [r for r in pool if _dist(r, r0) <= R + 1e-9]
    kp = sum(1 for r in hit if r["_kind"] == "park")
    ks = len(hit) - kp
    on = [r for r in hit if abs(_dist(r, r0) - R) < 1e-6]
    a = (rnote + f"{len(hit)} returned tree points lie within {N(R)} metres of {r0['_kind']} tree {r0[_C["id"]]} "
         f"(at {r0['_x']:.2f}, {r0['_y']:.2f} in {d.crs}), counting the centre tree itself and the boundary inclusively: "
         f"{kp} park and {ks} street records. {len(on)} point(s) lie exactly on the {N(R)} m boundary.")
    far = sorted((r for r in hit if r is not r0), key=lambda r: -_dist(r, r0))[:1]
    if far:
        a += f" The farthest included point is {far[0][_C["id"]]} at {f2(_dist(far[0], r0))} m."
    out = sorted((r for r in pool if _dist(r, r0) > R), key=lambda r: _dist(r, r0))[:1]
    if out:
        a += f" The nearest excluded point is {out[0][_C["id"]]} at {f2(_dist(out[0], r0))} m."
    e = [_rec_ev(d, r0, f"centre point ({r0['_x']:.2f}, {r0['_y']:.2f})")]
    e += [ev(P(d, k), f"all {len(L(d, k))} point geometries", f"{x} points within {N(R)} m") for k, x in (("park", kp), ("street", ks)) if k in d.layers]
    return a, e


def h_disc(d, q, c):
    r = _rec(d, _gisids(q)[0])
    dia = float(r[_C["crown"]])
    A = math.pi * (dia / 2) ** 2
    a = (f"Tree {r[_C["id"]]} has a recorded crown diameter ({_C['crown']}) of {r[_C["crown"]]} m, so the radius is {f2(dia / 2)} m and the "
         f"disc area is π × {f2(dia / 2)}² = {f2(A)} square metres. This is a simple circle estimate, not a measured canopy outline.")
    _, doc = _xsd_doc(d, _C["crown"])
    return a, [_rec_ev(d, r, f"{_C['crown']}={r[_C['crown']]}" + (f" ({doc})" if doc else " (crown diameter, m)"))]


def h_trunk_diam(d, q, c):
    r = _rec(d, _gisids(q)[0])
    u = float(r[_C["trunk"]])
    a = (f"Park tree {r[_C["id"]]} has a recorded trunk circumference ({_C['trunk']}) of {r[_C["trunk"]]} cm. Treating the trunk as a perfect "
         f"circle, diameter = circumference / π = {r[_C["trunk"]]} / π = {f2(u / math.pi)} centimetres.")
    if r["_kind"] == "street":
        a = a.replace("Park tree", "Street tree")
    p, doc = _xsd_doc(d, _C["trunk"])
    e = [_rec_ev(d, r, f"{_C['trunk']}={r[_C["trunk"]]}")]
    if p:
        e.append(ev(p, f"element {_C['trunk']} documentation", doc))
    return a, e


def h_field_def(d, q, c):
    """Definition/scope caveat for one field: the field named in the question (default: the trunk field),
    its schema documentation, the unit read from that text and, for a named record, the stored value."""
    ids = _gisids(q)
    r = _rec(d, ids[0]) if ids else None
    named = [h for h in lib_schema.header_terms(q, _fields(d)) if h != _C["id"]]
    f = named[0] if named else _C["trunk"]
    p, doc = _xsd_doc(d, f)
    dl = lib_schema.fold(doc or "")
    circ = any(w in dl for slot in lib_schema.CONCEPTS["circumference"] for w in slot)
    unit = "cm" if re.search(r"\bcm\b|centimet", dl) else ("m" if re.search(r"\bm\b|\bmeter|\bmetre", dl) else None)
    if doc:
        a = (f"The field {f} is documented as \"{doc}\""
             + (", i.e. a circumference" if circ else "")
             + ({"cm": " in centimetres", "m": " in metres"}.get(unit, "")) + (", not a diameter" if circ else "")
             + (" and not metres" if unit == "cm" else "") + ".")
    else:
        a = f"No schema documentation for {f} is supplied with these files, so its definition and unit cannot be quoted."
    e = []
    if r and unit != "cm":
        a += f" For record {r[_C['id']]} the stored value is {r.get(f)}" + (" metres." if unit == "m" else ", in a unit the supplied files do not document.")
        e.append(_rec_ev(d, r, f"{f}={r.get(f)}"))
    if r and unit == "cm" and _num(r.get(f)) is not None:
        u = _num(r.get(f))
        a += f" For record {r[_C['id']]} the stored value is {r.get(f)} cm = {f2(u / 100)} metres"
        a += (f" of circumference; the implied diameter is about {f2(u / math.pi)} cm ({f2(u / 100 / math.pi)} m)." if circ else ".")
        e.append(_rec_ev(d, r, f"{f}={r.get(f)}"))
    if p:
        e.insert(0, ev(p, f"element {f} xs:documentation", doc))
    return a, e


def h_zero(d, q, c):
    hits = [r for r in d.all if _num(r.get(_C["crown"])) == 0 and _num(r.get(_C["height"])) == 0]
    p, t = _guide(d)
    ids = ", ".join(f"{r[_C["id"]]} ({r['_kind']} layer)" for r in hits) or "none"
    stat = [k for k in _fields(d) if re.search(r"status|state|removed|deleted", k, re.I)]
    a = (f"{len(hits)} record(s) have both {_C['crown']} (crown diameter) and {_C['height']} (tree height) stored as 0: {ids}. "
         + (f"The register has no removal or status field, so these values alone do not record a removal; " if not stat else
            "The register's own status field" + ("s" if len(stat) > 1 else "") + " (" + "; ".join(
                f"{k}: " + ", ".join(str(r.get(k)) for r in hits) for k in stat) + " for these records) is what records removal, so check it; ")
         + f"the record is still returned as a live feature, and a zero is only a stored measurement value (it may mean not measured, "
         f"not recorded or a young/replanted tree).")
    e = [_rec_ev(d, r, f"{_C['crown']}={r.get(_C["crown"])}, {_C['height']}={r.get(_C["height"])}, {_C['trunk']}={r.get(_C["trunk"])}") for r in hits]
    zs = [x.strip() for x in re.split(r"(?<=[.!?])\s+", t or "") if re.search(r"\bzero\b", x, re.I)] if p else []
    if zs:
        e.append(ev(p, "source guide sentence on zero values", zs[0][:200]))
    return a, e


def h_latin_genus(d, q, c):
    r = _rec(d, _gisids(q)[0])
    a = (f"For tree {r[_C["id"]]} ({r['_kind']} layer) the local-language genus label {_C['genus_local']} is "
         f"{'null/blank' if _null(r.get(_C["genus_local"])) else repr(r.get(_C["genus_local"]))}, but the native record still stores the "
         f"Latin genus {_C['genus']} = {r.get(_C["genus"])} (botanical name {_C['species']} = {r.get(_C["species"])}"
         f"{', ' + _C['species_local'] + ' = ' + str(r.get(_C["species_local"])) if _C.get("species_local") and r.get(_C["species_local"]) else ''}).")
    return a, [_rec_ev(d, r, f"{_C['genus_local']}={r.get(_C["genus_local"])}, {_C['genus']}={r.get(_C["genus"])}, {_C['species']}={r.get(_C["species"])}")]


def h_null_genus(d, q, c):
    """count local-label nulls per loaded layer, and how many of those rows still carry the scientific genus"""
    gl, gn = _C.get("genus_local"), _C.get("genus")
    if gn and not gl and d.layers:  # one genus column only: count its nulls per layer
        out, e, tg = [], [], 0
        for k, lay in d.layers.items():
            R = lay.get("recs", [])
            ng = sum(1 for r in R if _null(r.get(gn)))
            tg += ng
            out.append(f"{ng} in layer {lay.get('name', k)}")
            e.append(ev(lay.get("path"), f"properties {gn} over {len(R)} features", f"{ng} null {gn}"))
        return f"{tg} {gn} values are null ({', '.join(out)}).", e
    if not gl or not gn or not d.layers:
        return None
    out, e = [], []
    tg = tl = carry = 0
    for k, lay in d.layers.items():
        R = lay.get("recs", [])
        ng = sum(1 for r in R if _null(r.get(gl)))
        nl = sum(1 for r in R if _null(r.get(gn)))
        nc = sum(1 for r in R if _null(r.get(gl)) and not _null(r.get(gn)))
        tg, tl, carry = tg + ng, tl + nl, carry + nc
        out.append(f"{ng} in layer {lay.get('name', k)}")
        e.append(ev(lay.get("path"), f"properties {gl} / {gn} over {len(R)} features", f"{ng} null {gl}, {nl} null {gn}, {nc} with {gl} null and {gn} present"))
    lat = collections.Counter(r.get(gn) for r in d.all if _null(r.get(gl)) and not _null(r.get(gn)))
    a = f"{tg} {gl} values are null ({', '.join(out)}) and {tl} {gn} values are null. "
    if tg:
        a += f"{carry} of the {tg} records with a null {gl} still carry a {gn} value"
        a += f" ({', '.join(f'{g}: {n}' for g, n in lat.most_common())})." if lat else "."
    return a, e


def h_nulls_year_age(d, q, c):
    e, parts = [], []
    tp = ta = 0
    for k in sorted(d.layers):
        R = L(d, k)
        np_ = sum(1 for r in R if _null(r.get(_C["plant_year"])))
        na = sum(1 for r in R if _null(r.get(_C["age"])))
        tp, ta = tp + np_, ta + na
        parts.append(f"the {k} layer has {np_} null planting years and {na} null ages out of {len(R)}")
        e.append(ev(P(d, k), f"properties {_C['plant_year']} / {_C['age']} over all {len(R)} features", f"{np_} null {_C['plant_year']}, {na} null {_C['age']}"))
    a = (f"Across all {len(d.all)} returned records, {tp} have no planting year ({_C['plant_year']} is null) and {ta} have no stored age "
         f"({_C['age']} is null). By layer, {'; '.join(parts)}.")
    both = sum(1 for r in d.all if _null(r.get(_C["plant_year"])) and _null(r.get(_C["age"])))
    a += f" {both} records lack both fields."
    return a, e


def h_year_no_age(d, q, c):
    hits = [r for r in d.all if _null(r.get(_C["plant_year"])) and not _null(r.get(_C["age"]))]
    by = collections.Counter(r["_kind"] for r in hits)
    a = (f"{len(hits)} records have a null planting year ({_C['plant_year']}) but a stored age ({_C['age']}) "
         f"({by.get('park', 0)} park, {by.get('street', 0)} street). In the register their {_C['plant_year']} value stays null, and any year derived as reference year minus age would be an inference, "
         f"not a recorded value (the age's reference date is not stated per record).")
    e = [_rec_ev(d, r, f"{_C['plant_year']}=null, {_C['age']}={r.get(_C["age"])}") for r in hits[:5]]
    return a, e


def h_age_compare(d, q, c):
    ys = _year_range(q)
    Y = ys[0] if ys else datetime.date.today().year
    both = [r for r in d.all if not _null(r.get(_C["plant_year"])) and not _null(r.get(_C["age"]))]
    dis = [r for r in both if int(float(r[_C["age"]])) != Y - int(str(r[_C["plant_year"]])[:4])]
    by = collections.Counter(r["_kind"] for r in dis)
    dfl = [k for k in _fields(d) if lib_schema.bind([k], "date") == k and k != _C["plant_year"]]
    a = (f"{len(both)} records have both planting year and stored age. Comparing {_C['age']} with {Y} minus {_C['plant_year']}, "
         f"{len(dis)} disagree and {len(both) - len(dis)} agree"
         + (f" ({by.get('park', 0)} park, {by.get('street', 0)} street disagreements)" if dis else "") + ". "
         f"{_C['age']} matches a {Y} reference year for {len(both) - len(dis)} of them; "
         + (f"and the register carries no per-record measurement or survey date." if not dfl else
            f"only the register's date field{'s' if len(dfl) > 1 else ''} {', '.join(dfl)} could say when a record was captured."))
    if dis:
        a += " Examples: " + ", ".join(f"{r[_C["id"]]} ({_C['plant_year']} {r[_C["plant_year"]]}, {_C['age']} {r[_C["age"]]})" for r in dis[:3]) + "."
    e = [ev(P(d, k), f"properties {_C['plant_year']} + {_C['age']}, {sum(1 for r in both if r['_kind'] == k)} records with both",
            f"{by.get(k, 0)} disagree with {Y} - {_C['plant_year']}") for k in d.layers]
    return a, e


def h_year_pct(d, q, c):
    ys = _year_range(q)
    y1, y2 = (min(ys[:2]), max(ys[:2])) if len(ys) >= 2 else (ys[0], ys[0])
    known = [r for r in d.all if not _null(r.get(_C["plant_year"]))]
    lay = _layer_in(q, d)
    if lay and re.search(rf"\b{lay}\b (records|trees|layer)", q, re.I):
        known = [r for r in known if r["_kind"] == lay]
    hit = [r for r in known if y1 <= int(str(r[_C["plant_year"]])[:4]) <= y2]
    by = collections.Counter(r["_kind"] for r in hit)
    a = (f"Among the {len(known)} records with a known planting year, {len(hit)} were planted from {y1} through {y2} inclusive, "
         f"which is {len(hit)} / {len(known)} = {f2(100 * len(hit) / len(known))}%. The numerator is {len(hit)} "
         f"({by.get('park', 0)} park, {by.get('street', 0)} street) and the denominator is {len(known)}; "
         f"{len(d.all) - len(known)} records with a null planting year are excluded.")
    e = [ev(P(d, k), f"property {_C['plant_year']}", f"{sum(1 for r in known if r['_kind'] == k)} known years, {by.get(k, 0)} in {y1}-{y2}")
         for k in d.layers]
    return a, e


def _q_nums(q):
    return [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", q)]


def _xy_nums(d, q):
    """question numbers that fall near the x range / y range of the loaded points (assigned to the closer axis)"""
    pts = [r for r in d.all if r.get("_x") is not None]
    if not pts:
        return [], []
    xs, ys = [r["_x"] for r in pts], [r["_y"] for r in pts]
    rx, ry = (min(xs), max(xs)), (min(ys), max(ys))
    pad = max(rx[1] - rx[0], ry[1] - ry[0], 1.0)
    dist = lambda v, lo_hi: 0 if lo_hi[0] <= v <= lo_hi[1] else min(abs(v - lo_hi[0]), abs(v - lo_hi[1]))
    E, N = [], []
    for v in _q_nums(q):
        dx, dy = dist(v, rx), dist(v, ry)
        if min(dx, dy) <= pad:
            (E if dx <= dy else N).append(v)
    return E, N


def _bbox_from_q(d, q):
    E, N = _xy_nums(d, q)
    if len(E) >= 2 and len(N) >= 2:
        return (min(E[:2]), min(N[:2]), max(E[:2]), max(N[:2])), None
    p, bb = _guide_bbox(d)
    return bb, p


def _outside(r, bb):
    x0, y0, x1, y1 = bb
    edges = []
    if r["_x"] < x0: edges.append(("western (minimum easting)", x0 - r["_x"], x0, "easting"))
    if r["_x"] > x1: edges.append(("eastern (maximum easting)", r["_x"] - x1, x1, "easting"))
    if r["_y"] < y0: edges.append(("southern (minimum northing)", y0 - r["_y"], y0, "northing"))
    if r["_y"] > y1: edges.append(("northern (maximum northing)", r["_y"] - y1, y1, "northing"))
    return edges


def h_box_out(d, q, c):
    bb, gp = _bbox_from_q(d, q)
    outs = [(r, _outside(r, bb)) for r in d.all]
    outs = [(r, e) for r, e in outs if e]
    if not outs:
        return (f"All {len(d.all)} returned points lie inside the inclusive box {N(bb[0])}–{N(bb[2])} easting and {N(bb[1])}–{N(bb[3])} northing.",
                [ev(P(d, k), "all point geometries", "inside box") for k in d.layers])
    parts = []
    for r, es in outs:
        val = {"easting": r["_x"], "northing": r["_y"]}
        parts.append(f"{r[_C["id"]]} ({r['_kind']} layer, point {r['_x']:.2f}, {r['_y']:.2f}) is outside: it crosses the "
                     + " and ".join(f"{n} edge {N(lim)}, its {ax} {val[ax]:.2f} being {f2(dist)} metres beyond it" for n, dist, lim, ax in es))
    a = (f"{len(outs)} of the {len(d.all)} returned points {'falls' if len(outs) == 1 else 'fall'} outside the inclusive box {N(bb[0])} ≤ easting ≤ {N(bb[2])} and "
         f"{N(bb[1])} ≤ northing ≤ {N(bb[3])}. " + "; ".join(parts) + ".")
    e = [_rec_ev(d, r, f"point ({r['_x']:.4f}, {r['_y']:.4f}) {d.crs} outside box") for r, _ in outs[:5]]
    return a, e


def h_box_filter(d, q, c):
    bb, gp = _bbox_from_q(d, q)
    kept = {k: sum(1 for r in L(d, k) if not _outside(r, bb)) for k in sorted(d.layers)}
    rem = {k: len(L(d, k)) - kept[k] for k in kept}
    a = (f"Keeping only points with {N(bb[0])} ≤ easting ≤ {N(bb[2])} and {N(bb[1])} ≤ northing ≤ {N(bb[3])} (boundary included), "
         f"{kept['park']} park records and {kept['street']} street records remain ({kept['park'] + kept['street']} in total), "
         f"and {rem['park'] + rem['street']} record(s) are removed ({rem['park']} park, {rem['street']} street) "
         f"out of {len(d.all)} returned.")
    gone = [r for r in d.all if _outside(r, bb)]
    if gone:
        a += " Removed: " + ", ".join(f"{r[_C["id"]]} ({r['_x']:.2f}, {r['_y']:.2f})" for r in gone[:5]) + "."
    e = [ev(P(d, k), f"all {len(L(d, k))} point geometries ({d.crs})", f"{kept[k]} inside box, {rem[k]} outside") for k in sorted(d.layers)]
    return a, e


def h_nearest(d, q, c):
    pos = _asks(q, "crown")
    A = [r for r in L(d, "park") if not pos or (_num(r.get(_C["crown"])) or 0) > 0]
    B = [r for r in L(d, "street") if not pos or (_num(r.get(_C["crown"])) or 0) > 0]
    best = None
    for a_ in A:
        for b_ in B:
            dd = _dist(a_, b_)
            if best is None or dd < best[0] - 1e-12:
                best = (dd, [(a_, b_)])
            elif abs(dd - best[0]) <= 1e-9:
                best[1].append((a_, b_))
    dd, prs = best
    a_, b_ = prs[0]
    a = (f"Among {len(A)} park and {len(B)} street records{' with a positive crown diameter' if pos else ''}, the closest park–street "
         f"pair is park tree {a_[_C["id"]]} and street tree {b_[_C["id"]]}, with a planar centre-to-centre distance of {f2(dd)} metres "
         f"in {d.crs}.")
    if len(prs) > 1:
        a += " Tied pairs: " + ", ".join(f"{x[_C["id"]]}–{y[_C["id"]]}" for x, y in prs[1:]) + "."
    e = _two_ev(d, a_, b_)
    return a, e


def h_lonlat(d, q, c):
    ids = _gisids(q)
    r = _rec(d, ids[0]) if ids else d.all[0]
    k = r["_kind"]
    crs = (d.layers[k]["root"].get("crs") or {}).get("properties", {}).get("name", "")
    epsg = re.search(r"EPSG:+(\d+)", crs or "")
    epsg = epsg.group(1) if epsg else d.crs.split(":")[-1]
    from pyproj import Transformer
    t = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    lon, lat = t.transform(r["_x"], r["_y"])
    a = (f"The native GeoJSON coordinates use EPSG:{epsg} ({_crs_name('EPSG:' + epsg)}), a projected CRS in metres "
         f"(easting, northing), not longitude/latitude. Tree {r[_C["id"]]} is stored at easting {r['_x']:.2f}, northing {r['_y']:.2f}; "
         f"transformed to WGS84 (EPSG:4326) you should plot longitude {lon:.6f}, latitude {lat:.6f}.")
    e = [ev(P(d, k), "FeatureCollection crs.properties.name", crs or f"EPSG:{epsg}"),
         _rec_ev(d, r, f"Point coordinates [{r['_x']}, {r['_y']}]")]
    return a, e


def _gml_ids(p):
    t = _txt(p)
    return set(re.findall(rf"<[\w]+:{re.escape(_C['id'])}>([^<]+)</", t)), re.search(r'numberMatched="(\d+)"', t)


def h_distinct(d, q, c):
    parts, e, tot, same_sets, nfmt = [], [], 0, [], 1
    for k in sorted(d.layers):
        ids = {r[_C["id"]] for r in L(d, k)}
        srcs = [f"GeoJSON {len(L(d, k))} features"]
        e.append(ev(P(d, k), f"features, property {_C['id']}", f"{len(L(d, k))} features, {len(ids)} distinct {_C['id']}"))
        if k in d.gml:
            g, nm = _gml_ids(d.gml[k])
            srcs.append(f"GML {len(g)}" + (f" (numberMatched {nm.group(1)})" if nm else ""))
            e.append(ev(d.gml[k], f"wfs:member {_C['id']} elements", f"{len(g)} distinct {_C['id']}, same set: {g == ids}"))
            same_sets.append(g == ids)
            ids |= g
        if k in d.gpkg:
            p, t = d.gpkg[k]
            cn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            g = {x for (x,) in cn.execute(f'select {_C['id']} from "{t}"')}
            cn.close()
            srcs.append(f"GeoPackage {len(g)}")
            same_sets.append(g == {r[_C["id"]] for r in L(d, k)})
            e.append(ev(p, f"table {t}, column {_C['id']}", f"{len(g)} distinct {_C['id']}"))
            ids |= g
        tot += len(ids)
        parts.append(f"{len(ids)} in the {k} layer ({', '.join(srcs)})")
    nfmt = 1 + int(bool(d.gml)) + int(bool(d.gpkg))
    raw = sum(len(L(d, k)) * (1 + int(k in d.gml) + int(k in d.gpkg)) for k in sorted(d.layers))
    a = f"You have {tot} distinct registered trees: " + " and ".join(parts) + ". "
    if same_sets and all(same_sets):
        a += (f"The {nfmt} download formats are alternative encodings of the same records (their {_C['id']} sets are identical), so adding "
              f"them up would count each tree {nfmt} times ({raw} rows); deduplicating by {_C['id']} gives {tot}.")
    else:
        a += (f"The download formats overlap but their {_C['id']} sets are not identical, so the union deduplicated by {_C['id']} gives {tot} "
              f"rather than the {raw} rows obtained by adding the files.")
    return a, e


def N(v):
    v = float(v)
    return str(int(v)) if v == int(v) else f"{v:.2f}".rstrip("0").rstrip(".")


# licence name stems (EN/DE) and the common open-licence family markers; URLs are licence links when a stem is in them
_LIC_STEMS = ("lizenz", "licen", "commons", "cc-by", "cc by", "dl-de", "odbl", "cc0")


def _licence_name(t):
    """First short text run (no tags/quotes) that starts at a licence word: returns a match-like with group(1)."""
    for run in re.finditer(r"[^<\"\n>]{2,140}", t):
        s = run.group(0)
        low = s.lower()
        hits = [low.find(w) for w in _LIC_STEMS if w in low]
        if hits:
            i = min(hits)
            j = low.rfind(" ", 0, i) + 1  # start of the word that holds the stem
            frag = s[j:]
            if re.search(r"https?://", frag[:8]) or len(frag.strip()) < 4:
                continue
            return re.match(r"(.*)", frag.strip(), re.S)
    return None


def _licence_url(t):
    for u in re.finditer(r"https?://[^\s\"<>]+", t):
        if any(w in u.group(0).lower() for w in _LIC_STEMS + ("license", "licence")):
            return u
    return None


def h_licence(d, q, c):
    name = url = name_p = None
    e = []
    for p in d.meta:
        t = _txt(p)
        m = _licence_name(t)
        u = _licence_url(t)
        if m and not name:
            name = m.group(1).strip().rstrip(";,. ")
            mv = re.match(r".*?Version\s*\d+(?:\.\d+)?", name)
            name = mv.group(0) if mv else re.split(r"\s+https?://|[.;:]\s", name)[0].rstrip(";,. ")
            name_p = p
            e.append(ev(p, "licence / fees element", name))
        if u and not url:
            url = u.group(0).rstrip(".,;)")
            e.append(ev(p, "licence link", url))
    pa, ma = _meta_find(d, r"AccessConstraints>\s*(?:<gco:CharacterString>)?([^<]+)<")
    if not name:
        return None
    a = (f"The publisher metadata attaches the data licence \"{name}\"" + (f", link {url}" if url else "") +
         f" (read from the metadata file {pathlib.Path(name_p).name}).")
    if ma and ma.group(1).strip():
        a += f" The access constraints read: \"{ma.group(1).strip()}\"."
    return a, e


def _street_layer(d):
    """(records, path, layer name) of the street layer; with no street-named layer, the records that carry a street value"""
    if "street" in d.layers:
        return L(d, "street"), P(d, "street"), d.layers["street"]["name"]
    R = [r for r in d.all if not _null(r.get(_C["street"]))]
    k = R[0]["_kind"] if R else None
    return R, (P(d, k) if k else None), (d.layers[k]["name"] if k else "")


def h_top_street(d, q, c):
    R, sp, _ = _street_layer(d)
    cnt = collections.Counter(r.get(_C["street"]) for r in R if not _null(r.get(_C["street"])))
    if not cnt:
        return None
    (s, n), = cnt.most_common(1)
    ties = [x for x, v in cnt.items() if v == n]
    p, t = _guide(d)
    bb0, _, lim = _limited(d)
    a = (f"{' and '.join(ties)} {'has' if len(ties) == 1 else 'have'} the most street-tree records in this supplied extract, with {n} "
         f"of {len(R)} street records. "
         + (f"No, this is not a whole-street inventory total: the extract only covers the "
            f"queried bounding box, so trees on other parts of the street outside the box are not included." if bb0 else
            f"No, this is not a whole-street inventory total: the source guide describes the files as a partial extract." if lim else
            f"The supplied files do not state that the extract covers each whole street, so it cannot be presented as a whole-street total."))
    if cnt.most_common(2)[1:]:
        s2, n2 = cnt.most_common(2)[1]
        a += f" The next street is {s2} with {n2} records."
    e = [ev(sp, f"property {_C['street']}='{s}'", f"{n} records")]
    if p:
        _, bb = _guide_bbox(d)
        e.append(ev(p, "WFS query description", f"bbox {','.join(N(v) for v in bb)} ({d.crs})" if bb else "extract is a box query"))
    return a, e


def h_labels(d, q, c):
    ab = {r.get(_C["species"]) for r in d.all if not _null(r.get(_C["species"]))}
    ga = {r.get(_C["genus"]) for r in d.all if not _null(r.get(_C["genus"]))}
    cult = sorted(x for x in ab if "'" in x or "‘" in x)
    spec = sorted(x for x in ab if re.search(r"\bspec\.?|\bsp\.", x))
    hyb = sorted(x for x in ab if " x " in x or "×" in x)
    a = (f"Across both layers there are {len(ab)} distinct native {_C['species']} labels and {len(ga)} distinct {_C['genus']} (genus) labels. "
         f"Of the {_C['species']} labels, {len(cult)} are cultivar "
         f"names (e.g. {', '.join(cult[:2])}), and {len(spec)} are genus-only entries (e.g. {', '.join(spec[:2])})"
         + (f", plus {len(hyb)} hybrid label{'s' if len(hyb) != 1 else ''}" if hyb else "") +
         ", so the labels mix species, cultivars and unresolved genus-level entries.")
    e = [ev(P(d, k), f"properties {_C['species']}, {_C['genus']}", f"{len({r.get(_C["species"]) for r in L(d, k)})} {_C['species']}, "
            f"{len({r.get(_C["genus"]) for r in L(d, k)})} {_C['genus']} labels") for k in sorted(d.layers)]
    return a, e


def h_coverage(d, q, c):
    sp, scope = _scope(d)
    gp, gt = _guide(d)
    inc = re.search(r"\bincluding\s+([^?.]{3,80})", q, re.I)
    bb, _, lim = _limited(d)
    a = (("No. The extract cannot estimate a complete count of every tree in the city. " if lim else
          "Not from these files alone: they do not show that the extract is complete for the whole city. ") + f"It contains {len(L(d, 'park'))} park and "
         f"{len(L(d, 'street'))} street records ({len(d.all)} in total)"
         + (f" returned from one WFS box query ({N(bb[0])},{N(bb[1])} to {N(bb[2])},{N(bb[3])} in {d.crs}, about "
            f"{f2((bb[2] - bb[0]) / 1000)} km × {f2((bb[3] - bb[1]) / 1000)} km)" if bb else "") +
         ". " + (f"The publisher's scope statement says: \"{scope}\". " if scope else
                 "The supplied metadata gives no wider scope statement than the two register layers. ") +
         (f"The files hold no records for {inc.group(1).strip()} beyond the trees these register layers list, so " if inc else "So ") +
         f"the supported coverage is only the register's {' and '.join(k for k in ('park', 'street') if L(d, k))} tree records"
         + (" inside the queried box" if bb else "") + ", not a city-wide total.")
    e = []
    if sp:
        e.append(ev(sp, "Abstract", scope))
    if gp:
        e.append(ev(gp, "WFS query + coverage note", f"bbox {','.join(N(v) for v in bb)} ({d.crs})" if bb else "coverage note"))
    e += [ev(P(d, k), "FeatureCollection", f"{len(L(d, k))} features") for k in sorted(d.layers)]
    return a, e


def h_generic(d, q, c):
    ids = _gisids(q)
    if ids and _rec(d, ids[0]):
        r = _rec(d, ids[0])
        keys = [k for k in r if not k.startswith("_")]
        a = (f"Tree {r[_C["id"]]} is in the {r['_kind']} layer at ({r['_x']:.2f}, {r['_y']:.2f}) in {d.crs}. Its record: "
             + ", ".join(f"{k}={r[k]}" for k in keys) + ".")
        return a, [_rec_ev(d, r, "full record")]
    a = (f"The supplied extract has {len(L(d, 'park'))} park and {len(L(d, 'street'))} street tree records "
         f"({len(d.all)} in total); the most common genus is {_top_genus(d) or f"not determinable (no {_C['genus']} values)"}.")
    return a, [ev(P(d, k), "FeatureCollection", f"{len(L(d, k))} features") for k in d.layers]


# ---------------------------------------------------------------- simple aggregate family (count / mean / threshold / filter / extreme)
_NUMC = ("height", "crown", "trunk", "age", "plant_year")
_CMP = {"before": "<", "earlier": "<", "prior": "<", "older": "<", "after": ">", "later": ">", "newer": ">",
        "since": ">=", "from": ">="}


def _scope_recs(d, q):
    k = _layer_in(q, d)
    return (L(d, k), k) if k else (d.all, None)


def _scope_ev(d, k, what):
    kinds = [k] if k else [x for x in d.layers]
    return [ev(P(d, x), f"layer {d.layers[x]['name']}", what) for x in kinds]


def _num_concept(q):
    """the one numeric concept the question names, else None"""
    hit = [c for c in _NUMC if _asks(q, c)]
    if "plant_year" in hit and "age" in hit:
        return None
    return hit[0] if len(hit) == 1 else None


def _year_cmp(q):
    """(operator, year) from 'before/after/since <year>' in the question"""
    m = re.search(r"\b(\w+)\s+(?:than\s+|the\s+year\s+)?(1[5-9]\d\d|20\d\d)\b", q, re.I)
    if not m:
        return None
    w = m.group(1).lower()
    return (_CMP[w], int(m.group(2))) if w in _CMP else None


def _value_filter(d, recs, q):
    """(header, value) when one question word equals a category value of exactly one text column"""
    hs = [k for k in (recs[0] if recs else {}) if not k.startswith("_") and k != _C["id"]]
    words = {w.lower() for w in re.findall(r"[A-Za-z][\w-]{2,}", q)} - {"tree", "trees", "the", "register"}
    hits = []
    for h in hs:
        vals = [r.get(h) for r in recs if isinstance(r.get(h), str) and r.get(h).strip()]
        if len(vals) < len(recs) // 2 or len(set(vals)) > max(1, len(vals) // 2):
            continue
        low = {v.lower(): v for v in vals}
        hits += [(h, low[w]) for w in words if w in low]
    pref = [x for x in hits if x[0] == _C["genus"]]
    hits = pref or hits
    return hits[0] if len({x[0] for x in hits}) == 1 and len({x[1] for x in hits}) == 1 else None


def h_agg(d, q, c):
    recs, k = _scope_recs(d, q)
    if not recs:
        return None
    ops = set(lib_ops.ops_of(q))
    yc = _year_cmp(q)
    if yc and "count" in ops:
        col = _C["plant_year"] if _C["plant_year"] in recs[0] else None
        if not col:
            return None
        op, y = yc
        vals = [_num(r.get(col)) for r in recs]
        f = {"<": lambda v: v < y, ">": lambda v: v > y, ">=": lambda v: v >= y}[op]
        n = sum(1 for v in vals if v is not None and f(v))
        return (f"{n} trees have {col} {op} {y} (of {len(recs)} records).",
                _scope_ev(d, k, f"{col} {op} {y}: {n} records"))
    con = _num_concept(q)
    ext = ops & {"first", "last", "min", "max"}
    if ext and (con or _asks(q, "plant")):
        con = con or "plant_year"
        if con == "age" and ext == {"first"}:  # "oldest" by age is the largest age
            ext = {"max"}
        col = _C[con]
        vals = [v for v in (_num(r.get(col)) for r in recs) if v is not None]
        if not vals or len(ext) != 1:
            return None
        hi = ext <= {"last", "max"}
        v = max(vals) if hi else min(vals)
        return (f"The {'highest' if hi else 'lowest'} {col} is {N(v)}.",
                _scope_ev(d, k, f"{'max' if hi else 'min'}({col}) over {len(vals)} values = {N(v)}"))
    if "mean" in ops:
        if not con:
            return None
        col = _C[con]
        vals = [v for v in (_num(r.get(col)) for r in recs) if v is not None]
        if not vals:
            return None
        m = sum(vals) / len(vals)
        return (f"The mean {col} is {m:.2f} (over {len(vals)} records).",
                _scope_ev(d, k, f"mean({col}) over {len(vals)} values = {m:.2f}"))
    if "count" in ops and not ops & {"share", "threshold", "difference", "per", "nearest", "within"} and not con:
        vf = _value_filter(d, recs, q)
        if vf:
            h, v = vf
            n = sum(1 for r in recs if r.get(h) == v)
            return f"{n} trees have {h} = {v}.", _scope_ev(d, k, f"{h} = {v}: {n} records")
        if re.findall(r"\b([A-Z][A-Za-z]*\d\w*)", q):
            return None  # a named category we cannot find in the data
        return f"The register contains {len(recs)} tree records.", _scope_ev(d, k, f"{len(recs)} features")
    return None


def route(q, c, d):
    """Operation family from lib_ops words + lib_schema concepts + record ids read from the loaded register."""
    toks = set(lib_schema.tokens(q))
    ops = set(lib_ops.ops_of(q))
    ids = _gisids(q)
    ys = _year_range(q)
    want = lambda *ws: any(w in toks for w in ws)
    if want("licence", "license", "licensing"):
        return h_licence
    if want("longitude", "latitude", "coordinate", "coordinates"):
        return h_lonlat
    if len(ids) >= 2:
        if want("union") or "at least" in q.lower():
            return h_union
        if want("intersection", "area"):
            return h_intersection
        return h_gap
    exact = [h for h in _fields(d) if lib_schema.fold(h) in toks and h != _C["id"]]
    if exact and want("mean", "means", "meaning"):
        return h_field_def
    if ids and (_asks(q, "circumference") or _asks(q, "trunk")):
        return h_trunk_diam
    if ids and ("within" in ops or want("radius")):
        return h_radius
    if ids and want("area"):
        return h_disc
    if want("zero"):
        return h_zero
    if ids and _asks(q, "genus"):
        return h_latin_genus
    if _asks(q, "genus") and want("null", "missing", "blank", "empty"):
        return h_null_genus
    if _asks(q, "plant_year"):
        if _asks(q, "age") and (want("compare") or "difference" in ops):
            return h_age_compare
        if _asks(q, "age") and want("null", "missing") and "share" not in ops and q.lower().count("how many") < 2:
            return h_year_no_age
        if len(ys) >= 2 and "share" in ops:
            return h_year_pct
        if want("null", "missing"):
            return h_nulls_year_age
    if _asks(q, "species"):
        return h_labels
    if want("each", "per") and want("layer", "layers"):
        return h_genus_layers
    if want("pooled", "overall"):
        return h_pooled
    exts = {pathlib.Path(f).suffix.lower().lstrip(".") for f in d.files}
    if want("distinct", "duplicate", "duplicates", "unique") or len(exts & toks) >= 2:
        return h_distinct
    if "nearest" in ops or want("distance"):
        return h_nearest
    if _asks(q, "street") and "share" in ops:
        return h_street_share
    if _asks(q, "street") and "max" in ops:
        return h_top_street
    E, N = _xy_nums(d, q)
    if len(E) >= 2 and len(N) >= 2:
        return h_box_out if want("outside") else h_box_filter
    if ops & {"count", "total"} and want("complete", "whole", "entire", "every", "representative") and not ids:
        return h_coverage
    if _asks(q, "genus") and "max" in ops:
        return h_top_genus
    if ids:
        return h_generic
    return h_agg if h_agg(d, q, c) else None


def answer(question, context, files):
    try:
        d = _load(files)
        fn = route(question or "", context or "", d)
        if fn is None:
            return None
        res = fn(d, question or "", context or "")
        if not res or not res[0]:
            return None  # the handler found no bound column or value for this question
        mark = _C.__missing__("")  # the prefix every unbound concept carries
        if mark in res[0] or not res[1] or any(mark in str(e) for e in res[1]):
            return None  # a concept the answer needs is unbound in these files (or no evidence): no claim
        return {"answer": res[0], "evidence": res[1]}
    except Exception:
        return None
