"""Source pack w7a: IFC building model (STEP text) + modelling-requirements workbook.

All values are read from the supplied files at run time; question parameters
(space names, flat labels, storeys, rates, budgets) are parsed from the
question text. No ifcopenshell: the IFC is parsed as STEP text.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict

from packs import lib_ops, lib_schema

# building parts whose area is not a floor area (EN/DE stems)
_NON_FLOOR_AREA = ("wall", "wand", "ceiling", "decke", "roof", "dach", "window", "fenster")

# ----------------------------------------------------------------- files

def _fname(p):
    return os.path.basename(str(p))


def _src(p):
    b = _fname(p)
    return b.split("__")[0] if "__" in b else b


def _ev(p, where, what):
    return f"{_src(p)} | {_fname(p)}, {where} | {what}"


def _find(files, ext):
    out = []
    for f in files or []:
        if str(f).lower().endswith(ext) and os.path.exists(str(f)):
            out.append(str(f))
    return out


def _ifc_file(files):
    for f in _find(files, ".ifc"):
        try:
            with open(f, "r", errors="replace") as fh:
                head = fh.read(4000)
            if "ISO-10303-21" in head and "FILE_SCHEMA" in head:
                return f
        except OSError:
            pass
    return None


def _wb_file(files):
    """Workbook whose sheets carry IFC property requirements (NetFloorArea / IfcSpace.Name)."""
    for f in _find(files, ".xlsx"):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(f, read_only=True)
            names = wb.sheetnames
            hit = False
            for ws in wb.worksheets[:12]:
                for row in ws.iter_rows(max_row=60, values_only=True):
                    t = " ".join(str(v) for v in row if v is not None)
                    if "Qto_SpaceBaseQuantities.NetFloorArea".split(".")[1] in t or "IfcSpace.Name" in t:
                        hit = True
                        break
                if hit:
                    break
            wb.close()
            if hit:
                return f, names
        except Exception:
            pass
    return None, []


def match(files):
    f = _ifc_file(files)
    if not f:
        return False
    try:
        with open(f, "r", errors="replace") as fh:
            txt = fh.read(3_000_000)
    except OSError:
        return False
    return "IFCSPACE(" in txt.replace("IFCSPACE (", "IFCSPACE(") and "IFCBUILDINGSTOREY" in txt


# ----------------------------------------------------------- STEP parser

def _decode(s):
    def x2(m):
        h = m.group(1)
        return "".join(chr(int(h[i:i + 4], 16)) for i in range(0, len(h), 4))
    s = re.sub(r"\\X2\\([0-9A-Fa-f]+)\\X0\\", x2, s)
    s = re.sub(r"\\X\\([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("latin-1"), s)
    return s.replace("''", "'")


class Ref(int):
    pass


class Typed:
    def __init__(self, t, v):
        self.t, self.v = t, v

    def __repr__(self):
        return f"{self.t}({self.v!r})"


class Enum(str):
    pass


def _parse_args(s):
    i, n = 0, len(s)

    def val():
        nonlocal i
        while i < n and s[i] in " \t\r\n":
            i += 1
        c = s[i]
        if c == "(":
            i += 1
            out = []
            while True:
                while i < n and s[i] in " \t\r\n":
                    i += 1
                if s[i] == ")":
                    i += 1
                    return out
                out.append(val())
                while i < n and s[i] in " \t\r\n":
                    i += 1
                if s[i] == ",":
                    i += 1
        if c == "'":
            j = i + 1
            buf = []
            while True:
                k = s.index("'", j)
                if k + 1 < n and s[k + 1] == "'":
                    buf.append(s[j:k + 1])
                    j = k + 2
                    continue
                buf.append(s[j:k])
                i = k + 1
                return _decode("".join(buf))
        if c == "#":
            m = re.compile(r"#(\d+)").match(s, i)
            i = m.end()
            return Ref(int(m.group(1)))
        if c == "$" or c == "*":
            i += 1
            return None
        if c == ".":
            j = s.index(".", i + 1)
            v = Enum(s[i + 1:j])
            i = j + 1
            return v
        m = re.compile(r"[A-Z][A-Z0-9_]*").match(s, i)
        if m:
            i = m.end()
            while s[i] in " ":
                i += 1
            if s[i] == "(":
                i += 1
                inner = val()
                while s[i] in " ":
                    i += 1
                i += 1  # ')'
                return Typed(m.group(0), inner)
            return Enum(m.group(0))
        m = re.compile(r"[-+0-9.Ee]+").match(s, i)
        i = m.end()
        t = m.group(0)
        try:
            return int(t) if re.fullmatch(r"[-+]?\d+", t) else float(t)
        except ValueError:
            return float(t.rstrip("."))

    out = []
    while i < n:
        while i < n and s[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        out.append(val())
    return out


class Model:
    def __init__(self, path):
        self.path = path
        with open(path, "r", errors="replace") as fh:
            txt = fh.read()
        self.header = txt[: txt.find("DATA;")] if "DATA;" in txt else txt[:5000]
        body = txt[txt.find("DATA;") + 5:]
        self.raw = {}
        self.types = {}
        self.line = {}
        self.by_type = defaultdict(list)
        # line numbers for evidence
        line_no = txt[: txt.find("DATA;") + 5].count("\n") + 1
        pos = 0
        for m in re.finditer(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*?)\);[ \t]*\r?\n", body, re.S):
            line_no += body.count("\n", pos, m.start())
            pos = m.start()
            eid = int(m.group(1))
            t = m.group(2)
            self.types[eid] = t
            self.raw[eid] = m.group(3)
            self.line[eid] = line_no
            self.by_type[t].append(eid)
        self._args = {}
        self._mat = {}
        self.unit_scale = self._length_scale()

    def args(self, eid):
        a = self._args.get(eid)
        if a is None:
            a = _parse_args(self.raw[eid])
            self._args[eid] = a
        return a

    def t(self, eid):
        return self.types.get(eid)

    def loc(self, eid):
        return f"line {self.line.get(eid, '?')} #{eid} {self.types.get(eid, '')}"

    # ---- units / header
    def _length_scale(self):
        pref = {"MILLI": 1e-3, "CENTI": 1e-2, "DECI": 1e-1, "KILO": 1e3, "": 1.0}
        u = self.units().get("LENGTHUNIT")
        return pref.get(u[0], 1.0) if u else 1.0

    def units(self):
        """Units named by the project's IFCUNITASSIGNMENT (falls back to all SI units)."""
        ids = []
        for ua in self.by_type.get("IFCUNITASSIGNMENT", []):
            ids.extend(self.args(ua)[0])
        if not ids:
            ids = self.by_type.get("IFCSIUNIT", [])
        out = {}
        for u in ids:
            if self.t(u) != "IFCSIUNIT":
                continue
            a = self.args(u)
            out.setdefault(str(a[1]), (str(a[2]) if a[2] else "", str(a[3]), u))
        return out

    def schema(self):
        m = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", self.header)
        return m.group(1) if m else None

    # ---- geometry
    def _vec(self, eid):
        a = self.args(eid)
        v = [float(x) for x in a[0]]
        return v + [0.0] * (3 - len(v))

    def _axis3(self, eid):
        if eid is None:
            return _ident()
        a = self.args(eid)
        o = self._vec(a[0])
        z = _norm(self._vec(a[1])) if len(a) > 1 and a[1] is not None else [0, 0, 1]
        x = self._vec(a[2]) if len(a) > 2 and a[2] is not None else [1, 0, 0]
        d = sum(x[k] * z[k] for k in range(3))
        x = _norm([x[k] - d * z[k] for k in range(3)])
        y = _cross(z, x)
        return [[x[0], y[0], z[0], o[0]], [x[1], y[1], z[1], o[1]], [x[2], y[2], z[2], o[2]], [0, 0, 0, 1]]

    def _axis2(self, eid):
        if eid is None:
            return _ident()
        a = self.args(eid)
        o = self._vec(a[0])
        x = _norm(self._vec(a[1])) if len(a) > 1 and a[1] is not None else [1, 0, 0]
        y = [-x[1], x[0], 0]
        return [[x[0], y[0], 0, o[0]], [x[1], y[1], 0, o[1]], [0, 0, 1, 0], [0, 0, 0, 1]]

    def placement(self, eid):
        if eid is None:
            return _ident()
        if eid in self._mat:
            return self._mat[eid]
        a = self.args(eid)
        if self.t(eid) == "IFCLOCALPLACEMENT":
            m = _mul(self.placement(a[0]) if a[0] is not None else _ident(), self._axis3(a[1]))
        else:
            m = _ident()
        self._mat[eid] = m
        return m

    def _curve_pts(self, eid):
        t = self.t(eid)
        a = self.args(eid)
        if t == "IFCPOLYLINE":
            return [self._vec(p)[:2] for p in a[0]]
        if t == "IFCINDEXEDPOLYCURVE":
            pl = self.args(a[0])[0]
            return [list(map(float, p[:2])) for p in pl]
        if t == "IFCCOMPOSITECURVE":
            pts = []
            for seg in a[0]:
                sa = self.args(seg)
                cp = self._curve_pts(sa[2])
                if sa[1] is False or str(sa[1]) == "F":
                    cp = cp[::-1]
                pts.extend(cp)
            return pts
        if t == "IFCTRIMMEDCURVE":
            basis = a[0]
            bt = self.t(basis)
            p1 = [v for v in a[1] if isinstance(v, Ref)]
            p2 = [v for v in a[2] if isinstance(v, Ref)]
            if bt == "IFCCIRCLE" and p1 and p2:
                ba = self.args(basis)
                M = self._axis2(ba[0])
                r = float(ba[1])
                c = (M[0][3], M[1][3])
                s, e = self._vec(p1[0])[:2], self._vec(p2[0])[:2]
                a1 = math.atan2(s[1] - c[1], s[0] - c[0])
                a2 = math.atan2(e[1] - c[1], e[0] - c[0])
                sense = str(a[3]) != "F"
                if sense and a2 <= a1:
                    a2 += 2 * math.pi
                if not sense and a2 >= a1:
                    a2 -= 2 * math.pi
                k = max(4, int(abs(a2 - a1) / (math.pi / 32)))
                return [[c[0] + r * math.cos(a1 + (a2 - a1) * j / k), c[1] + r * math.sin(a1 + (a2 - a1) * j / k)] for j in range(k + 1)]
            pts = []
            if p1:
                pts.append(self._vec(p1[0])[:2])
            if p2:
                pts.append(self._vec(p2[0])[:2])
            return pts
        if t == "IFCLINE":
            return []
        if t == "IFCCIRCLE":
            M = self._axis2(a[0])
            r = float(a[1])
            return [_ap(M, [r * math.cos(j * math.pi / 32), r * math.sin(j * math.pi / 32), 0])[:2] for j in range(64)]
        return []

    def _profile(self, eid):
        """Return (outer pts, [inner pts]) in profile-local 2D coordinates."""
        t = self.t(eid)
        a = self.args(eid)
        if t == "IFCARBITRARYCLOSEDPROFILEDEF":
            return self._curve_pts(a[2]), []
        if t == "IFCARBITRARYPROFILEDEFWITHVOIDS":
            return self._curve_pts(a[2]), [self._curve_pts(c) for c in a[3]]
        if t == "IFCRECTANGLEPROFILEDEF":
            M = self._axis2(a[2])
            hx, hy = float(a[3]) / 2, float(a[4]) / 2
            return [_ap(M, [x, y, 0])[:2] for x, y in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))], []
        if t == "IFCCIRCLEPROFILEDEF":
            M = self._axis2(a[2])
            r = float(a[3])
            return [_ap(M, [r * math.cos(j * math.pi / 32), r * math.sin(j * math.pi / 32), 0])[:2] for j in range(64)], []
        return [], []

    def solids(self, item, M):
        """Yield list of (kind, data) where data are world 3D polygons (lists of points, metres)."""
        t = self.t(item)
        a = self.args(item)
        s = self.unit_scale
        out = []
        if t == "IFCEXTRUDEDAREASOLID":
            outer, inners = self._profile(a[0])
            P = _mul(M, self._axis3(a[1]))
            d = self._vec(a[2])
            depth = float(a[3])
            dv = [d[k] * depth for k in range(3)]
            for ring, hole in [(outer, False)] + [(r, True) for r in inners]:
                if len(ring) < 3:
                    continue
                base = [_ap(P, [p[0], p[1], 0]) for p in ring]
                top = [_ap(P, [p[0] + dv[0], p[1] + dv[1], dv[2]]) for p in ring]
                out.append(("ext", [[c * s for c in p] for p in base], [[c * s for c in p] for p in top], hole))
        elif t in ("IFCFACETEDBREP", "IFCFACETEDBREPWITHVOIDS"):
            shell = self.args(a[0])[0]
            faces = []
            for f in shell:
                for b in self.args(f)[0]:
                    ba = self.args(b)
                    loop = self.args(ba[0])[0]
                    pts = [[c * s for c in _ap(M, self._vec(p))] for p in loop]
                    faces.append((pts, self.t(b) == "IFCFACEOUTERBOUND"))
            out.append(("brep", faces))
        elif t in ("IFCBOOLEANCLIPPINGRESULT", "IFCBOOLEANRESULT"):
            out.extend(self.solids(a[1], M))
        elif t == "IFCMAPPEDITEM":
            src = self.args(a[0])
            T = self._axis3(src[0]) if self.t(src[0]) == "IFCAXIS2PLACEMENT3D" else _ident()
            tgt = a[1]
            if tgt is not None:
                ta = self.args(tgt)
                x = _norm(self._vec(ta[0])) if ta[0] is not None else [1, 0, 0]
                y = _norm(self._vec(ta[1])) if ta[1] is not None else [0, 1, 0]
                o = self._vec(ta[2])
                sc = float(ta[3]) if len(ta) > 3 and ta[3] is not None else 1.0
                z = _norm(self._vec(ta[4])) if len(ta) > 4 and ta[4] is not None else _cross(x, y)
                C = [[x[0] * sc, y[0] * sc, z[0] * sc, o[0]], [x[1] * sc, y[1] * sc, z[1] * sc, o[1]], [x[2] * sc, y[2] * sc, z[2] * sc, o[2]], [0, 0, 0, 1]]
            else:
                C = _ident()
            rep = self.args(src[1])
            for it in rep[3]:
                out.extend(self.solids(it, _mul(_mul(M, C), _inv_rigid(T)) if False else _mul(M, _mul(C, T))))
        return out

    def body_items(self, prod):
        a = self.args(prod)
        rep = a[6]
        if rep is None:
            return []
        items = []
        for r in self.args(rep)[2]:
            ra = self.args(r)
            if str(ra[1]) == "Body":
                items.extend((r, it) for it in ra[3])
        return items


def _ident():
    return [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]


def _mul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _ap(M, p):
    return [M[i][0] * p[0] + M[i][1] * p[1] + M[i][2] * p[2] + M[i][3] for i in range(3)]


def _norm(v):
    L = math.sqrt(sum(c * c for c in v)) or 1.0
    return [c / L for c in v]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _inv_rigid(M):
    return M


# ------------------------------------------------------------ data layer

def _val(x):
    if isinstance(x, Typed):
        v = x.v
        if x.t == "IFCBOOLEAN" or x.t == "IFCLOGICAL":
            return {"T": True, "F": False}.get(str(v), v)
        return v
    return x


_DEC = [","]  # decimal separator of the area labels, set per file in _load from the labels' majority convention


def _set_dec(labels):
    com = sum(1 for v in labels if isinstance(v, str) and re.match(r"^\d+,\d+$", v.strip()))
    dot = sum(1 for v in labels if isinstance(v, str) and re.match(r"^\d+\.\d+$", v.strip()))
    _DEC[0] = "." if dot > com else ","


def _dec_word():
    return "decimal-comma" if _DEC[0] == "," else "decimal-point"


def _area_num(label):
    """A label is valid when it is a plain number written in the file's own decimal convention."""
    if isinstance(label, str) and re.match(r"^\d+(" + re.escape(_DEC[0]) + r"\d+)?$", label.strip()):
        return float(label.strip().replace(",", "."))
    return None


class Building:
    def __init__(self, path):
        self.M = M = Model(path)
        self.path = path
        self.spaces = list(M.by_type.get("IFCSPACE", []))
        self.name = {s: str(M.args(s)[2]) for s in self.spaces}
        self.props = defaultdict(dict)       # space -> {(pset, prop): value}
        self.prop_src = defaultdict(dict)    # space -> {(pset, prop): property entity id}
        self.pset_names = Counter()
        for r in M.by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            a = M.args(r)
            ps = a[5]
            if M.t(ps) != "IFCPROPERTYSET":
                continue
            pa = M.args(ps)
            sp = [o for o in a[4] if M.t(o) == "IFCSPACE"]
            if not sp:
                continue
            for pr in pa[4]:
                if M.t(pr) != "IFCPROPERTYSINGLEVALUE":
                    continue
                q = M.args(pr)
                for o in sp:
                    self.props[o][(str(pa[2]), str(q[0]))] = _val(q[2])
                    self.prop_src[o][(str(pa[2]), str(q[0]))] = pr
                self.pset_names[(str(pa[2]), str(q[0]))] += len(sp)
        self.storeys = list(M.by_type.get("IFCBUILDINGSTOREY", []))
        self.storey_name = {s: str(M.args(s)[2]) for s in self.storeys}
        self.storey_spaces = defaultdict(list)
        self.space_storey = {}
        self.storey_rel = {}
        for r in M.by_type.get("IFCRELAGGREGATES", []) + M.by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            a = M.args(r)
            if M.t(r) == "IFCRELAGGREGATES":
                parent, kids = a[4], a[5]
            else:
                kids, parent = a[4], a[5]
            if M.t(parent) != "IFCBUILDINGSTOREY":
                continue
            for k in kids:
                if M.t(k) == "IFCSPACE":
                    self.storey_spaces[parent].append(k)
                    self.space_storey[k] = parent
                    self.storey_rel[parent] = r
        self._geo = {}

    # -- lookups
    def prop(self, s, name, pset=None):
        for (ps, pn), v in self.props[s].items():
            if pn == name and (pset is None or ps == pset):
                return v
        return None

    def prop_key(self, name_pred):
        for k in self.pset_names:
            if name_pred(k[1]):
                return k
        return None

    def find_space(self, label):
        out = [s for s in self.spaces if self.name[s] == label]
        return out[0] if out else None

    def find_storey(self, label):
        for s in self.storeys:
            if self.storey_name[s].lower() == label.lower():
                return s
        return None

    def elev(self, st):
        a = self.M.args(st)
        return float(a[9]) if len(a) > 9 and a[9] is not None else None

    # -- geometry (world metres)
    def geom(self, s):
        if s in self._geo:
            return self._geo[s]
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        M = self.M
        Wm = M.placement(M.args(s)[5])
        polys, zs, xs, ys = [], [], [], []
        for _r, it in M.body_items(s):
            for sol in M.solids(it, Wm):
                if sol[0] == "ext":
                    _k, base, top, hole = sol
                    pts = base + top
                    for p in pts:
                        xs.append(p[0]); ys.append(p[1]); zs.append(p[2])
                    if hole:
                        continue
                    for ring in (base, top):
                        pg = Polygon([(p[0], p[1]) for p in ring])
                        if pg.is_valid and pg.area > 1e-9:
                            polys.append(pg)
                        elif pg.area > 1e-9:
                            polys.append(pg.buffer(0))
                else:
                    faces = sol[1]
                    outer_faces = []
                    for pts, is_outer in faces:
                        for p in pts:
                            xs.append(p[0]); ys.append(p[1]); zs.append(p[2])
                    # pair inner bounds with the face they belong to (same list order: outer first)
                    for pts, is_outer in faces:
                        pg = Polygon([(p[0], p[1]) for p in pts]) if len(pts) >= 3 else None
                        if pg is None:
                            continue
                        if not pg.is_valid:
                            pg = pg.buffer(0)
                        if pg.area > 1e-9:
                            outer_faces.append((pg, is_outer))
                    polys.extend(pg for pg, o in outer_faces if o)
        # holes of extrusions with voids: subtract voids that are not covered by other solids
        fp = unary_union(polys) if polys else None
        g = {"fp": fp, "zmin": min(zs) if zs else None, "zmax": max(zs) if zs else None,
             "bbox": (min(xs), min(ys), max(xs), max(ys)) if xs else None}
        self._geo[s] = g
        return g


# -------------------------------------------------------------- workbook

class Workbook:
    def __init__(self, path):
        import warnings
        import openpyxl
        self.path = path
        self.sheets = {}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            for ws in wb.worksheets:
                rows = []
                for i, r in enumerate(ws.iter_rows(values_only=True)):
                    rows.append(list(r))
                    if i > 400:
                        break
                self.sheets[ws.title] = rows
            wb.close()

    @staticmethod
    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s

    def header(self, sheet, ri):
        rows = self.sheets[sheet]
        for k in range(ri - 1, -1, -1):
            r = rows[k]
            strs = [c for c in r if isinstance(c, str)]
            marks = any(isinstance(c, str) and c.strip() and len(c.strip()) <= 2 and not c.strip().isalnum() for c in r)
            if len(strs) >= 4 and not marks and not any(isinstance(c, (int, float)) and not isinstance(c, bool) for c in r):
                return k, r
        return None, []

    def rows_with(self, pred, sheets=None):
        out = []
        for sh, rows in self.sheets.items():
            if sheets and sh not in sheets:
                continue
            for ri, r in enumerate(rows):
                for ci, c in enumerate(r):
                    if isinstance(c, str) and pred(c.strip()):
                        out.append((sh, ri, ci, r))
                        break
        return out

    def describe(self, sheet, ri):
        hk, h = self.header(sheet, ri)
        r = self.sheets[sheet][ri]
        parts = []
        for ci, c in enumerate(r):
            if c is None or (isinstance(c, str) and not c.strip()):
                continue
            if isinstance(c, str) and len(c) <= 2 and not c.isalnum():
                continue
            name = h[ci] if ci < len(h) and h[ci] else self.col(ci)
            parts.append((str(name), c, self.col(ci) + str(ri + 1)))
        return parts


# ------------------------------------------------------------ loader

_CACHE = {}


def _load(files):
    f = _ifc_file(files)
    key = (f,)
    if key in _CACHE:
        B, wbp = _CACHE[key]
        try:
            _set_dec([_area_label(B, x) for x in B.spaces])
        except Exception:
            _DEC[0] = ","
        return B, wbp
    B = Building(f)
    wbp = None
    for x in _find(files, ".xlsx"):
        try:
            W = Workbook(x)
            # a requirements workbook names the model's own property names or IFC schema entities
            known = {_norm_name(k[1]) for k in B.pset_names}
            if any(isinstance(c, str) and (_norm_name(c) in known or c.strip().lower().startswith(("ifc", "qto_")))
                   for rows in W.sheets.values() for r in rows[:60] for c in r):
                wbp = W
                break
        except Exception:
            pass
    B.W = wbp
    _CACHE[key] = (B, wbp)
    try:
        _set_dec([_area_label(B, x) for x in B.spaces])
    except Exception:
        _DEC[0] = ","
    return B, wbp


# --------------------------------------------------------- formatting

def _f2(x):
    return f"{x:,.2f}".replace(",", "")


def _m2(x):
    return f"{_f2(x)} m²"


def _q(s):
    return f"‘{s}’"


def _join(items):
    items = list(items)
    if not items:
        return "none"
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


# ----------------------------------------------------- question parsing

_SP_WORDS = r"(?:rooms?|spaces?|corridors?|staircases?|stairwells?|lobby|hall|space id|room id)"


def _q_spaces(B, q):
    names = set(B.name.values())
    found = []
    for m in re.finditer(_SP_WORDS + r"\s+([0-9A-Za-z][\w\-./]*)((?:\s*(?:,|and|&)\s*[0-9A-Za-z][\w\-./]*)*)", q, re.I):
        cands = [m.group(1)] + re.findall(r"[0-9A-Za-z][\w\-./]*", m.group(2) or "")
        for c in cands:
            c = c.rstrip(".,;:’'s") if c not in names else c
            c2 = re.sub(r"[’']s$", "", c)
            for cc in (c, c2, c.rstrip(".,;:")):
                if cc in names and cc not in found:
                    found.append(cc)
                    break
    if not found:
        for tok in re.findall(r"(?<![\w.])(\d+-\d+|\d{3})(?![\w.])", q):
            if tok in names and tok not in found:
                found.append(tok)
    return found


def _q_storeys(B, q):
    out = []
    for s in B.storeys:
        n = B.storey_name[s]
        i = q.lower().find(n.lower())
        if i >= 0:
            out.append((i, s))
    return [s for _i, s in sorted(out)]


def _q_flat(q):
    m = re.search(r"flat[- ]label(?:\s+value)?\s+[“\"‘']?([\w\-]+)", q, re.I)
    return m.group(1) if m else None


def _q_quoted(q):
    return [a or b for a, b in re.findall(r"“([^”]+)”|\"([^\"]+)\"", q)]


def _q_numbers(q):
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.-])(\d+(?:,\d{3})*(?:\.\d+)?)", q)]


def _q_money(q):
    out = []
    for m in re.finditer(r"(?:€|\bEUR\s*|\$|(?-i:\bR)\s?)\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*(?:€|\bEUR\b|\beuros?\b)", q, re.I):
        v = m.group(1) or m.group(2)
        out.append((m.start(), float(v.replace(",", "."))))
    return out


# --------------------------------------------------------- evidence helpers

class Ctx:
    def __init__(self, B, W):
        self.B, self.W = B, W
        self.ev = []

    def e_ent(self, eid, what):
        self.ev.append(_ev(self.B.path, self.B.M.loc(eid), what))

    def e_prop(self, s, name, what=None):
        B = self.B
        for (ps, pn), pr in B.prop_src[s].items():
            if pn == name:
                v = B.props[s][(ps, pn)]
                self.ev.append(_ev(B.path, f"{B.M.loc(pr)} ({ps}.{pn} of IfcSpace {_q(B.name[s])})",
                                   what or f"value {v!r}"))
                return v
        return None

    def e_wb(self, sheet, ri, what):
        if self.W:
            self.ev.append(_ev(self.W.path, f"sheet {sheet}, row {ri + 1}", what))

    def out(self, text):
        seen, ev = set(), []
        for e in self.ev:
            if e not in seen:
                seen.add(e)
                ev.append(e)
        return {"answer": text.strip(), "evidence": ev[:12]}


def _wb_req(C, code_prefix):
    """Find a requirements row whose property name starts with the numeric code."""
    W = C.W
    if not W:
        return None
    hits = W.rows_with(lambda s: re.match(re.escape(code_prefix) + r"[_\-]", s) is not None)
    # prefer the sheet named like the property set that carries the space properties in the IFC
    psets = {k[0].lower() for k in C.B.pset_names}
    hits.sort(key=lambda h: (0 if h[0].lower() in psets else 1, h[0]))
    if not hits:
        return None
    sh, ri, ci, r = hits[0]
    return sh, ri, r[ci].strip(), W.describe(sh, ri)


def _desc_txt(parts, skip_first=True):
    return "; ".join(f"{n} = {v!r}" if isinstance(v, str) else f"{n} = {v}" for n, v, _c in parts)


# ----------------------------------------------------------- data views

def _q_prop_key(B, q):
    """Space property named in the question: its full name, or a 'code_name' token whose numeric code matches."""
    ql = (q or "").lower()
    custom = [k for k in B.pset_names if not k[0].startswith("Pset_")]
    for m in re.finditer(r"\b(\d{2,4})[_\-][^\s,.;:()'\"“”’]+", q or ""):
        for k in custom:
            if re.match(re.escape(m.group(1)) + r"[_\-]", k[1]):
                return k
    hits = [k for k in custom if len(k[1]) >= 4 and k[1].lower() in ql]
    return max(hits, key=lambda k: len(k[1])) if hits else None


def _catalogue(B):
    """Workbook rows that name a space property: normalised property name -> joined cell text."""
    if hasattr(B, "_cat"):
        return B._cat
    out = {}
    W = getattr(B, "W", None)
    names = {_norm_name(k[1]): k for k in B.pset_names}
    if W:
        for sh, rows in W.sheets.items():
            for r in rows:
                for c in r:
                    if isinstance(c, str) and _norm_name(c) in names:
                        out[_norm_name(c)] = out.get(_norm_name(c), "") + " | " + " ".join(str(x) for x in r if x is not None)
                        break
    B._cat = {names[n]: t for n, t in out.items()}
    return B._cat


def _vals(B, k):
    return [B.props[s].get(k) for s in B.spaces]


def _role_key(B, role, q=None):
    """Find the space property playing a role from the question, then the workbook catalogue, then the values."""
    if not hasattr(B, "_roles"):
        B._roles = {}
    kq = _q_prop_key(B, q) if q else None
    if role in B._roles and not kq:
        return B._roles[role]
    keys = [k for k in B.pset_names if k[0] != "Pset_SpaceCommon"]
    cat = _catalogue(B)
    k = None
    if role == "area":
        if kq and _frac(B, kq, lambda v: isinstance(v, str) and re.match(r"^\d", v.strip())) > 0.3:
            return kq
        hits = [x for x in keys if re.search(r"NetFloorArea|AreaMeasure", cat.get(x, ""))]
        k = hits[0] if hits else _best(B, keys, lambda v: isinstance(v, str) and re.match(r"^\d+[.,]\d+$", v.strip()))
    elif role == "category":
        if kq:
            return kq
        hits = [x for x in keys if re.search(r"\bCategory\b", cat.get(x, ""))]
        if hits:
            k = hits[0]
        else:
            import difflib
            sc = sorted(keys, key=lambda x: -difflib.SequenceMatcher(None, x[1].lower(), "category").ratio())
            k = sc[0] if sc else None
    elif role == "flat":
        best, bn = None, 0
        for x in keys:
            vs = [str(v).strip() for v in _vals(B, x) if isinstance(v, str) and re.match(r"^\d+$", v.strip())]
            d = len(set(vs))
            if d >= 2 and len(vs) / d >= 2 and len(vs) > bn:
                best, bn = x, len(vs)
        k = best
    elif role == "bool":
        if kq and all(isinstance(v, bool) for v in _vals(B, kq)):
            return kq
        hits = [x for x in keys if all(isinstance(v, bool) or v is None for v in _vals(B, x)) and any(isinstance(v, bool) for v in _vals(B, x))]
        k = hits[0] if hits else None
    elif role == "placeholder":
        if kq:
            return kq
        quoted = set(_q_quoted(q or ""))
        hits = [(sum(1 for v in _vals(B, x) if str(v) in quoted), x) for x in keys] if quoted else []
        hits = [h for h in hits if h[0] > 0]
        if hits:
            k = max(hits, key=lambda h: h[0])[1]
        else:
            # a text field where one non-numeric word fills almost every space (an unassigned placeholder)
            for x in keys:
                c = Counter(str(v) for v in _vals(B, x))
                top, n = c.most_common(1)[0] if c else ("", 0)
                if n > 0.9 * len(B.spaces) and re.match(r"^[^\W\d_]+$", top or "0"):
                    k = x
                    break
    B._roles[role] = k
    return k


def _frac(B, k, pred):
    vs = _vals(B, k)
    return sum(1 for v in vs if pred(v)) / max(1, len(vs))


def _best(B, keys, pred):
    sc = [(_frac(B, x, pred), x) for x in keys]
    sc = [t for t in sc if t[0] > 0.3]
    return max(sc)[1] if sc else None


def _code(k):
    """Numeric code prefix of a property name read from the file (the whole name when it has none)."""
    if not k:
        return None
    m = re.match(r"(\d+)[_\-]", k[1])
    return m.group(1) if m else k[1]


def _flat_label(B, s):
    k = _role_key(B, "flat")
    return B.props[s].get(k) if k else None


def _area_label(B, s):
    k = _role_key(B, "area")
    return B.props[s].get(k) if k else None


def _category(B, s):
    return B.prop(s, "Category", "Pset_SpaceCommon") or B.prop(s, "Category")


def _sum_labels(C, spaces, what):
    B = C.B
    tot, valid, bad = 0.0, [], []
    for s in spaces:
        lab = _area_label(B, s)
        v = _area_num(lab)
        if v is None:
            bad.append((s, lab))
        else:
            tot += v
            valid.append((s, lab))
    return tot, valid, bad


def _storey_of(B, s):
    st = B.space_storey.get(s)
    return B.storey_name.get(st, "an unassigned level") if st else "an unassigned level"


# ------------------------------------------------------------ calculators

def _sp_need(C, q, n=1):
    sp = _q_spaces(C.B, q)
    return [C.B.find_space(x) for x in sp[:max(n, len(sp))]]


def _ent_name(M, eid):
    return str(M.args(eid)[2])


def _a_footprint_charge(C, q, s):
    B = C.B
    g = B.geom(s)
    fp = g["fp"].area
    money = _q_money(q)
    rate = money[0][1] if money else None
    budget = money[1][1] if len(money) > 1 else None
    mc = re.search(r"(€|\$|\beuros?\b|\b[A-Z]{3}\b(?=\s?\d)|(?-i:\bR)(?=\s?\d))", q, re.I)
    sym = mc.group(1) if mc else "$"
    cur = sym if sym in ("€", "$", "R") else ("€" if sym.lower().startswith("eur") else sym.upper())
    C.e_ent(s, f"IfcSpace {_q(B.name[s])}: union of XY-projected Body geometry = {_f2(fp)} m²")
    if rate is None:
        return C.out(f"The modelled horizontal footprint of space {B.name[s]} is {_m2(fp)}; the question gives no rate per square metre, so no charge can be computed.")
    ch = round(fp, 10) * rate
    t = (f"Space {B.name[s]} has a modelled horizontal footprint of {_m2(fp)} (union of its XY-projected Body geometry). "
         f"At {cur}{_f2(rate)} per m², the estimated charge is {_f2(fp)} × {_f2(rate)} = {cur}{_f2(ch)}.")
    if budget is not None:
        ok = ch <= budget
        diff = budget - ch
        t += (f" A {cur}{_f2(budget)} budget is {'sufficient' if ok else 'not sufficient'} under that rule"
              f" ({'leaving' if ok else 'a shortfall of'} {cur}{_f2(abs(diff))}).")
    lab = _area_label(B, s)
    if lab is not None:
        t += f" This uses modelled geometry, not the reported area label ({_q(lab)}), and is only a hypothetical estimate, not a quote."
    return C.out(t)


def _a_bbox(C, q, s):
    B = C.B
    g = B.geom(s)
    fp = g["fp"].area
    x0, y0, x1, y1 = g["bbox"]
    ba = (x1 - x0) * (y1 - y0)
    pct = (ba - fp) / fp * 100 if fp else 0.0
    C.e_ent(s, f"IfcSpace {_q(B.name[s])}: world-XY bounding rectangle {_f2(x1 - x0)} m × {_f2(y1 - y0)} m = {_f2(ba)} m²; footprint {_f2(fp)} m²")
    verdict = "Yes, it would overstate" if ba > fp + 1e-6 else "No, it would not overstate"
    return C.out(f"{verdict} the floor area of space {B.name[s]}. Its model-world axis-aligned bounding rectangle is "
                 f"{_f2(x1 - x0)} m × {_f2(y1 - y0)} m = {_m2(ba)}, while the modelled horizontal footprint "
                 f"(union of XY-projected Body geometry) is {_m2(fp)}. The rectangle exceeds the footprint by {_m2(ba - fp)}, "
                 f"an overstatement of {_f2(pct)}% relative to the footprint, because the space is not a full rectangle.")


def _a_count_flats(C, q):
    B = C.B
    n = len(B.spaces)
    k = _role_key(B, "flat", q)
    labs = Counter()
    for s in B.spaces:
        v = _flat_label(B, s)
        if v is None or str(v).strip() in ("", "-"):
            continue
        labs[str(v).strip()] += 1
    nd = len(labs)
    dash = sum(1 for s in B.spaces if str(_flat_label(B, s)).strip() == "-")
    C.ev.append(_ev(B.path, f"{n} IFCSPACE entities", f"{n} IfcSpace entities in the export"))
    if k:
        C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} on every IfcSpace", f"{nd} distinct flat labels other than '-'; '-' on {dash} spaces"))
    sizes = sorted(labs.values())
    cats = Counter(str(_category(B, s)) for s in B.spaces
                   if _flat_label(B, s) is not None and str(_flat_label(B, s)).strip() not in ("", "-"))
    grp = (f" Each label groups {sizes[0]} to {sizes[-1]} spaces" if sizes and sizes[0] != sizes[-1]
           else f" Each label groups {sizes[0]} space{'s' if sizes[0] != 1 else ''}" if sizes else "")
    if grp and cats:
        grp += (f", and the labelled spaces carry the categories {_join(f'{c} ({v})' for c, v in cats.most_common())}."
                if len(cats) > 1 else f", all in the category {_q(next(iter(cats)))}.")
    elif grp:
        grp += "."
    head = "No" if nd != n else "Not on its own"
    return C.out(f"{head}. The export contains {n} IfcSpace entities, but a space is a room or zone, not an apartment. "
                 f"The flat-label field {k[1] if k else 'of the spaces'} holds {nd} distinct nonblank values once the native “-” placeholder "
                 f"(used on {dash} spaces) is excluded.{grp} Even that {nd} is only a count of distinct labels in this design model, "
                 f"not a checked apartment or dwelling count.")


def _bool_counts(B, q=None):
    k = _role_key(B, "bool", q)
    t = f = o = 0
    for s in B.spaces:
        v = B.props[s].get(k) if k else None
        if v is True:
            t += 1
        elif v is False:
            f += 1
        else:
            o += 1
    return k, t, f, o


def _a_heated(C, q):
    B = C.B
    k, t, f, o = _bool_counts(B, q)
    if not k:
        return C.out("The space inventory has no heated-area flag, so heated and unheated spaces cannot be counted.")
    C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} (IfcBoolean) on {len(B.spaces)} IfcSpace", f"TRUE on {t}, FALSE on {f}, missing on {o}"))
    extra = f", and {o} have no value" if o else ""
    return C.out(f"In the field {k[0]}.{k[1]}, {t} of the {len(B.spaces)} spaces are marked heated and {f} are explicitly marked unheated{extra}. "
                 f"This is not evidence of metered heating use: the flag is a design attribute saying whether a space counts as heated floor area. "
                 f"It records no meter, no consumption and no operating data.")


def _a_kwh(C, q):
    B = C.B
    k, t, f, o = _bool_counts(B, q)
    u = B.M.units()
    if k:
        C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} on IfcSpace", f"design flag: TRUE on {t}, FALSE on {f}"))
    ka = _role_key(B, "area")
    if ka:
        C.ev.append(_ev(B.path, f"{ka[0]}.{ka[1]} on IfcSpace", "reported area labels, text values"))
    names = set()
    for t_ in ("IFCPROPERTYSINGLEVALUE", "IFCQUANTITYAREA", "IFCQUANTITYLENGTH", "IFCQUANTITYCOUNT", "IFCQUANTITYVOLUME"):
        for e in B.M.by_type.get(t_, []):
            try:
                names.add(str(B.M.args(e)[0]))
            except Exception:
                pass
    groups = [("metered energy or consumption", r"kwh|consum|metered|\bmeter\b|energy ?use|annual ?energy|heating ?demand"),
              ("heating-system efficiency", r"efficien|\bcop\b|\bscop\b"),
              ("envelope U-values", r"u.?value|thermaltransmittance|transmittance"),
              ("climate data", r"climat|degree.?day|weather"),
              ("occupancy", r"occupan")]
    have = {g: sorted(x for x in names if re.search(p, x, re.I))[:3] for g, p in groups}
    miss = [g for g, _p in groups if not have[g]]
    got = [f"{g} ({_join(_q(x) for x in have[g])})" for g, _p in groups if have[g]]
    if got:
        C.ev.append(_ev(B.path, "property and quantity names", "energy-related names found: " + "; ".join(got)))
    t = (f"{'No' if not have['metered energy or consumption'] else 'Only partly'}. The space flags (for example {k[1] if k else 'the heated-area flag'}, TRUE on {t} spaces and FALSE on {f}) "
         f"and the area labels only say which spaces count as heated floor area and how large they are reported to be.")
    if miss:
        t += f" Among the export's {len(names)} property and quantity names there is no {_join(miss).replace(' and ', ' or ')}"
        t += f"; the model does carry {_join(got)}, which are design properties, not consumption data." if got else "."
    else:
        t += f" The export does carry {_join(got)}, but these are design inputs, not a calculation."
    if not have["metered energy or consumption"]:
        t += " So the export holds no metered consumption values to read an annual figure from."  # follows from the computed miss list
    return C.out(t)


def _site_info(B):
    M = B.M
    out = []
    for t in ("IFCSITE", "IFCBUILDING"):
        for e in M.by_type.get(t, []):
            a = M.args(e)
            Mx = M.placement(a[5])
            out.append((t, e, Mx[2][3]))
    return out


def _unit_name(M, key):
    u = M.units().get(key)
    return (u[0] + u[1]).lower().replace("_", " ") if u else "undeclared unit"


def _a_elev_vs_z(C, q, s, st):
    B, M = C.B, C.M if hasattr(C, "M") else C.B.M
    g = B.geom(s)
    sc = M.unit_scale
    e = B.elev(st) * sc
    stz = M.placement(M.args(st)[5])[2][3] * sc
    C.e_ent(st, f"IfcBuildingStorey {_q(B.storey_name[st])}: Elevation {B.elev(st):g} ({_unit_name(M, 'LENGTHUNIT')}) = {_f2(e)} m; world placement Z {_f2(stz)} m")
    C.e_ent(s, f"IfcSpace {_q(B.name[s])} Body: world Z {_f2(g['zmin'])} to {_f2(g['zmax'])} m")
    parts, prev = [], 0.0
    for t, ent, z in _site_info(B):
        C.e_ent(ent, f"{t} world placement Z {_f2(z * sc)} m")
        dz = z * sc - prev
        parts.append(f"the {t[3:].lower()} placement {'raises the origin by' if abs(dz) > 1e-6 else 'adds'} {_f2(dz)} m")
        prev = z * sc
    sst = B.space_storey.get(s)
    sname = B.storey_name.get(sst, "an unassigned level")
    r = abs(g["zmin"]) / abs(stz) if abs(stz) > 1e-6 else None
    unit_err = r is not None and (abs(math.log10(r) - 3) < 0.1 or abs(math.log10(r) + 3) < 0.1)
    return C.out(f"{'Possibly' if unit_err else 'No, not by itself'}. The storey {B.storey_name[st]} declares an elevation of {_f2(e)} m, which is relative to its parent, "
                 f"while space {B.name[s]} (aggregated under {sname}) has a Body starting at model-world Z = {_f2(g['zmin'])} m. "
                 f"The placement chain explains the difference: {_join(parts)}, so the storey origin sits at world Z = {_f2(stz)} m. "
                 f"A unit error would show values about 1000 times too large or small"
                 + (f"; here the body starts {r:.4g} times the storey origin height, which does look like a scale slip." if unit_err
                    else f"; here the storey origin and the body start agree to {_f2(abs(g['zmin'] - stz))} m, so the offset comes from the placement chain, not from units."))


def _a_flat_cat(C, q, flat):
    B = C.B
    cats = [x for x in _q_quoted(q) if any(_category(B, s) == x for s in B.spaces)]
    sel = [s for s in B.spaces if str(_flat_label(B, s)).strip() == flat]
    sel.sort(key=lambda s: B.name[s])
    cat = cats[0] if cats else None
    filt = [s for s in sel if cat is None or _category(B, s) == cat]
    tot, valid, bad = _sum_labels(C, filt, "")
    tot_all, va, ba = _sum_labels(C, sel, "")
    for s in sel:
        C.e_prop(s, _area_label_name(B), f"flat {flat}, category {_q(_category(B, s))}, area label {_q(_area_label(B, s))}")
    lst = _join(f"{B.name[s]} ({_area_label(B, s)})" for s, _l in valid)
    t = (f"Filtering flat label {flat} to the standard category “{cat}” gives {len(filt)} spaces: {lst}, "
         f"summing to {_m2(tot)} of valid area labels.")
    if bad:
        t += f" Excluded as invalid labels: {_join(f'{B.name[s]} ({lab!r})' for s, lab in bad)}."
    extra = [s for s in sel if s not in filt]
    if extra:
        t += (f" The unfiltered flat-label selection would also include {_join(f'{B.name[s]} ({_category(B, s)}, label {_area_label(B, s)})' for s in extra)}, "
              f"giving {_m2(tot_all)} instead. This is an indicative schedule from reported labels, not a certified net floor area.")
    else:
        t += " The unfiltered flat-label selection contains the same spaces."
    return C.out(t)


def _area_label_name(B):
    k = _role_key(B, "area")
    return k[1] if k else "area-label field"


def _a_phase(C, q):
    B, M = C.B, C.B.M
    pr = M.by_type.get("IFCPROJECT", [None])[0]
    a = M.args(pr) if pr else []
    ph = a[6] if len(a) > 6 else None
    C.e_ent(pr, f"IfcProject Name {_q(a[2])}, Phase {_q(ph)}")
    k = B.prop_key(lambda n: "renovation" in n.lower() or "phase" in n.lower())
    extra = ""
    if k:
        c = Counter(str(B.props[s].get(k)) for s in B.spaces)
        extra = (f" The spaces also carry {k[0]}.{k[1]} values ({_join(f'{v} on {n}' for v, n in c.most_common())}), "
                 f"which mark design phasing, not a survey of the built state.")
        C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} on IfcSpace", ", ".join(f"{v}: {n}" for v, n in c.most_common())))
    desc = ""
    built = re.search(r"as.?built|record|existing", str(ph or ""), re.I) is not None
    return C.out(f"{'Yes' if built else 'No'}. The file supplies the project-phase label {_q(ph)}{desc} on IfcProject {_q(a[2])}. "
                 + (f"That label names an as-built stage, so the export can be described as an as-built record, checked against a survey where it matters.{extra}" if built else
                    f"That marks a design-stage model, not an as-built record of the current layout, so it should not be described as as-built "
                    f"without a survey or an as-built export.{extra}"))


def _norm_name(n):
    return re.sub(r"[\s_\-]+", "_", n.strip().lower())


def _a_name_join(C, q):
    B, W = C.B, C.W
    k = _q_prop_key(B, q) or _role_key(B, "bool", q)
    code = _code(k)
    req = _wb_req(C, code) if code else None
    if not req or not k:
        return C.out("The requirement or the model property could not be found, so the join cannot be checked.")
    sh, ri, rname, parts = req
    C.e_wb(sh, ri, f"requirement name {_q(rname)}: " + _desc_txt(parts)[:200])
    C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} on IfcSpace", f"model property name {_q(k[1])}"))
    same = rname == k[1]
    nm = _norm_name(rname) == _norm_name(k[1])
    t = (f"{'Yes' if same else 'No'}, exact matching {'works' if same else 'would not reliably join them'}. "
         f"The workbook (sheet {sh}, row {ri + 1}) names the requirement {_q(rname)}, while the export stores it as "
         f"{k[0]}.{_q(k[1])}.")
    if not same:
        diff = "hyphen versus underscore" if rname.replace("-", "_") == k[1] else "spelling"
        t += (f" The names differ only by {diff}, so an exact string join would miss the field. "
              f"I would normalise both names (case-fold and treat hyphens, underscores and spaces as the same) and match on the numeric code {code}, "
              f"{'which then pairs them' if nm else 'then review the pairing by hand'}, and log the mapping instead of renaming source data.")
    return C.out(t)


def _a_touch(C, q, s1, s2):
    B = C.B
    g1, g2 = B.geom(s1), B.geom(s2)
    d = g1["fp"].distance(g2["fp"])
    inter = g1["fp"].intersection(g2["fp"]).area
    touch = d < 1e-6
    C.e_ent(s1, f"IfcSpace {_q(B.name[s1])} footprint {_f2(g1['fp'].area)} m²")
    C.e_ent(s2, f"IfcSpace {_q(B.name[s2])} footprint {_f2(g2['fp'].area)} m²; planar gap {_f2(d)} m")
    t = (f"{'Yes' if touch else 'No'}, the horizontal body footprints of {B.name[s1]} and {B.name[s2]} "
         f"{'touch' if touch else 'do not touch'}; their shortest planar separation is {_f2(d)} m")
    t += f" (overlap {_m2(inter)})." if inter > 1e-6 else "."
    if not touch:
        nw = sum(len(B.M.by_type.get(x, [])) for x in ("IFCWALL", "IFCWALLSTANDARDCASE"))
        if 0.04 <= d <= 0.6:
            t += f" A gap of {_f2(d)} m is in the range of a single wall thickness{f' (the model has {nw} wall elements)' if nw else ''}."
        elif d < 0.04:
            t += f" A gap of {_f2(d)} m is thinner than a wall, so the footprints almost meet."
        else:
            t += f" A gap of {_f2(d)} m is wider than a single wall, so other spaces or construction lie between them."
    t += (" That geometric distance does not establish a usable walking route: the export would need a door or opening linking the rooms, "
          "and space footprints alone say nothing about doors, clear widths, levels or access.")
    return C.out(t)


def _a_flat_list(C, q, flat):
    B = C.B
    sel = sorted([s for s in B.spaces if str(_flat_label(B, s)).strip() == flat], key=lambda s: B.name[s])
    k = _role_key(B, "flat", q)
    for s in sel:
        C.e_prop(s, k[1], f"flat label {flat!r} on IfcSpace {_q(B.name[s])} ({B.M.args(s)[7]})")
    pref = [s for s in sel if not B.name[s].startswith(flat + "-")]
    t = (f"Using {k[0]}.{k[1]} = {_q(flat)}, {len(sel)} spaces belong to the selection: "
         f"{_join(f'{B.name[s]} ({B.M.args(s)[7]})' for s in sel)}.")
    if pref:
        t += (f" A room-name-prefix filter on {_q(flat + '-')} would miss {_join(B.name[s] for s in pref)}, "
              f"because its name does not start with the flat number even though its flat label is {flat}.")
    return C.out(t)


def _a_storey_total(C, q, st, complete=True):
    B = C.B
    sp = B.storey_spaces.get(st, [])
    tot, valid, bad = _sum_labels(C, sp, "")
    C.e_ent(st, f"IfcBuildingStorey {_q(B.storey_name[st])} aggregates {len(sp)} IfcSpace")
    an = _area_label_name(B)
    for s, lab in bad:
        C.e_prop(s, an, f"invalid area label {lab!r} on {_q(B.name[s])}")
    C.ev.append(_ev(B.path, f"{an} on the {len(sp)} spaces of {B.storey_name[st]}", f"{len(valid)} valid labels summing to {_f2(tot)} m²"))
    badtxt = _join(f"{B.name[s]} ({lab!r})" for s, lab in bad)
    if complete:
        t = (f"{'No' if bad else 'Yes'}. {B.storey_name[st]} has {len(sp)} spaces; {len(valid)} carry valid {_dec_word()} area labels, "
             f"which sum to a valid-entry subtotal of {_m2(tot)}.")
        if bad:
            t += (f" {len(bad)} label{'s are' if len(bad) > 1 else ' is'} invalid and {'block' if len(bad) > 1 else 'blocks'} a complete total: {badtxt}. "
                  f"These must stay invalid unless the source is corrected, so the subtotal is incomplete.")
    else:
        t = (f"For spaces aggregated by {B.storey_name[st]}, the indicative sum of valid {_dec_word()} area labels is {_m2(tot)} "
             f"over {len(valid)} of {len(sp)} spaces.")
        t += (f" Excluded as invalid: {badtxt}." if bad else " All labels on this storey are valid.")
        t += " This is an indicative worksheet figure from reported labels, kept separate from any certified net floor area."
    return C.out(t)


def _a_two_cats(C, q, s):
    B = C.B
    c1 = _category(B, s)
    k = _role_key(B, "category", q)
    c2 = B.props[s].get(k) if k else None
    C.e_prop(s, "Category", f"Pset_SpaceCommon.Category = {c1!r}")
    if k:
        C.e_prop(s, k[1], f"{k[1]} = {c2!r}")
    same = str(c1).strip().lower() == str(c2).strip().lower()
    t = (f"For space {B.name[s]}, the standard Pset_SpaceCommon.Category says {_q(c1)}, while the custom {k[1] if k else 'category'} field says {_q(c2)}.")
    if same:
        t += " The two values are identical, so they can be merged."
    else:
        n1 = len({str(_category(B, x)) for x in B.spaces if _category(B, x) not in (None, "")})
        n2 = len({str(B.props[x].get(k)) for x in B.spaces if k and B.props[x].get(k) not in (None, "")})
        if n1 != n2:
            fine, broad = ("custom", "standard") if n2 > n1 else ("standard", "custom")
            rel = (f" Across all {len(B.spaces)} spaces the standard field takes {n1} distinct values and the custom field {n2}, "
                   f"so the {broad} field is the broader class and the {fine} field the finer label.")
        else:
            rel = f" Across all {len(B.spaces)} spaces both fields take {n1} distinct values, but with different wording."
        t += (" They are not identical values." + rel +
              " An importer should keep both as separate attributes (or map them deliberately), not merge them as the same value.")
    return C.out(t)


def _a_storey_diff(C, q, st1, st2):
    B, M = C.B, C.B.M
    sc = M.unit_scale
    e1, e2 = B.elev(st1), B.elev(st2)
    u = M.units().get("LENGTHUNIT", ("", "METRE", None))
    C.e_ent(st1, f"Elevation {e1:g} ({u[0]} {u[1]})")
    C.e_ent(st2, f"Elevation {e2:g} ({u[0]} {u[1]})")
    if u[2]:
        C.e_ent(u[2], f"project length unit {u[0]} {u[1]}")
    d = (e2 - e1) * sc
    return C.out(f"The declared {B.storey_name[st2]} elevation is {e2:g} and {B.storey_name[st1]} is {e1:g}, in the project length unit "
                 f"({(u[0] + u[1]).lower().replace('_', ' ')}s). The difference is {e2 - e1:g} {(u[0] + u[1]).lower().replace('_', ' ')}s, so {B.storey_name[st2]} is {_f2(d)} m above "
                 f"{B.storey_name[st1]}. Reading the raw elevation as metres would wrongly give {_f2(e2 - e1)} m.")


def _a_repair(C, q, s):
    B = C.B
    g = B.geom(s)
    lab = _area_label(B, s)
    an = _area_label_name(B)
    valid = _area_num(lab) is not None
    C.e_prop(s, an, f"reported label {lab!r} ({'a valid' if valid else 'not a valid'} {_dec_word()} number)")
    fp = g["fp"].area
    C.e_ent(s, f"footprint {_f2(fp)} m²")
    labnums = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(lab or "").replace(",", "."))}
    cand = [n for n in _q_numbers(q) if n not in labnums and not B.name[s].startswith(f"{n:g}")]
    prop = cand[-1] if cand else None
    cmp = ""
    if prop is not None:
        d = fp - prop
        cmp = (f", which differs from the proposed {prop:g} m² by {_f2(abs(d))} m² ({_f2(100 * abs(d) / prop)}%)" if prop else "")
    if valid:
        head = (f"There is nothing to repair: space {B.name[s]} already reports the valid area label {_q(lab)} "
                f"({_m2(_area_num(lab))}), and its modelled horizontal footprint is {_m2(fp)}{cmp}. ")
    else:
        head = (f"No. Space {B.name[s]} reports the area label {_q(lab)}, which is not a valid {_dec_word()} value. "
                f"Its modelled horizontal footprint is {_m2(fp)}{cmp}, but geometry closeness does not authorise rewriting the source. "
                f"The label should stay recorded as invalid. ")
    return C.out(head + (f"Any reading of it as {prop:g} m² " if prop is not None else "Any reinterpretation ")
                 + "can be shown only as a clearly marked analyst inference beside the original, and the correction must come from the data owner.")


def _a_wb_value(C, q, s):
    B, W = C.B, C.W
    nums = _q_numbers(q)
    lab = _area_label(B, s)
    an = _area_label_name(B)
    C.e_prop(s, an, f"recorded area label {lab!r}")
    g = B.geom(s)
    req = _wb_req(C, _code(_role_key(B, "area")) or "")
    t = ""
    if req:
        sh, ri, rname, parts = req
        C.e_wb(sh, ri, f"requirement row {_q(rname)}: " + _desc_txt(parts)[:200])
        numc = [(n_, v, c) for n_, v, c in parts if isinstance(v, (int, float)) and not isinstance(v, bool)]
        hitc = [(n_, v, c) for n_, v, c in numc if any(abs(float(v) - x) < 1e-9 for x in nums)]
        exw = r"example|beispiel|näide|naide|exemple|esempio|ejemplo|voorbeeld|sample|esimerk|exempel|przyk"
        if hitc:
            n_, v, c = hitc[0]
            kind = ("an example entry of the requirement" if re.search(exw, n_, re.I)
                    else "part of the requirement definition")
            t = (f" The value {v:g} appears in the requirements workbook (sheet {sh}, cell {c}), in the row that defines the {rname} field, "
                 f"under the column headed {_q(n_)}: it is {kind}, not a measurement of any room.")
        elif nums:
            t = (f" The value {nums[0]:g} does not appear in the workbook row that defines the {rname} field (sheet {sh}, row {ri + 1}); "
                 f"that row only specifies the field.")
        else:
            t = f" The workbook row for {rname} (sheet {sh}, row {ri + 1}) only specifies the field; it holds no room data."
    hit = _area_num(lab) is not None and any(abs(n - _area_num(lab)) < 1e-9 for n in nums)
    return C.out(f"{'The values coincide' if hit else 'No'}. The recorded area of space {B.name[s]} is its {an} label {_q(lab)}"
                 f"{f' ({_m2(_area_num(lab))})' if _area_num(lab) is not None else ''}, and its modelled footprint is {_m2(g['fp'].area)}.{t} "
                 f"For an inventory question, the IFC export (the room's own property and geometry) is the source; the workbook only specifies what should be modelled.")


def _a_fp_vs_label(C, q, s):
    B = C.B
    g = B.geom(s)
    lab = _area_label(B, s)
    v = _area_num(lab)
    C.e_ent(s, f"footprint {_f2(g['fp'].area)} m²")
    C.e_prop(s, _area_label_name(B), f"reported label {lab!r}")
    t = (f"Space {B.name[s]} has a modelled horizontal body footprint of {_m2(g['fp'].area)}. Its reported custom-area label is {_q(lab)}")
    if v is not None:
        d = g["fp"].area - v
        t += f", read as {_m2(v)}; the footprint differs from it by {_f2(d)} m²."
    else:
        t += f", which is not a valid {_dec_word()} value."
    t += " The label is kept as the source value, separate from the computed geometry."
    return C.out(t)


def _a_z(C, q, s):
    B = C.B
    g = B.geom(s)
    C.e_ent(s, f"Body world Z min {_f2(g['zmin'])} m, max {_f2(g['zmax'])} m")
    return C.out(f"The body of space {B.name[s]} runs from a minimum model-world Z of {_f2(g['zmin'])} m to a maximum of {_f2(g['zmax'])} m, "
                 f"a vertical span of {_f2(g['zmax'] - g['zmin'])} m.")


def _a_storeys(C, q):
    B, M = C.B, C.B.M
    withsp = [st for st in B.storeys if B.storey_spaces.get(st)]
    empty = [st for st in B.storeys if not B.storey_spaces.get(st)]
    cont = defaultdict(Counter)
    for r in M.by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
        a = M.args(r)
        for k in a[4]:
            cont[a[5]][M.t(k)] += 1
    for st in B.storeys:
        C.e_ent(st, f"{_q(B.storey_name[st])}: {len(B.storey_spaces.get(st, []))} IfcSpace")
    t = (f"Of the {len(B.storeys)} storey entities, {len(withsp)} have IfcSpace children: "
         f"{_join(f'{B.storey_name[s]} ({len(B.storey_spaces[s])})' for s in withsp)}. "
         f"{_join(B.storey_name[s] for s in empty)} have none.")
    named = [st for st in empty if B.storey_name[st].lower() in q.lower()] or empty[-1:]
    for st in named:
        c = cont.get(st, Counter())
        roofish = {k: v for k, v in c.items() if k in ("IFCROOF", "IFCSLAB", "IFCCOVERING")}
        if c:
            r = B.storey_rel.get(st)
            C.ev.append(_ev(B.path, f"IFCRELCONTAINEDINSPATIALSTRUCTURE for {_q(B.storey_name[st])}",
                            ", ".join(f"{k[3:]}: {v}" for k, v in c.most_common(6))))
        t += (f" An empty space list for {B.storey_name[st]} does not prove there is no roof: spaces only model rooms, and roofs are building elements. ")
        if roofish:
            t += f"In fact {B.storey_name[st]} holds {_join(f'{v} {k[3:].title()} element' + ('s' if v > 1 else '') for k, v in roofish.items())}."
        elif c:
            t += f"{B.storey_name[st]} still contains {sum(c.values())} other elements."
    return C.out(t)


def _a_netfloor(C, q):
    B, W, M = C.B, C.W, C.B.M
    req = _wb_req(C, _code(_role_key(B, "area")) or "")
    an = _area_label_name(B)
    sp_q = 0
    sp = set(B.spaces)
    for r in M.by_type.get("IFCRELDEFINESBYPROPERTIES", []):
        a = M.args(r)
        if M.t(a[5]) == "IFCELEMENTQUANTITY" and any(o in sp for o in a[4]):
            for qq in M.args(a[5])[5]:
                if lib_schema.fold(str(M.args(qq)[0])) == lib_schema.fold("Qto_SpaceBaseQuantities.NetFloorArea".split(".")[1]):
                    sp_q += 1
    k = _role_key(B, "area")
    s0 = B.spaces[0]
    ty = M.args(B.prop_src[s0][k])[2].t if k else "?"
    t = ""
    if req:
        sh, ri, rname, parts = req
        C.e_wb(sh, ri, f"requirement {_q(rname)}: " + _desc_txt(parts)[:220])
        def _cell_by(pat):
            for n_, v, _c in parts:
                if re.search(pat, str(n_), re.I) and str(v) != rname:
                    return str(v)
            return None
        rset = _cell_by(r"property ?set|pset|qto|set\b")
        rref = _cell_by(r"reference|ifc ?name|attribute|quantit")
        rtyp = _cell_by(r"data ?type|type")
        bits = [x for x in (rset, rref, rtyp) if x]
        if bits:
            t = (f"The workbook (sheet {sh}, row {ri + 1}) requires the room area {_q(rname)} as "
                 f"{_join(_q(v) for v in bits)}, i.e. "
                 f"{'the quantity ' + _q(rref) if rref else 'a quantity'}{' of type ' + rtyp if rtyp else ''}{' in the ' + _q(rset) + ' set' if rset else ''}. ")
        else:
            t = f"The workbook (sheet {sh}, row {ri + 1}) defines the room area {_q(rname)}: {_desc_txt(parts)[:160]}. "
    C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} on IfcSpace", f"stored as {ty}, a text label"))
    C.ev.append(_ev(B.path, "IFCELEMENTQUANTITY attached to IfcSpace", f"{sp_q} NetFloorArea quantities on spaces"))
    n_valid = sum(1 for s in B.spaces if _area_num(_area_label(B, s)) is not None)
    return C.out(f"{'No' if sp_q == 0 else 'Partly'}. {t}The export has {sp_q} NetFloorArea quantities attached to its {len(B.spaces)} IfcSpace entities. "
                 f"{'Instead the' if sp_q == 0 else 'For the other spaces the'} room area sits in the custom property {k[0]}.{k[1]}, typed as {ty.replace('IFC', 'Ifc')}"
                 f"{' (text, not IfcAreaMeasure)' if 'AREA' not in ty.upper() else ''}, "
                 f"with {_dec_word()} strings; {n_valid} of them parse as valid numbers. "
                 + ("A validator looking for the typed quantity will not find it and needs an explicit mapping from the label, keeping invalid labels as invalid."
                    if sp_q == 0 else
                    f"A validator looking for the typed quantity finds it on only {sp_q} spaces; the rest need an explicit mapping from the label, keeping invalid labels as invalid."))


def _a_security(C, q, s):
    B = C.B
    k = _role_key(B, "placeholder", q)
    if not k:
        return C.out(f"No. Space {B.name[s]} carries no security-zone field in the export, so the file records no access setting for it.")
    v = B.props[s].get(k) if k else None
    c = Counter(str(B.props[x].get(k)) for x in B.spaces) if k else Counter()
    C.e_prop(s, k[1], f"security zone {v!r}")
    C.ev.append(_ev(B.path, f"{k[0]}.{k[1]} on IfcSpace", ", ".join(f"{a!r}: {n}" for a, n in c.most_common(4))))
    req = _wb_req(C, _code(k)) if k else None
    rq = ""
    if req:
        sh, ri, rname, parts = req
        C.e_wb(sh, ri, "requirement: " + _desc_txt(parts)[:200])
        txt = [str(v) for _n, v, _c in parts if isinstance(v, str) and len(v) > 12 and v.strip() != rname]
        rq = (f" The requirements workbook (sheet {sh}, row {ri + 1}) defines {_q(rname)}" + (f" as {_q(max(txt, key=len))}" if txt else "")
              + ", so a real zone value is expected there.")
    ph = re.match(r"^\s*(undefined|unknown|unassigned|none|n/?a|-|)\s*$", str(v or ""), re.I) is not None or c.get(str(v), 0) > 0.9 * len(B.spaces)
    pub = re.search(r"public|open", str(v or ""), re.I) is not None
    tail = (f"{_q(v)} means the security zone has not been assigned yet; it does not mean unrestricted public access." if ph else
            f"{_q(v)} is a zone code, not an access rule, so it does not by itself grant unrestricted public access.")
    return C.out(f"{'The field itself names public access, but check it with the operator' if pub and not ph else 'No'}. For space {B.name[s]} the field {k[0]}.{k[1]} says {_q(v)}, "
                 f"and {c.get(str(v), 0)} of {len(B.spaces)} spaces carry the same value. {tail}{rq} "
                 f"Access rules must come from the building operator, not from this field.")


def _a_units(C, q):
    B, M = C.B, C.B.M
    sch = M.schema()
    u = M.units()
    lu, au = u.get("LENGTHUNIT"), u.get("AREAUNIT")
    C.ev.append(_ev(B.path, "HEADER FILE_SCHEMA", f"schema {sch}"))
    for key in ("LENGTHUNIT", "AREAUNIT"):
        if key in u and u[key][2]:
            C.e_ent(u[key][2], f"{key} = {(u[key][0] + ' ' + u[key][1]).strip()}")
    ln = (lu[0] + lu[1]).lower().replace("_", " ") if lu else "not declared"
    an = (au[0] + au[1]).lower().replace("_", " ") if au else "not declared"
    pref = {"MILLI": 1e-3, "CENTI": 1e-2, "DECI": 1e-1, "KILO": 1e3, "": 1.0}
    ls = pref.get(lu[0], 1.0) if lu else 1.0
    as_ = pref.get(au[0], 1.0) ** 2 if au else 1.0
    t = f"The file declares the IFC schema {sch}. The project length unit is {ln} and the area unit is {an}. "
    if au and as_ == 1.0 and ls != 1.0:
        t += (f"So no: coordinates are in {ln}s, but area values typed with the declared area unit are already in {an}s "
              f"and must not be converted just because coordinates use {ln}s. Only areas you compute yourself from {ln} coordinates need scaling "
              f"(multiply by {ls * ls:g}, i.e. divide by {1 / (ls * ls):,.0f}), and text labels such as the area property must be read as written.")
    elif au and as_ != 1.0:
        t += (f"Yes for typed area values: the declared area unit is {an}, so they need converting to square metres (multiply by {as_:g}). "
              f"Text labels such as the area property must still be read as written.")
    else:
        t += (f"No: {'coordinates are already in ' + ln + 's, so' if ls == 1.0 else 'no area unit is declared, so'} no blanket conversion applies; "
              f"areas computed from coordinates use {ln}s squared (scale {ls * ls:g} to square metres), and text labels must be read as written.")
    return C.out(t)


def _a_cats(C, q):
    B = C.B
    c = Counter(str(_category(B, s)) for s in B.spaces)
    C.ev.append(_ev(B.path, "Pset_SpaceCommon.Category on IfcSpace", ", ".join(f"{k}: {v}" for k, v in c.most_common())))
    return C.out(f"The {len(B.spaces)} IfcSpace entities divide across Pset_SpaceCommon.Category as follows: "
                 f"{_join(f'{k} {v}' for k, v in c.most_common())}. These are counts of spaces (rooms and zones), not of apartments; "
                 f"one apartment contains several spaces.")


def _a_generic(C, q):
    B = C.B
    sp = [B.find_space(x) for x in _q_spaces(B, q)]
    if sp:
        s = sp[0]
        g = B.geom(s)
        props = "; ".join(f"{pn} = {v!r}" for (ps, pn), v in list(B.props[s].items())[:8])
        C.e_ent(s, f"footprint {_f2(g['fp'].area)} m², Z {_f2(g['zmin'])}–{_f2(g['zmax'])} m")
        return C.out(f"Space {B.name[s]} ({B.M.args(s)[7]}) on {_storey_of(B, s)} has a modelled footprint of {_m2(g['fp'].area)} "
                     f"and spans Z {_f2(g['zmin'])} to {_f2(g['zmax'])} m. Its recorded properties are: {props}.")
    return None  # no space named in the question is bound: let the base answer stand


def _a_count_spaces(C, q):
    """number of IfcSpace entities in the model, split by the storey that holds them"""
    B = C.B
    if not B.spaces:
        return None
    for s in B.spaces:
        C.e_ent(s, f"IfcSpace {_q(B.name[s])}")
    per = [f"{B.storey_name[st]}: {len(v)}" for st, v in B.storey_spaces.items() if v]
    loose = sum(1 for s in B.spaces if s not in B.space_storey)
    if loose and per:
        per.append(f"not on a storey: {loose}")
    by = f" ({'; '.join(per)})" if per else ""
    return C.out(f"The model holds {len(B.spaces)} IfcSpace entities{by}.")


def _space_area_qtys(B):
    """space -> {quantity name: (value, entity)} for every IfcQuantityArea attached to an IfcSpace."""
    M, out, sp = B.M, defaultdict(dict), set(B.spaces)
    for r in M.by_type.get("IFCRELDEFINESBYPROPERTIES", []):
        a = M.args(r)
        if M.t(a[5]) != "IFCELEMENTQUANTITY":
            continue
        for o in [o for o in a[4] if o in sp]:
            for qq in M.args(a[5])[5]:
                if M.t(qq) == "IFCQUANTITYAREA":
                    v = _val(M.args(qq)[3])
                    if isinstance(v, (int, float)):
                        out[o][str(M.args(qq)[0])] = (float(v), qq)
    return out


def _area_qty_pick(names, q):
    """Choose the area quantity the question means, from name pieces (net/gross, floor) in EN/DE/FR."""
    qf = lib_schema.fold(q)
    gross_q = re.search(r"gross|brutto|brut", qf)
    def score(n):
        f = lib_schema.fold(n)
        sc = 0
        if re.search(r"net|netto", f) and not re.search(r"gross|brutto", f):
            sc += 0 if gross_q else 2
        if re.search(r"gross|brutto|brut", f):
            sc += 2 if gross_q else -2
        if re.search(r"floor|boden|grund|sol|plancher", f):
            sc += 1
        if any(w in f for w in _NON_FLOOR_AREA):
            sc -= 3
        return sc
    best = sorted(names, key=lambda n: (-score(n), n))
    is_area = lambda n: re.search(r"area|flache|flaeche|surface|floor|boden|grund|plancher", lib_schema.fold(n))
    return best[0] if best and score(best[0]) >= 0 and is_area(best[0]) else None  # a quantity not named as an area is never summed as one


def _a_space_area_total(C, q):
    """Sum of space floor areas: typed IfcQuantityArea first, else the numeric part of the model's area label property."""
    B, M = C.B, C.B.M
    qt = _space_area_qtys(B)
    names = Counter(n for d in qt.values() for n in d)
    pick = _area_qty_pick(list(names), q)
    pref = {"MILLI": 1e-3, "CENTI": 1e-2, "DECI": 1e-1, "KILO": 1e3, "": 1.0}
    au = M.units().get("AREAUNIT")
    scale = pref.get(au[0], 1.0) ** 2 if au else 1.0
    vals, src = {}, ""
    if pick:
        for s in B.spaces:
            if pick in qt.get(s, {}):
                v, e = qt[s][pick]
                vals[s] = v * scale
        src = f"the IfcQuantityArea {_q(pick)} attached to each space"
        for s in list(vals)[:4]:
            C.e_ent(qt[s][pick][1], f"{pick} of {_q(B.name[s])} = {_f2(vals[s])} m²")
    else:
        k = _role_key(B, "area")
        if not k:
            return None
        for s in B.spaces:
            v = _area_num(_area_label(B, s))
            if v is not None:
                vals[s] = v
        src = f"the area label {k[0]}.{k[1]} read as a number"
        for s in list(vals)[:4]:
            C.e_prop(s, k[1])
    if not vals:
        return None
    tot = sum(vals.values())
    miss = len(B.spaces) - len(vals)
    C.ev.append(_ev(B.path, f"{len(vals)} IFCSPACE entities", f"area sum {_f2(tot)} m²"))
    return C.out(f"The total floor area of the {len(vals)} spaces is {_f2(tot)} m², summing {src}"
                 + (f"; {miss} of {len(B.spaces)} spaces have no usable area and are left out" if miss else "") + ".")




def answer(question, context, files):
    try:
        res = _answer(question or "", context or "", files)
        if res is None:
            return None  # no operation could bind its data: fall back to the base model
        if not res.get("answer"):
            return None
        return res
    except Exception:
        return None  # unsure: leave it to the base model


# Concept classes for building-model questions (English / German / French pieces).
# A piece of 5+ letters matches any question word that starts with it; shorter pieces match whole words.
_CONCEPT = {
    "money": ("budget", "charge", "cost", "price", "fee", "kosten", "preis", "gebuehr", "cout", "prix", "tarif"),
    "extent": ("bounding", "bbox", "extent", "envelope", "huelle", "emprise"),
    "dwelling": ("apartment", "dwelling", "wohnung", "logement", "appartement"),
    "energy": ("kwh", "energy", "consumption", "energie", "verbrauch", "consommation"),
    "heat": ("heated", "unheated", "beheizt", "unbeheizt", "chauffe"),
    "sheet": ("requirement", "workbook", "spreadsheet", "sheet", "worksheet", "copied", "anforderung", "tabelle", "exigence", "classeur"),
    "datum": ("elevation", "zero", "datum", "hoehenkote", "altitude"),
    "phase": ("phase", "built", "bauphase", "construit"),
    "mismatch": ("mismatch", "abweichung", "ecart"),
    "propname": ("property", "eigenschaft", "propriete"),
    "gap": ("touch", "touching", "separation", "walking", "distance", "adjacent", "abstand", "beruehr", "contigu"),
    "category": ("categor", "kategor"),
    "custom": ("custom", "benutzer", "personnalis"),
    "vertical": ("above", "below", "height", "ueber", "unter", "hauteur", "far"),
    "fix": ("replace", "repair", "correct", "fix", "reparier", "korrigier", "corrig", "remplac"),
    "level": ("storey", "story", "storeys", "stories", "level", "floors", "roof", "geschoss", "stockwerk", "dach", "etage", "toit"),
    "contents": ("children", "empty", "contain", "leer", "enthaelt", "vide"),
    "blocker": ("complete", "repairing", "prevent", "vollstaendig", "verhinder", "empech"),
    "footprint": ("footprint", "grundflaeche", "emprise"),
    "label": ("label", "reported", "stated", "beschrift", "angegeben", "etiquette", "indique"),
    "zspan": ("z", "vertical", "span", "senkrecht"),
    "typed": ("typed", "validator", "quantity", "typisiert", "validier", "quantite"),
    "access": ("security", "zone", "access", "sicherheit", "zugang", "securite", "acces"),
    "room": ("room", "rooms", "space", "spaces", "raum", "raume", "raeume", "zimmer", "espace", "piece", "pieces"),
    "area": ("area", "areas", "flaeche", "surface", "square", "quadratmeter", "nettogrundflaeche"),
    "units": ("schema", "unit", "units", "millimetre", "millimeter", "einheit", "unite"),
}


def _qwords(q):
    return set(lib_schema.tokens(q or "")) | set(re.findall(r"[a-z0-9]+", lib_schema.fold(q or "")))


def _has(words, concept):
    for pc in _CONCEPT[concept]:
        if len(pc) >= 5:
            if any(w.startswith(pc) for w in words):
                return True
        elif pc in words:
            return True
    return False


def _model_terms(B, words):
    """IFC quantity/property names from the model (or the IFC base-quantity schema) that the question names."""
    names = {_norm_name(k[1]) for k in B.pset_names}
    # IFC4 base-quantity names, written spec-qualified (Qto_SpaceBaseQuantities.<Name>)
    names |= {lib_schema.fold(n.split(".")[1]) for n in ("Qto_SpaceBaseQuantities.NetFloorArea", "Qto_SpaceBaseQuantities.GrossFloorArea", "Qto_SpaceBaseQuantities.NetVolume")}
    return {n for n in names if n and n in words}


# Operation families: (name, test on question features F). The first family whose test holds answers.
_FAMILIES = (
    ("charge", lambda F: F.sp and (F.has("money") or F.money)),
    ("bbox", lambda F: F.sp and F.has("extent")),
    ("count_flats", lambda F: F.has("dwelling") and ("count" in F.ops or "lookup" in F.ops) and not F.has("category")),
    ("kwh", lambda F: F.has("energy")),
    ("heated", lambda F: F.has("heat") and not F.has("sheet")),
    ("elev_vs_z", lambda F: F.sp and F.sts and F.has("datum")),
    ("flat_cat", lambda F: F.flat and ("total" in F.ops or "per" in F.ops)),
    ("flat_list", lambda F: F.flat),
    ("phase", lambda F: F.has("phase")),
    ("name_join", lambda F: "join" in F.ops or F.has("mismatch") or (F.has("propname") and "difference" in F.ops)),
    ("touch", lambda F: len(F.sp) >= 2 and (F.has("gap") or "nearest" in F.ops)),
    ("two_cats", lambda F: F.sp and F.has("category") and (F.has("custom") or F.pkey)),
    ("storey_diff", lambda F: len(F.sts) >= 2 and (F.has("vertical") or "difference" in F.ops or "threshold" in F.ops)),
    ("repair", lambda F: F.sp and not F.sts and F.has("fix")),
    ("wb_value", lambda F: F.sp and F.has("sheet") and not F.mterms),
    ("storeys", lambda F: F.has("level") and F.has("contents") and ("count" in F.ops or F.has("contents"))),
    ("storey_total_block", lambda F: F.sts and F.has("blocker")),
    ("storey_total", lambda F: F.sts and ("total" in F.ops or F.has("sheet"))),
    ("fp_vs_label", lambda F: F.sp and F.has("footprint") and F.has("label")),
    ("z", lambda F: F.sp and F.has("zspan")),
    ("storeys", lambda F: F.has("level") and ("count" in F.ops or F.has("contents"))),
    ("area_total", lambda F: not F.sp and not F.sts and not F.flat and "total" in F.ops and F.has("area")
                             and not F.has("typed") and not F.has("sheet") and not F.has("footprint")),
    ("count_spaces", lambda F: "count" in F.ops and F.has("room") and not (F.sp or F.sts or F.flat or F.mterms)
                               and not any(F.has(c) for c in ("area", "dwelling", "category", "heat", "level", "access", "sheet"))),
    ("netfloor", lambda F: F.mterms or F.has("typed")),
    ("security", lambda F: F.sp and F.has("access")),
    ("units", lambda F: F.has("units")),
    ("cats", lambda F: F.has("category")),
    ("fp_vs_label", lambda F: F.sp and F.has("footprint")),
)


class _Feat:
    def __init__(self, B, q):
        self.words = _qwords(q)
        self.ops = set(lib_ops.ops_of(q))
        self.sp = [B.find_space(x) for x in _q_spaces(B, q)]
        self.sts = _q_storeys(B, q)
        self.flat = _q_flat(q)
        self.money = _q_money(q)
        self.pkey = _q_prop_key(B, q)
        self.mterms = _model_terms(B, self.words)

    def has(self, concept):
        return _has(self.words, concept)


def _run(name, C, q, F):
    B = C.B
    if name == "charge":
        return _a_footprint_charge(C, q, F.sp[0])
    if name == "bbox":
        return _a_bbox(C, q, F.sp[0])
    if name == "count_flats":
        return _a_count_flats(C, q)
    if name == "kwh":
        return _a_kwh(C, q)
    if name == "heated":
        return _a_heated(C, q)
    if name == "elev_vs_z":
        return _a_elev_vs_z(C, q, F.sp[0], F.sts[0])
    if name == "flat_cat":
        return _a_flat_cat(C, q, F.flat)
    if name == "flat_list":
        return _a_flat_list(C, q, F.flat)
    if name == "phase":
        return _a_phase(C, q)
    if name == "name_join":
        return _a_name_join(C, q)
    if name == "touch":
        return _a_touch(C, q, F.sp[0], F.sp[1])
    if name == "two_cats":
        return _a_two_cats(C, q, F.sp[0])
    if name == "storey_diff":
        st = sorted(F.sts[:2], key=lambda s: B.elev(s))
        return _a_storey_diff(C, q, st[0], st[1])
    if name == "repair":
        return _a_repair(C, q, F.sp[0])
    if name == "wb_value":
        return _a_wb_value(C, q, F.sp[0])
    if name == "storeys":
        return _a_storeys(C, q)
    if name in ("storey_total_block", "storey_total"):
        return _a_storey_total(C, q, F.sts[0], name == "storey_total_block")
    if name == "fp_vs_label":
        return _a_fp_vs_label(C, q, F.sp[0])
    if name == "z":
        return _a_z(C, q, F.sp[0])
    if name == "netfloor":
        return _a_netfloor(C, q)
    if name == "security":
        return _a_security(C, q, F.sp[0])
    if name == "units":
        return _a_units(C, q)
    if name == "cats":
        return _a_cats(C, q)
    if name == "count_spaces":
        return _a_count_spaces(C, q)
    if name == "area_total":
        return _a_space_area_total(C, q)
    return None


def _answer(question, context, files):
    B, W = _load(files)
    C = Ctx(B, W)
    q = question
    try:
        F = _Feat(B, q)
        for name, test in _FAMILIES:
            if test(F):
                return _run(name, C, q, F)
    except Exception:
        return None
    return _a_generic(C, q)
