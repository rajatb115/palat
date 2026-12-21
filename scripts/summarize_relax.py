# SPDX-License-Identifier: MIT
"""Summarize run_relax_benchmark.py output: status per bound, relabeling against VeriEQL,
minimal-relaxation statistics, witness validation, timing.

Usage: python scripts/summarize_relax.py results/X_relax.jsonl
"""
import collections
import json
import statistics
import sys


def main(path):
    rows = [json.loads(line) for line in open(path)]
    bounds = sorted({r['bound'] for r in rows})
    print(f'# {path}: {len(rows)} (pair, bound) results, bounds {bounds}\n')
    for b in bounds:
        rs = [r for r in rows if r['bound'] == b]
        st = collections.Counter(r['status'] for r in rs)
        print(f'## bound {b}  ({len(rs)} pairs)')
        for k, v in st.most_common():
            print(f'  {k:24s} {v:6d}')
        # relabeling vs VeriEQL
        cross = collections.Counter((r.get('verieql'), r['status']) for r in rs)
        print('  VeriEQL label x our status:', dict(sorted(cross.items(), key=str)))
        neq = [r for r in rs if r['status'] == 'neq_under_sigma']
        print('  neq_under_sigma validation:', dict(collections.Counter(r.get('validation') for r in neq)))
        rel = [r for r in rs if r['status'] == 'relaxed']
        if rel:
            n_mcs = [len(r['mcs']) for r in rel]
            sizes = [len(m['removed']) for r in rel for m in r['mcs']]
            min_sizes = [len(r['minimum']) for r in rel]
            kinds = collections.Counter(k for r in rel for m in r['mcs'] for k in set(m['kinds']))
            only = collections.Counter('+'.join(sorted(set(m['kinds']))) for r in rel for m in r['mcs'])
            val = collections.Counter(m['validation'] for r in rel for m in r['mcs'])
            print(f'  relaxed pairs: {len(rel)}; minimal relaxations per pair: median '
                  f'{statistics.median(n_mcs)}, max {max(n_mcs)}; incomplete (hit limit): '
                  f'{sum(not r["mcs_complete"] for r in rel)}')
            print(f'  size of minimal relaxations: {dict(sorted(collections.Counter(sizes).items()))}; '
                  f'minimum size: {dict(sorted(collections.Counter(min_sizes).items()))}')
            print(f'  minimal relaxations containing kind: {dict(kinds.most_common())}')
            print(f'  kind combinations: {dict(only.most_common())}')
            print(f'  witness validation: {dict(val.most_common())}')
            pairs_val = collections.Counter(
                'all confirmed' if all(m['validation'] == 'confirmed' for m in r['mcs'])
                else 'some invalid_after_relaxation' if any(m['validation'] == 'invalid_after_relaxation' for m in r['mcs'])
                else 'other' for r in rel)
            print(f'  relaxed pairs by witness validation: {dict(pairs_val.most_common())}')
        codes = collections.Counter(
            (x.get('validation_error') or '?').split(':')[0]
            for r in rs for x in ([r] if r['status'] == 'neq_under_sigma' else r.get('mcs', []))
            if x.get('validation') in ('inconclusive', 'invalid_after_relaxation'))
        if codes:
            print(f'  DBMS errors of inconclusive / invalid witnesses: {dict(codes.most_common(8))}')
        t = [r['total_s'] for r in rs if 'total_s' in r]
        if t:
            print(f'  time per pair (s): median {statistics.median(t):.2f}, '
                  f'p90 {sorted(t)[int(0.9 * len(t)) - 1]:.2f}, max {max(t):.1f}')
        errs = collections.Counter((r.get('error') or '')[:70] for r in rs if r['status'] in ('unsupported_query', 'crash'))
        if errs:
            print('  top unsupported/crash reasons:')
            for k, v in errs.most_common(6):
                print(f'    {v:5d}  {k}')
        print()


if __name__ == '__main__':
    main(sys.argv[1])
