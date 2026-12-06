"""Pack w6a: categorical land-cover GeoTIFF crops with a municipality boundary GeoJSON, boundary metadata
and organiser notes.

Everything is read at run time: legend, edition year, algorithm version and tile from the
TIFF tags; polygons and their name key from the GeoJSON; metadata keys from the JSON. Cells are selected
by centre inside the boundary (all_touched=False), nodata excluded, areas are WGS84 geodesic cell areas.
The operation comes from lib_ops; city, edition, classes, numbers and decimals are parsed from the question.
Unknown questions return None so the row falls back to the base answer.
"""
from __future__ import annotations

import json
import math
import pathlib
import re
from functools import lru_cache

import unicodedata

import numpy as np

from packs import lib_ops, lib_schema

ALIAS = {  # domain words -> first word of the legend name they refer to
    "tree": "tree", "trees": "tree", "canopy": "tree", "shrub": "shrubland", "grass": "grassland",
    "crop": "cropland", "farm": "cropland", "farms": "cropland", "farmland": "cropland",
    "built": "built-up", "urban": "built-up", "bare": "bare/sparse", "sparse": "bare/sparse",
    "snow": "snow", "ice": "snow", "water": "permanent", "wetland": "herbaceous",
    "mangrove": "mangroves", "moss": "moss", "lichen": "moss",
}
# fallback when a legend does not use the words above: domain word -> word stems that may open any word of a
# legend name, in English, German, French and Dutch (German compounds open with the stem, e.g. "wasser...")
CONCEPT = {
    "tree": ("tree", "wood", "forest", "baum", "wald", "gehoelz", "arbre", "foret"),
    "shrub": ("shrub", "bush", "strauch", "gebuesch", "arbust", "struik"),
    "grass": ("grass", "herbaceous", "meadow", "pasture", "gras", "wiese", "prairie", "pelouse"),
    "crop": ("crop", "arable", "agricult", "acker", "landwirt", "culture", "akker"),
    "built": ("built", "urban", "artificial", "impervious", "sealed", "settlement", "bebaut", "siedlung", "versiegel",
              "bati", "urbain", "bebouw"),
    "bare": ("bare", "barren", "sparse", "kahl", "vegetationslos", "offenbod"),
    "snow": ("snow", "ice", "glacier", "schnee", "neige", "glace"),
    "water": ("water", "wasser", "gewaesser", "eau", "lake", "river"),
    "wetland": ("wetland", "marsh", "swamp", "feucht", "sumpf", "moor", "marais", "zones humides"),
    "mangrove": ("mangrove",),
    "moss": ("moss", "lichen", "moos", "flechte", "mousse"),
}
_CW = {"trees": "tree", "canopy": "tree", "forest": "tree", "woods": "tree", "farm": "crop", "farms": "crop",
       "farmland": "crop", "cropland": "crop", "grassland": "grass", "urban": "built", "ice": "snow", "sparse": "bare"}
NATURAL_VEG = ("tree", "shrubland", "grassland", "herbaceous", "mangroves", "moss")


def _fold(s):
    s = str(s).lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


# ---------------------------------------------------------------- files
def _sid(p):
    return p.name.split("__", 1)[0]


def _orig(p):
    return p.name.split("__", 1)[-1]


def _tags(p):
    import rasterio
    with rasterio.open(p) as d:
        return d.tags()


def _lc_rasters(files):
    out = []
    for p in files:
        if p.suffix.lower() in (".tif", ".tiff"):
            try:
                t = _tags(p)
            except Exception:
                continue
            if "legend" in t and re.search(r"land\s*cover", t.get("product_type", "") + t.get("title", ""), re.I):
                out.append(p)
    return out


def _name_key(props):
    """Property key holding the feature name, read from the GeoJSON (a key ending in or containing 'name')."""
    ks = [k for k in props if isinstance(k, str) and "name" in k.lower()]
    ks.sort(key=lambda k: (not k.lower().endswith("name"), len(k)))
    return ks[0] if ks else None


def _is_meta(p):
    """A JSON object with both a year-like and a date-like key (boundary metadata)."""
    try:
        d = json.loads(p.read_text())
    except Exception:
        return False
    if not isinstance(d, dict):
        return False
    ks = [str(k).lower() for k in d]
    return any("year" in k for k in ks) and any("date" in k for k in ks)


def _boundary(files):
    for p in files:
        if p.suffix.lower() in (".geojson", ".json"):
            try:
                g = json.loads(p.read_text())
            except Exception:
                continue
            if isinstance(g, dict) and g.get("type") == "FeatureCollection":
                if any(_name_key(f.get("properties") or {}) for f in g.get("features", [])):
                    return p, g
    return None, None


def match(files):
    try:
        files = [pathlib.Path(f) for f in files or []]
        return bool(_lc_rasters(files)) and _boundary(files)[0] is not None
    except Exception:
        return False


def _text(files, pred):
    for p in files:
        if p.suffix.lower() in (".txt", ".md", ".json") and pred(p):
            return p
    return None


# ---------------------------------------------------------------- raster model
class Ras:
    def __init__(self, p):
        import rasterio
        self.p = p
        with rasterio.open(p) as d:
            self.t = d.tags()
            self.tr = d.transform
            self.shape = d.shape
            self.bounds = d.bounds
            self.nodata = d.nodata
            self.res = d.transform.a
            self.crs = d.crs.to_string() if d.crs else (d.tags().get("product_crs") or "unstated CRS")
        self.year = int(self.t.get("time_start", self.t.get("title", "0"))[:4]) if re.match(r"\d{4}", self.t.get("time_start", "")) else int(re.search(r"(\d{4})", self.t.get("title", "0000")).group(1))
        self.version = self.t.get("product_version") or self.t.get("algorithm_version") or "?"
        self.algo = self.t.get("algorithm_version", self.version)
        self.tile = self.t.get("product_tile", "")
        self.legend = {}
        for line in self.t.get("legend", "").splitlines():
            m = re.match(r"\s*(\d+)\s+(.+?)\s*$", line)
            if m:
                self.legend[int(m.group(1))] = m.group(2)

    @property
    def name(self):
        return _orig(self.p)

    def ev(self, what):
        return f"{_sid(self.p)} | {self.name}, band 1 | {what}"


def _nbands(p):
    import rasterio
    with rasterio.open(p) as d:
        return d.count


def _tag_text(p):
    if p.suffix.lower() not in (".tif", ".tiff"):
        return ""
    try:
        return " ".join(str(v) for v in _tags(p).values())
    except Exception:
        return ""


def _arr(path):
    import rasterio
    with rasterio.open(path) as d:
        return d.read(1)


@lru_cache(maxsize=8)
def _nodata(path):
    """Nodata value from the raster header; 0 is the documented WorldCover nodata when the header has none."""
    import rasterio
    with rasterio.open(path) as d:
        return int(d.nodata) if d.nodata is not None else 0


@lru_cache(maxsize=8)
def _rowareas(path):
    import rasterio
    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    with rasterio.open(path) as d:
        T, h = d.transform, d.height
    out = np.empty(h)
    for i in range(h):
        top = T.f + i * T.e
        bot = top + T.e
        out[i] = abs(geod.polygon_area_perimeter([0, T.a, T.a, 0], [bot, bot, top, top])[0])
    return out


@lru_cache(maxsize=8)
def _mask(path, gpath, fname):
    import rasterio
    from rasterio.features import geometry_mask
    g = json.loads(pathlib.Path(gpath).read_text())
    geom = [f["geometry"] for f in g["features"] if f["properties"].get(_name_key(f["properties"])) == fname][0]
    with rasterio.open(path) as d:
        return geometry_mask([geom], out_shape=d.shape, transform=d.transform, invert=True, all_touched=False)


@lru_cache(maxsize=8)
def _stats(path, gpath, fname):
    """class -> (cells, m2) for valid cells with centre inside the feature."""
    a = _arr(path)
    m = _mask(path, gpath, fname)
    ra = _rowareas(path)
    nd = _nodata(path)
    v = m & (a != nd)
    rows = np.nonzero(v)[0]
    cls = a[v]
    out = {}
    cnt = np.bincount(cls.astype(np.int64), minlength=256)
    area = np.bincount(cls.astype(np.int64), weights=ra[rows], minlength=256)
    for c in np.nonzero(cnt)[0]:
        out[int(c)] = (int(cnt[c]), float(area[c]))
    rect = {"n": int(a.size), "valid": int((a != nd).sum()), "inmask": int(m.sum()),
            "nodata_in": int((m & (a == nd)).sum()), "rect_m2": float(ra.sum() * a.shape[1])}
    return out, rect


@lru_cache(maxsize=4)
def _cross(p_old, p_new, gpath, fname):
    a, b = _arr(p_old), _arr(p_new)
    m = _mask(p_new, gpath, fname)
    ra = _rowareas(p_new)
    v = m & (a != _nodata(p_old)) & (b != _nodata(p_new))
    rows = np.nonzero(v)[0]
    code = a[v].astype(np.int32) * 256 + b[v].astype(np.int32)
    cnt = np.bincount(code, minlength=65536)
    area = np.bincount(code, weights=ra[rows], minlength=65536)
    return cnt, area, int(v.sum())


def _geod_area(geom):
    from pyproj import Geod
    return abs(Geod(ellps="WGS84").geometry_area_perimeter(geom)[0])


# ---------------------------------------------------------------- context
class Ctx:
    def __init__(self, q, context, files):
        self.q, self.c = q, context
        self.ql, self.cl = q.lower(), context.lower()
        self.files = files
        self.ras = [Ras(p) for p in _lc_rasters(files)]
        self.gp, self.g = _boundary(files)
        self.nk = next(k for k in (_name_key(f.get("properties") or {}) for f in self.g["features"]) if k)
        self.feats = {f["properties"][self.nk]: f for f in self.g["features"] if self.nk in (f.get("properties") or {})}
        self.ev = []
        self.notes = _text(files, lambda p: "note" in p.name.lower())
        self.guide = _text(files, lambda p: "guide" in p.name.lower())
        self.meta = _text(files, lambda p: p.suffix == ".json" and _is_meta(p))
        self.attrib = _text(files, lambda p: "attribution" in p.name.lower())
        self.gtext = _read(self.guide) + "\n" + _read(self.notes)
        src = context + "\n" + self.gtext
        m = re.search(r"areas? to (\d+(?:\.\d+)?)\s*km", src, re.I)
        self.adp = _dp(m.group(1)) if m else 2
        m = re.search(r"(?:shares|percentages?) to (\d+(?:\.\d+)?)", src, re.I)
        self.sdp = _dp(m.group(1)) if m else 2
        m = re.search(r"\b(one|two|three|four|\d) decimal", self.ql)
        if m:
            self.adp = {"one": 1, "two": 2, "three": 3, "four": 4}.get(m.group(1)) or int(m.group(1))
        self.legend = {}
        for r in self.ras:
            self.legend.update(r.legend)
        self.first = {c: n.split()[0].lower() for c, n in self.legend.items()}

    def add(self, e):
        if e not in self.ev:
            self.ev.append(e)

    def gev(self, fname, what):
        return f"{_sid(self.gp)} | {_orig(self.gp)}, feature {self.nk}='{fname}' | {what}"

    def tev(self, p, where, what):
        return f"{_sid(p)} | {_orig(p)}, {where} | {what}"

    # --- city / feature
    def city_hits(self, text):
        hits = []
        for n in self.feats:
            words = [w for w in re.findall(r"[a-z]+", n.lower()) if w not in ("city", "of", "the", "municipality", "metropolitan")]
            if words and all(w in text for w in words):
                hits.append(n)
        return hits

    def city(self):
        h = self.city_hits(self.ql)
        if len(h) == 1:
            return h[0]
        if re.search(r"\b(?:within|inside|outside|missing|gap)\b", self.ql):
            part = [n for n in self.feats if self.partial(n)]
            if len(part) == 1:
                return part[0]
        h2 = self.city_hits(self.cl)
        if h2:
            return h2[0]
        return h[0] if h else list(self.feats)[0]

    def rasters_for(self, n):
        from shapely.geometry import shape, box
        g = shape(self.feats[n]["geometry"])
        return [r for r in self.ras if g.intersects(box(*r.bounds))]

    def partial(self, n):
        from shapely.geometry import shape, box
        g = shape(self.feats[n]["geometry"])
        rs = self.rasters_for(n)
        return bool(rs) and not box(*rs[0].bounds).buffer(1e-9).contains(g)

    def raster(self, n, year=None):
        rs = sorted(self.rasters_for(n), key=lambda r: r.year)
        if year:
            for r in rs:
                if r.year == year:
                    return r
        yrs = [int(y) for y in re.findall(r"\b(20\d\d)\b", self.q) if any(r.year == int(y) for r in rs)]
        if not yrs:
            yrs = [int(y) for y in re.findall(r"\b(20\d\d)\b", self.c) if any(r.year == int(y) for r in rs)]
        ops = lib_ops.ops_of(self.q)
        if "first" in ops and "last" not in ops:
            return rs[0]
        if yrs:
            y = max(yrs)
            return [r for r in rs if r.year == y][0]
        return rs[-1]

    def stats(self, n, r):
        s, rect = _stats(str(r.p), str(self.gp), n)
        return s, rect

    # --- classes
    def classes(self, text=None):
        t = (text if text is not None else self.ql)
        t = re.sub(r"\bnon[- ]\w+", " ", t)
        found = []
        words = re.findall(r"[a-z]+", t)
        for w in words:
            key = ALIAS.get(w) or ALIAS.get(w.rstrip("s")) or w
            hit = [c for c, f in self.first.items() if key == f or (len(key) >= 5 and f.startswith(key))]
            if not hit:
                hit = self._concept_hit(w)
            found += [c for c in hit if c not in found]
        return found

    def _concept_hit(self, w):
        """the one legend class whose name has a word opening with a stem of w's concept; none if 0 or 2+ classes"""
        con = _CW.get(w) or (w if w in CONCEPT else _CW.get(w.rstrip("s")) or (w.rstrip("s") if w.rstrip("s") in CONCEPT else None))
        if not con:
            return []
        stems = [x for x in CONCEPT[con] if len(x) >= 3]
        hit = [c for c, n in self.legend.items()
               if any(t.startswith(x) for t in re.findall(r"[a-z]+", _fold(n)) for x in stems)]
        return hit if len(hit) == 1 else []

    def water(self):
        """codes of the legend's water class(es): alias first word, else the concept stem match"""
        w = [k for k, f in self.first.items() if f == ALIAS["water"]]
        return w or self._concept_hit("water")

    def cname(self, c):
        return self.legend.get(c, str(c))

    def sent(self, pat, default=""):
        """First sentence of the notes/guide text matching pat (read at run time)."""
        return _sent(self.gtext, pat) or default

    def nev(self, p, pat):
        """Evidence quoting the first sentence of file p matching pat, located by the section heading read from p."""
        if not p:
            return ""
        where, s = _locate(_read(p), pat)
        if s:
            self.add(self.tev(p, where, s.rstrip(".")))
        return s

    def class_pat(self, k):
        nm = re.escape(self.cname(k).split("/")[0].split()[0])
        return rf"\b{nm}\b[^.]*\b(?:includes|describes?|has|means|covers)\b"

    def class_def(self, k):
        """Sentence of the notes defining class k (by its legend name)."""
        nm = re.escape(self.cname(k).split("/")[0].split()[0])
        return self.sent(rf"\b{nm}\b[^.]*\b(?:includes|describes?|has|means|covers)\b")


def _read(p):
    try:
        return p.read_text() if p else ""
    except Exception:
        return ""


def _locate(text, pat):
    """(section heading or 'paragraph n', first matching sentence) from a notes/guide text."""
    head, n = "", 0
    for para in re.split(r"\n\s*\n", text or ""):
        lines = [x for x in para.strip().splitlines() if x.strip()]
        if not lines:
            continue
        n += 1
        if re.match(r"\s*(?:#+\s*|\d+\.\s+)\S", lines[0]) and not lines[0].rstrip().endswith("."):
            head = re.sub(r"^(\d+)\.\s+", r"\1 ", re.sub(r"^\s*#+\s*", "", lines[0]).strip())
            lines = lines[1:]
        s = _sent("\n".join(lines), pat)
        if s:
            return (f"section {head}" if head else f"paragraph {n}"), s
    return "", ""


def _sent(text, pat):
    flat = re.sub(r"\s+", " ", text or "")
    for s in re.split(r"(?<=[.;])\s+(?=[A-Z])", flat):
        if re.search(pat, s, re.I):
            return s.strip().rstrip(".;") + "."
    return ""


def _dp(s):
    return len(s.split(".")[1]) if "." in s else 0


def _cell_m(r):
    """Nominal cell size in metres: from the TIFF title if stated, else the grid step at the equator."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*m\s+resolution", r.t.get("title", ""))
    return float(m.group(1)) if m else r.res * 6378137 * math.pi / 180


def km2(m2, dp=1):
    return f"{m2 / 1e6:,.{dp}f} km²"


def pct(x, dp=2):
    return f"{x:.{dp}f}%"


def n0(x):
    return f"{x:,}"


# ---------------------------------------------------------------- building blocks
def class_block(c: Ctx, n, r, codes, label=None, water=True):
    s, rect = c.stats(n, r)
    tot = sum(a for k, (_, a) in s.items() if water or k not in c.water())
    cells = sum(s.get(k, (0, 0))[0] for k in codes)
    area = sum(s.get(k, (0, 0))[1] for k in codes)
    return cells, area, tot, s


def ev_select(c: Ctx, n, r, what):
    c.add(r.ev(f"cells with centre inside '{n}', nodata {_nodata(str(r.p))} excluded, WGS84 geodesic cell areas: {what}"))
    c.add(c.gev(n, "municipal boundary used as the selection mask"))


def scope(c: Ctx, n, r):
    part = c.partial(n)
    s = f"{r.year} land-cover map ({r.version}, file {r.name}) inside the supplied {n} boundary"
    if part:
        s += " (only the part covered by this raster window)"
    return s


# ---------------------------------------------------------------- handlers
def h_class_share(c: Ctx, codes=None, label=None):
    n = c.city(); r = c.raster(n)
    codes = codes or c.classes() or [min(c.legend)]
    cells, area, tot, s = class_block(c, n, r, codes)
    lab = label or " + ".join(f"{c.cname(k)} (class {k})" for k in codes)
    a = (f"In the {scope(c, n, r)}, {lab} covers {n0(cells)} cells, i.e. {km2(area, c.adp)}, which is "
         f"{pct(100 * area / tot, c.sdp)} of the {km2(tot, c.adp)} of valid mapped area (water included in the total)")
    wk = [k for k in s if k in c.water() and k not in codes]
    tw = tot - sum(s[k][1] for k in wk)
    a += (f"; with water excluded from the total ({km2(tw, c.adp)}) it is {pct(100 * area / tw, c.sdp)}." if wk and tw > 0 else ".")
    ev_select(c, n, r, f"{lab}: {n0(cells)} cells, {area / 1e6:.4f} km² of {tot / 1e6:.4f} km²")
    return a


def h_groupdef(c: Ctx):
    m = re.search(r"(?:to mean|means?|defined as|:)\s*(.+?)(?:\.|\?|$)", c.ql)
    codes = c.classes(m.group(1)) if m else c.classes()
    lab = re.search(r"[\"“']([^\"”']+)[\"”']", c.q)
    lab = f"'{lab.group(1)}' ({', '.join(c.cname(k) for k in codes)})" if lab else ", ".join(c.cname(k) for k in codes)
    return h_class_share(c, codes, lab)


def h_nominal(c: Ctx):
    n = c.city(); r = c.raster(n)
    codes = c.classes() or [min(c.legend)]
    ncell, area, tot, s = class_block(c, n, r, codes)
    m = re.search(r"(\d+(?:\.\d+)?)\s*m(?:²|2|\s*sq)", c.q)
    nom = float(m.group(1)) if m else round(_cell_m(r) ** 2)  # unparsed: nominal square of the stated cell size
    nominal = ncell * nom
    lab = " + ".join(c.cname(k) for k in codes)
    mc = re.search(r"(\d[\d,]*)\s+(?:[a-z-]+\s+){0,3}(?:cells|pixels)", c.ql)
    asked = int(mc.group(1).replace(",", "")) if mc else None
    mk = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*km", c.q)
    claimed = float(mk.group(1).replace(",", "")) if mk else None
    if asked is None and claimed:
        close = abs(claimed - nominal / 1e6) <= 0.01 * claimed
        asked = ncell if close else -1
    cnt_ok = ("The cell count is right" if asked == ncell else
              f"The cell count should be {n0(ncell)}" if asked is not None else f"The selection holds {n0(ncell)} grid cells")
    off = abs(nominal - area) / area if area else 0
    a = (f"{cnt_ok}, {'but the area method is not' if off > 0.001 else 'and the nominal area is close to the geodesic one'}. In the {scope(c, n, r)} there are {n0(ncell)} {lab} grid cells; "
         f"multiplying by {nom:g} m² gives {km2(nominal, c.adp)}, but grid cells are 1/{round(1 / r.res):,} degree squares whose ground area shrinks "
         f"with latitude (about {area / ncell:.1f} m² each here). Summing the WGS84 geodesic area of each selected cell gives "
         f"{km2(area, c.adp)} ({pct(100 * area / tot, c.sdp)} of the valid mapped area), so the nominal figure overstates it by "
         f"{km2(nominal - area, c.adp)} ({100 * (nominal - area) / area:.{c.sdp}f}%). Use {km2(area, c.adp)} in the briefing.").replace(
        "overstates it by -", "understates it by ")
    ev_select(c, n, r, f"{lab}: {ncell} grid cells, geodesic {area / 1e6:.4f} km²")
    c.nev(c.guide, r"geodesic")
    return a


def _years(old, new):
    y = new.year - old.year
    return f"{y} year" + ("" if y == 1 else "s")


def _algo(old, new):
    """Method clause read from the algorithm_version tags of the two editions."""
    if old.algo != new.algo:
        return f"the two editions were produced with different classification algorithms ({old.algo} vs {new.algo})"
    return f"both editions report the same algorithm version ({new.algo}), but label differences can still come from classification error"


def _pair(c: Ctx, n):
    rs = sorted(c.rasters_for(n), key=lambda r: r.year)
    return rs[0], rs[-1]


def h_edition_diff(c: Ctx, trap=False):
    n = c.city(); old, new = _pair(c, n)
    codes = c.classes() or [min(c.legend)]
    lab = " + ".join(c.cname(k) for k in codes)
    _, ao, to, _ = class_block(c, n, old, codes)
    _, an, tn, _ = class_block(c, n, new, codes)
    d = an - ao
    word = "larger" if d >= 0 else "smaller"
    a = (f"Within the same {n} boundary, mapped {lab} is {km2(ao, c.adp)} in the {old.year} edition ({old.version}) and "
         f"{km2(an, c.adp)} in the {new.year} edition ({new.version}), so the newer map is {km2(abs(d), c.adp)} {word}, "
         f"{pct(100 * abs(d) / ao, c.sdp)} of the {old.year} figure (shares: {pct(100 * ao / to, c.sdp)} vs {pct(100 * an / tn, c.sdp)}).")
    if old.p != new.p:
        note = c.nev(c.notes, r"algorithm") if old.algo != new.algo else ""
        a += (f" That alone is not evidence of real {lab.lower()} change over {_years(old, new)}: {_algo(old, new)}. "
              + (f"{note} " if note else "")
              + f"Report it as a difference between map editions, not as {'growth' if d >= 0 else 'loss'} of {lab.lower()}.")
    ev_select(c, n, old, f"{lab} {ao / 1e6:.4f} km² ({old.year})")
    ev_select(c, n, new, f"{lab} {an / 1e6:.4f} km² ({new.year})")
    return a


def h_changed(c: Ctx):
    n = c.city(); old, new = _pair(c, n)
    cnt, area, tot = _cross(str(old.p), str(new.p), str(c.gp), n)
    same = sum(cnt[k * 256 + k] for k in range(256))
    sarea = sum(area[k * 256 + k] for k in range(256))
    tarea = area.sum()
    diff, darea = tot - same, tarea - sarea
    a = (f"Of the {n0(tot)} cells inside the {n} boundary that are valid (not nodata) in both the {old.year} ({old.version}) and "
         f"{new.year} ({new.version}) maps, {n0(int(diff))} carry a different class label in the newer map: "
         f"{pct(100 * diff / tot, c.sdp)} by cell count, or {km2(darea, c.adp)} of {km2(tarea, c.adp)} = {pct(100 * darea / tarea, c.sdp)} by geodesic area. "
         f"Because {_algo(old, new)}, this measures label disagreement between map editions, not verified land change.")
    c.add(old.ev(f"{old.year} labels of jointly valid cells inside '{n}'"))
    c.add(new.ev(f"{new.year} labels; {int(diff)} of {tot} jointly valid cells differ"))
    c.add(c.gev(n, "selection mask"))
    return a


def h_transition(c: Ctx):
    n = c.city(); old, new = _pair(c, n)
    m = re.search(r"from (.+?) (?:to|into) (.+?)(?:[,.?]|$)", c.ql)
    fa = c.classes(m.group(1)) if m else []
    fb = c.classes(m.group(2)) if m else []
    if not fa or not fb:
        cl = c.classes()
        fa, fb = cl[:1], cl[1:2] or cl[:1]
    cnt, area, tot = _cross(str(old.p), str(new.p), str(c.gp), n)
    k = fa[0] * 256 + fb[0]
    a = (f"On the aligned grids inside the {n} boundary, {n0(int(cnt[k]))} cells are labelled {c.cname(fa[0])} in the {old.year} map "
         f"({old.version}) and {c.cname(fb[0])} in the {new.year} map ({new.version}), a geodesic area of {km2(area[k], c.adp)} "
         f"({pct(100 * cnt[k] / tot, c.sdp)} of the {n0(tot)} jointly valid cells). At map-label level this is a label transition "
         f"between two map editions: {_algo(old, new)}. It is not proof that {c.cname(fa[0]).lower()} was actually replaced by {c.cname(fb[0]).lower()} on the ground.")
    c.add(old.ev(f"class {fa[0]} in {old.year}"))
    c.add(new.ev(f"class {fb[0]} in {new.year}; {int(cnt[k])} cells, {area[k] / 1e6:.4f} km²"))
    c.add(c.gev(n, "selection mask"))
    return a


def h_gainloss(c: Ctx):
    n = c.city(); old, new = _pair(c, n)
    k = (c.classes() or [min(c.legend)])[0]
    cnt, area, tot = _cross(str(old.p), str(new.p), str(c.gp), n)
    gain = sum(cnt[j * 256 + k] for j in range(256) if j != k)
    loss = sum(cnt[k * 256 + j] for j in range(256) if j != k)
    ga = sum(area[j * 256 + k] for j in range(256) if j != k)
    la = sum(area[k * 256 + j] for j in range(256) if j != k)
    so, sn = _stats(str(old.p), str(c.gp), n)[0], _stats(str(new.p), str(c.gp), n)[0]
    no, nn = so.get(k, (0, 0))[0], sn.get(k, (0, 0))[0]
    jo = sum(cnt[k * 256 + j] for j in range(1, 256))
    jn = sum(cnt[j * 256 + k] for j in range(1, 256))
    a = (f"Among the {n0(tot)} jointly valid cells inside the {n} boundary, {n0(int(gain))} cells are newly labelled {c.cname(k)} in "
         f"{new.year} (other class in {old.year}; {km2(ga, c.adp)}) and {n0(int(loss))} cells stopped being {c.cname(k)} ({km2(la, c.adp)}). "
         f"Gains minus losses is {int(gain) - int(loss):+,} cells, which equals the net change in {c.cname(k)} cells "
         f"({n0(int(jo))} in {old.year} to {n0(int(jn))} in {new.year}, {int(jn) - int(jo):+,})")
    if (no, nn) != (jo, jn):
        a += f"; on all valid cells per map the counts are {n0(no)} and {n0(nn)} ({nn - no:+,})"
    net, gross = abs(int(gain) - int(loss)), int(gain) + int(loss)
    a += (". So the balance matches" + (f", but the net figure hides a gross turnover of {n0(gross)} cells in both directions"
                                        if gross > net else "") +
          (f", which partly reflects the algorithm change between editions ({old.algo} vs {new.algo})." if old.algo != new.algo
           else f"; both editions report algorithm version {new.algo}."))
    c.add(old.ev(f"{old.year} class {k}: {jo} jointly valid cells"))
    c.add(new.ev(f"{new.year} class {k}: {jn} cells; gains {int(gain)}, losses {int(loss)}"))
    c.add(c.gev(n, "selection mask"))
    return a


def h_compare_cities(c: Ctx):
    codes = c.classes() or [min(c.legend)]
    lab = " + ".join(c.cname(k) for k in codes)
    parts, part_cities = [], []
    for n in c.feats:
        if not c.rasters_for(n):
            continue
        r = c.raster(n)
        cells, area, tot, _ = class_block(c, n, r, codes)
        tag = " (mapped part only)" if c.partial(n) else ""
        if c.partial(n):
            part_cities.append(n)
        parts.append(f"{n}{tag}: {km2(area, c.adp)} of {km2(tot, c.adp)}, {pct(100 * area / tot, c.sdp)} ({r.year} map)")
        ev_select(c, n, r, f"{lab} {area / 1e6:.4f} km² of {tot / 1e6:.4f} km²")
    a = f"Mapped {lab} share per feature: " + "; ".join(parts) + ". "
    a += (f"This does not prove which whole city has more {lab}: " +
          (f"the {', '.join(part_cities)} figure covers only the part of the municipality inside the supplied raster window, " if part_cities else "") +
          f"{lab} is a map class, not canopy or green-space quality ({' '.join(c.class_def(k) for k in codes).rstrip('.') or 'class definitions in the TIFF legend'}), and city boundaries, climate and land use differ.")
    if part_cities:
        c.nev(c.guide, r"\btile only\b|\bonly\b[^.]*\b(?:tile|window)\b|window edge|\bpartial\b")
    return a


def h_coverage(c: Ctx):
    from shapely.geometry import shape, box
    n = c.city(); r = c.raster(n)
    g = shape(c.feats[n]["geometry"])
    A = _geod_area(g)
    inter = g.intersection(box(*r.bounds))
    Ai = _geod_area(inter)
    a = (f"Using vector areas, the supplied {n} boundary is {km2(A, c.adp)} (WGS84 geodesic) and the part inside the {r.name} window "
         f"({r.bounds.left:.4f} to {r.bounds.right:.4f} E, {r.bounds.bottom:.4f} to {r.bounds.top:.4f}) is {km2(Ai, c.adp)}, so the tile covers "
         f"{pct(100 * Ai / A, c.sdp)} of the municipality and {km2(A - Ai, c.adp)} ({pct(100 * (A - Ai) / A, c.sdp)}) is missing. "
         + (f"{'An' if n[:1].lower() in 'aeiou' else 'A'} {n}-wide number cannot be published from this tile alone." if Ai < 0.999 * A
           else f"The window covers the whole municipality, so a {n}-wide number can be computed from it."))
    c.add(c.gev(n, f"boundary polygon, geodesic area {A / 1e6:.4f} km²"))
    c.add(r.ev(f"raster bounds {tuple(round(x, 6) for x in r.bounds)}; intersection {Ai / 1e6:.4f} km²"))
    return a


def _tile_name(lon, lat, step):
    la = math.floor(lat / step) * step
    lo = math.floor(lon / step) * step
    return f"{'S' if la < 0 else 'N'}{abs(la):02d}{'W' if lo < 0 else 'E'}{abs(lo):03d}"


def h_tile(c: Ctx):
    from shapely.geometry import shape, box
    n = c.city(); r = c.raster(n)
    g = shape(c.feats[n]["geometry"])
    gb = g.bounds; rb = r.bounds
    rest = g.difference(box(*rb))
    dirs = []
    if gb[1] < rb.bottom - 1e-9:
        dirs.append(("south", rb.bottom - gb[1]))
    if gb[3] > rb.top + 1e-9:
        dirs.append(("north", gb[3] - rb.top))
    if gb[0] < rb.left - 1e-9:
        dirs.append(("west", rb.left - gb[0]))
    if gb[2] > rb.right + 1e-9:
        dirs.append(("east", gb[2] - rb.right))
    rx = r"(\d+)\s*(?:x|\u00d7|[- ]by[- ])\s*\d+[- ]degree"
    m = re.search(rx, c.ql) or re.search(rx, c.gtext, re.I)
    step = int(m.group(1)) if m else None
    tiles = sorted({_tile_name(x, y, step) for x, y in [(p.x, p.y) for p in [rest.representative_point()]]}) if step and not rest.is_empty else []
    own = r.tile or (_tile_name(rb.left + 1e-6, rb.bottom + 1e-6, step) if step else r.name)
    asked = [d for d in ("south", "west", "north", "east") if d in c.ql]
    if not dirs:
        return ""
    dtxt = " and ".join(f"{d} ({v:.4f}° beyond the window edge)" for d, v in dirs)
    lim = {"south": (gb[1], rb.bottom), "north": (gb[3], rb.top), "west": (gb[0], rb.left), "east": (gb[2], rb.right)}
    ltxt = ", and ".join(f"its {d}ern limit is {lim[d][0]:.4f}° against the window edge at {lim[d][1]:.4f}°" for d, _ in dirs)
    a = (f"The supplied window comes from tile {own}; the {n} boundary extends past the window to the "
         f"{dtxt}: {ltxt}. ")
    if tiles:
        a += (f"The missing piece ({km2(_geod_area(rest), c.adp)}) lies in the {step}x{step}-degree tile {', '.join(tiles)}, so that is the additional "
              f"{r.year} tile needed.")
    for d in asked:
        if d not in [x for x, _ in dirs]:
            a += f" The gap is not to the {d}."
    c.add(c.gev(n, f"boundary bounds {tuple(round(x, 4) for x in gb)}"))
    c.add(r.ev(f"tag product_tile={r.tile}; bounds {tuple(round(x, 4) for x in rb)}"))
    c.nev(c.notes, r"(?:south|north)\w*\s+corner|tile'?s? name")
    return a


def h_rect(c: Ctx):
    n = c.city(); r = c.raster(n)
    s, rect = c.stats(n, r)
    tot = sum(a for _, a in s.values())
    der = (r.t.get("DERIVATION") or c.sent(r"rectangular|not pre-masked") or "rectangular crop").strip().rstrip(".")
    inside = sum(v[0] for v in s.values())
    a = (f"{'No' if rect['n'] > inside else 'Yes'}. {r.name} is a rectangular raster (TIFF tag DERIVATION: '{der}'); it holds "
         f"{n0(rect['n'])} cells covering about {km2(rect['rect_m2'], c.adp)}, but only {n0(sum(v[0] for v in s.values()))} valid cells "
         f"have their centres inside the supplied {n} boundary, {km2(tot, c.adp)}. The other {n0(rect['n'] - sum(v[0] for v in s.values()))} cells "
         f"(about {km2(rect['rect_m2'] - tot, c.adp)}) lie outside the municipal boundary or are nodata, so mask with the boundary "
         f"(cell centres, all_touched=False), exclude nodata {_nodata(str(r.p))} and sum geodesic cell areas.")
    c.add(r.ev(f"full rectangle {r.shape[0]} x {r.shape[1]} cells; tag DERIVATION='{der}'"))
    ev_select(c, n, r, f"{sum(v[0] for v in s.values())} cells, {tot / 1e6:.4f} km² inside boundary")
    c.nev(c.guide, r"rectangular|pre-masked")
    return a


def _meta(c):
    try:
        return json.loads(c.meta.read_text()) if c.meta else {}
    except Exception:
        return {}


def h_value_code(c: Ctx, v):
    r = c.ras[0]
    nm = c.cname(v)
    nb = sorted({_nbands(x.p) for x in c.ras})
    a = (f"In the TIFF legend, code {v} means '{nm}': it is a class code, not a probability. The map is a categorical "
         f"{'single-band' if nb == [1] else 'multi-band'} land-cover classification, so a cell with value {v} is classified as {nm}. "
         f"{c.sent(r'not probabilities', 'Codes are categories, not confidence values or counts.')} "
         + ("None of the supplied rasters is a per-cell probability layer: each is a single band of the legend's class codes." if nb == [1]
            else "Some supplied rasters have more than one band; only the class band is described by the legend."))
    c.add(r.ev(f"TIFF tag legend: {v} {nm}"))
    c.nev(c.notes, r"not probabilities|probabilit")
    return a


def h_meta(c: Ctx, n):
    """Lookup family: metadata keys (raster tags, boundary metadata JSON) named by the question."""
    r = c.raster(n)
    md = _meta(c)
    pool = {**{k: (v, "tag") for k, v in r.t.items() if k.lower() != "legend"},
            **{k: (v, "meta") for k, v in md.items() if not isinstance(v, (dict, list))}}
    if lib_ops.op_of(c.q) != "lookup":
        return None
    qw = set(re.findall(r"[a-z0-9]+", lib_schema.fold(c.q)))
    # a key binds only when every one of its own tokens is a word of the question (no partial-token guesses)
    hits = [k for k in lib_schema.header_terms(c.q, list(pool))
            if lib_schema.tokens(k) and all(t in qw for t in lib_schema.tokens(k))][:4]
    if not hits:
        return None
    parts = []
    for k in hits:
        v, where = pool[k]
        v = str(v)[:160]
        parts.append(f"{k} = {v}")
        c.add(r.ev(f"TIFF tag {k}={v}") if where == "tag" else c.tev(c.meta, f"key {k}", f"{k}={v}"))
    return f"From the supplied files ({r.name} tags and the boundary metadata): " + "; ".join(parts) + "."


def _legend_nums(c: Ctx):
    nums = [int(x) for x in re.findall(r"\b(\d+)\b", c.q)]
    yrs = {r.year for r in c.ras}
    return [v for v in nums if v in c.legend and v not in yrs]


# ---------------------------------------------------------------- router
def answer(question, context, files):
    try:
        return _answer(question, context or "", [pathlib.Path(f) for f in files or []])
    except Exception:
        return None


def _answer(question, context, files):
    """Operation families picked from lib_ops and general words; anything else returns None (base fallback)."""
    c = Ctx(question, context, files)
    ql = c.ql
    ops = set(lib_ops.ops_of(c.q))
    codes = c.classes()
    hits = [h for h in c.city_hits(ql) if c.rasters_for(h)]
    n = c.city()
    years = {r.year for r in c.rasters_for(n)}
    change = bool(ops & {"change", "difference"}) or re.search(r"\b(?:between|compare|versus)\b", ql)
    a = None
    if len(hits) >= 2 and codes and not (change and len(years) >= 2 and len(hits) < 2):
        a = h_compare_cities(c)                                   # share per feature (several features)
    elif len(years) >= 2 and change:                              # change family between editions
        if len(codes) >= 2:
            a = h_transition(c)
        elif codes:
            a = h_gainloss(c) if "count" in ops else h_edition_diff(c)
        elif re.search(r"\b(?:class|category|value)\b", ql):
            a = h_changed(c)
    elif re.search(r"\b(?:within|inside|outside|missing|gap)\b", ql) and c.partial(n):
        a = (h_coverage(c) + " " + h_tile(c)).strip()                       # spatial within / coverage
    elif re.search(r"(\d+(?:\.\d+)?)\s*m(?:²|2|\s*sq)", c.q) and codes:
        a = h_nominal(c)                                          # area estimate check
    elif _legend_nums(c) and not codes:
        a = h_value_code(c, _legend_nums(c)[0])                   # definition of a code
    elif len(codes) >= 2 and re.search(r"\b(?:define|definition|means|meaning)\b", ql):
        a = h_groupdef(c)                                         # definition / scope of a group
    elif codes:
        a = h_class_share(c)                                      # share family
    elif re.search(r"\b(?:every|all)\b", ql) and "share" not in ops:
        a = h_rect(c)                                             # scope caveat: rectangle vs boundary
    else:
        a = h_meta(c, n)                                          # lookup family
    if not a:
        return None
    if not c.ev:
        c.add(c.ras[0].ev("land-cover classes"))
    return {"answer": a, "evidence": c.ev}
