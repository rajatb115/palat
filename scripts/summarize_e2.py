# SPDX-License-Identifier: MIT
"""Summary of experiment E2 (algorithms versus baselines) from run_baselines.py output.

Usage: python scripts/summarize_e2.py strengthen|relax OUT.jsonl [--cactus CACTUS.csv]
"""
import argparse
import collections
import statistics as st

import json

METHODS = {'strengthen': ['alg2', 'alg2_fixed', 'b1_exhaustive', 'b2_greedy', 'b5_add_all'],
           'relax': ['alg1', 'maxsmt', 'mcs_enum', 'b1_exhaustive']}


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else float('nan')


def method_table(rows, methods):
    print(f"{'method':14s} {'ran':>5s} {'found':>6s} {'other statuses':38s} {'calls med':>9s} {'p90':>6s} "
          f"{'max':>6s} {'secs med':>8s} {'p90':>7s} {'total':>8s}")
    for m in methods:
        rs = [r[m] for r in rows if m in r]
        c = collections.Counter(x['status'] for x in rs)
        ok = [x for x in rs if x['status'] == 'found']
        calls, secs = [x['calls'] for x in ok], [x['secs'] for x in ok]
        other = ', '.join(f'{k} {v}' for k, v in sorted(c.items()) if k != 'found')
        print(f'{m:14s} {len(rs):5d} {c["found"]:6d} {other:38s} {st.median(calls) if calls else 0:9.0f} '
              f'{q(calls, .9):6.0f} {max(calls, default=0):6d} {st.median(secs) if secs else 0:8.2f} '
              f'{q(secs, .9):7.2f} {sum(x.get("secs", 0) for x in rs):8.0f}')


def size_of(r, m):
    x = r.get(m)
    return x['size'] if x and x['status'] == 'found' else None


def strengthen_report(rows):
    print('\n-- optimality (unit weights; optimum = Algorithm 2 = B1)')
    both = [r for r in rows if size_of(r, 'alg2') is not None and size_of(r, 'b1_exhaustive') is not None]
    bad = [r['line'] for r in both if size_of(r, 'alg2') != size_of(r, 'b1_exhaustive')]
    print(f'Algorithm 2 and B1 both found: {len(both)}; sizes differ: {len(bad)} (must be 0) {bad[:10]}')
    opt = {r['line']: size_of(r, 'alg2') if size_of(r, 'alg2') is not None else size_of(r, 'b1_exhaustive')
           for r in rows}
    for m in ('b2_greedy', 'b5_add_all'):
        rs = [r for r in rows if opt[r['line']] is not None and m in r]
        found = [r for r in rs if r[m]['status'] == 'found']
        gaps = collections.Counter(r[m]['size'] - opt[r['line']] for r in found)
        inadm = sum(r[m]['status'] == 'inadmissible' for r in rs)
        nonopt = sum(v for g, v in gaps.items() if g > 0)
        print(f'{m}: on {len(rs)} pairs with an optimum, found {len(found)}, optimal {gaps.get(0, 0)}, '
              f'larger than optimum {nonopt}, inadmissible answer {inadm}; excess atoms {dict(sorted(gaps.items()))}')
        if found:
            print(f'   size: median {st.median(r[m]["size"] for r in found)} vs optimum '
                  f'{st.median(opt[r["line"]] for r in found)}')
    print('\n-- verifier calls by pool size (pairs where Algorithm 2 and B1 both found an answer)')
    buckets = collections.defaultdict(list)
    for r in both:
        p = r.get('n_pool', 0)
        b = '<=8' if p <= 8 else '9-15' if p <= 15 else '16-25' if p <= 25 else '>25'
        buckets[b].append(r)
    for b in ('<=8', '9-15', '16-25', '>25'):
        rs = buckets.get(b, [])
        if rs:
            ratio = [r['b1_exhaustive']['calls'] / max(r['alg2']['calls'], 1) for r in rs]
            print(f'pool {b:6s} n={len(rs):5d}  calls alg2 median {st.median(r["alg2"]["calls"] for r in rs):5.0f}  '
                  f'B1 median {st.median(r["b1_exhaustive"]["calls"] for r in rs):6.0f}  B1/alg2 median {st.median(ratio):6.1f} '
                  f'p90 {q(ratio, .9):6.1f}')
    t_out = [r for r in rows if r.get('b1_exhaustive', {}).get('status') == 'timeout']
    print(f'B1 timeouts: {len(t_out)}; of those Algorithm 2 found {sum(size_of(r, "alg2") is not None for r in t_out)}')


def relax_report(rows):
    print('\n-- optimality (minimum = MaxSMT = B1 first)')
    both = [r for r in rows if size_of(r, 'maxsmt') is not None and size_of(r, 'b1_exhaustive') is not None]
    print(f'MaxSMT and B1 both found: {len(both)}; sizes differ: '
          f'{sum(size_of(r, "maxsmt") != size_of(r, "b1_exhaustive") for r in both)} (must be 0)')
    al = [r for r in both if size_of(r, 'alg1') is not None]
    gaps = collections.Counter(size_of(r, 'alg1') - size_of(r, 'maxsmt') for r in al)
    print(f'Algorithm 1 (one minimal relaxation) vs minimum: {dict(sorted(gaps.items()))}')
    eb = [r for r in rows if r.get('mcs_enum', {}).get('status') == 'found'
          and r.get('b1_exhaustive', {}).get('status') == 'found']
    diff = [r['line'] for r in eb if sorted(map(tuple, r['mcs_enum']['all'])) != sorted(map(tuple, r['b1_exhaustive']['all']))]
    print(f'MCS enumeration vs B1 (all minimal relaxations): {len(eb)} pairs, sets differ {len(diff)} (must be 0) {diff[:10]}')
    print('\n-- cost of all minimal relaxations, by |Sigma|')
    buckets = collections.defaultdict(list)
    for r in eb:
        buckets[min(r.get('n_sigma', 0), 9)].append(r)
    for k in sorted(buckets):
        rs = buckets[k]
        print(f'|Sigma| {"9+" if k == 9 else k:>2}  n={len(rs):5d}  calls enum median {st.median(r["mcs_enum"]["calls"] for r in rs):5.0f}  '
              f'B1 {st.median(r["b1_exhaustive"]["calls"] for r in rs):6.0f}   secs enum {st.median(r["mcs_enum"]["secs"] for r in rs):6.2f}  '
              f'B1 {st.median(r["b1_exhaustive"]["secs"] for r in rs):6.2f}')


def cactus(rows, methods, path):
    with open(path, 'w') as f:
        f.write('method,rank,secs\n')
        for m in methods:
            secs = sorted(r[m]['secs'] for r in rows if r.get(m, {}).get('status') == 'found')
            for i, s in enumerate(secs, 1):
                f.write(f'{m},{i},{s}\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['strengthen', 'relax'])
    ap.add_argument('out')
    ap.add_argument('--cactus', default=None)
    args = ap.parse_args()
    rows = [json.loads(line) for line in open(args.out)]
    errs = collections.Counter(r['error'].split(':')[0] for r in rows if 'error' in r)
    print(f'{len(rows)} pairs; errors {dict(errs)}')
    method_table(rows, METHODS[args.mode])
    (strengthen_report if args.mode == 'strengthen' else relax_report)(rows)
    if args.cactus:
        cactus(rows, METHODS[args.mode], args.cactus)


if __name__ == '__main__':
    main()
