"""Assemble a submission: source packs where they match, F5 rows elsewhere."""
import argparse, csv, importlib, json, pathlib, re, sys, time, traceback

ENTRY = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENTRY))
BASE = ENTRY / "out/F5/submission-F5.md"


def load_blocks(path):
    blocks, cur = {}, None
    for line in path.read_text().splitlines():
        m = re.match(r"^## (\S+)$", line)
        if m:
            cur = m.group(1); blocks[cur] = []
        elif cur:
            blocks[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in blocks.items()}


def _usable(res):
    """a pack answer ships only with at least one evidence line and no unbound-column marker (NUL) anywhere"""
    ev = [e for e in res.get("evidence") or [] if str(e).strip()]
    return bool(ev) and "\0" not in res["answer"] and not any("\0" in str(e) for e in ev)


def render(rid, res):
    ev = "\n".join(f"- {e}" for e in res.get("evidence") or [])
    return f"## {rid}\n\n{res['answer'].strip()}\n\n### Evidence\n{ev}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", default=str(BASE))
    ap.add_argument("--trace", default=None)
    a = ap.parse_args()
    packs = [importlib.import_module(f"packs.{p.strip()}") for p in a.packs.split(",") if p.strip()]
    base = load_blocks(pathlib.Path(a.base))
    man = {r["Source_ID"]: ENTRY / "data" / r["File"] for r in csv.DictReader(open(ENTRY / "data/SourceManifest.csv"))}
    rows = list(csv.DictReader(open(ENTRY / "data/Test.csv")))
    stats = {p.__name__: [0, 0, 0] for p in packs}
    out, trace = ["# Submission", ""], []
    for r in rows:
        files = [man[s] for s in json.loads(r["Source_IDs"])]
        res, who = None, None
        for p in packs:
            try:
                if not p.match(files):
                    continue
            except Exception:
                continue
            st = stats[p.__name__]; st[0] += 1; t = time.time()
            try:
                res = p.answer(r["Question"], r["Context"], files)
            except Exception:
                st[2] += 1; trace.append({"id": r["ID"], "pack": p.__name__, "err": traceback.format_exc()[-800:]})
                res = None
            if res and res.get("answer") and not _usable(res):
                res = None  # unbound column leaked into the text, or no evidence line: let the next pack or the base answer
            if res and res.get("answer"):
                st[1] += 1; who = p.__name__
                trace.append({"id": r["ID"], "pack": who, "s": round(time.time() - t, 2)})
                break
        out.append(render(r["ID"], res) if who else f"## {r['ID']}\n\n{base[r['ID']]}\n")
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.out).write_text("\n".join(out))
    if a.trace:
        pathlib.Path(a.trace).write_text("\n".join(json.dumps(t) for t in trace))
    for k, (cov, ans, err) in stats.items():
        print(f"{k}: matched={cov} answered={ans} crashed={err}")
    print(f"rows={len(rows)} from_packs={sum(s[1] for s in stats.values())} out={a.out}")


if __name__ == "__main__":
    main()
