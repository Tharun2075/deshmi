"""base-v7f5.md = v7 filtered Test submission (v7/out/ft-test-submission.md) where its answer is not
'Not determinable...', else the F5 block. usage: merge_base.py FT.md F5.md OUT.md"""
import re, sys
def P(p):
    x = re.split(r'^## (\S+)[ \t]*$', open(p, encoding='utf-8').read(), flags=re.M)
    return x[0], {x[i]: x[i+1] for i in range(1, len(x), 2)}
h, ft = P(sys.argv[1]); _, f5 = P(sys.argv[2])
out = h
for k, v in ft.items():
    nd = ' '.join(v.partition('### Evidence')[0].split()).startswith('Not determinable')
    out += f"## {k}" + (f5[k] if nd else v)
open(sys.argv[3], 'w', encoding='utf-8').write(out)
