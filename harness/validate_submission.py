"""Validate a Submission.md against SampleSubmission.md structure and Test.csv IDs.

Usage: python -I validate_submission.py out/Submission.md [--data DIR]
Exit 0 when valid; otherwise every problem is printed with a 'Fix: <exact change>' line.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EV_RE = re.compile(r"^- ([^|]+?) \| ([^|]+?) \| (.+)$")
ID_RE = re.compile(r"^## (\S+)$")


def expected_ids(data_dir: Path) -> list[str]:
    with open(data_dir / "Test.csv", newline="", encoding="utf-8") as fh:
        return [r["ID"] for r in csv.DictReader(fh)]


def sample_order(data_dir: Path) -> list[str]:
    p = data_dir / "SampleSubmission.md"
    if not p.exists():
        return []
    return [m.group(1) for l in p.read_text(encoding="utf-8").splitlines() if (m := ID_RE.match(l))]


def known_sources(data_dir: Path) -> set[str]:
    p = data_dir / "SourceManifest.csv"
    if not p.exists():
        return set()
    with open(p, newline="", encoding="utf-8") as fh:
        return {r["Source_ID"] for r in csv.DictReader(fh)}


def validate(text: str, ids: list[str], order: list[str] | None = None,
             sources: set[str] | None = None) -> list[str]:
    """Return a list of problems; each ends with 'Fix: ...'. Empty list = valid."""
    errs: list[str] = []
    if text.startswith("﻿"):
        errs.append("File starts with a UTF-8 BOM. Fix: save as UTF-8 without BOM.")
        text = text[1:]
    if "\r" in text:
        errs.append("File has CR (Windows) line endings. Fix: convert line endings to LF (\\n).")
        text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or lines[0] != "# Submission":
        errs.append(f"Line 1 is {lines[0][:40]!r}, not '# Submission'. Fix: make line 1 exactly '# Submission'.")
    if len(lines) > 1 and lines[1] != "":
        errs.append("Line 2 is not blank. Fix: put one empty line after '# Submission'.")
    if not text.endswith("\n") or text.endswith("\n\n"):
        errs.append("File must end with exactly one newline after the last evidence line. "
                    "Fix: strip trailing blank lines and end the file with a single '\\n'.")

    # split into sections at '## ' headings
    heads = [i for i, l in enumerate(lines) if l.startswith("## ")]
    stray = [i + 1 for i, l in enumerate(lines[2:heads[0] if heads else len(lines)], 2) if l.strip()]
    if stray:
        errs.append(f"Text before the first '## ' section at line(s) {stray[:5]}. "
                    "Fix: delete everything between '# Submission' and the first '## <ID>'.")
    seen: dict[str, int] = {}
    got_order = []
    for n, start in enumerate(heads):
        end = heads[n + 1] if n + 1 < len(heads) else len(lines)
        sec = lines[start:end]
        while len(sec) > 1 and sec[-1] == "":
            sec = sec[:-1]
        m = ID_RE.match(sec[0])
        ln = start + 1
        if not m:
            errs.append(f"Line {ln}: heading {sec[0][:60]!r} is not '## <ID>'. Fix: write '## <ID>' with one space and no extra text.")
            continue
        qid = m.group(1)
        got_order.append(qid)
        if qid in seen:
            errs.append(f"Line {ln}: ID {qid} appears again (first at line {seen[qid]}). Fix: delete the duplicate section at line {ln}.")
        else:
            seen[qid] = ln
        if len(sec) < 2 or sec[1] != "":
            errs.append(f"Line {ln + 1} ({qid}): no blank line after the heading. Fix: insert an empty line after '## {qid}'.")
        try:
            ev = sec.index("### Evidence")
        except ValueError:
            errs.append(f"Section {qid} (line {ln}) has no '### Evidence' line. Fix: add a blank line, '### Evidence', then '- SOURCE_ID | locator | claim' lines.")
            continue
        answer = [l for l in sec[2:ev]]
        if not "".join(answer).strip():
            errs.append(f"Section {qid} (line {ln}) has an empty answer. Fix: write the answer text between '## {qid}' and '### Evidence'.")
        if ev >= 1 and sec[ev - 1] != "":
            errs.append(f"Line {start + ev + 1} ({qid}): no blank line before '### Evidence'. Fix: insert an empty line before '### Evidence'.")
        for k, l in enumerate(answer):
            if l.startswith("#"):
                errs.append(f"Line {start + 3 + k} ({qid}): answer line starts with '#'. Fix: remove the leading '#' characters from that answer line.")
        bullets = sec[ev + 1:]
        if not bullets:
            errs.append(f"Section {qid} (line {ln}) has no evidence bullet. Fix: add at least one line '- SOURCE_ID | locator | supported claim' under '### Evidence'.")
        for k, l in enumerate(bullets):
            bl = start + ev + 2 + k
            mm = EV_RE.match(l)
            if not mm:
                errs.append(f"Line {bl} ({qid}): evidence {l[:60]!r} is not '- SOURCE_ID | locator | supported claim'. "
                            "Fix: write exactly three fields separated by ' | ', starting with '- ', no '|' inside fields, no blank lines.")
                continue
            if sources and mm.group(1) not in sources and mm.group(1) != "SOURCE_ID":
                errs.append(f"Line {bl} ({qid}): unknown Source_ID {mm.group(1)!r}. Fix: use a Source_ID from SourceManifest.csv.")

    want = set(ids)
    missing = [i for i in ids if i not in seen]
    extra = [i for i in seen if i not in want]
    if missing:
        errs.append(f"{len(missing)} Test ID(s) missing, e.g. {missing[:3]}. Fix: add a '## <ID>' section for each missing ID (all {len(ids)} required).")
    if extra:
        errs.append(f"{len(extra)} ID(s) not in Test.csv, e.g. {extra[:3]}. Fix: delete the sections for these IDs.")
    if order and not missing and not extra and len(got_order) == len(order) and got_order != order:
        i = next(k for k, (a, b) in enumerate(zip(got_order, order)) if a != b)
        errs.append(f"Section order differs from SampleSubmission.md at position {i + 1} ({got_order[i]} vs {order[i]}). "
                    "Fix: write sections in SampleSubmission.md order.")
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("submission")
    ap.add_argument("--data", default=str(HERE.parent / "data"))
    a = ap.parse_args(argv)
    data = Path(a.data)
    p = Path(a.submission)
    try:
        text = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        print(f"FAIL: not UTF-8 ({e}). Fix: re-save {p.name} as UTF-8.")
        return 1
    errs = validate(text, expected_ids(data), sample_order(data), known_sources(data))
    for e in errs[:50]:
        print("FAIL:", e)
    if len(errs) > 50:
        print(f"... {len(errs) - 50} more problems")
    if errs:
        return 1
    print(f"OK: {p} valid ({len(expected_ids(data))} IDs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
