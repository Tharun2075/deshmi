#!/bin/bash
# Final-file gate: official-format validator + no NUL marker + every row has an evidence bullet.
# Usage: tools/check_final.sh FILE   (run from the repo root; contest data in ./data, see README)
F=${1:?file}; PY=${PY:-python3}
"$PY" harness/validate_submission.py "$F" || { echo "Fix: the row named above came from a pack answer with no evidence; rebuild with packs/combine.py (it drops such answers)"; exit 1; }
"$PY" -I - "$F" <<'PY' || exit 1
import re, sys
x = re.split(r'^## (\S+)[ \t]*$', open(sys.argv[1], encoding='utf-8').read(), flags=re.M)
bad = [x[i] for i in range(1, len(x), 2) if '\x00' in x[i+1]]
print(f"rows={len(x)//2} nul_rows={len(bad)} {bad[:5]}")
sys.exit(1 if bad else 0)
PY
echo "CHECK_FINAL OK"
