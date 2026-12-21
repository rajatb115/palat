# SPDX-License-Identifier: MIT
"""Count constraint kinds per VeriEQL benchmark file (WP2 first step)."""
import collections
import json
import sys


def kinds(constraint):
    op = next(iter(constraint))
    if op == 'primary':
        return 'primary(composite)' if len(constraint[op]) > 1 else 'primary'
    return op


for path in sys.argv[1:]:
    pairs = [json.loads(line) for line in open(path)]
    keys = collections.Counter(k for p in pairs for k in p)
    per_pair = collections.Counter()
    total = collections.Counter()
    with_constraints = 0
    problems = set()
    problems_with = set()
    for p in pairs:
        cs = p.get('constraint') or []
        problems.add(p.get('file'))
        if cs:
            with_constraints += 1
            problems_with.add(p.get('file'))
        seen = set()
        for c in cs:
            k = kinds(c)
            total[k] += 1
            seen.add(k)
        for k in seen:
            per_pair[k] += 1
    print(f'== {path}')
    print(f'  pairs={len(pairs)} with_constraints={with_constraints} '
          f'problems={len(problems)} problems_with_constraints={len(problems_with)}')
    print(f'  record keys: {dict(keys)}')
    print('  pairs containing each constraint kind:')
    for k, v in per_pair.most_common():
        print(f'    {k:22s} {v:6d}  ({100 * v / len(pairs):.1f}% of pairs)')
