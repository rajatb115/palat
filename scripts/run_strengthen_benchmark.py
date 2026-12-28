# SPDX-License-Identifier: MIT
"""Strengthening on a VeriEQL benchmark file.

For every selected pair that is NOT equivalent under its declared constraints Sigma at
bound N (checked here, SQL semantics), build the query-driven template pool and run
  * Algorithm 3 (all subset-minimal admissible sufficient sets, up to --limit), and
  * Algorithm 2 (minimum-weight answer, with bound doubling n0=1 .. N).
Answers are 'Bounded'; run_prover.py then confirms them with QED. Added inclusions need no
key on their target; scripts/realizable.py reports the realizable variant. A pair with no answer is labelled
pool_insufficient if Sigma plus the whole pool is not sufficient at N (one check), and
no_admissible_answer otherwise (sufficient subsets exist, none admissible at M).

Usage:
  python scripts/run_strengthen_benchmark.py BENCH.jsonlines OUT.jsonl --bound 2 --adm-bound 2 \
      [--workers 48] [--timeout 600] [--limit 20] [--only ...|@FILE] [--from-relax RELAX.jsonl]
      [--fresh-retry S] [--dbms postgres|mysql|sqlite] [--shard K/N] [--resume]
--from-relax selects the pairs whose status was neq_under_sigma at --bound in a relaxation run
(intersected with --only when both are given). --fresh-retry: see FlipChecker.fresh_retry_ms.
--dbms: every separating instance that yields a kill set (in both algorithms) is executed on
this DBMS (the benchmark's dialect); 'none' skips validation. A refuted or violating instance
stops the pair (status witness_refuted); the counts of validation statuses are recorded in
'validation' (Algorithm 3) and alg2.validation.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from run_relax_benchmark import kind, nondeterminism  # noqa: E402


def run_one(pair, *args, **kwargs):
    from flipsql import runner
    return runner.exact_round_if(lambda r: r['status'] == 'witness_refuted',
                                 lambda: strengthen_pair(pair, *args, **kwargs), pair['pair'])


def strengthen_pair(pair, bound, adm_bound, limit, timeout_ms, retry_ms=None, dbms=None):
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.strengthen import EncodingMismatch, WitnessRefuted, _Oracles, enumerate_strengthenings, strengthen

    t0 = time.time()
    sql1, sql2 = pair['pair']
    out = {'bound': bound, 'adm_bound': adm_bound}
    reason = nondeterminism(sql1, sql2)
    if reason:
        return {**out, 'status': 'nondeterministic', 'error': reason}
    conv = convert(pair.get('constraint'))
    if conv.unsupported:
        return {**out, 'status': 'unsupported_constraint'}
    schema, sigma, _ = restrict(pair['schema'], conv.atoms, sql1, sql2)
    pool = template_pool(schema, sql1, sql2, sigma)
    out.update(n_sigma=len(sigma), n_pool=len(pool), pool=[str(a) for a in pool])
    try:
        ch = FlipChecker(schema, sql1, sql2, sigma, bound=bound, timeout_ms=timeout_ms, fresh_retry_ms=retry_ms)
        if ch.separating(sigma) is None:
            return {**out, 'status': 'eq_under_sigma', 'total_s': round(time.time() - t0, 3)}
        orcs = [_Oracles(schema, sql1, sql2, sigma, pool, adm_bound, timeout_ms, dbms=dbms, fresh_retry_ms=retry_ms)
                for _ in range(2)]  # separate solvers for enumeration and Algorithm 2, as without oracles
        found, info = enumerate_strengthenings(schema, sql1, sql2, sigma, pool, N=bound, M=adm_bound,
                                               timeout_ms=timeout_ms, limit=limit, oracles=orcs[0])
        best = strengthen(schema, sql1, sql2, sigma, pool, n0=1, n_max=bound, M=adm_bound,
                          timeout_ms=timeout_ms, oracles=orcs[1])
        status = 'strengthened' if found else ('pool_insufficient' if info['stop'] == 'pool_insufficient'
                                               else 'no_admissible_answer')
        if status == 'no_admissible_answer':
            active = list(sigma) + list(pool)
            if FlipChecker(schema, sql1, sql2, active, bound=bound, timeout_ms=timeout_ms,
                           fresh_retry_ms=retry_ms).separating(active) is not None:
                status = 'pool_insufficient'
    except UnsupportedPair as e:
        return {**out, 'status': 'unsupported_query', 'error': str(e)[:300]}
    except EncodingMismatch as e:
        return {**out, 'status': 'encoding_mismatch', 'error': str(e)[:500]}
    except WitnessRefuted as e:
        return {**out, 'status': 'witness_refuted', 'error': e.status, 'witness': e.instance, 'active': e.active,
                'algorithm': 2 if 'found' in locals() else 3, 'total_s': round(time.time() - t0, 3)}
    out.update(
        status=status,
        stop=info['stop'], kill_sets=info['kill_sets'], blocked=info['blocked'], dbms=dbms,
        validation=info['validation'],
        answers=[{'add': sorted(str(c) for c in f), 'kinds': sorted(kind(c) for c in f)} for f in found],
        alg2=dict(status=best.status, add=sorted(str(c) for c in best.delta), iterations=best.iterations,
                  calls=best.calls, validation=dict(orcs[1].validation)),
        total_s=round(time.time() - t0, 3),
    )
    if retry_ms:
        chs = [ch] + [c for o in orcs for c in (o.adm, *o.by_bound.values())]
        out.update(fresh_retries=sum(c.stats.fresh_retries for c in chs),
                   fresh_hits=sum(c.stats.fresh_hits for c in chs))
    return out


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('out')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--adm-bound', type=int, default=2)
    ap.add_argument('--limit', type=int, default=20)
    ap.add_argument('--from-relax', default=None)
    ap.add_argument('--fresh-retry', type=int, default=None, metavar='S')
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite', 'none'])
    runner.add_arguments(ap, workers=48, timeout=600)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))

    pairs = [json.loads(line) for line in open(args.bench)]
    only = runner.parse_only(args.only)
    if args.from_relax:
        lines = sorted({r['line'] for r in map(json.loads, open(args.from_relax))
                        if r['bound'] == args.bound and r['status'] == 'neq_under_sigma'})
        if only is not None:
            lines = [i for i in lines if i in set(only)]
    elif only is not None:
        lines = only
    else:
        lines = list(range(len(pairs)))

    def decorate(i, res):
        res.update(line=i, index=pairs[i].get('index'), file=pairs[i].get('file'), pair=pairs[i]['pair'])

    runner.run(lines, lambda i: run_one(pairs[i], args.bound, args.adm_bound, args.limit, args.timeout * 1000,
                                       args.fresh_retry * 1000 if args.fresh_retry else None,
                                       None if args.dbms == 'none' else args.dbms),
               args.out, workers=args.workers, timeout=args.timeout, key=lambda i: i,
               record_key=lambda r: r['line'], decorate=decorate,
               on_timeout=lambda i, r: {'status': 'timeout', 'bound': args.bound},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
