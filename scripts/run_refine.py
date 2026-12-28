# SPDX-License-Identifier: MIT
"""Strength-aware tie-break and constant weakening for Algorithm 2's answer (E6 follow-up).

For every strengthened pair, the candidates are the enumerated answers (Algorithm 3, from
the strengthening run) of the same weight as Algorithm 2's answer; strengthen.refine picks
one that no other candidate is strictly weaker than (preferring Algorithm 2's answer) and
then moves its CHECK thresholds as far as sufficiency at the strengthening bound allows.
``complete`` says whether the candidates are all answers of that weight (the enumeration
finished, or reached a heavier answer before its limit).

Usage:
  python scripts/run_refine.py BENCH STRENGTHEN OUT [--imp-bound 3] [--workers 12] [--timeout 900]
      [--only ..] [--shard K/N] [--resume]
  python scripts/run_refine.py --summarize OUT [E6_OUT]
"""
import argparse
import collections
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def run_one(pair, rec, imp_bound, timeout_ms):
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.strengthen import refine

    t0 = time.time()
    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    names = {str(a): a for a in list(sigma) + template_pool(schema, sql1, sql2, sigma)}
    try:
        alg2 = [names[n] for n in rec['alg2']['add']]
        answers = [[names[n] for n in a['add']] for a in rec['answers']]
    except KeyError as e:
        return {'status': 'name_mismatch', 'error': str(e)}
    w = len(alg2)
    cands = [a for a in answers if len(a) == w]
    complete = rec.get('stop') == 'complete' or any(len(a) > w for a in answers)
    chosen, info = refine(schema, sql1, sql2, sigma, alg2, cands, N=rec.get('bound', 2),
                          timeout_ms=timeout_ms, imp_bound=imp_bound)
    return {'status': 'ok', 'weight': w, 'complete': complete, 'alg2': sorted(map(str, alg2)),
            'refined': sorted(map(str, chosen)), 'changed': set(map(str, chosen)) != set(map(str, alg2)),
            **info, 'secs': round(time.time() - t0, 3)}


def summarize(path, e6_path=None):
    recs = [json.loads(line) for line in open(path)]
    ok = [r for r in recs if r['status'] == 'ok']
    pct = lambda k, n: f'{k} ({100 * k / max(n, 1):.1f}%)'  # noqa: E731
    print(f'# {path}: {len(recs)} strengthened pairs; status {dict(collections.Counter(r["status"] for r in recs))}')
    multi = [r for r in ok if r['n_candidates'] > 1]
    print(f'  pairs with two or more answers of the minimum weight: {pct(len(multi), len(ok))}; '
          f'all of them enumerated: {pct(sum(r["complete"] for r in multi), len(multi))}')
    print(f'  tie-break by strength replaced Algorithm 2\'s answer: {pct(sum(r["tie_break_changed"] for r in ok), len(ok))}'
          f' (of the pairs with several: {pct(sum(r["tie_break_changed"] for r in multi), len(multi))})')
    thr = [r for r in ok if r['moves']]
    moved = [r for r in thr if any(m[2] != 0 for m in r['moves'])]
    print(f'  refined answers with a CHECK threshold: {len(thr)}; a threshold moved: {pct(len(moved), len(thr))}')
    dist = collections.Counter('unbounded' if m[2] is None else ('1' if m[2] == 1 else '2-9' if m[2] < 10 else '>=10')
                               for r in thr for m in r['moves'] if m[2] != 0)
    print(f'    distance moved: {dict(dist)}')
    print(f'  refined answer differs from Algorithm 2\'s: {pct(sum(r["changed"] for r in ok), len(ok))}')
    secs = sorted(r['secs'] for r in ok)
    calls = sorted(r['imp_calls'] for r in multi)
    med = lambda xs: xs[len(xs) // 2] if xs else None  # noqa: E731
    print(f'  cost: seconds median {med(secs)}, 90th percentile {secs[int(0.9 * len(secs))] if secs else None}; '
          f'implication checks median {med(calls)} (pairs with several answers)')
    kinds = collections.Counter((tuple(sorted(set(r['alg2']) - set(r['refined']))),
                                 tuple(sorted(set(r['refined']) - set(r['alg2'])))) for r in ok if r['tie_break_changed'])
    for (a, b), v in kinds.most_common(5):
        print(f'    e.g. {v}x  {list(a)} -> {list(b)}')
    if e6_path:
        e6 = {r['line']: r for r in map(json.loads, open(e6_path)) if r.get('status') == 'ok'}
        strong = [r for r in ok if e6.get(r['line'], {}).get('alg2_needlessly_strong')]
        print(f'  E6 "needlessly strong" pairs: {len(strong)}; tie-break replaced the answer in '
              f'{pct(sum(r["tie_break_changed"] for r in strong), len(strong))}')


def main():
    from flipsql import runner
    if len(sys.argv) > 2 and sys.argv[1] == '--summarize':
        summarize(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('strengthen')
    ap.add_argument('out')
    ap.add_argument('--imp-bound', type=int, default=3)
    runner.add_arguments(ap, workers=12, timeout=900)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    pairs = [json.loads(line) for line in open(args.bench)]
    recs = {r['line']: r for r in map(json.loads, open(args.strengthen)) if r['status'] == 'strengthened'}
    only = runner.parse_only(args.only)
    lines = sorted(recs) if only is None else [i for i in only if i in recs]

    def decorate(i, res):
        res['line'] = i

    runner.run(lines, lambda i: run_one(pairs[i], recs[i], args.imp_bound, 60_000), args.out,
               workers=args.workers, timeout=args.timeout, key=lambda i: i, record_key=lambda r: r['line'],
               decorate=decorate, on_timeout=lambda i, r: {'status': 'timeout'},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
