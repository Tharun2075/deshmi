"""Shared time helpers: durations in words or digits, hours in a year from the calendar, the time
grain a question asks for, and public holidays by rule (fixed date, nth weekday, Easter offset).

Nothing here is tied to one source: number words and unit words are general vocabulary in
English / German / French, and every date is computed for the year asked.
"""
import calendar
import datetime as dt
import re

from dateutil.easter import easter

NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fortyfive": 45, "sixty": 60, "ninety": 90, "half": 0.5,
    "quarter": 0.25, "ein": 1, "eine": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4,
    "fuenf": 5, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
}
# unit word stem -> minutes
UNIT_MIN = {
    "s": 1 / 60, "sec": 1 / 60, "second": 1 / 60, "sekunde": 1 / 60, "seconde": 1 / 60,
    "min": 1, "mins": 1, "minute": 1, "minuten": 1,
    "h": 60, "hr": 60, "hrs": 60, "hour": 60, "std": 60, "stunde": 60, "stunden": 60, "heure": 60,
    "d": 24 * 60, "day": 24 * 60, "tag": 24 * 60, "tage": 24 * 60, "jour": 24 * 60,
    "week": 7 * 24 * 60, "woche": 7 * 24 * 60, "semaine": 7 * 24 * 60,
}
_UNIT_RX = r"(?:seconds?|secs?|sekunden?|secondes?|minutes?|minuten|mins?|hours?|hrs?|h|std|stunden?|heures?|days?|tage?|jours?|weeks?|wochen?|semaines?|d|s)"
_NUM_RX = r"(?:\d+(?:[.,]\d+)?|" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r")"
_DUR = re.compile(r"(?<![\w.])(" + _NUM_RX + r")(?:\s+and\s+a\s+half)?[\s-]*(?:an?\s+)?(" + _UNIT_RX + r")\b", re.I)


def _unit_minutes(u):
    u = u.lower()
    if u in UNIT_MIN:
        return UNIT_MIN[u]
    for stem in sorted(UNIT_MIN, key=len, reverse=True):
        if len(stem) > 2 and u.startswith(stem):
            return UNIT_MIN[stem]
    return None


def _num(tok):
    t = tok.lower().replace(",", ".")
    return float(t) if re.fullmatch(r"\d+(?:\.\d+)?", t) else NUM_WORDS.get(t)


def parse_duration(text):
    """minutes in the first duration of `text` ("2 h 30 min" sums adjacent parts); None if none"""
    total, end = None, None
    for m in _DUR.finditer(str(text)):
        if end is not None and str(text)[end:m.start()].strip(" ,and") != "":
            break
        n, u = _num(m.group(1)), _unit_minutes(m.group(2))
        if n is None or u is None:
            continue
        if re.search(r"and\s+a\s+half", m.group(0), re.I):
            n += 0.5
        total, end = (total or 0) + n * u, m.end()
    if total is None:
        return None
    return int(total) if float(total).is_integer() else total


def hours_in_year(y):
    """hours in calendar year y, counted from the calendar (leap years included)"""
    return (dt.date(int(y) + 1, 1, 1) - dt.date(int(y), 1, 1)).days * 24


def days_in_month(y, m):
    return calendar.monthrange(int(y), int(m))[1]


_GRAIN = [
    ("financial_year", r"\bfinancial[\s-]+year|\bfiscal\b|\bFY\s?\d|\bFY\b|gesch(?:ae|ä)ftsjahr|\bexercice\b"),
    ("day", r"\b(?:per|each|every|by|a)\s+(?:day|tag|jour)\b|\bdaily\b|\bt(?:ae|ä)glich|\bjournali"),
    ("month", r"\b(?:per|each|every|by|a)\s+(?:month|monat|mois)\b|\bmonthly\b|\bmonatlich|\bmensuel"),
    ("calendar_year", r"\b(?:per|each|every|by|a)\s+(?:year|jahr|an)\b|\bcalendar[\s-]+year|\bkalenderjahr|\bannual|\byearly\b|\bj(?:ae|ä)hrlich|\bannuel"),
    ("month", r"\bmonths?\b|\bmonat|\bmois\b|\b(?:" + "|".join(m for m in calendar.month_name if m) + r")\b"),
    ("day", r"\bdays?\b|\bdates?\b|\btag\b|\bjour\b"),
    ("calendar_year", r"\byears?\b|\bjahr|\b(?:19|20)\d\d\b"),
]


def time_grain(text):
    """calendar_year | financial_year | month | day | None, explicit 'per X' wording first"""
    for name, rx in _GRAIN:
        if re.search(rx, str(text), re.I):
            return name
    return None


def _nth(year, month, weekday, n):
    """n-th weekday (Mon=0) of month; n=-1 = last"""
    days = [d for d in range(1, days_in_month(year, month) + 1) if dt.date(year, month, d).weekday() == weekday]
    return dt.date(year, month, days[n if n < 0 else n - 1])


# ordered: specific names (eve, monday, second day) before the general name they contain
HOLIDAYS = [
    (r"new\s*year'?s?\s*eve|silvester|sylvestre", ("fixed", 12, 31)),
    (r"new\s*year|neujahr|nouvel\s*an|jour\s*de\s*l'?an", ("fixed", 1, 1)),
    (r"epiphan|dreik(?:oe|ö)nig|three\s*kings", ("fixed", 1, 6)),
    (r"valentin", ("fixed", 2, 14)),
    (r"good\s*friday|karfreitag|vendredi\s*saint", ("easter", -2)),
    (r"easter\s*monday|ostermontag|lundi\s*de\s*p(?:a|â)ques", ("easter", 1)),
    (r"easter|ostern|ostersonntag|p(?:a|â)ques", ("easter", 0)),
    (r"ascension|himmelfahrt", ("easter", 39)),
    (r"whit\s*monday|pfingstmontag|lundi\s*de\s*pentec", ("easter", 50)),
    (r"pentecost|whitsun|whit\s*sunday|pfingst|pentec", ("easter", 49)),
    (r"corpus\s*christi|fronleichnam|f(?:e|ê)te[\s-]*dieu", ("easter", 60)),
    (r"labor\s*day", ("nth", 9, 0, 1)),
    (r"labour\s*day|may\s*day|tag\s*der\s*arbeit|f(?:e|ê)te\s*du\s*travail|1st\s*of\s*may|may\s*1st", ("fixed", 5, 1)),
    (r"martin\s*luther\s*king|\bmlk\b", ("nth", 1, 0, 3)),
    (r"president'?s?\s*day|washington'?s?\s*birthday", ("nth", 2, 0, 3)),
    (r"memorial\s*day", ("nth", 5, 0, -1)),
    (r"mother'?s?\s*day|muttertag", ("nth", 5, 6, 2)),
    (r"father'?s?\s*day", ("nth", 6, 6, 3)),
    (r"juneteenth", ("fixed", 6, 19)),
    (r"indep\w*\s*day|fourth\s*of\s*july|4th\s*of\s*july|july\s*4(?:th)?\b", ("fixed", 7, 4)),
    (r"bastille|f(?:e|ê)te\s*nationale", ("fixed", 7, 14)),
    (r"assumption|mari(?:ae|ä)\s*himmelfahrt|assomption", ("fixed", 8, 15)),
    (r"columbus\s*day|indigenous\s*peoples", ("nth", 10, 0, 2)),
    (r"deutschen\s*einheit|german\s*unity", ("fixed", 10, 3)),
    (r"hallowe'?en", ("fixed", 10, 31)),
    (r"all\s*saints|allerheiligen|toussaint", ("fixed", 11, 1)),
    (r"veteran|armistice|remembrance\s*day", ("fixed", 11, 11)),
    (r"thanksgiving", ("nth", 11, 3, 4)),
    (r"boxing\s*day|st\.?\s*stephen|stephanstag|zweite[rn]?\s*weihnacht", ("fixed", 12, 26)),
    (r"(?:x-?mas|christ\w*)\s*eve|heilig(?:er)?\s*abend|r(?:e|é)veillon", ("fixed", 12, 24)),
    (r"\bx-?mas\b|weihnacht|\bno(?:e|ë)l\b|nativit|christ(?!i\b)\w*", ("fixed", 12, 25)),
]


def holiday(name, year):
    """date of the holiday called `name` in `year` from the rule table; None if no rule matches"""
    y = int(year)
    for rx, rule in HOLIDAYS:
        if re.search(rx, str(name), re.I):
            kind = rule[0]
            if kind == "fixed":
                return dt.date(y, rule[1], rule[2])
            if kind == "easter":
                return easter(y) + dt.timedelta(days=rule[1])
            return _nth(y, rule[1], rule[2], rule[3])
    return None
