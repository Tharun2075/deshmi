"""sub-all5.md -> sub-final.md: strip the SRC_<hex12>__ file-id prefix from ANSWER text only
(Evidence lines keep it). In U4 this touched 1 row (2 occurrences).
usage: finalize.py IN.md OUT.md"""
import re, sys
t = open(sys.argv[1], encoding="utf-8").read()
parts = re.split(r'(^## \S+[ \t]*$)', t, flags=re.M)
for i in range(2, len(parts), 2):
    a, sep, ev = parts[i].partition('### Evidence')
    parts[i] = re.sub(r'SRC_[0-9a-f]{12}__', '', a) + sep + ev
open(sys.argv[2], "w", encoding="utf-8").write(''.join(parts))
