# SPDX-License-Identifier: MIT
"""Whole-pool sufficiency check (admissibility bound M; supplement, Part IV).

For each listed pair, one check at bound N: does Sigma plus the whole candidate pool make
the two queries equivalent? If not, no subset of the pool is sufficient (the pair is
pool-insufficient, whatever M is); if so, the pool holds sufficient sets and a pair with no
answer has none that is admissible at M.

Usage: python scripts/pool_check.py BENCH.jsonlines OUT.jsonl --only @FILE [--bound 2]
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))


def run_one(pair, bound, timeout_ms):
    from flipsql import FlipChecker
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict

    t0 = time.time()
    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    pool = template_pool(schema, sql1, sql2, sigma)
    active = list(sigma) + list(pool)
    w = FlipChecker(schema, sql1, sql2, active, bound=bound, timeout_ms=timeout_ms).separating(active)
    return {'bound': bound, 'n_pool': len(pool), 'whole_pool': 'insufficient' if w is not None else 'sufficient',
            'total_s': round(time.time() - t0, 3)}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('out')
    ap.add_argument('--bound', type=int, default=2)
    runner.add_arguments(ap, workers=20, timeout=600)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    pairs = [json.loads(line) for line in open(args.bench)]
    lines = runner.parse_only(args.only)

    def decorate(i, res):
        res.update(line=i, index=pairs[i].get('index'), file=pairs[i].get('file'))

    runner.run(lines, lambda i: run_one(pairs[i], args.bound, args.timeout * 1000), args.out,
               workers=args.workers, timeout=args.timeout, key=lambda i: i, record_key=lambda r: r['line'],
               decorate=decorate, on_timeout=lambda i, r: {'whole_pool': 'timeout', 'bound': args.bound},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
