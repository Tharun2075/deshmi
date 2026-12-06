"""Source pack: property-graph SQLite projection (CityGML buildings + OSM features).

Tables nodes / edges / projection_metadata; nodes carry labels_json + properties_json.
Every number is read from the file at run time; every parameter is parsed from the question/context.
"""
import json, math, re, sqlite3, collections, pathlib
from packs import lib_schema, lib_ops

_CACHE = {}


def _sqlite_files(files):
    out = []
    for f in files:
        p = pathlib.Path(f)
        try:
            with open(p, "rb") as fh:
                if fh.read(16).startswith(b"SQLite format 3"):
                    out.append(p)
        except Exception:
            pass
    return out


def match(files):
    for p in _sqlite_files(files):
        try:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            t = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            ok = {"nodes", "edges", "projection_metadata"} <= t and c.execute(
                "select 1 from nodes where labels_json like '%\"Building\"%' limit 1").fetchone() is not None
            c.close()
            if ok:
                return True
        except Exception:
            pass
    return False


# ---------------------------------------------------------------- loading
class G:
    pass


def _load(files):
    sq = _sqlite_files(files)
    p = next((x for x in sq if match([x])), sq[0] if sq else None)
    if p is None:
        raise ValueError("no SQLite projection among the files")
    if str(p) in _CACHE:
        return _CACHE[str(p)]
    g = G()
    g.path = p
    g.sid, g.fname = (p.name.split("__", 1) + [p.name])[:2] if "__" in p.name else ("SRC", p.name)
    g.c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    g.nodes = {}          # node_id -> (original_id, labels, props)
    g.by_orig = {}
    g.by_label = collections.defaultdict(list)
    for nid, oid, lj, pj in g.c.execute(
            "select node_id, original_id, labels_json, properties_json from nodes "
            "where labels_json like '%Building%' or labels_json like '%Osm%' or labels_json like '%Dataset%'"):
        labels = json.loads(lj)
        props = json.loads(pj) if pj else {}
        g.nodes[nid] = (oid, labels, props)
        g.by_orig[str(oid)] = nid
        for l in labels:
            g.by_label[l].append(nid)
    g.meta = {}
    for k, v in g.c.execute("select key, value_json from projection_metadata"):
        try:
            g.meta[k] = json.loads(v)
        except Exception:
            g.meta[k] = v
    g.crs = _detect_crs(g)
    g.enriched = [(s, e, json.loads(pj) if pj else {}) for s, e, pj in g.c.execute(
        "select start_node_id, end_node_id, properties_json from edges where relationship_type='ENRICHED_BY'")]
    _CACHE[str(p)] = g
    return g


def exact(g, label):
    """Nodes whose label list ends with exactly this label (exact label membership)."""
    return [n for n in g.by_label.get(label, [])]


def ev(g, where, what):
    return f"{g.sid} | {g.fname}, {where} | {what}"


def fnum(x):
    try:
        return float(x)
    except Exception:
        return None


def r2(x, d=2):
    return f"{x:,.{d}f}"


def tags(props):
    t = props.get("other_tags")
    if isinstance(t, str):
        try:
            return json.loads(t)
        except Exception:
            return {}
    return t or {}


def _detect_crs(g):
    """EPSG code declared in projection_metadata (crs keys first), else in any Dataset/Building node property."""
    keys = sorted(g.meta, key=lambda k: 0 if "crs" in k.lower() or "srs" in k.lower() else 1)
    for k in keys:
        m = re.search(r"EPSG(?::+|\D{0,12})(\d{4,5})", json.dumps(g.meta[k], ensure_ascii=False))
        if m:
            return f"EPSG:{m.group(1)}"
    for nid, (_, labels, props) in g.nodes.items():
        m = re.search(r"EPSG(?::+|\D{0,12})(\d{4,5})", json.dumps(props, ensure_ascii=False))
        if m:
            return f"EPSG:{m.group(1)}"
    return None


def crs_label(g):
    return g.crs or "the source projected CRS"


def meta_text(g, key, n=220):
    v = g.meta.get(key)
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return (s or "")[:n]


# ---------------------------------------------------------------- field binding by multilingual word-piece (local helpers)
_PIECES = {  # short stems in several languages, matched inside folded header tokens
    "address": ("address", "adress", "osoite", "anschrift", "adresse", "street"),
    "storeys": ("storey", "floor", "level", "kerro", "geschoss", "etage"),
    "completion": ("complet", "valmist", "baujahr", "fertig", "built"),
    "ground": ("ground", "gelaende", "terrain", "maanpinta"),
}


def _is_int_small(v):
    f = fnum(v)
    return f is not None and not isinstance(v, bool) and f == int(f) and 0 <= f <= 200


def _is_addr(v):
    return isinstance(v, str) and re.search(r"\d", v) is not None and "<" not in v


def _is_date(v):
    return isinstance(v, str) and re.match(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./]\d{1,2}[./]\d{2,4}", v) is not None


def _is_num(v):
    return fnum(v) is not None and not isinstance(v, bool)


def pkey(props, concept, osm=False, want=None):
    """first property key whose folded tokens hold one of the concept's word-pieces (and whose value passes `want`)"""
    for k, v in props.items():
        if k.lower().startswith("osm_") != osm:
            continue
        j = "".join(lib_schema.tokens(k))
        if any(pc in j for pc in _PIECES[concept]) and v is not None and (want is None or want(v)):
            return k
    return None


def hkey(props):
    """the non-OSM numeric property that best names a height (lib_schema concept 'height')"""
    hs = [k for k, v in props.items() if not k.lower().startswith("osm_") and _is_num(v) and k != "bbox"]
    sc = lib_schema.scores(hs, "height")
    return sc[0][1] if sc else None


def _dump_key(g):
    """projection_metadata key whose value names the source file (pbf/osm/xml/gml/zip archive)"""
    exts = tuple("." + x for x in "pbf osm xml gml zip gz bz2".split())
    return next((k for k, v in g.meta.items() if any(e in str(v).lower() for e in exts)), None)


def _crs_key(g):
    return next((k for k in g.meta if "crs" in k.lower()), None)


def _kind_key(p):
    return next((k for k, v in p.items() if k.startswith("osm_") and k not in ("osm_id", "osm_type", "osm_name") and v), None)


def _osm_labels(g):
    """labels carried by OSM records, minus the umbrella labels that cover every OSM record"""
    cnt = {l: len([n for n in ids if g.nodes[n][2].get("osm_type")]) for l, ids in g.by_label.items()}
    top = max(cnt.values()) if cnt else 0
    return [l for l, c in cnt.items() if 0 < c < top]


def _label_named(g, text):
    tl = text.lower()
    hit = [l for l in _osm_labels(g) if l.lower() in tl]
    return max(hit, key=len) if hit else None


def _label_by_token(g, text):
    tl = text.lower()
    hit = [l for l in _osm_labels(g) if lib_schema.tokens(l) and lib_schema.tokens(l)[-1] in tl]
    return max(hit, key=len) if hit else None


# ---------------------------------------------------------------- entity lookup from question/context
def find_building(g, text):
    """a Building whose original id appears in the text (whole, or as a unique id prefix)"""
    bset = set(exact(g, "Building"))
    toks = [t.rstrip("-.,;:") for t in re.findall(r"[\w:/.-]{8,}", text)]
    for t in toks:
        if t in g.by_orig and g.by_orig[t] in bset:
            return g.by_orig[t]
    for t in toks:
        if re.search(r"\d", t):
            hit = [nid for nid in bset if str(g.nodes[nid][0]).startswith(t)]
            if len(hit) == 1:
                return hit[0]
    return None


def find_building_by_address(g, text):
    addrs = {}
    for nid in exact(g, "Building"):
        pp = g.nodes[nid][2]
        k = pkey(pp, "address", want=_is_addr)
        if k:
            addrs.setdefault(pp[k].lower(), nid)
    best = None
    for a, nid in addrs.items():
        if a in text.lower() and (best is None or len(a) > len(best[0])):
            best = (a, nid)
    return best[1] if best else None


def find_osm(g, text):
    out = []
    for m in re.finditer(r"osm:(node|way|relation)/(\d+)", text):
        k = f"osm:{m.group(1)}/{m.group(2)}"
        if k in g.by_orig and g.by_orig[k] not in out:
            out.append(g.by_orig[k])
    for m in re.finditer(r"\b(node|way|relation)s?\s+((?:\d+(?:\s*(?:,|and)\s*)?)+)", text, re.I):
        for num in re.findall(r"\d+", m.group(2)):
            k = f"osm:{m.group(1).lower()}/{num}"
            if k in g.by_orig and g.by_orig[k] not in out:
                out.append(g.by_orig[k])
    return out


def bld_name(g, nid):
    o, _, p = g.nodes[nid]
    k = pkey(p, "address", want=_is_addr)
    a = p.get(k) if k else None
    return f"{o}" + (f" ({a})" if a else "")


# ---------------------------------------------------------------- roof geometry
def roof_planes(g, bnid):
    c = g.c
    out = []
    surf = c.execute("select e.end_node_id, n.properties_json, n.original_id from edges e join nodes n on n.node_id=e.end_node_id "
                     "where e.start_node_id=? and e.relationship_type='HAS_BOUNDARY'", (bnid,)).fetchall()
    for snid, spj, soid in surf:
        sp = json.loads(spj) if spj else {}
        if "roof" not in str(sp.get("surface_type", "")).lower():
            continue
        polys = c.execute("select end_node_id from edges where start_node_id=? and relationship_type='HAS_POLYGON'", (snid,)).fetchall()
        for (pnid,) in polys:
            rings = c.execute("select e.relationship_type, n.properties_json from edges e join nodes n on n.node_id=e.end_node_id "
                              "where e.start_node_id=? and e.relationship_type in ('HAS_EXTERIOR_RING','HAS_INTERIOR_RING')", (pnid,)).fetchall()
            ext, ints = None, []
            for rt, rpj in rings:
                rp = json.loads(rpj) if rpj else {}
                v = [float(x) for x in str(rp.get("pos_list", "")).split()]
                pts = [tuple(v[i:i + 3]) for i in range(0, len(v) - 2, 3)]
                if rt == "HAS_EXTERIOR_RING":
                    ext = pts
                else:
                    ints.append(pts)
            if ext:
                out.append({"surface": soid, "props": sp, "ext": ext, "ints": ints})
    return out


def newell(pts):
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1, z1 = pts[i]
        x2, y2, z2 = pts[(i + 1) % n]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    return nx, ny, nz


def plane_stats(pl):
    def a3(r):
        nx, ny, nz = newell(r)
        return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)

    def a2(r):
        s = 0.0
        for i in range(len(r)):
            x1, y1 = r[i][0], r[i][1]
            x2, y2 = r[(i + 1) % len(r)][0], r[(i + 1) % len(r)][1]
            s += x1 * y2 - x2 * y1
        return abs(s) / 2

    area = a3(pl["ext"]) - sum(a3(r) for r in pl["ints"])
    plan = a2(pl["ext"]) - sum(a2(r) for r in pl["ints"])
    nx, ny, nz = newell(pl["ext"])
    nn = math.sqrt(nx * nx + ny * ny + nz * nz) or 1
    tilt = math.degrees(math.acos(min(1.0, abs(nz) / nn)))
    return area, plan, tilt


def roof_summary(g, bnid):
    planes = roof_planes(g, bnid)
    rows = []
    for pl in planes:
        a, p, t = plane_stats(pl)
        rows.append((pl, a, p, t))
    return rows


def roof_evidence(g, bnid, rows):
    o = g.nodes[bnid][0]
    e = []
    for pl, a, p, t in rows:
        sp = pl["props"]
        e.append(ev(g, f"BoundarySurface {pl['surface']} (RoofSurface of {o}), GeometryRing pos_list via HAS_POLYGON/HAS_EXTERIOR_RING",
                    f"3D ring coordinates give surface {a:.1f} m², plan {p:.1f} m², tilt {t:.1f}°; stored area field {sp.get('area')} and roofpitch {sp.get('roofpitch')}"))
    return e


# ---------------------------------------------------------------- handlers
def _fam_label(g, q, ctx):
    return _label_named(g, q) or _label_named(g, ctx)


def h_road_records(g, q, ctx):
    L = _fam_label(g, q, ctx)
    ids = exact(g, L)
    types = collections.Counter(g.nodes[n][2].get("osm_type") for n in ids)
    names = collections.Counter()
    for n in ids:
        p = g.nodes[n][2]
        if p.get("osm_type") == "way" and p.get("name"):
            names[p["name"]] += 1
    nm, k = names.most_common(1)[0] if names else ("", 0)
    nodes = [g.nodes[n][2] for n in ids if g.nodes[n][2].get("osm_type") == "node"]
    hw = collections.Counter(p.get(_kind_key(p)) for p in nodes if _kind_key(p))
    top_node = ", ".join(f"{h} {c:,}" for h, c in hw.most_common(3) if h)
    split = k > 1 or types.get("node", 0) or types.get("relation", 0)
    ans = (f"{'No' if split else 'Not exactly'}. There are {len(ids):,} records with the exact {L} label, but a record is one OSM element, not one feature. "
           f"They mix {types.get('way', 0):,} ways, {types.get('node', 0):,} nodes and {types.get('relation', 0):,} relations, "
           f"and one named street is usually split into many way records. A concrete counterexample: the street named \"{nm}\" "
           f"appears as {k} separate {L} way records in this snapshot, so it would be counted {k} times. "
           f"The node records are point features such as {top_node}, not line features at all. "
           f"So {len(ids):,} is a record count, not the number of separate features.")
    e = [ev(g, f"nodes table, labels_json contains {L}", f"{len(ids):,} {L} records: way {types.get('way', 0):,}, node {types.get('node', 0):,}, relation {types.get('relation', 0):,}"),
         ev(g, f"nodes table, {L} way records with name = '{nm}'", f"{k} separate way records carry the same name"),
         ev(g, f"nodes table, {L} node records, {_kind_key(nodes[0]) if nodes and _kind_key(nodes[0]) else 'osm tags'}", f"node records are point features: {top_node}")]
    return ans, e


def h_road_breakdown(g, q, ctx):
    L = _fam_label(g, q, ctx)
    ids = exact(g, L)
    types = collections.Counter(g.nodes[n][2].get("osm_type") for n in ids)
    ans = (f"The {len(ids):,} {L} records split into {types.get('node', 0):,} OSM node records, "
           f"{types.get('way', 0):,} OSM way records and {types.get('relation', 0):,} OSM relation records. "
           f"These are record counts by osm_type, not counts of distinct features.")
    e = [ev(g, f"nodes table, {L} label, properties.osm_type = '{t}'", f"{c:,} records") for t, c in
         sorted(types.items(), key=lambda x: str(x[0]))]
    return ans, e


def h_road_tag(g, q, ctx):
    L = _fam_label(g, q, ctx)
    ids = exact(g, L)
    m = re.search(r"tagged\s+[\"']?([A-Za-z_:]+)", q)
    val = m.group(1) if m else None
    tm = re.search(r"\b(node|way|relation)\s+records", q, re.I)
    otype = tm.group(1).lower() if tm else None
    sel = [n for n in ids if (otype is None or g.nodes[n][2].get("osm_type") == otype)]
    keys = collections.Counter()
    hit = 0
    for n in sel:
        p = g.nodes[n][2]
        found = None
        for k, v in p.items():
            if k.startswith("osm_") and str(v) == val:
                found = k
                break
        if not found:
            for k, v in tags(p).items():
                if str(v) == val:
                    found = "other_tags." + k
                    break
        if found:
            hit += 1
            keys[found] += 1
    allv = sum(1 for n in ids if any(str(v) == val for k, v in g.nodes[n][2].items() if k.startswith("osm_")))
    kk = ", ".join(k for k, _ in keys.most_common(2))
    dk = _dump_key(g)
    dump = meta_text(g, dk).strip('"') if dk else ""
    what = str(val).replace("_", " ")
    ans = (f"There are {hit:,} {L} {otype or ''} records tagged {val} in this extract (tag {kk}). "
           f"This is only the count of mapped records in this OSM snapshot" + (f" (source dump {dump})" if dump else "") +
           f"; it does not show how many {what} features exist or work in the city, because OSM coverage is volunteer-mapped "
           f"and may be incomplete, and the snapshot is fixed at its export date.").replace("  ", " ")
    e = [ev(g, f"nodes table, {L} label, osm_type = '{otype}', {kk} = '{val}'", f"{hit:,} records")]
    if allv != hit:
        e.append(ev(g, f"nodes table, {L} label, any osm_type, {kk} = '{val}'", f"{allv:,} records across all OSM element types"))
    if dk:
        e.append(ev(g, f"projection_metadata, key {dk}", meta_text(g, dk)))
    return ans, e


def norm_id(p):
    return p.get("source_gml_id") or p.get("id")


def h_building_count(g, q, ctx):
    ids = exact(g, "Building")
    norm = collections.Counter(norm_id(g.nodes[n][2]) for n in ids)
    n_sg = sum(1 for n in ids if g.nodes[n][2].get("source_gml_id"))
    dup = sum(1 for v in norm.values() if v > 1)
    ans = (f"There are {len(ids):,} Building records. Using source_gml_id when present and otherwise id, they represent "
           f"{len(norm):,} distinct normalised original CityGML IDs"
           + (f" ({dup:,} IDs occur on more than one record)." if dup else ", so every record has its own original ID."))
    e = [ev(g, "nodes table, labels_json = [Entity, Building]", f"{len(ids):,} Building records"),
         ev(g, "nodes table, Building properties source_gml_id / id", f"{n_sg:,} records have source_gml_id; {len(norm):,} distinct normalised IDs")]
    return ans, e


def _enrich(g):
    b = set(exact(g, "Building"))
    links = [(s, e, p) for s, e, p in g.enriched if s in b]
    return b, links


def h_enrich_pct(g, q, ctx):
    b, links = _enrich(g)
    sb = {s for s, _, _ in links}
    pct = 100 * len(sb) / len(b)
    ans = (f"{len(sb):,} of the {len(b):,} CityGML Building records have at least one OSM enrichment link, which is {pct:.2f}%. "
           f"This counts distinct buildings; the {len(links):,} ENRICHED_BY links are more because some buildings link to several OSM objects.")
    e = [ev(g, "edges table, relationship_type = ENRICHED_BY from Building nodes", f"{len(links):,} links from {len(sb):,} distinct Building start nodes"),
         ev(g, "nodes table, labels_json = [Entity, Building]", f"{len(b):,} Building records; {len(sb):,}/{len(b):,} = {pct:.2f}%")]
    return ans, e


def h_enrich_join(g, q, ctx):
    b, links = _enrich(g)
    sb = {s for s, _, _ in links}
    eo = {e for _, e, _ in links}
    ans = (f"The join holds {len(links):,} ENRICHED_BY links. They come from {len(sb):,} distinct CityGML Building records "
           f"and point to {len(eo):,} distinct OSM objects. The three numbers differ because some buildings link to several OSM objects "
           f"and some OSM objects are shared by several buildings.")
    e = [ev(g, "edges table, relationship_type = ENRICHED_BY", f"{len(links):,} link rows"),
         ev(g, "edges table, ENRICHED_BY start_node_id (Building)", f"{len(sb):,} distinct Building records"),
         ev(g, "edges table, ENRICHED_BY end_node_id (OsmFeature)", f"{len(eo):,} distinct OSM objects")]
    return ans, e


def h_mean_height(g, q, ctx):
    ids = exact(g, "Building")
    hk = collections.Counter(hkey(g.nodes[n][2]) for n in ids).most_common(1)[0][0]
    if hk is None:
        raise ValueError("no height field")
    vals = [fnum(g.nodes[n][2].get(hk)) for n in ids]
    have = [v for v in vals if v is not None]
    miss = len(vals) - len(have)
    mean = sum(have) / len(have)
    ans = (f"The average recorded building height is {mean:.2f} m, taken over the {len(have):,} Building records that have a "
           f"{hk} value. {miss:,} records are missing it and were left out rather than counted as zero.")
    e = [ev(g, f"nodes table, Building properties {hk}", f"{len(have):,} values, mean {mean:.4f} m"),
         ev(g, f"nodes table, Building properties {hk}", f"{miss:,} of {len(ids):,} records have no value")]
    return ans, e


def h_dataset_bbox(g, q, ctx):
    dn = exact(g, "Dataset")[0]
    dp = g.nodes[dn][2]
    dx0, dy0, dx1, dy1 = (float(dp[k]) for k in ("bbox_min_x", "bbox_min_y", "bbox_max_x", "bbox_max_y"))
    ids = exact(g, "Building")
    bb = [g.nodes[n][2].get("bbox") for n in ids]
    bb = [x for x in bb if x and len(x) == 4]
    mnx, mny = min(x[0] for x in bb), min(x[1] for x in bb)
    mxx, mxy = max(x[2] for x in bb), max(x[3] for x in bb)
    outside = sum(1 for x in bb if x[0] < dx0 or x[1] < dy0 or x[2] > dx1 or x[3] > dy1)
    same = [n for n in ids if g.nodes[n][2].get("bbox") == [dx0, dy0, dx1, dy1]]
    w, h = dx1 - dx0, dy1 - dy0
    ans = (f"{'No' if outside else 'Yes'}. The Dataset node's bounding box runs from x {dx0:,.3f} to {dx1:,.3f} and y {dy0:,.3f} to {dy1:,.3f} ({crs_label(g)}), "
           f"only about {w:.1f} m by {h:.1f} m"
           + (f", which is the envelope of a single building ({bld_name(g, same[0])})" if same else "")
           + f". The actual {len(bb):,} Building records span x {mnx:,.3f} to {mxx:,.3f} and y {mny:,.3f} to {mxy:,.3f}, "
           f"about {(mxx - mnx) / 1000:.2f} km by {(mxy - mny) / 1000:.2f} km, and {outside:,} of them fall at least partly outside the Dataset box. "
           
           + ("Compute the map extent from the Building records' own bbox values instead." if outside else
              "It contains every Building record's bbox, so it can be used as the map extent."))
    e = [ev(g, "nodes table, Dataset node, bbox_lower_corner / bbox_upper_corner", f"{dp.get('bbox_lower_corner')} to {dp.get('bbox_upper_corner')}"),
         ev(g, "nodes table, Building properties bbox (min/max over all records)", f"extent {mnx:.3f},{mny:.3f} to {mxx:.3f},{mxy:.3f}; {outside:,} records outside the Dataset box")]
    if same:
        e.append(ev(g, f"nodes table, Building {g.nodes[same[0]][0]} bbox", "identical to the Dataset bbox"))
    return ans, e


def h_veg_count(g, q, ctx):
    L = _label_by_token(g, q)
    ids = exact(g, L)
    types = collections.Counter(g.nodes[n][2].get("osm_type") for n in ids)
    kinds = collections.Counter()
    for n in ids:
        p = g.nodes[n][2]
        k = _kind_key(p)
        if k:
            kinds[f"{k[4:]}={p[k]}"] += 1
    tree_pieces = {pc for slot in lib_schema.CONCEPTS["tree"] for pc in slot}
    tk = [k for k in kinds if lib_schema.fold(k.split("=", 1)[1]) in tree_pieces]
    trees = sum(kinds[k] for k in tk)
    top = ", ".join(f"{k} {c:,}" for k, c in kinds.most_common(4))
    ans = (f"The inventory has {len(ids):,} records with the exact {L} label "
           f"({types.get('way', 0):,} ways, {types.get('relation', 0):,} relations, {types.get('node', 0):,} nodes). "
           f"These are OSM features, mostly mapped areas such as {top}, so one record can be a whole area rather than one plant. "
           f"It must not be presented as a count of individual trees"
           + (f"; only {trees:,} records are single trees tagged {', '.join(tk)}." if trees else "."))
    e = [ev(g, f"nodes table, labels_json contains {L}", f"{len(ids):,} records"),
         ev(g, f"nodes table, {L} osm_type and OSM kind tags", f"types {dict(types)}; kinds {top}")]
    return ans, e


def _case_building(g, q, ctx):
    return find_building(g, q + " " + ctx) or find_building_by_address(g, q + " " + ctx)


def h_height(g, q, ctx):
    b = _case_building(g, q, ctx)
    o, _, p = g.nodes[b]
    nums = [x for x in re.findall(r"\d+(?:\.\d+)?", q) if "." in x]
    if not nums:
        raise ValueError("no height value in the question")
    qv = float(nums[0])
    eq = [k for k, v in p.items() if fnum(v) is not None and not isinstance(v, bool) and abs(fnum(v) - qv) < 1e-6 and k not in ("bbox",)]
    gk = pkey(p, "ground", want=_is_num)
    gl = fnum(p.get(gk)) if gk else None
    hk = hkey(p)
    mh = fnum(p.get(hk)) if hk else None
    diff = qv - gl if gl is not None else None
    same = mh is not None and abs(qv - mh) < 0.01
    ans = ((f"Yes. {qv:g} equals the recorded {hk}" if same else
            f"No. {qv:g} is not the height above ground: it is stored in {', '.join(eq) or 'the roof elevation fields'}, which are roof elevations "
            f"in the height system (metres above the vertical datum)") +
           (f". The ground level is recorded as {gl:g} m, and {qv:g} − {gl:g} = {diff:.2f} m" if gl is not None else "") +
           f". Use the recorded {hk} of {mh:.2f} m as the building's height.")
    e = [ev(g, f"nodes table, Building {o}, {', '.join(eq)}", f"{qv:g} (absolute roof elevation)"),
         ev(g, f"nodes table, Building {o}, {gk}", f"{gl:g} m ground elevation"),
         ev(g, f"nodes table, Building {o}, {hk}", f"{mh:g} m recorded height")]
    return ans, e


def h_pin(g, q, ctx):
    from pyproj import Transformer
    b = _case_building(g, q, ctx)
    o, _, p = g.nodes[b]
    x, y = float(p["center_x"]), float(p["center_y"])
    m = re.search(r"EPSG[: ]+(\d{4,5})", ctx + " " + q)
    src = f"EPSG:{m.group(1)}" if m else g.crs
    if src is None:
        raise ValueError("no CRS declared")
    lon, lat = Transformer.from_crs(src, "EPSG:4326", always_xy=True).transform(x, y)
    loc = p.get("location") or {}
    srid = (loc.get("crs") or {}).get("srid")
    cname = (loc.get("crs") or {}).get("name")
    ans = (f"The stored centre of the building is x {x:.3f}, y {y:.3f} in {src} metres, which is longitude {lon:.6f}, latitude {lat:.6f} "
           f"in WGS84. " + (f"The location field's SRID {srid}" + (f" ('{cname}')" if cname else "") +
           f" is only the graph's own point tag; the numbers themselves are {src} coordinates, not degrees." if srid is not None else
           f"The numbers are {src} coordinates, not degrees."))
    e = [ev(g, f"nodes table, Building {o}, center_x / center_y", f"{x}, {y} ({src})"),
         ev(g, f"nodes table, Building {o}, location.crs", f"srid {srid} {cname or ''}".strip()),
         ]
    ck = _crs_key(g)
    if ck:
        e.append(ev(g, f"projection_metadata, key {ck}", meta_text(g, ck)))
    return ans, e


def h_shared(g, q, ctx):
    b = _case_building(g, q, ctx)
    o, _, p = g.nodes[b]
    mine = [(e, pp) for s, e, pp in g.enriched if s == b]
    parts, evs = [], []
    for e, pp in mine:
        eo = g.nodes[e][0] if e in g.nodes else e
        srcs = sorted({s for s, ee, _ in g.enriched if ee == e and s in set(exact(g, "Building"))})
        parts.append(f"{eo} is linked with match_type {pp.get('match_type')} (is_primary {pp.get('is_primary')}, Jaccard {pp.get('jaccard', 0):.4f}), "
                     f"and {len(srcs)} CityGML Building records point to it")
        evs.append(ev(g, f"edges table, ENRICHED_BY {o} -> {eo}", f"match_type {pp.get('match_type')}, is_primary {pp.get('is_primary')}, jaccard {pp.get('jaccard')}"))
        evs.append(ev(g, f"edges table, ENRICHED_BY with end node {eo}", f"{len(srcs)} distinct Building start nodes"))
    shared = p.get("osm_shared")
    ans = (("It is shared, not exclusive. " if shared or any(len(x) > 1 for x in parts) else "It is an exclusive match. ")
           + "; ".join(parts) + f". The building record itself also says osm_shared = {shared} and osm_match_type = {p.get('osm_match_type')}.")
    evs.append(ev(g, f"nodes table, Building {o}, osm_shared / osm_match_type", f"{shared} / {p.get('osm_match_type')}"))
    return ans, evs


def h_completion(g, q, ctx):
    b = _case_building(g, q, ctx)
    o, _, p = g.nodes[b]
    yrs = re.findall(r"\b(1[89]\d\d|20\d\d)\b", q)
    y = yrs[0] if yrs else None
    ck = pkey(p, "completion", want=_is_date)
    if ck is None:
        raise ValueError("no completion field")
    hits = [k for k, v in p.items() if y and isinstance(v, str) and v.startswith(y) and k != ck]
    val = p.get(ck)
    ans = (("Yes" if y and val and str(val)[:4] == y else "No" if y and val else "The record answers this") +
           f". The recorded completion date ({ck}) is {val}" +
           (f", so the building was completed in {val[:4]}, not {y}." if y and val and val[:4] != y else ".") +
           (f" The {y} dates in the export are {', '.join(f'{k} {p[k]}' for k in hits)}, which are the record's "
            + " and ".join(re.sub(r"[_ ]?(date|datum|pvm)$", "", k, flags=re.I).replace("_", " ") or k for k in hits)
            + " date fields, not its recorded completion date." if hits else ""))
    e = [ev(g, f"nodes table, Building {o}, {ck}", f"completion date {val}")]
    for k in hits:
        e.append(ev(g, f"nodes table, Building {o}, {k}", f"{p[k]} (a different date field, not completion)"))
    return ans, e


def h_storeys(g, q, ctx):
    b = _case_building(g, q, ctx)
    o, _, p = g.nodes[b]
    kk = pkey(p, "storeys", want=_is_int_small)
    k = fnum(p.get(kk)) if kk else None
    lk = pkey(p, "storeys", osm=True)
    lv = p.get(lk) if lk else None
    osm_n = [e for s, e, _ in g.enriched if s == b and e in g.nodes]
    osm = [str(g.nodes[e][0]) for e in osm_n]
    nsh = len({s for s, e, _ in g.enriched if e in set(osm_n)} ) if osm_n else 0
    shared = bool(p.get("osm_shared")) or nsh > 1
    same = lv is not None and k is not None and fnum(lv) == k
    ans = ((f"Describe it as a {k:g}-storey building, citing the city's CityGML record: its {kk} (number of storeys) field is {k:g}. "
            if k is not None else "The city's CityGML record has no number-of-storeys value. ")
           + ((f"The {lv} comes from a different source: {lk} was copied from the linked OpenStreetMap object "
               f"({', '.join(osm) or 'not listed'})"
               + (f", which is a shared 1:n match covering more than this building" if shared else "")
               + (". The two sources agree." if same else
                  f". The merged record holds both values; if you mention {lv}, label it as the OSM building:levels tag, "
                  f"not the official storey count."))
              if lv is not None else "No OSM building:levels value is attached to this record."))
    e = [ev(g, f"nodes table, Building {o}, {kk}", f"{k:g} storeys in the city CityGML attributes" if k is not None else "no value"),
         ev(g, f"nodes table, Building {o}, {lk}", f"{lv} from OSM enrichment")]
    for x in osm:
        e.append(ev(g, f"nodes table, {x} properties {lk}", f"{g.nodes[g.by_orig[x]][2].get(lk)}" if x in g.by_orig and lk else "not loaded"))
    return ans, e


def h_roof_area(g, q, ctx):
    b = _case_building(g, q, ctx)
    rows = roof_summary(g, b)
    tot = sum(a for _, a, _, _ in rows)
    fields = [fnum(pl["props"].get("area")) for pl, *_ in rows]
    fs = sum(f for f in fields if f is not None)
    each = " and ".join(f"{a:.1f} m²" for _, a, _, _ in rows)
    ans = (f"Calculated from the 3D ring coordinates, the building has {len(rows)} roof surfaces of {each}, "
           f"for a total sloping roof surface of {tot:.1f} m². "
           + ((f"The stored area fields add up to {fs:.1f} m², {abs(tot - fs):.1f} m² " + ("more" if fs > tot else "less")
               + " than the geometry, so they are not the measurement." if abs(tot - fs) >= 0.05 else
               f"The stored area fields add up to the same {fs:.1f} m².") if any(f is not None for f in fields)
              else "No stored area field is present, so the geometry is the only source."))
    return ans, roof_evidence(g, b, rows)


def h_roof_plan(g, q, ctx):
    b = _case_building(g, q, ctx)
    rows = roof_summary(g, b)
    tot = sum(a for _, a, _, _ in rows)
    plan = sum(p for _, _, p, _ in rows)
    pct = (tot - plan) / tot * 100
    ans = (f"Measured from above (projected onto the horizontal plane), the roof faces cover {plan:.1f} m². "
           f"Their combined sloping surface is {tot:.1f} m², so the plan area understates it by {tot - plan:.1f} m², which is {pct:.2f}%.")
    return ans, roof_evidence(g, b, rows)


def h_roof_tilt(g, q, ctx):
    b = _case_building(g, q, ctx)
    rows = roof_summary(g, b)
    ts = [t for *_, t in rows]
    pitches = [pl["props"].get("roofpitch") for pl, *_ in rows]
    pv = fnum(pitches[0]) if pitches else None
    tl = " and ".join(f"{t:.1f}°" for t in ts)
    comp = pv is not None and all(abs((90 - t) - pv) < 1.5 for t in ts)
    okp = pv is not None and all(abs(t - pv) < 1.5 for t in ts)
    ans = (f"Calculated from the ring coordinates, the {len(rows)} roof planes are tilted {tl} above horizontal. "
           + (f"Yes, the stored roofpitch value {pv:g}° agrees with the geometry, so it can be copied" if okp else
              f"No, you should not copy the stored roofpitch value: it is {pv:g}° for the planes, which does not match the geometry"
              if pv is not None else "No roofpitch value is stored for these planes, so the geometry is the only source")
           + (f"; it equals 90° minus the measured tilt, so it is measured from the vertical rather than from the horizontal." if comp and not okp else ".")
           + f" Use about {sum(ts) / len(ts):.1f}° for the tilt.")
    return ans, roof_evidence(g, b, rows)


def h_roof_kwp(g, q, ctx):
    b = _case_building(g, q, ctx)
    rows = roof_summary(g, b)
    tot = sum(a for _, a, _, _ in rows)
    pm = re.search(r"(\d+(?:\.\d+)?)\s*%", q)
    frac = float(pm.group(1)) / 100 if pm else 1.0
    wm = re.search(r"(\d+(?:\.\d+)?)\s*W(?:p|att)", q, re.I)
    wp = float(wm.group(1)) if wm else None
    kwp = tot * frac * wp / 1000
    ans = (f"The coordinate-derived roof surface is {tot:.1f} m². Using {frac * 100:g}% of it gives {tot * frac:.1f} m² of panels, and at "
           f"{wp:g} Wp per m² that is {tot * frac:.4f} × {wp:g} / 1000 = {kwp:.2f} kWp of peak capacity. "
           f"This is a hypothetical installed-capacity screen only, not an energy generation forecast.")
    return ans, roof_evidence(g, b, rows)


def _poi(g, q, ctx):
    o = find_osm(g, q + " " + ctx)
    return o[0] if o else None


def h_distance(g, q, ctx):
    n = _poi(g, q, ctx)
    oid, _, p = g.nodes[n]
    b = find_building_by_address(g, ctx + " " + q) or _case_building(g, q, ctx)
    bo, _, bp = g.nodes[b]
    ak = pkey(bp, "address", want=_is_addr)
    adr = bp.get(ak) if ak else bo
    dx, dy = float(p["center_x"]) - float(bp["center_x"]), float(p["center_y"]) - float(bp["center_y"])
    d = math.hypot(dx, dy)
    ans = (f"The straight-line distance between the stored centres of {oid} and the {adr} building is {d:.1f} m "
           f"(two-dimensional, {crs_label(g)}). It should not be quoted as a walking distance: it is a straight line between two centre points "
           f"and ignores streets, paths and entrances, so any walking route is at least this long and usually longer.")
    e = [ev(g, f"nodes table, {oid}, center_x / center_y", f"{p['center_x']}, {p['center_y']}"),
         ev(g, f"nodes table, Building {bo} ({adr}), center_x / center_y", f"{bp['center_x']}, {bp['center_y']}; distance {d:.1f} m")]
    return ans, e


def _ynword(v):
    return {"no": "not", "yes": ""}.get(str(v).lower(), None)


def h_brief(g, q, ctx):
    n = _poi(g, q, ctx)
    oid, _, p = g.nodes[n]
    t = tags(p)
    ql = q.lower()
    ids = {str(g.nodes[x][2].get("osm_id")) for x in find_osm(g, q)}
    m = next((m for m in re.finditer(r"\b(\d+)\s+([a-z]+)", ql) if m.group(1) not in ids), None)
    need, unit = (int(m.group(1)), m.group(2)) if m else (None, "")
    cap = t.get("capacity")
    parts, facts = [], []
    if need is not None and cap is not None:
        parts.append(f"Capacity: it meets the need for {need} {unit}, because capacity is recorded as {cap}." if (fnum(cap) or 0) >= need
                     else f"Capacity: it fails, because capacity is recorded as only {cap} for {need} {unit}.")
    for k, v in t.items():
        if k == "capacity":
            continue
        if _ynword(v) is not None and k.lower() in ql:
            parts.append(f"{k.capitalize()}: it meets this, because {k} is recorded as {v}." if str(v).lower() == "yes"
                         else f"{k.capitalize()}: it fails, because {k} is recorded as {v}.")
        else:
            facts.append(f"{k}={v}")
    kk = _kind_key(p)
    kind = p.get(kk) if kk else ""
    met = [x.split(":")[0].lower() for x in parts if ": it meets" in x]
    fail = [x.split(":")[0].lower() for x in parts if ": it fails" in x]
    ans = (f"{oid} is recorded as {kind}. " + " ".join(parts)
           + (f" Other recorded tags: {', '.join(facts)}." if facts else "")
           + (f" So it meets the {' and '.join(met)} part{'s' if len(met) > 1 else ''} of the brief" if met else " So it meets none of the checks recorded here")
           + (f" but fails the {' and '.join(fail)} requirement{'s' if len(fail) > 1 else ''}." if fail else "."))
    e = [ev(g, f"nodes table, {oid}, other_tags", json.dumps(t, ensure_ascii=False)),
         ev(g, f"nodes table, {oid}, {kk}", f"{kind}")]
    return ans, e


def h_unmatched(g, q, ctx):
    n = _poi(g, q, ctx)
    oid, _, p = g.nodes[n]
    t = tags(p)
    kk = _kind_key(p)
    kind = str(p.get(kk)) if kk else "object"
    dk = _dump_key(g)
    ans = (("No" if t or kk else "Not on this field alone") +
           f". matched = {p.get('matched')} with unmatched_reason = {p.get('unmatched_reason')} only means the projection's spatial join found "
           f"no CityGML building containing this OSM object; that describes the join result, not the object. It does not say the {kind} does not exist: "
           f"the record still carries real tags ({kk} {p.get(kk)}, {', '.join(f'{k} {v}' for k, v in t.items() if k != 'type')}). "
           f"Keep it, and if its existence matters, check it on site or in current OSM, because this export is a snapshot"
           + (f" ({meta_text(g, dk).strip(chr(34))})." if dk else "."))
    e = [ev(g, f"nodes table, {oid}, matched / unmatched_reason", f"{p.get('matched')} / {p.get('unmatched_reason')}"),
         ev(g, f"nodes table, {oid}, {kk} and other_tags", f"{p.get(kk)}; {json.dumps(t, ensure_ascii=False)}")]
    return ans, e


def _rel_in_q(g, q, ctx):
    o = find_osm(g, q)
    return o if o else find_osm(g, ctx)


PROTECT = ("protect", "nature_reserve", "protected_area", "heritage", "conservation")


def h_access(g, q, ctx):
    n = _rel_in_q(g, q, ctx)[0]
    oid, _, p = g.nodes[n]
    t = tags(p)
    prot = [f"{k}={v}" for k, v in list(t.items()) + list(p.items()) if any(w in f"{k}={v}".lower() for w in PROTECT)]
    acc = t.get("access", p.get("osm_access"))
    nat = p.get("osm_natural") or p.get("osm_landuse")
    ans = (f"Relation {p.get('osm_id')} is tagged access={acc}" + (f" (it is {nat})" if nat else "") +
           (f". That only says who is allowed to enter (access={acc}); it says nothing about legal protection. " if acc is not None
              else ". No access tag is recorded, and nothing here speaks to legal protection. ")
           + (f"No, it does not establish legally protected {nat or 'land'}: the record has no protection tag such as boundary=protected_area, "
              "protect_class or leisure=nature_reserve." if not prot else f"Protection-related tags are present: {', '.join(prot)}."))
    e = [ev(g, f"nodes table, {oid}, other_tags", json.dumps(t, ensure_ascii=False)),
         ev(g, f"nodes table, {oid}, osm_natural", f"{nat}; no protection tag recorded" if not prot else ", ".join(prot))]
    return ans, e


def h_park(g, q, ctx):
    n = _rel_in_q(g, q, ctx)[0]
    oid, _, p = g.nodes[n]
    t = tags(p)
    osm = {k: v for k, v in p.items() if k.startswith("osm_") and k not in ("osm_id", "osm_type")}
    missing = [k for k in ("access", "fee", "opening_hours") if k not in t and f"osm_{k}" not in p]
    acc = str(t.get("access", p.get("osm_access", ""))).lower()
    ok = acc in ("yes", "public", "permissive") and not missing
    ans = (f"{'Not from this record alone' if ok else 'No'}. Relation {p.get('osm_id')} is tagged leisure={p.get('osm_leisure')}"
           + (f" with operator \"{p.get('osm_operator')}\"" if p.get("osm_operator") else "")
           + (f", and it carries no {', '.join(missing)} tags" if missing else "") + ". The record does not say entry is unrestricted or free; "
           + (f"a named operator (\"{p.get('osm_operator')}\") manages the site, so access may be controlled or paid. " if p.get("osm_operator") else "")
           + "Check the access rules with the operator before advertising it as an unrestricted public park.")
    e = [ev(g, f"nodes table, {oid}, osm_* fields", json.dumps(osm, ensure_ascii=False)),
         ev(g, f"nodes table, {oid}, other_tags", f"{json.dumps(t, ensure_ascii=False)} (no {', '.join(missing)})")]
    return ans, e


def h_bbox_area(g, q, ctx):
    ns = _rel_in_q(g, q, ctx)
    parts, e = [], []
    for n in ns:
        oid, _, p = g.nodes[n]
        x0, y0, x1, y1 = p["bbox"]
        ha = (x1 - x0) * (y1 - y0) / 10000
        parts.append(f"relation {p.get('osm_id')} has a bounding rectangle of {x1 - x0:.1f} m × {y1 - y0:.1f} m = {ha:.2f} ha")
        e.append(ev(g, f"nodes table, {oid}, bbox", f"[{x0}, {y0}, {x1}, {y1}] -> envelope {ha:.4f} ha"))
    ans = ("For the map-layout check, " + "; ".join(parts) + ". These are rectangular envelope areas in " + crs_label(g) + ", "
           "not the actual green-space areas: the real polygons cover less than their bounding rectangles.")
    return ans, e


def h_generic(g, q, ctx):
    txt = q + " " + ctx
    b = _case_building(g, q, ctx)
    if b:
        o, _, p = g.nodes[b]
        keys = [pkey(p, "address", want=_is_addr), hkey(p), pkey(p, "storeys", want=_is_int_small),
                pkey(p, "completion", want=_is_date), "osm_match_type"]
        keys = [k for k in dict.fromkeys(keys) if k]
        s = ", ".join(f"{k} {p.get(k)}" for k in keys if p.get(k) is not None)
        return (f"The record for building {bld_name(g, b)} shows {s}.", [ev(g, f"nodes table, Building {o}", s)])
    o = find_osm(g, txt)
    if o:
        oid, _, p = g.nodes[o[0]]
        s = ", ".join(f"{k} {v}" for k, v in p.items() if k.startswith("osm_") or k == "other_tags")
        return (f"The record {oid} shows {s}.", [ev(g, f"nodes table, {oid}", s[:200])])
    return None  # unknown question: no guess, the row falls back to the base model


# ---------------------------------------------------------------- family: building property share / value count (header bound by concept or value)
def _bld_props(g):
    ids = exact(g, "Building")
    keys = list(dict.fromkeys(k for n in ids for k in g.nodes[n][2] if not k.lower().startswith("osm_")))
    return ids, keys


def _q_field(g, q):
    """the Building property a question names: a lib_schema concept whose word-piece starts a question word, bound
    among the Building headers (with sample values); None when absent or ambiguous"""
    ids, keys = _bld_props(g)
    qt = [t for t in lib_schema.tokens(q) if len(t) > 2]
    hits = set()
    for c, slots in lib_schema.CONCEPTS.items():
        if len(slots) != 1 or not any(t.startswith(pc) for pc in slots[0] if len(pc) > 3 for t in qt):
            continue
        vals = {k: [g.nodes[n][2].get(k) for n in ids[:200] if g.nodes[n][2].get(k) is not None] for k in keys}
        k = lib_schema.bind(keys, c, values=vals)
        if k:
            hits.add(k)
    return hits.pop() if len(hits) == 1 else None


def h_bld_share(g, q, ctx):
    ids, _ = _bld_props(g)
    k = _q_field(g, q)
    if not k or not ids:
        return None
    have = sum(1 for n in ids if g.nodes[n][2].get(k) not in (None, ""))
    pct = 100 * have / len(ids)
    return (f"{have:,} of the {len(ids):,} Building records have a {k} value, which is {pct:.2f}%.",
            [ev(g, f"nodes table, Building properties {k}", f"{have:,}/{len(ids):,} non-empty = {pct:.2f}%")])


def _q_value(g, q):
    """(key, value) of a Building text property whose whole value is written in the question; unique or None"""
    ids, keys = _bld_props(g)
    ql = " " + lib_schema.fold(q) + " "
    hits = set()
    for k in keys:
        for v in {v for v in (g.nodes[n][2].get(k) for n in ids) if isinstance(v, str)}:
            if isinstance(v, str) and len(v) > 2 and not _is_num(v) and re.search(r"(?<![\w])" + re.escape(lib_schema.fold(v)) + r"(?![\w])", ql):
                hits.add((k, v))
    vals = {v for _, v in hits}
    hits = {h for h in hits if not any(o != h[1] and lib_schema.fold(h[1]) in lib_schema.fold(o) for o in vals)}
    return hits.pop() if len(hits) == 1 else None


def h_bld_count_where(g, q, ctx):
    ids, _ = _bld_props(g)
    kv = _q_value(g, q)
    if not kv:
        return None
    k, v = kv
    n = sum(1 for i in ids if g.nodes[i][2].get(k) == v)
    return (f"{n:,} of the {len(ids):,} Building records have {k} = {v}.",
            [ev(g, f"nodes table, Building properties {k}", f"{n:,} records with value {v}")])


# ---------------------------------------------------------------- router
def _pick(g, q, ctx):
    ql = q.lower()
    cl = ctx.lower()
    has = lambda *w: any(x in ql for x in w)
    green = ("vegetat",) + lib_schema.CONCEPTS["plant"][0] + lib_schema.CONCEPTS["tree"][0]
    if any(re.search(rf"\b{w}", ql) for w in green) and "count" in lib_ops.ops_of(q) and _label_by_token(g, ql):
        return h_veg_count
    lab = _label_named(g, q) or _label_named(g, ctx)
    if lab and (_label_named(g, q) or lib_schema.tokens(lab)[-1] in ql):
        if has("tagged"):
            return h_road_tag
        kinds = sum(1 for w in ("node", "way", "relation") if re.search(rf"\b{w}s?\b", ql))
        if kinds >= 2:
            return h_road_breakdown
        return h_road_records
    b = find_building(g, q + " " + ctx)
    if b and has("roof") and roof_planes(g, b):
        if has("kwp", "wp", "capacity", "peak", "panel", "photovoltaic", "solar"):
            return h_roof_kwp
        if has("tilt", "pitch", "slope", "angle", "inclin"):
            return h_roof_tilt
        if has("plan", "horizontal", "projected", "footprint", "overhead"):
            return h_roof_plan
        return h_roof_area
    if has("dataset") and has("bounding box", "bbox"):
        return h_dataset_bbox
    if has("bounding-rectangle", "bounding rectangle", "bounding-box", "bounding box", "hectare"):
        return h_bbox_area
    oq = find_osm(g, q)
    if has("access") and oq:
        return h_access
    if has("park") and not has("parking") and oq:
        return h_park
    if find_osm(g, ctx):
        if has("matched", "delete", "nonexistent", "non-existent", "not contain", "remove", "drop", "not exist",
               "n't exist"):
            return h_unmatched
        if has("far", "distance", "how close", "metres from", "meters from", "away from"):
            return h_distance
        if has("meet", "fail", "requirement", "criteria", "brief", "suitable", "satisf", "need", "capacity"):
            return h_brief
    if b:
        if has("storey", "story", "stories", "floors", "levels"):
            return h_storeys
        if has("completed", "completion", "built", "construction year", "year of construction", "finished"):
            return h_completion
        if has("longitude", "latitude", "pin", "srid", "lon/lat", "wgs84", "wgs 84", "gps", "degrees"):
            return h_pin
        if has("shared", "exclusive", "point to", "one-to-one", "1:1", "unique match", "linked to", "other buildings"):
            return h_shared
        if has("height", "tall"):
            return h_height
    if has("average", "mean") and has("height"):
        return h_mean_height
    if has("join") or (has("links") and has("separate", "break", "split")):
        return h_enrich_join
    if has("enrichment", "enriched") and has("percentage", "percent", "%", "how many"):
        return h_enrich_pct
    if has("building"):
        ops = lib_ops.ops_of(q)
        if "share" in ops and _q_field(g, q):
            return h_bld_share
        if ("count" in ops or "share" not in ops) and _q_value(g, q):
            return h_bld_count_where
        qw = re.findall(r"[a-z]+", ql)
        if set(qw) & {"marked", "tagged", "labeled", "labelled", "classified"} or any(
                a in ("with", "of") and b in ("use", "type", "usage") for a, b in zip(qw, qw[1:])):
            return h_generic  # a filtered count whose value is not in the data: no plain total
        if "count" in ops or has("number of building"):
            return h_building_count
    return h_generic


def route(q, ctx):
    """route needs the loaded graph to find entities, so it defers the choice to call time"""
    return lambda g, q2, c2: _pick(g, q2, c2)(g, q2, c2)


def answer(question, context, files):
    try:
        g = _load(files)
        fn = route(question or "", context or "")
        try:
            r = fn(g, question or "", context or "")
        except Exception:
            r = h_generic(g, question or "", context or "")
        if not r:
            return None
        a, e = r
        return {"answer": a, "evidence": e}
    except Exception:
        return None
