# SPDX-License-Identifier: MIT
"""E4: candidate pools for strengthening.

P1 (query-driven templates) results come from the strengthening run. This script runs
  P4  the large enumerated reference pool (candidates.reference_pool): Algorithm 3 (up to
      --limit answers) and Algorithm 2;
  P2  the counterexample-driven pool (candidates.witness_proposals): Algorithm 2 with a
      pool grown from the separating instances (strengthen.strengthen_cex),
on the pairs that are not equivalent under Sigma, one task per (pair, pool).

Usage:
  python scripts/run_e4.py BENCH RELAX OUT [--sample 1000 --seed 0 | --only ..] [--pools P4,P2]
      [--bound 2 --adm-bound 2 --workers 12 --timeout 600 --limit 20] [--shard K/N] [--resume]
  python scripts/run_e4.py --summarize OUT P1_STRENGTHEN
"""
import argparse
import collections
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))


def run_one(pair, pool_name, bound, adm_bound, limit, timeout_ms):
    from flipsql.candidates import query_columns, reference_pool, template_pool, witness_proposals
    from flipsql.convert import convert, restrict
    from flipsql.strengthen import enumerate_strengthenings, strengthen, strengthen_cex
    from run_relax_benchmark import kind

    t0 = time.time()
    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    p1 = set(template_pool(schema, sql1, sql2, sigma))
    out = {'pool': pool_name}
    fmt = lambda f: {'add': sorted(map(str, f)), 'kinds': sorted(kind(c) for c in f),  # noqa: E731
                     'in_p1': all(c in p1 for c in f)}
    if pool_name == 'P4':
        pool = reference_pool(schema, sql1, sql2, sigma)
        found, info = enumerate_strengthenings(schema, sql1, sql2, sigma, pool, N=bound, M=adm_bound,
                                               timeout_ms=timeout_ms, limit=limit)
        best = strengthen(schema, sql1, sql2, sigma, pool, n0=1, n_max=bound, M=adm_bound, timeout_ms=timeout_ms)
        out.update(n_pool=len(pool), stop=info['stop'], enum_calls=info['calls'],
                   answers=[fmt(f) for f in found],
                   alg2=dict(status=best.status, **fmt(best.delta), calls=best.calls, iterations=best.iterations))
    else:
        _, cols, _, _ = query_columns(schema, sql1, sql2)
        best, n_pool = strengthen_cex(schema, sql1, sql2, sigma, lambda d: witness_proposals(d, schema, cols),
                                      N=bound, M=adm_bound, timeout_ms=timeout_ms)
        out.update(n_pool=n_pool,
                   alg2=dict(status=best.status, **fmt(best.delta), calls=best.calls, iterations=best.iterations))
    out['total_s'] = round(time.time() - t0, 3)
    return out


def summarize(path, p1_path):
    recs = list(map(json.loads, open(path)))
    p1 = {r['line']: r for r in map(json.loads, open(p1_path))}
    by = collections.defaultdict(dict)
    for r in recs:
        by[r['line']][r['pool']] = r
    lines = sorted(by)
    pct = lambda k, n: f'{k} ({100 * k / max(n, 1):.1f}%)'  # noqa: E731
    found = lambda r: r is not None and r.get('alg2', {}).get('status') == 'Bounded'  # noqa: E731
    print(f'# {path}: {len(lines)} pairs not equivalent under Sigma')
    for name in ('P1', 'P4', 'P2'):
        rs = [p1.get(i) if name == 'P1' else by[i].get(name) for i in lines]
        rs = [r for r in rs if r is not None]
        if not rs:
            continue
        st = collections.Counter(r.get('status', 'ok') if 'alg2' not in r else r['alg2']['status'] for r in rs)
        pools = sorted(r.get('n_pool', 0) for r in rs if 'n_pool' in r)
        calls = sorted(r['alg2']['calls'] for r in rs if found(r) or (name == 'P1' and r.get('alg2')))
        med = lambda xs: xs[len(xs) // 2] if xs else None  # noqa: E731
        print(f'  {name}: Algorithm 2 statuses {dict(st)}; pool size median {med(pools)}; '
              f'solver calls median {med(calls)}')
    both = [i for i in lines if 'P4' in by[i] and by[i]['P4'].get('pool') and i in p1]
    f1 = {i for i in both if found(p1[i])}
    f4 = {i for i in both if found(by[i]['P4'])}
    print(f'  pairs with an answer: P1 {len(f1)}, P4 {len(f4)} (of {len(both)} run with P4); '
          f'P4 only {len(f4 - f1)}, P1 only {len(f1 - f4)}')
    print(f'  pair-level recall of P1 (P4 pairs with an answer that P1 also strengthens): '
          f'{pct(len(f1 & f4), len(f4))}')
    same = sum(1 for i in f1 & f4 if len(by[i]['P4']['alg2']['add']) == len(p1[i]['alg2']['add']))
    print(f'  same minimum size with P1 and P4: {pct(same, len(f1 & f4))}')
    ans = [a for i in both for a in by[i]['P4'].get('answers', [])]
    print(f'  answer-level recall (P4 answers, up to the enumeration limit, using only P1 atoms): '
          f'{pct(sum(a["in_p1"] for a in ans), len(ans))}')
    per_pair = [by[i]['P4'] for i in both if by[i]['P4'].get('answers')]
    print(f'  pairs whose every P4 answer is in P1: {pct(sum(all(a["in_p1"] for a in r["answers"]) for r in per_pair), len(per_pair))}; '
          f'with some answer in P1: {pct(sum(any(a["in_p1"] for a in r["answers"]) for r in per_pair), len(per_pair))}')
    smaller = sum(1 for i in f1 & f4 if len(by[i]['P4']['alg2']['add']) < len(p1[i]['alg2']['add']))
    print(f'  pairs where P4 gives a smaller minimum answer than P1: {pct(smaller, len(f1 & f4))}')
    out_kinds = collections.Counter(k for a in ans if not a['in_p1'] for k in set(a['kinds']))
    print(f'  kinds in P4 answers outside P1: {dict(out_kinds.most_common())}')
    two = [i for i in lines if 'P2' in by[i] and i in p1]
    f2 = {i for i in two if found(by[i]['P2'])}
    f1b = {i for i in two if found(p1[i])}
    f4b = {i for i in two if 'P4' in by[i] and found(by[i]['P4'])}
    print(f'  P2 (counterexample-driven) on {len(two)} pairs: answer for {len(f2)}; '
          f'P2 only (not P1) {len(f2 - f1b)}, not P4 {len(f2 - f4b)}; P1 only {len(f1b - f2)}')


def main():
    from flipsql import runner
    if len(sys.argv) > 3 and sys.argv[1] == '--summarize':
        summarize(sys.argv[2], sys.argv[3])
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--pools', default='P4,P2')
    ap.add_argument('--sample', type=int, default=None)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--adm-bound', type=int, default=2)
    ap.add_argument('--limit', type=int, default=20)
    runner.add_arguments(ap, workers=12, timeout=600)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    pairs = [json.loads(line) for line in open(args.bench)]
    lines = sorted({r['line'] for r in map(json.loads, open(args.relax))
                    if r['bound'] == args.bound and r['status'] == 'neq_under_sigma'})
    only = runner.parse_only(args.only)
    if only is not None:
        lines = [i for i in lines if i in set(only)]
    if args.sample and args.sample < len(lines):
        lines = sorted(random.Random(args.seed).sample(lines, args.sample))
    tasks = [(i, p) for i in lines for p in args.pools.split(',')]
    print(f'{len(lines)} pairs', flush=True)

    def decorate(t, res):
        res.setdefault('pool', t[1])
        res.update(line=t[0], file=pairs[t[0]].get('file'))

    runner.run(tasks, lambda t: run_one(pairs[t[0]], t[1], args.bound, args.adm_bound, args.limit, args.timeout * 1000),
               args.out, workers=args.workers, timeout=args.timeout, key=tuple,
               record_key=lambda r: (r['line'], r['pool']), decorate=decorate,
               on_timeout=lambda t, r: {'pool': t[1], 'status': 'timeout'},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
