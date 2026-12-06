"""Pack w5a: RNB (Referentiel National des Batiments) building extract.

Reads the native list snapshot / detail objects (arrays of objects keyed by building ID with
point, shape, addresses, external IDs, plots), the derived GeoJSON, the collection record and
the organiser guide. Every number is computed from the files at run time; parameters
(IDs, budgets, factors, radii, caps, addresses) are parsed from the question.
"""
import json, math, pathlib, re, unicodedata
from functools import lru_cache
from itertools import combinations
from packs import lib_ops, lib_schema, lib_time

NUM = r"(\d[\d,   ]*(?:\.\d+)?)"


# ---------------------------------------------------------------- loading
def _load_json(p):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None



K = {}  # source field names, bound from the records at load time


def _bk(keys, *pieces):
    """first key whose word-pieces cover all pieces (a piece of 3+ letters may be a word prefix)"""
    for k in keys or []:
        t = [x for x in re.split(r"[^a-z0-9]+", str(k).lower()) if x]
        if all(any(x == p or (len(p) > 2 and x.startswith(p)) for x in t) for p in pieces):
            return k
    return None


def _addr_key(keys):
    """address-list key, spelled the English, French/German (adresse, adressen) or Dutch (adres) way"""
    return _bk(keys, "address") or _bk(keys, "adres") or _bk(keys, "adr")


_WKT = re.compile(r"\s*(multi)?(polygon|point|linestring)\s*(z\s*)?\(", re.I)


def _geo_type(v):
    """geometry type of a GeoJSON dict or a WKT string, else None"""
    if isinstance(v, dict) and "coordinates" in v:
        return str(v.get("type") or "")
    if isinstance(v, str):
        m = _WKT.match(v)
        if m:
            return ("Multi" if m.group(1) else "") + m.group(2).capitalize().replace("string", "String")
    return None


def _geo_keys(objs):
    """(point key, outline key) picked by the value shape, not by the key name"""
    pt = sh = None
    for o in objs:
        for k, v in o.items():
            t = _geo_type(v)
            if t == "Point" and pt is None:
                pt = k
            elif t and t != "Point" and sh is None:
                sh = k
        if pt and sh:
            break
    return pt, sh


def _to_geom(v):
    from shapely.geometry import shape as shp
    from shapely import wkt
    return shp(v) if isinstance(v, dict) else wkt.loads(v)


def _unwrap(obj):
    """a building array, or the first building array held by a wrapper object"""
    if isinstance(obj, dict):
        return next((v for v in obj.values() if _is_rnb_array(v)), obj)
    return obj


def _is_rnb_array(obj):
    if not (isinstance(obj, list) and obj and isinstance(obj[0], dict)):
        return False
    o = obj[0]
    ak = _addr_key(o)
    return bool(_bk(o, "id") and ak and isinstance(o.get(ak), list)
                and any(_geo_type(v) for v in o.values()))


def _bind(objs, coll):
    objs = [o for o in objs or [] if isinstance(o, dict)]
    top = list(dict.fromkeys(k for o in objs for k in o))
    k = {"id": _bk(top, "id"), "addr": _addr_key(top), "ext": _bk(top, "ext"), "plot": _bk(top, "plot"),
         "active": _bk(top, "active")}

    def sub(tag):
        return list(dict.fromkeys(x for o in objs for e in (o.get(k[tag]) or []) if isinstance(e, dict) for x in e)) if k[tag] else []
    A, E, Pl = sub("addr"), sub("ext"), sub("plot")
    k.update(ban=_bk(A, "ban"), snum=_bk(A, "number"), srep=_bk(A, "rep"), zip=_bk(A, "zip"), insee=_bk(A, "insee"),
             made=_bk(E, "creat"), version=_bk(E, "version"), cover=_bk(Pl, "cover"))
    C = list(coll) if isinstance(coll, dict) else []
    for t in ("complete", "random", "selection", "continuation", "acquired", "filter"):
        k[t] = _bk(C, t)
    flt = coll.get(k["filter"]) if C and k["filter"] else None
    k["name"] = _bk(list(flt), "name") if isinstance(flt, dict) else None
    k["pt"], k["shape"] = _geo_keys(objs)
    return k


def match(files):
    has_arr = False
    for f in files:
        f = pathlib.Path(f)
        if f.suffix.lower() not in (".json", ".geojson"):
            continue
        if f.stat().st_size > 50_000_000:
            continue
        obj = _load_json(f)
        obj = _unwrap(obj)
        if _is_rnb_array(obj):
            has_arr = True
    return has_arr


def _sid(p):
    return pathlib.Path(p).name.split("__")[0]


def _fname(p):
    n = pathlib.Path(p).name
    return n.split("__", 1)[1] if "__" in n else n


class Data:
    pass


# The metric CRS comes from the question or its context at run time ("EPSG:xxxx", or a projected
# CRS named there that covers the data). With no CRS stated, it falls back to the WGS 84 UTM zone
# of the supplied markers (pyproj), so the fallback depends only on where the data lies.
def _epsg_in_text(t):
    for m in re.finditer(r"EPSG\s*:?\s*(\d{4,5})", t or "", re.I):
        if m.group(1) != "4326":
            return m.group(1)
    return None


@lru_cache(maxsize=4)
def _bbox(key):
    xs, ys = [], []
    for f in key:
        f = pathlib.Path(f)
        if f.suffix.lower() not in (".json", ".geojson"):
            continue
        obj = _load_json(f)
        obj = _unwrap(obj)
        if not _is_rnb_array(obj):
            continue
        ptk = _geo_keys(obj)[0]
        for o in obj:
            c = ((o.get(ptk) or {}).get("coordinates") or []) if ptk else []
            if len(c) >= 2:
                xs.append(float(c[0])); ys.append(float(c[1]))
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


@lru_cache(maxsize=4)
def _projected_near(bb):
    from pyproj.aoi import AreaOfInterest
    from pyproj.database import query_crs_info
    from pyproj.enums import PJType
    return query_crs_info(auth_name="EPSG", pj_types=PJType.PROJECTED_CRS,
                          area_of_interest=AreaOfInterest(*bb), contains=True)


def _epsg_named(t, bb):
    """A projected CRS named in words (e.g. its EPSG name's projection part) whose area covers the data."""
    if not bb or not t:
        return None
    tn = re.sub(r"[^a-z0-9]", "", t.lower())
    best = None
    for info in _projected_near(bb):
        part = info.name.split(" / ")[-1]
        pn = re.sub(r"[^a-z0-9]", "", part.lower())
        if len(pn) >= 4 and pn in tn and (best is None or len(pn) > best[0]):
            best = (len(pn), info.code)
    return best[1] if best else None


def _epsg_from_location(bb):
    from pyproj.aoi import AreaOfInterest
    from pyproj.database import query_utm_crs_info
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    infos = query_utm_crs_info(datum_name="WGS 84", area_of_interest=AreaOfInterest(cx, cy, cx, cy))
    return infos[0].code


def _epsg(text, key):
    code = _epsg_in_text(text)
    if code:
        return code
    bb = _bbox(key)
    try:
        code = _epsg_named(text, bb)
    except Exception:
        code = None
    if code:
        return code
    return _epsg_from_location(bb) if bb else None


@lru_cache(maxsize=4)
def _data(key, epsg):
    files = [pathlib.Path(x) for x in key]
    D = Data()
    D.records = D.details = D.geo = D.coll = D.guide = None
    for f in files:
        if f.suffix.lower() in (".json", ".geojson"):
            obj = _load_json(f)
            if isinstance(obj, dict) and obj.get("type") == "FeatureCollection":
                D.geo = f
            elif _is_rnb_array(_unwrap(obj)):
                obj = _unwrap(obj)
            if _is_rnb_array(obj):
                if any(_bk(o, "plot") for o in obj):
                    D.details, D.det_obj = f, obj
                else:
                    D.records, D.rec_obj = f, obj
            elif isinstance(obj, dict) and obj.get("type") != "FeatureCollection":
                D.coll, D.coll_obj = f, obj
        elif f.suffix.lower() in (".txt", ".md"):
            D.guide = f
    objs = getattr(D, "det_obj", None) or getattr(D, "rec_obj", None)
    K.clear()
    K.update(_bind(objs, getattr(D, "coll_obj", None)))
    D.K = dict(K)
    objs = [o for o in objs if isinstance(o, dict) and o.get(K["id"])]
    for o in objs:  # tolerate records with missing or null list fields
        for k in [k for k in (K["addr"], K["ext"]) if k]:
            o[k] = [x for x in (o.get(k) or []) if isinstance(x, dict)]
    D.main = D.details or D.records
    D.objs = objs
    D.by_id = {o[K["id"]]: o for o in objs}
    D.index = {o[K["id"]]: i for i, o in enumerate(objs)}
    from pyproj import Transformer
    from shapely.ops import transform
    D.epsg = epsg
    tr = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    D.geom, D.pt = {}, {}
    for o in objs:
        s = o.get(K["shape"]) if K["shape"] else None
        D.geom[o[K["id"]]] = transform(tr.transform, _to_geom(s)) if _geo_type(s) else None
        p = o.get(K["pt"]) if K["pt"] else None
        D.pt[o[K["id"]]] = transform(tr.transform, _to_geom(p)) if _geo_type(p) else None
    return D


def _get(files, q=None):
    key = tuple(sorted(str(f) for f in files))
    return _data(key, _epsg(q, key))


# ---------------------------------------------------------------- helpers
def f2(x):
    return f"{x:,.2f}"


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s)).strip()


def _nums(q):
    out = []
    for m in re.finditer(r"(?<![A-Z0-9])(\d[\d,]*(?:\.\d+)?)", q):
        t = m.group(1).replace(",", "")
        try:
            out.append((float(t), m.start(), m.end()))
        except ValueError:
            pass
    return out


def _ids(q, D):
    """building ids from the records that the question names, in question order"""
    return sorted((r for r in D.by_id if r and str(r) in q), key=lambda r: q.index(str(r)))


def is_poly(D, rid):
    g = D.geom.get(rid)
    return g is not None and g.geom_type in ("Polygon", "MultiPolygon")


def area(D, rid):
    return D.geom[rid].area if is_poly(D, rid) else None


def ev(D, rid, what, f=None):
    f = f or D.main
    i = D.index.get(rid)
    loc = f"object [{i}] {K['id']}={rid}" if i is not None else f"{K['id']}={rid}"
    return f"{_sid(f)} | {_fname(f)}, {loc} | {what}"


def ev_file(D, f, loc, what):
    return f"{_sid(f)} | {_fname(f)}, {loc} | {what}"


def plots(o):
    return o.get(K["plot"]) or []


def _guide_text(D):
    if not D.guide:
        return ""
    try:
        return D.guide.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _sent(D, *words):
    """First guide sentence that contains all the given words (case-insensitive), else None."""
    for s_ in re.split(r"(?<=[.!?])\s+", _guide_text(D)):
        if all(w.lower() in s_.lower() for w in words):
            return s_.strip().rstrip(".")
    return None


def _guide_ev(D, fallback, *words):
    if not D.guide:
        return None
    return ev_file(D, D.guide, "field meanings", _sent(D, *words) or fallback)


def _keys(D):
    """Every field name used in the records, including nested address/external ID/plot fields."""
    ks = set()
    for o in D.objs:
        ks |= set(o)
        for sub in (K["addr"], K["ext"], K["plot"]):
            for x in o.get(sub) or []:
                if isinstance(x, dict):
                    ks |= {f"{sub}.{k}" for k in x}
    return ks


def _keys_like(D, pat):
    return sorted(k for k in _keys(D) if re.search(pat, k, re.I))


def _lonlat(o):
    c = ((o.get(K["pt"]) or {}).get("coordinates") if K.get("pt") else None) or [None, None]
    return c[0], c[1]




def _addr_txt(a):
    rep = f" {a[K['srep']]}" if a.get(K["srep"]) else ""
    return f"{a.get(K['snum']) or ''}{rep} {a.get('street') or ''}".strip()


# ---------------------------------------------------------------- handlers
def h_count_dupes(q, D):
    n = len(D.objs)
    ids = [o[K["id"]] for o in D.objs]
    dup = len(ids) - len(set(ids))
    ev_ = [ev_file(D, D.main, f"array of {n} objects", f"{n} building objects, {len(set(ids))} distinct building ID values")]
    if D.geo:
        g = _load_json(D.geo)
        ev_.append(ev_file(D, D.geo, "features", f"{len(g['features'])} features with the same ids"))
    rep = "no RNB ID repeats" if dup == 0 else f"{dup} RNB ID values repeat"
    return (f"The extract contains {n} building records, and {rep}: there are {len(set(ids))} distinct building ID values "
            f"for {n} records, so each record is a separate building identifier."), ev_


def h_flatten_join(q, D):
    rid = _ids(q, D)[0]
    o = D.by_id[rid]
    na, ne = len(o[K["addr"]]), len(o[K["ext"]])
    rows = na * ne
    b = 1 if rows else 0
    return (f"Flattening {rid} gives {na} address rows and {ne} external IDs rows; joining them on the RNB ID pairs every "
            f"address with every external ID, so the join returns {na} × {ne} = {rows} output rows. Those {rows} rows "
            f"still represent only {b} building ({rid}); the row count is a many-to-many fan-out, not a building count."), \
        [ev(D, rid, f"addresses has {na} entries; external IDs has {ne} entries")]




def h_addr_sources(q, D):
    rid = _ids(q, D)[0]
    o = D.by_id[rid]
    A = o[K["addr"]]
    from collections import Counter
    c = Counter(a.get("source") for a in A)
    noban = sum(1 for a in A if not a.get(K["ban"]))
    parts = ", ".join(f"{v} from {k}" for k, v in c.items())
    return (f"{rid} has {len(A)} address links: {parts}. {noban} of those links have no address-base ID "
            f"(address-base ID is null), and {len(A) - noban} carry a address-base ID."), \
        [ev(D, rid, f"address links: source counts {dict(c)}; address-base ID null in {noban}")]


def _addr_hits(q, D):
    """Find addresses mentioned in the question: numbers (with optional rep) before a street name."""
    qn = _norm(q)
    streets = {}
    for o in D.objs:
        for a in o[K["addr"]]:
            s = _norm(a.get("street"))
            if s and s in qn:
                streets.setdefault(s, []).append((o, a))
    if not streets:
        return None, []
    s = max(streets, key=len)
    pos = qn.index(s)
    before = qn[:pos]
    m = re.search(r"((?:\d+\s*(?:bis|ter|quater)?\s*(?:and|et|,|&)?\s*)+)$", before.strip() + " ")
    wanted = []
    if m:
        for t in re.finditer(r"(\d+)\s*(bis|ter|quater)?", m.group(1)):
            wanted.append((t.group(1), (t.group(2) or "").lower()))
    hits = []
    for o, a in streets[s]:
        num = str(a.get(K["snum"]) or "")
        rep = (a.get(K["srep"]) or "").lower()
        if not wanted or (num, rep) in wanted:
            hits.append((o, a))
    return s, hits


def h_same_building(q, D):
    s, hits = _addr_hits(q, D)
    if not hits:
        return None
    bids = sorted({o[K["id"]] for o, a in hits})
    ev_ = [ev(D, o[K["id"]], f"address id {a['id']} = {_addr_txt(a)}, address-base ID {a.get(K['ban'])}") for o, a in hits]
    alist = " and ".join(f"{_addr_txt(a)} (address ID {a['id']})" for o, a in hits)
    if len(bids) == 1:
        return (f"Yes. Both addresses are linked to the same RNB building, {bids[0]}: {alist}."), ev_
    return (f"No. The addresses are linked to different RNB buildings ({', '.join(bids)}): {alist}."), ev_


def h_shared_address(q, D):
    s, hits = _addr_hits(q, D)
    if not hits:
        return None
    bids = sorted({o[K["id"]] for o, a in hits}, key=lambda r: D.index[r])
    aids = sorted({a["id"] for o, a in hits})
    ev_ = [ev(D, o[K["id"]], f"address id {a['id']} = {_addr_txt(a)}") for o, a in hits]
    txt = _addr_txt(hits[0][1])
    ans = (f"{len(bids)} RNB buildings are linked to {txt}: {', '.join(bids)} (shared address ID {', '.join(aids)}). ")
    if len(bids) > 1:
        g1, g2 = D.geom[bids[0]], D.geom[bids[1]]
        p1, p2 = D.pt[bids[0]], D.pt[bids[1]]
        both = g1 is not None and g2 is not None
        ov = g1.intersection(g2).area if both else 0.0
        small = min(g1.area, g2.area) if both else 0.0
        share = ov / small * 100 if small > 0 else 0.0
        md = f"markers {f2(p1.distance(p2))} m apart" if p1 is not None and p2 is not None else "separate records"
        if both and ov * 2 >= small:
            ans += (f"Not on the address alone: they keep separate RNB identifiers and {md}, but their footprints "
                    f"overlap by {f2(ov)} m² ({f2(share)}% of the smaller one), so they may be duplicate records of one "
                    f"building and are worth a geometry review before any merge.")
        else:
            ans += (f"No, the shared address is not enough to merge them: they keep separate RNB identifiers, {md} "
                    f"and " + (f"separate footprints ({f2(ov)} m² overlap)" if both else "not two comparable footprints")
                    + ", and an address link can legitimately point to several buildings at the same entrance or plot.")
    return ans, ev_






def h_points_only(q, D):
    pts = [r for r in D.by_id if not is_poly(D, r)]
    n = len(D.objs)
    return (f"{len(pts)} of the {n} buildings have a shape that is only a Point, so they still need an outline before a "
            f"footprint can be measured: {', '.join(pts)}."), \
        [ev(D, r, "shape type Point (no polygon outline)") for r in pts]


def h_is_active(q, D):
    from collections import Counter
    ca = Counter(o.get(K["active"]) for o in D.objs)
    cs = Counter(o.get("status") for o in D.objs)
    ev_ = [ev_file(D, D.main, "active flag / status fields", f"active flag counts {dict(ca)}; status counts {dict(cs)}")]
    g = _guide_ev(D, "active flag / status meaning", K["active"])
    if g:
        ev_.append(g)
    sa = ", ".join(f"{v} records with active flag={str(k).lower()}" for k, v in ca.items())
    ss = ", ".join(f"{v} with status '{k}'" for k, v in cs.items())
    occ = _keys_like(D, r"occup|vacan|usage|tenant|resident")
    gs = _sent(D, K["active"])
    if not gs:  # the flag's meaning must come from the source guide
        return None
    meaning = f"the source guide says \"{gs}\""
    if occ:
        return (f"Not on its own: {meaning}. Occupancy-related field(s) {', '.join(occ)} exist and should be used "
                f"instead. In these records there are {sa} and {ss}."), ev_
    return (f"{meaning[:1].upper()}{meaning[1:]}. In these records there are {sa} and "
            f"{ss}. None of the {len(_keys(D))} field names in the extract names occupancy or use."), ev_


def h_largest(q, D):
    polys = sorted((r for r in D.by_id if is_poly(D, r)), key=lambda r: -area(D, r))
    small = bool(re.search(r"\bsmallest\b", q, re.I))
    r = polys[-1] if small else polys[0]
    word = "smallest" if small else "largest"
    return (f"The {word} measurable footprint is {r}, at {f2(area(D, r))} m² (shape polygon area in EPSG:{D.epsg}, holes "
            f"excluded; {len(D.objs) - len(polys)} point-only records cannot be measured)."), \
        [ev(D, r, f"shape {D.geom[r].geom_type} area {f2(area(D, r))} m²")]


def _src_key(s):
    return re.sub(r"[^a-z]", "", s.lower())


def h_ext_without(q, D):
    srcs = sorted({e["source"] for o in D.objs for e in o[K["ext"]]})
    ql = _src_key(q)
    pos = {s: ql.find(_src_key(s)) for s in srcs if _src_key(s) in ql}
    m = re.search(r"\bbut (?:no|not|without)\b(.*)", q, re.I)
    if not m or len(pos) < 2:
        return None
    neg = _src_key(m.group(1))
    no = [s for s in pos if _src_key(s) in neg][0]
    yes = [s for s in pos if s != no][0]
    hit = [o[K["id"]] for o in D.objs if any(e["source"] == yes for e in o[K["ext"]])
           and not any(e["source"] == no for e in o[K["ext"]])]
    return (f"{len(hit)} supplied buildings have a {yes} external reference but no {no} external reference: "
            f"{', '.join(hit)}."), [ev(D, r, f"external IDs sources {[e['source'] for e in D.by_id[r][K['ext']]]}") for r in hit]


def h_parcels(q, D):
    rid = _ids(q, D)[0]
    P = plots(D.by_id[rid])
    top = max(P, key=lambda p: p[K["cover"]])
    return (f"{rid} has {len(P)} parcel links. The parcel covering the largest share of its building geometry is "
            f"{top['id']}, with cover ratio {top[K['cover']]}, i.e. {f2(top[K['cover']] * 100)}% of the "
            f"building."), [ev(D, rid, f"plots: {len(P)} entries; max cover ratio {top[K['cover']]} on {top['id']}", D.details)]


def h_created_at(q, D):
    rid = _ids(q, D)[0]
    o = D.by_id[rid]
    ql = _src_key(q)
    E = [e for e in o[K["ext"]] if _src_key(e["source"]) in ql] or o[K["ext"]]
    e = E[0]
    ev_ = [ev(D, rid, f"external IDs {e['source']} id {e['id']} creation date {e[K['made']]}")]
    g = _guide_ev(D, "external IDs meaning", K["ext"], K["made"])
    if g:
        ev_.append(g)
    built = _keys_like(D, r"construct|built|build_year|year|annee|date_constr")
    gs = _sent(D, K["made"]) or _sent(D, K["made"].split("_")[0], K["ext"])
    tail = (f"The extract has the field(s) {', '.join(built)} for a construction date." if built else
            f"None of the {len(_keys(D))} field names in the extract names a construction year or date.")
    return (f"The {K['made']} value {e[K['made']]} sits on {rid}'s {e['source']} external-ID link ({e['id']}, version "
            f"{e[K['version']]}), not on the building record itself"
            + (f"; the source guide says \"{gs}\". " if gs else ". ") + tail), ev_


def h_radius(q, D):
    rid = _ids(q, D)[0]
    m = re.search(NUM + r"\s*(?:metres|meters|m)\b", q)
    r = float(m.group(1).replace(",", "").replace(" ", ""))
    c = D.pt[rid]
    hit = sorted(((o, c.distance(D.pt[o])) for o in D.by_id if o != rid), key=lambda t: t[1])
    hit = [(o, d) for o, d in hit if d <= r + 1e-9]
    lst = "; ".join(f"{o} ({f2(d)} m)" for o, d in hit)
    return (f"{len(hit)} other supplied markers lie within {f2(r).rstrip('0').rstrip('.')} m of {rid}'s marker (straight-line "
            f"EPSG:{D.epsg} distance): {lst}." if hit else
            f"No other supplied marker lies within {r} m of {rid}'s marker."), \
        [ev(D, rid, "point (centre marker)")] + [ev(D, o, f"point at {f2(d)} m") for o, d in hit[:10]]


def h_webmap(q, D):
    rid = _ids(q, D)[0]
    o = D.by_id[rid]
    lon, lat = _lonlat(o)
    st = _geo_type(o.get(K["shape"])) if K["shape"] else None
    return (f"In the supplied WGS84 record, {rid}'s marker (point) is at longitude {lon} and latitude {lat}. For the building "
            f"outline use the {K['shape']} field (here a {st}); point is only a representative marker, not the outline."), \
        [ev(D, rid, f"point.coordinates [{lon}, {lat}]; shape type {st}")]


def h_ext_ref(q, D):
    rid = _ids(q, D)[0]
    o = D.by_id[rid]
    ql = _src_key(q)
    E = [e for e in o[K["ext"]] if _src_key(e["source"]) in ql] or o[K["ext"]]
    parts = "; ".join(f"the {e['source']} external ID is {e['id']} with source version {e[K['version']]}" for e in E)
    return (f"For {rid}, {parts}."), [ev(D, rid, f"external IDs {e['source']}: id {e['id']}, source version {e[K['version']]}") for e in E]


def h_mean_area(q, D):
    polys = [r for r in D.by_id if is_poly(D, r)]
    tot = sum(area(D, r) for r in polys)
    n = len(D.objs)
    return (f"The mean footprint among buildings with a polygon is {f2(tot / len(polys))} m², using a denominator of "
            f"{len(polys)} polygon buildings (total {f2(tot)} m²). The other {n - len(polys)} of the {n} records are "
            f"point-only and are excluded rather than counted as zero."), \
        [ev_file(D, D.main, "shape of all objects", f"{len(polys)} Polygon/MultiPolygon shapes, {n - len(polys)} Point shapes; EPSG:{D.epsg} area sum {f2(tot)} m²")]


def h_pct_poly(q, D):
    polys = [r for r in D.by_id if is_poly(D, r)]
    n = len(D.objs)
    out = [r for r in D.by_id if not is_poly(D, r)]
    return (f"{len(polys)} of the {n} supplied buildings have a polygon shape, so {f2(100 * len(polys) / n)}% can be "
            f"included in a polygon-footprint total, and {len(out)} would be left out ({', '.join(out)}, whose shape is "
            f"only a point)."), [ev(D, r, "shape type Point") for r in out]




def _tidy(t):
    t = re.sub(r"(?<=[A-Za-z:])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", t or "")
    return re.sub(r"\s+", " ", t)


def h_coverage_city(q, D):
    c = getattr(D, "coll_obj", {}) or {}
    ev_ = [ev_file(D, D.coll, k, f"{k} = {c[k]}") for k in (K["complete"], K["random"], K["selection"], K["continuation"]) if k in c]
    city = (c.get(K["filter"]) or {}).get(K["name"], "the city")
    if c.get(K["complete"]) is True:
        return (f"Yes. The collection record says completeness flag is true for {city}, so the {len(D.objs)} buildings "
                f"cover the whole city filter (random-sample flag {str(c.get(K['random'])).lower()}, acquired "
                f"{c.get(K['acquired'])})."), ev_
    sel = _tidy(c.get(K["selection"], "")).rstrip(".") if K.get("selection") else ""
    if c.get(K["complete"]) is not False:
        return None
    return (f"No. The collection record says completeness flag is false and random-sample flag is "
            f"{str(c.get(K['random'])).lower()}"
            + (f"; it describes the selection as \"{sel}\"" if sel else "")
            + (f", with continuation flag {str(c.get(K['continuation'])).lower()}" if K.get("continuation") in c else "")
            + f". So the {len(D.objs)} buildings support only a label such as 'partial extract of {len(D.objs)} buildings for "
              f"{city} (acquired {c.get(K['acquired'])})', not 'all buildings in {city}'"
            + (", and as the random-sample flag is false it is not a random sample either." if c.get(K["random"]) is False else ".")), ev_


def h_shortlist(q, D):
    am = re.search(r"(?:over|more than|above|greater than|>)\s*" + NUM + r"\s*m", q)
    amin = float(am.group(1).replace(",", "").replace(" ", "")) if am else 0
    def need(kind):
        # "<n> or more <kind>", "at least <n> <kind>", "<kind> >= <n>": n as digits or a number word
        nw = "|".join(sorted((re.escape(w) for w in lib_time.NUM_WORDS if len(w) > 2 and w != "half"), key=len, reverse=True))
        m = (re.search(r"(\d+|" + nw + r")\s+(?:or more\s+|\+\s*)?(?:\w+\s+)?" + kind, q, re.I)
             or re.search(kind + r"\w*\s*(?:>=|≥|of at least|of)\s*(\d+)", q, re.I))
        if not m:
            return 0
        t = m.group(1).lower()
        v = int(t) if t.isdigit() else lib_time.NUM_WORDS.get(t, 0)
        return int(v) if v and float(v).is_integer() else 0
    na, npl = need("address"), need("parcel")
    hit = [o[K["id"]] for o in D.objs if is_poly(D, o[K["id"]]) and area(D, o[K["id"]]) > amin
           and len(o[K["addr"]]) >= na and len(plots(o)) >= npl]
    lst = "; ".join(f"{r} ({f2(area(D, r))} m², {len(D.by_id[r][K['addr']])} addresses, {len(plots(D.by_id[r]))} parcels)" for r in hit)
    return (f"{len(hit)} RNB IDs satisfy all the conditions (footprint over {f2(amin)} m², at least {na} address links and "
            f"at least {npl} parcel links): {lst}."), \
        [ev(D, r, f"area {f2(area(D, r))} m², {len(D.by_id[r][K['addr']])} addresses, {len(plots(D.by_id[r]))} parcel links", D.details) for r in hit]


def h_nearest(q, D):
    rid = _ids(q, D)[0]
    c = D.pt[rid]
    o, d = min(((o, c.distance(D.pt[o])) for o in D.by_id if o != rid), key=lambda t: t[1])
    return (f"The closest other supplied marker to {rid} is {o}, at a straight-line distance of {f2(d)} m in EPSG:{D.epsg} "
            f"(marker to marker, not a walking distance)."), [ev(D, rid, "point"), ev(D, o, f"point, {f2(d)} m away")]


def h_two_ids(q, D):
    a, b = _ids(q, D)[:2]
    d = D.pt[a].distance(D.pt[b])
    ga, gb = D.geom[a], D.geom[b]
    gap = ga.distance(gb)
    return (f"The marker-to-marker distance between {a} and {b} is {f2(d)} m, and the shortest gap between their supplied "
            f"building geometries is {f2(gap)} m, both measured in EPSG:{D.epsg}."), \
        [ev(D, a, f"point and {ga.geom_type} shape"), ev(D, b, f"point and {gb.geom_type} shape")]


def h_total_ha(q, D):
    polys = [r for r in D.by_id if is_poly(D, r)]
    tot = sum(area(D, r) for r in polys)
    return (f"The measurable footprints ({len(polys)} polygon buildings, holes excluded, EPSG:{D.epsg}) add up to {f2(tot)} m², "
            f"which is {tot / 10000:.5f} hectares. The {len(D.objs) - len(polys)} point-only records are not included."), \
        [ev_file(D, D.main, "shape of all objects", f"{len(polys)} polygon shapes, area sum {tot} m²")]


def h_parcel_pct(q, D):
    rid = _ids(q, D)[0]
    pid = next((str(x.get("id")) for x in plots(D.by_id[rid]) if x.get("id") and str(x["id"]) in q), None)
    P = plots(D.by_id[rid])
    p = next((x for x in P if pid and str(x["id"]) == pid), max(P, key=lambda x: x[K["cover"]]))
    gs = _sent(D, K["cover"])
    if not gs:  # the share's meaning must come from the source guide
        return None
    ev_ = [ev(D, rid, f"plots id {p['id']} cover ratio {p[K['cover']]}", D.details)]
    g = _guide_ev(D, "cover ratio meaning", K["cover"])
    if g:
        ev_.append(g)
    head = (f"About {f2(p[K['cover']] * 100)}% of {rid} lies on parcel {p['id']} (cover ratio "
            f"{p[K['cover']]}). ")
    pa_key = next((k for k in p if re.search(r"area|surface|contenance", k, re.I) and isinstance(p[k], (int, float))), None)
    a = area(D, rid)
    if pa_key and a:
        built = a * p[K["cover"]] / p[pa_key] * 100
        return head + (f"The ratio itself is the building's share, but the plot record also gives {pa_key} = {p[pa_key]}, "
                       f"so the built share of the parcel is {f2(a)} × {p[K['cover']]} / {p[pa_key]} = {f2(built)}%."), ev_
    return head + (f"That ratio alone does not tell us what percentage of the parcel is built on: "
                   + f"the source guide says \"{gs}\", "
                   + f"and the plot record has only the fields {', '.join(sorted(p))}, so the parcel's own area is not in "
                     f"the extract."), ev_


def h_parcel_sum(q, D):
    rid = _ids(q, D)[0]
    P = plots(D.by_id[rid])
    s = sum(p[K["cover"]] for p in P)
    a = area(D, rid)
    left = a * (1 - s)
    return (f"{rid}'s {len(P)} returned parcel pieces have cover ratio values summing to {s}, i.e. {f2(s * 100)}% "
            f"coverage. With a projected footprint of {f2(a)} m² (EPSG:{D.epsg}), {f2(left)} m² of the footprint is left outside "
            f"them ({f2((1 - s) * 100)}%)."), \
        [ev(D, rid, f"plots ratios {[round(p[K['cover']], 6) for p in P]}", D.details), ev(D, rid, f"shape area {a} m²")]




def h_postal(q, D):
    from collections import Counter
    pc = Counter(a.get(K["zip"]) for o in D.objs for a in o[K["addr"]] if (a.get(K["zip"]) or "").strip())
    blank = sum(1 for o in D.objs for a in o[K["addr"]] if not (a.get(K["zip"]) or "").strip())
    insee = sorted({a.get(K["insee"]) for o in D.objs for a in o[K["addr"]] if (a.get(K["zip"]) or "").strip()})
    codes = ", ".join(f"{k} ({v} links)" for k, v in sorted(pc.items()))
    return (f"The nonblank postal codes in the supplied address links are {codes}. All of those addresses record commune "
            f"INSEE code {', '.join(insee)}" + (f" ({blank} link{'s' if blank != 1 else ''} with a blank postal code {'are' if blank != 1 else 'is'} not counted)." if blank else ".")
            + (" Several postal codes map to the one commune code, so the postal code is not the commune identifier."
               if len(pc) > 1 and len(insee) == 1 else
               (" The postal and commune codes are different code systems, so one cannot stand in for the other."
                if pc else ""))), \
        [ev_file(D, D.main, "address links.postal code / municipality code", f"zipcodes {dict(pc)}; insee {insee}")]


def h_count_records(q, D):
    n = len(D.objs)
    if len(D.by_id) != n:  # repeated ids: the record count is not the building count
        return None
    return f"The extract holds {n} building records, one per distinct {K['id']}.", [ev_file(D, D.main, "all objects", f"{n} records")]


def h_count_no_addr(q, D):
    no = [o[K["id"]] for o in D.objs if not o[K["addr"]]]
    return (f"{len(no)} of the {len(D.objs)} buildings have an empty {K['addr']} list (no linked address)."), \
        [ev_file(D, D.main, f"{K['addr']} empty", ", ".join(map(str, no[:20])))]


def h_total_addr(q, D):
    n = sum(len(o[K["addr"]]) for o in D.objs)
    return (f"Summing the {K['addr']} lists over all {len(D.objs)} buildings gives {n} address links."), \
        [ev_file(D, D.main, f"{K['addr']} lengths", f"sum {n}")]


def h_field(q, D):
    """lookup of the record fields the question names; None when no asked field binds to a record key"""
    rid = (_ids(q, D) or [None])[0]
    if not rid:
        return None
    o = D.by_id[rid]
    keys = [k for k in lib_schema.header_terms(q.replace(str(rid), " "), [k for k in o if k != K["id"]])]
    if not keys:
        return None
    def val(v):
        if isinstance(v, list):
            return f"{len(v)} entries"
        if isinstance(v, dict):
            return f"an object with fields {', '.join(map(str, v))}"
        return str(v)
    parts = "; ".join(f"{k} = {val(o[k])}" for k in keys)
    return f"In the supplied record for {rid}: {parts}.", [ev(D, rid, parts)]


# ---------------------------------------------------------------- routing


# ---------------------------------------------------------------- routing by operation family
def _says(ql, *w):
    return any(re.search(r"\b" + re.escape(x), ql) for x in w)


def _route(q, D):
    ql = q.lower()
    ids = _ids(q, D)
    nid = len(ids)
    ops = set(lib_ops.ops_of(q))
    plot = _says(ql, "parcel", "plot")
    shape = _says(ql, "polygon", "footprint", "outline", "shape")
    ext = _says(ql, "external", "reference")
    lack = _says(ql, "without", "lack", "missing", "only", "no ", "not ")
    # join of nested lists, or of buildings through a shared address
    if "join" in ops and nid:
        return h_flatten_join
    if _addr_hits(q, D)[1]:
        return h_same_building if _says(ql, "same") else h_shared_address
    # definition / scope caveats, read from the guide and the collection record
    if nid and K.get("made") and _says(ql, K["made"].split("_")[0]):
        return h_created_at
    if K.get("active") and _says(ql, "active"):
        return h_is_active
    if not nid and K.get("complete") and _says(ql, "all ", "every", "complete", "whole", "entire", "sample", "representative"):
        return h_coverage_city
    # lookups
    if not nid and _says(ql, "postal", "postcode", "zip"):
        return h_postal
    if nid == 1 and _says(ql, "address") and _says(ql, "source", "link"):
        return h_addr_sources
    # totals, means, shares
    if plot and nid and ("total" in ops or _says(ql, "sum", "add up", "outside")):
        return h_parcel_sum
    if plot and nid and ("share" in ops or _says(ql, "built")):
        return h_parcel_pct
    if not nid and ("total" in ops or _says(ql, "hectare")) and shape:
        return h_total_ha
    if not nid and "mean" in ops and shape:
        return h_mean_area
    # set difference
    if not nid and ext and lack:
        return h_ext_without
    if not nid and "share" in ops and shape and not plot:
        return h_pct_poly
    if not nid and shape and lack:
        return h_points_only
    # threshold filter, extremes, duplicates
    if not nid and plot and _says(ql, "address") and "threshold" in ops:
        return h_shortlist
    if not nid and ops & {"max", "min"} and shape:
        return h_largest
    if not nid and _says(ql, "repeat", "duplicat", "distinct"):
        return h_count_dupes
    # spatial
    if nid and "nearest" in ops:
        return h_nearest
    if nid >= 2 and _says(ql, "distance", "gap", "apart"):
        return h_two_ids
    if nid and "within" in ops:
        return h_radius
    # id lookups
    if nid and plot:
        return h_parcels
    if nid and _says(ql, "longitude", "latitude", "map"):
        return h_webmap
    if nid and (ext or _says(ql, "version")):
        return h_ext_ref
    # plain counts over the whole extract
    if not nid and not (plot or shape or ext) and K.get("addr"):
        bld = _says(ql, "building", "record", "entr", "object")
        adr = _says(ql, "address")
        if adr and lack and bld and ops & {"count"}:
            return h_count_no_addr
        if adr and not lack and (ops & {"total", "count"}) and _says(ql, "all", "every", "across", "total", "sum", "over"):
            return h_total_addr
        if bld and not adr and not lack and ops & {"count"} and not _nums(q):
            return h_count_records
    return h_field if nid else None


def answer(question, context, files):
    try:
        question = question or ""
        D = _get(files, question + " " + (context or ""))
        h = _route(question, D)
        res = h(question, D) if h else None
        if not res:
            return None
        a, e = res
        return {"answer": a, "evidence": e}
    except Exception:
        return None
