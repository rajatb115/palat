# SPDX-License-Identifier: MIT
"""Experiment E2: the algorithms versus the baselines, on the same pairs.

  strengthen  pairs that are not equivalent under Sigma at --bound (from a relaxation run):
              Algorithm 2 (bound doubling from 1, as deployed), Algorithm 2 at the fixed
              bound, B5 add-all, B2 greedy deletion, B1 exhaustive subsets.
  relax       pairs that are relaxed at --bound: Algorithm 1 (one minimal relaxation),
              MaxSMT minimum, MCS enumeration (all minimal relaxations), B1 exhaustive
              (minimum and all minimal relaxations).

Each method runs in its own process with fresh solvers, built before its clock starts
(build time is reported separately), and is killed after --method-timeout seconds of
wall-clock time (status 'timeout'); results are streamed per method.

Usage: python scripts/run_baselines.py MODE BENCH RELAX.jsonl OUT.jsonl [--bound 2]
           [--adm-bound 2] [--method-timeout 300] [--workers 32] [--only 1,2 | --only @F]
           [--shard K/N] [--resume] [--timeout S (per pair; default: all methods' limits + 120 s)]
           [--fresh-retry S [--fresh-cap S]] (see FlipChecker.fresh_retry_ms)
"""
import argparse
import json
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def setup(pair):
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    sql1, sql2 = pair['pair']
    conv = convert(pair.get('constraint'))
    schema, sigma, _ = restrict(pair['schema'], conv.atoms, sql1, sql2)
    return schema, sql1, sql2, sigma, template_pool(schema, sql1, sql2, sigma)


STRENGTHEN = ['alg2', 'alg2_fixed', 'b5_add_all', 'b2_greedy', 'b1_exhaustive']
RELAX = ['alg1', 'maxsmt', 'mcs_enum', 'b1_exhaustive']


def build_and_run(mode, name, pair, args, built):
    """Build the solvers for one method, call built(build_s), then run the method."""
    from flipsql import FlipChecker
    from flipsql import baselines as B
    schema, sql1, sql2, sigma, pool = setup(pair)
    N, M, tms = args.bound, args.adm_bound, args.method_timeout * 1000
    retry = args.fresh_retry * 1000 if args.fresh_retry else None
    cap = args.fresh_cap * 1000 if args.fresh_cap else None
    t0 = time.time()
    if mode == 'strengthen':
        from flipsql.strengthen import _Oracles, strengthen
        orc = _Oracles(schema, sql1, sql2, sigma, pool, M, tms, fresh_retry_ms=retry, fresh_cap_ms=cap)
        for n in (sorted({1, 2, N}) if name == 'alg2' else [N]):
            orc.checker(n)
        built(time.time() - t0)
        if name.startswith('alg2'):
            c0, t1 = orc.calls, time.time()
            try:
                r = strengthen(schema, sql1, sql2, sigma, pool, n0=1 if name == 'alg2' else N, n_max=N, M=M,
                               oracles=orc)
                res = dict(status={'Bounded': 'found', 'Infeasible': 'infeasible'}.get(r.status, r.status),
                           answer=r.delta, iterations=r.iterations, kill_sets=r.kill_sets, blocked=r.blocked)
            except TimeoutError:
                res = dict(status='solver_timeout', answer=[])
            res.update(calls=orc.calls - c0, secs=round(time.time() - t1, 3))
        else:
            fn = {'b5_add_all': B.b5_add_all_strengthen, 'b2_greedy': B.b2_greedy_strengthen,
                  'b1_exhaustive': B.b1_exhaustive_strengthen}[name]
            res = fn(orc, sigma, pool, N, deadline=time.time() + args.method_timeout)
        if retry:
            chs = [orc.adm, *orc.by_bound.values()]
            res.update(fresh_retries=sum(c.stats.fresh_retries for c in chs),
                       fresh_hits=sum(c.stats.fresh_hits for c in chs))
        return res

    from flipsql.relax import enumerate_minimal_relaxations, minimal_relax, minimum_relax
    ch = FlipChecker(schema, sql1, sql2, sigma, bound=N, timeout_ms=tms, fresh_retry_ms=retry, fresh_cap_ms=cap)
    built(time.time() - t0)
    if name == 'b1_exhaustive':
        res = B.b1_exhaustive_relax(ch, sigma, deadline=time.time() + args.method_timeout)
        if retry:
            res.update(fresh_retries=ch.stats.fresh_retries, fresh_hits=ch.stats.fresh_hits)
        return res
    t1 = time.time()
    try:
        if name == 'mcs_enum':
            found = enumerate_minimal_relaxations(ch, sigma)
            res = dict(status='found' if found else 'infeasible',
                       answer=min((sorted(map(str, m)) for m, _ in found), key=len, default=[]),
                       all=sorted(sorted(map(str, m)) for m, _ in found))
        else:
            r = (minimal_relax if name == 'alg1' else minimum_relax)(ch, sigma)
            res = dict(status='found' if r.status == 'relaxed' else r.status, answer=r.removed)
    except TimeoutError:
        res = dict(status='solver_timeout', answer=[])
    res.update(calls=ch.stats.calls, secs=round(time.time() - t1, 3))
    if retry:
        res.update(fresh_retries=ch.stats.fresh_retries, fresh_hits=ch.stats.fresh_hits)
    return res


def _method_child(mode, name, pair, args, conn):
    try:
        res = build_and_run(mode, name, pair, args, lambda b: conn.send(('built', round(b, 3))))
        if 'answer' in res:
            res['answer'] = sorted(str(a) for a in res['answer'])
            res['size'] = len(res['answer'])
        conn.send(('result', res))
    except Exception as e:  # noqa: BLE001
        conn.send(('result', dict(status='error', error=f'{type(e).__name__}: {e}'[:300])))
    conn.close()


def run_method(mode, name, pair, args):
    """One method in its own process: build time and a hard wall-clock limit on the run."""
    ctx = mp.get_context('fork')
    parent, child = ctx.Pipe(duplex=False)
    p = ctx.Process(target=_method_child, args=(mode, name, pair, args, child))
    p.start()
    child.close()
    build, res, t_run = None, None, None
    deadline = time.time() + args.build_timeout
    while res is None:
        left = deadline - time.time()
        if left <= 0 or not parent.poll(min(left, 1.0)):
            if left <= 0:
                res = dict(status='build_timeout' if build is None else 'timeout', answer=[], size=0,
                           calls=None, secs=None if build is None else round(time.time() - t_run, 3))
            elif not p.is_alive() and not parent.poll():
                res = dict(status='crash')
            continue
        try:
            kind, val = parent.recv()
        except EOFError:
            res = dict(status='crash')
            continue
        if kind == 'built':
            build, t_run = val, time.time()
            deadline = t_run + args.method_timeout
        else:
            res = val
    if p.is_alive():
        p.kill()
    p.join()
    res['build_s'] = build
    return res


def methods(mode, pair, args):
    """The record of one pair, streamed: pool sizes, then one entry per method."""
    try:
        schema, sql1, sql2, sigma, pool = setup(pair)
        yield dict(n_sigma=len(sigma), n_pool=len(pool)) if mode == 'strengthen' else dict(n_sigma=len(sigma))
        for name in (STRENGTHEN if mode == 'strengthen' else RELAX):
            yield {name: run_method(mode, name, pair, args)}
    except Exception as e:  # noqa: BLE001
        yield {'error': f'{type(e).__name__}: {e}'[:300]}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['strengthen', 'relax'])
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--adm-bound', type=int, default=2)
    ap.add_argument('--method-timeout', type=int, default=300, help='wall-clock seconds per method run')
    ap.add_argument('--build-timeout', type=int, default=300, help='seconds to build one method\'s solvers')
    ap.add_argument('--fresh-retry', type=int, default=None, metavar='S',
                    help='after S seconds on the shared solver, try the query on a fresh solver')
    ap.add_argument('--fresh-cap', type=int, default=None, metavar='S',
                    help='time limit of that fresh attempt (default: the --fresh-retry value)')
    ap.add_argument('--only-file', default=None, help='same as --only @FILE')
    runner.add_arguments(ap, workers=32, timeout=None)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))

    pairs = [json.loads(line) for line in open(args.bench)]
    want = 'neq_under_sigma' if args.mode == 'strengthen' else 'relaxed'
    lines = sorted({r['line'] for r in map(json.loads, open(args.relax))
                    if r['bound'] == args.bound and r['status'] == want})
    only = runner.parse_only('@' + args.only_file if args.only_file else args.only)
    if only is not None:
        lines = [i for i in lines if i in set(only)]
    n_methods = len(STRENGTHEN if args.mode == 'strengthen' else RELAX)
    outer = args.timeout or (args.method_timeout + args.build_timeout) * n_methods + 120
    print(f'{len(lines)} pairs, outer timeout {outer}s', flush=True)

    def decorate(i, rec):
        for k, v in (('line', i), ('file', pairs[i].get('file')), ('bound', args.bound)):
            rec.setdefault(k, v)

    runner.run(lines, lambda i: methods(args.mode, pairs[i], args), args.out, workers=args.workers,
               timeout=outer, key=lambda i: i, record_key=lambda r: r['line'], decorate=decorate,
               on_timeout=lambda i, r: {**r, 'error': 'outer timeout'},
               on_crash=lambda i, r: {**r, 'error': r.get('error', 'crash')},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
