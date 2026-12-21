# SPDX-License-Identifier: MIT
"""Summarize run_strengthen_benchmark.py output.

Usage: python scripts/summarize_strengthen.py results/X_strengthen.jsonl
"""
import collections
import json
import statistics
import sys


def main(path):
    rows = [json.loads(line) for line in open(path)]
    print(f'# {path}: {len(rows)} pairs')
    st = collections.Counter(r['status'] for r in rows)
    for k, v in st.most_common():
        print(f'  {k:24s} {v:6d}')
    ok = [r for r in rows if r['status'] == 'strengthened']
    if ok:
        n_ans = [len(r['answers']) for r in ok]
        sizes = collections.Counter(len(a['add']) for r in ok for a in r['answers'])
        best = collections.Counter(len(r['alg2']['add']) for r in ok)
        kinds = collections.Counter(k for r in ok for a in r['answers'] for k in set(a['kinds']))
        combos = collections.Counter('+'.join(sorted(set(a['kinds']))) for r in ok for a in r['answers'])
        first = collections.Counter('+'.join(sorted(set(r['answers'][0]['kinds']))) for r in ok)
        print(f'  strengthened pairs: {len(ok)}; answers per pair: median {statistics.median(n_ans)}, '
              f'max {max(n_ans)}; hit limit: {sum(r["stop"] == "limit" for r in ok)}')
        print(f'  answer sizes: {dict(sorted(sizes.items()))}; Algorithm 2 answer sizes: {dict(sorted(best.items()))}')
        print(f'  answers containing kind: {dict(kinds.most_common())}')
        print(f'  kind combinations (all answers): {dict(combos.most_common(10))}')
        print(f'  kind combinations (cheapest answer): {dict(first.most_common(10))}')
        print(f'  pool size: median {statistics.median(r["n_pool"] for r in ok)}; kill sets: median '
              f'{statistics.median(r["kill_sets"] for r in ok)}; blocked (inadmissible): total '
              f'{sum(r["blocked"] for r in ok)}')
    t = [r['total_s'] for r in rows if 'total_s' in r]
    if t:
        print(f'  time per pair (s): median {statistics.median(t):.2f}, max {max(t):.1f}')


if __name__ == '__main__':
    main(sys.argv[1])
