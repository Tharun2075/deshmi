"""Shared header binding: find which column holds a concept, in any language, from header word-pieces.

CONCEPTS hold only short multilingual word-pieces (English / German / French stems), never a full
column name of any one source. bind() scores every header found at run time by the pieces it
contains, optionally checks the column values fit the concept's kind, and returns a header only
when it wins by a clear margin; otherwise None (the caller then states the field is absent).
"""
import re
import unicodedata

# concept -> slots; a slot is a tuple of synonymous pieces, and a header must hit every slot
# (e.g. a planting year needs a "plant" piece AND a "year" piece).
CONCEPTS = {
    "tree": (("tree", "baum", "arbre"),),
    "year": (("year", "jahr", "annee", "yr"),),
    "plant": (("plant", "pflanz", "planta"),),
    "plant_year": (("plant", "pflanz", "planta"), ("year", "jahr", "annee", "yr")),
    "age": (("age", "alter"),),
    "height": (("height", "hoehe", "hohe", "hauteur", "hght"),),
    "crown": (("crown", "krone", "kron", "canopy", "couronne", "houppier"),),
    "trunk": (("trunk", "stamm", "tronc"),),
    "circumference": (("circumf", "umf", "girth", "circonf"),),
    "diameter": (("diam", "durch", "dbh"),),
    "genus": (("genus", "gatt", "genre"),),
    "species": (("species", "spec", "art", "espece"),),
    "street": (("street", "str", "road", "rue", "weg", "avenue"),),
    "district": (("district", "bezirk", "quartier", "arrond", "borough", "ward"),),
    "count": (("count", "cnt", "anzahl", "nombre", "total", "num"),),
    "date": (("date", "datum", "day", "tag", "jour"),),
    "hour": (("hour", "stunde", "heure", "hr"),),
    "month": (("month", "monat", "mois", "mon"),),
    "temperature": (("temp", "temperatur"),),
    "humidity": (("humid", "feucht", "hum"),),
    "wind": (("wind", "vent"),),
    "holiday": (("holiday", "feiertag", "ferie"),),
    "weekday": (("weekday", "wochentag", "dow", "semaine"),),
    "weather": (("weather", "wetter", "meteo"),),
    "season": (("season", "jahreszeit", "saison"),),
    "id": (("id", "nr", "nummer", "number", "code", "ident"),),
    "name": (("name", "nom", "bezeichn", "label"),),
    "area": (("area", "flaeche", "surface", "sqm", "m2"),),
    "energy": (("energy", "energie", "kwh", "mwh"),),
    "power": (("power", "kw", "kva", "leistung", "puissance"),),
    "cost": (("cost", "kosten", "cout", "price", "preis", "prix", "tariff", "tarif"),),
    "lat": (("lat", "breite"),),
    "lon": (("lon", "lng", "laenge"),),
    "population": (("pop", "einwohner", "habitant", "resident"),),
}

# what the values of a concept look like (used only when values are given to bind)
KIND = {
    "year": "year", "plant_year": "year", "age": "num", "height": "num", "crown": "num", "trunk": "num",
    "circumference": "num", "diameter": "num", "count": "num", "date": "date", "hour": "num",
    "month": "num", "temperature": "num", "humidity": "num", "wind": "num", "area": "num",
    "energy": "num", "power": "num", "cost": "num", "lat": "num", "lon": "num", "population": "num",
    "genus": "text", "species": "text", "street": "text", "district": "text", "name": "text",
}

MARGIN = 0.15
_STOP = {"the", "and", "for", "with", "from", "that", "this", "which", "what", "how", "many", "much",
         "are", "was", "were", "is", "of", "in", "on", "at", "to", "by", "per", "der", "die", "das",
         "und", "les", "des", "une", "est", "all", "any", "each", "does", "did", "has", "have"}


def fold(s):
    """lower-case, umlauts to ae/oe/ue, accents stripped, ß -> ss"""
    s = str(s).replace("ß", "ss")
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "ae"), ("Ö", "oe"), ("Ü", "ue")):
        s = s.replace(a, b)
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def tokens(header):
    """split a header into folded tokens: snake_case, camelCase, spaces, digits"""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(header))
    return [t for t in re.split(r"[^a-z0-9]+", fold(s)) if t]


_PIECES = None


def _vocab():
    global _PIECES
    if _PIECES is None:
        _PIECES = sorted({fold(p) for slots in CONCEPTS.values() for sl in slots for p in sl if len(p) >= 3},
                         key=len, reverse=True)
    return _PIECES


def split_compound(tok):
    """a compound word cut into concept pieces ("baumhoehe" -> baum, hoehe), else [tok].
    The cut must explain the whole word: pieces of >= 3 letters, one German linking letter (s/n/e)
    allowed between pieces, and a short ending (<= 2 letters) kept on the last piece."""
    if len(tok) < 6:
        return [tok]
    vocab = _vocab()
    memo = {}

    def go(i):
        if i == len(tok):
            return []
        if i in memo:
            return memo[i]
        best = None
        for p in vocab:
            if not tok.startswith(p, i):
                continue
            j = i + len(p)
            for k in range(0, 3):  # short ending glued to the last piece
                if j + k == len(tok):
                    best = [tok[i:j + k]]
                    break
            if best:
                break
            rest = go(j)
            if rest is None and j < len(tok) and tok[j] in "sne":
                rest = go(j + 1)
            if rest:
                best = [p] + rest
                break
        memo[i] = best
        return best

    out = go(0)
    return out if out and len(out) >= 2 else [tok]


def _piece_score(piece, toks, joined):
    if piece in toks:
        return 1.0
    if any(t.startswith(piece) for t in toks):
        return 0.9
    if len(piece) >= 4 and piece in joined:  # piece inside a compound word (German style)
        return 0.7
    return 0.0


def _name_score(header, concept):
    slots = CONCEPTS.get(concept)
    if not slots:
        raise KeyError(f"unknown concept {concept!r}; add its word-pieces to CONCEPTS")
    toks = [p for t in tokens(header) for p in split_compound(t)]
    joined = "".join(toks)
    got = []
    for slot in slots:
        best = max(_piece_score(p, toks, joined) for p in slot)
        if best == 0:
            return 0.0
        got.append(best)
    # header words not explained by any slot dilute the score a little
    extra = max(0, len(toks) - len(slots))
    return sum(got) / len(got) - 0.05 * extra


def _fits(v, kind):
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "null", "-"):
        return None
    num = re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?", s)
    if kind == "year":
        return bool(num) and 1000 <= float(s.replace(",", ".")) <= 2200
    if kind == "num":
        return bool(num)
    if kind == "date":
        return bool(re.match(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./]\d{1,2}[./]\d{2,4}", s))
    if kind == "text":
        return not num
    return True


def coverage(vals, concept):
    """share of non-empty values that look like the concept's kind (1.0 when kind unknown)"""
    kind = KIND.get(concept)
    if not kind:
        return 1.0
    seen = [f for f in (_fits(v, kind) for v in list(vals)[:500]) if f is not None]
    return sum(seen) / len(seen) if seen else 0.0


def scores(headers, concept, values=None):
    """[(score, header)] best first; values = {header: sample values} adds a value-fit check"""
    out = []
    for h in headers:
        s = _name_score(h, concept)
        if s <= 0:
            continue
        if values is not None and h in values:
            c = coverage(values[h], concept)
            if c < 0.5:
                continue
            s += 0.3 * c
        out.append((s, h))
    return sorted(out, key=lambda t: -t[0])


def bind(headers, concept, values=None, margin=MARGIN):
    """header that holds `concept`, or None when nothing fits or two headers fit about equally"""
    sc = scores(headers, concept, values)
    if not sc:
        return None
    if len(sc) > 1 and sc[0][0] - sc[1][0] < margin:
        return None
    return sc[0][1]


def bind_all(headers, concepts, values=None, margin=MARGIN):
    """{concept: header|None}; one header serves at most one concept (strongest claim wins)"""
    claims = []
    for c in concepts:
        sc = scores(headers, c, values)
        if sc and (len(sc) == 1 or sc[0][0] - sc[1][0] >= margin):
            claims.append((sc[0][0], c, sc[0][1]))
    out, used = {c: None for c in concepts}, set()
    for s, c, h in sorted(claims, key=lambda t: -t[0]):
        if h not in used:
            out[c], used = h, used | {h}
    return out


def header_terms(q, headers):
    """headers (as given) whose tokens match a content word of the question, in question order"""
    words = [w for w in re.findall(r"[a-z0-9]+", fold(q)) if len(w) >= 3 and w not in _STOP]
    toks = {h: tokens(h) for h in headers}
    out = []
    for w in words:
        for h, ts in toks.items():
            if h in out:
                continue
            if any(t == w or (len(t) >= 4 and (w.startswith(t) or t.startswith(w))) for t in ts):
                out.append(h)
    return out
