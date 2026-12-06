"""Shared operation picker and evidence line builder.

OPS maps an operation name to the plain operation words that ask for it (count, total, share,
nearest, first/last, per X, change, mean, max/min, threshold, within, join, difference, lookup).
op_of() returns the first operation in OPS order whose words appear, so the more specific
operations are listed first; ops_of() returns all of them (a pack combines e.g. count + threshold).
No domain or source words live here.
"""
import pathlib
import re

OPS = {
    "nearest": r"\bnearest\b|\bclosest\b|\bshortest\s+distance\b|\bproximity\b|\bn(?:ae|ä)chste|\ble\s+plus\s+proche",
    "within": r"\bwithin\b|\binside\b|\bcontained\s+in\b|\bintersect\w*|\binnerhalb\b|\bdans\s+un\s+rayon",
    "share": r"\bshare\b|\bpercent(?:age)?\b|\bproportion\b|\bfraction\b|\bratio\b|%|\banteil\b|\bpourcentage\b",
    "change": r"\bchange[ds]?\b|\bincrease[ds]?\b|\bdecrease[ds]?\b|\bgrowth\b|\bgr[eo]w\b|\bdecline[ds]?\b|\brise\b|\brose\b|\bfell\b|\bdrop(?:ped)?\b|\bver(?:ae|ä)nderung|\bevolution\b",
    "difference": r"\bdifference\b|\bdiffer\w*\b|\bnot\s+in\b|\bbut\s+not\b|\bmissing\s+from\b|\babsent\s+from\b|\bunterschied|\b(?:é|e)cart\b",
    "join": r"\bjoin\w*\b|\bmatch(?:ed|ing)?\s+(?:to|with)\b|\blink(?:ed)?\s+to\b|\bmerge[ds]?\b|\bcross[\s-]*referenc\w*|\bverkn(?:ue|ü)pf",
    "first": r"\bfirst\b|\bearliest\b|\boldest\b|\bersten?\b|\bpremier\b",
    "last": r"\blast\b|\blatest\b|\bmost\s+recent\b|\bnewest\b|\bletzten?\b|\bdernier\b",
    "max": r"\bmaximum\b|\bmax\b|\bhighest\b|\blargest\b|\bbiggest\b|\bgreatest\b|\bpeak\b|\bmost\b|\btop\b|\bh(?:oe|ö)chste|\bgr(?:oe|ö)(?:ss|ß)te|\bplus\s+(?:grand|élevé|eleve)",
    "min": r"\bminimum\b|\bmin\b|\blowest\b|\bsmallest\b|\bleast\b|\bfewest\b|\bniedrigste|\bkleinste|\bplus\s+petit|\bplus\s+bas",
    "mean": r"\bmean\b|\baverage\b|\bavg\b|\bdurchschnitt\w*|\bmittelwert\b|\bmoyenne?\b",
    "per": r"\bper\s+\w+|\bfor\s+each\s+\w+|\bje\s+\w+|\bpar\s+\w+",
    "total": r"\btotal\b|\bsum\b|\boverall\b|\bcombined\b|\baltogether\b|\baggregate\b|\bsumme\b|\binsgesamt\b|\bgesamt\w*",
    "count": r"\bhow\s+many\b|\bnumber\s+of\b|\bcount\b|\bhow\s+often\b|\bwie\s+viele\b|\banzahl\b|\bcombien\b|\bnombre\s+de\b",
    "threshold": r"\babove\b|\bbelow\b|\bexceed\w*\b|\bat\s+least\b|\bat\s+most\b|\bmore\s+than\b|\bless\s+than\b|\bgreater\s+than\b|\bfewer\s+than\b|\bover\b|\bunder\b|>=?|<=?|\b(?:ue|ü)ber\b|\bunter\b",
    "lookup": r".",
}
_RX = {k: re.compile(v, re.I) for k, v in OPS.items()}


def ops_of(q):
    """every operation whose words appear in q, in OPS order ('lookup' always last)"""
    return [k for k, rx in _RX.items() if rx.search(str(q))]


def op_of(q):
    """the primary operation asked by q; 'lookup' when no operation word is present"""
    return ops_of(q)[0] if str(q).strip() else "lookup"


def lineage_ev(src, loc, what):
    """'<source id> | <file name>, <loc> | <what>' from a staged source path '<id>__<name>'"""
    name = pathlib.Path(str(src)).name
    sid, _, fname = name.partition("__")
    if not fname:
        sid, fname = pathlib.Path(name).stem, name
    return f"{sid} | {fname}, {loc} | {what}"
