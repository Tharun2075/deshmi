"""Run the packs on synthetic cases from tests/gen_synth.py and print counts only (plan GEN-PLAN-1205, T4).

Usage: python tests/run_gen.py DIR [--packs pk_w1a,...] [--json OUT.json] [--timeout 20]

Per family (target pack = the pack whose input format the family copies):
  matched%   target pack's match() is true
  correct%   target pack's answer holds our computed value (numbers within tol, strings as whole words)
  invar%     same extracted answer for en / de / renamed headers (same dataset, op, wording)
  mutation%  answer changes when the mutated copy changes our expected value
  refuse%    target pack answered with a refusal ("not determinable", "cannot", ...); not counted in answ%
  para%      same extracted answer for the 3 reworded questions (same dataset, op, header variant)
  first      pack that answers first in combine.py order (how often it is the target pack)
"""
import argparse, collections, importlib, json, pathlib, re, signal, sys

ENTRY = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENTRY))
NUM = re.compile(r"-?\d[\d,']*\.?\d*(?:[eE][-+]?\d+)?")


class Timeout(Exception):
    pass


def _alarm(*_):
    raise Timeout()


def nums(text):
    out = []
    for m in NUM.findall(text or ""):
        s = m.replace(",", "").replace("'", "")
        try:
            out.append(float(s))
        except ValueError:
            pass
    return out


def is_num(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def correct(ans, expect, fam):
    if not ans:
        return False
    rel = 0.02 if fam == "landcover" else 1e-3
    got = nums(ans)
    for e in expect:
        if is_num(e):
            v = float(e)
            if not any(abs(g - v) <= max(0.006, rel * abs(v)) for g in got):
                return False
        elif not re.search(r"(?<![\w])" + re.escape(e.lower()) + r"(?![\w])", ans.lower()):
            return False
    return True


REFUSE = re.compile(r"not determinable|cannot be determined|not available in the provided|no answer", re.I)


def refused(ans):
    return bool(ans) and bool(REFUSE.search(ans))


def key_answer(ans):
    """Normalised form used for invariance and mutation: the numbers, else the lowered text."""
    if not ans or refused(ans):
        return None
    n = nums(ans)
    return tuple(round(x, 4) for x in n) if n else ans.strip().lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--packs", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--timeout", type=int, default=20)
    ap.add_argument("--families", default=None)
    a = ap.parse_args()
    root = pathlib.Path(a.dir).resolve()
    cases = json.loads((root / "cases.json").read_text())
    if a.families:
        cases = [c for c in cases if c["family"] in a.families.split(",")]
    names = a.packs.split(",") if a.packs else sorted(p.stem for p in (ENTRY / "packs").glob("pk_w*.py"))
    packs = {}
    for n in names:
        try:
            packs[n] = importlib.import_module(f"packs.{n}")
        except Exception as e:
            print(f"IMPORT-FAIL {n}: {type(e).__name__}")
    signal.signal(signal.SIGALRM, _alarm)
    mcache = {}

    def match(n, files):
        k = (n, tuple(map(str, files)))
        if k not in mcache:
            signal.alarm(a.timeout)
            try:
                mcache[k] = bool(packs[n].match(files))
            except Exception:
                mcache[k] = False
            finally:
                signal.alarm(0)
        return mcache[k]

    def answer(n, c, files):
        signal.alarm(a.timeout)
        try:
            r = packs[n].answer(c["question"], "", files)
            return (r or {}).get("answer") or "", None
        except Timeout:
            return "", "timeout"
        except Exception as e:
            return "", type(e).__name__
        finally:
            signal.alarm(0)

    res = []
    for c in cases:
        files = [root / f for f in c["files"]]
        tgt = c["pack"]
        row = {**{k: c[k] for k in ("family", "pack", "ds", "variant", "op", "op_i", "para", "mut_changes")},
               "matched": False, "ans": "", "err": None, "first": None, "first_ans": "", "matchers": []}
        row["matchers"] = [n for n in packs if match(n, files)]
        if tgt in packs and tgt in row["matchers"]:
            row["matched"] = True
            row["ans"], row["err"] = answer(tgt, c, files)
        for n in row["matchers"]:
            ans, _ = (row["ans"], row["err"]) if n == tgt else answer(n, c, files)
            if ans:
                row["first"], row["first_ans"] = n, ans
                break
        row["ok"] = correct(row["ans"], c["expect"], c["family"])
        row["first_ok"] = correct(row["first_ans"], c["expect"], c["family"])
        res.append(row)

    # aggregate
    by = collections.defaultdict(list)
    for r in res:
        by[r["family"]].append(r)
    print(f"{'family':12} {'pack':7} {'cases':>5} {'match%':>6} {'answ%':>6} {'corr%':>6} {'invar%':>6} "
          f"{'mut%':>5} {'refuse%':>7} {'para%':>6} {'first=tgt%':>10} {'firstcorr%':>10} errs  other-matchers")
    summary = {}
    for fam, rows in by.items():
        base = [r for r in rows if r["variant"] != "mut"]
        pct = lambda xs, f: 100.0 * sum(1 for x in xs if f(x)) / len(xs) if xs else 0.0
        grp = collections.defaultdict(dict)
        for r in base:
            grp[(r["ds"], r["op_i"], r["para"])][r["variant"]] = key_answer(r["ans"])
        inv = [g for g in grp.values() if len(g) == 3]
        pg = collections.defaultdict(list)
        for r in base:
            pg[(r["ds"], r["op_i"], r["variant"])].append(key_answer(r["ans"]))
        pgs = [g for g in pg.values() if len(g) == 3]
        para_ok = sum(1 for g in pgs if None not in g and len(set(g)) == 1)
        inv_ok = sum(1 for g in inv if None not in g.values() and len(set(g.values())) == 1)
        en = {(r["ds"], r["op_i"], r["para"]): key_answer(r["ans"]) for r in base if r["variant"] == "en"}
        muts = [r for r in rows if r["variant"] == "mut" and r["mut_changes"]]
        mut_ok = sum(1 for r in muts if key_answer(r["ans"]) is not None
                     and key_answer(r["ans"]) != en.get((r["ds"], r["op_i"], r["para"])))
        errs = collections.Counter(r["err"] for r in rows if r["err"])
        others = collections.Counter(m for r in rows for m in r["matchers"] if m != r["pack"])
        s = {"cases": len(rows), "match": pct(base, lambda r: r["matched"]), "answered": pct(base, lambda r: r["ans"] and not refused(r["ans"])),
             "refused": pct(base, lambda r: refused(r["ans"])),
             "paraphrase": 100.0 * para_ok / len(pgs) if pgs else 0.0,
             "correct": pct(base, lambda r: r["ok"]), "invariant": 100.0 * inv_ok / len(inv) if inv else 0.0,
             "mutation": 100.0 * mut_ok / len(muts) if muts else 0.0, "mut_n": len(muts),
             "first_is_target": pct(base, lambda r: r["pack"] is not None and r["first"] == r["pack"]),
             "first_correct": pct(base, lambda r: r["first_ok"]), "errs": dict(errs), "other": dict(others),
             "correct_by_variant": {v: pct([r for r in base if r["variant"] == v], lambda r: r["ok"])
                                    for v in ("en", "de", "renamed")}}
        summary[fam] = s
        print(f"{fam:12} {(rows[0]['pack'] or 'none').replace('pk_', ''):7} {len(rows):5d} {s['match']:6.1f} {s['answered']:6.1f} "
              f"{s['correct']:6.1f} {s['invariant']:6.1f} {s['mutation']:5.1f} {s['refused']:7.1f} {s['paraphrase']:6.1f} {s['first_is_target']:10.1f} "
              f"{s['first_correct']:10.1f} {sum(errs.values()):4d}  {','.join(k[3:] for k in others) or '-'}")
    print("correct% by header variant (en/de/renamed):")
    for fam, s in summary.items():
        cv = s["correct_by_variant"]
        print(f"  {fam:12} {cv['en']:5.1f} {cv['de']:5.1f} {cv['renamed']:5.1f}")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps({"summary": summary, "rows": res}, indent=0))


if __name__ == "__main__":
    main()
