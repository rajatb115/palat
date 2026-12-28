# SPDX-License-Identifier: MIT
"""Re-check bounded "equivalent" answers at larger bounds (experiment E5, bound sensitivity).

For every target of run_prover.py (eq0, eq_sigma, eq_str) found at --from-bound, search for a
separating instance at each of --bounds under the same constraint set. A separating
instance refutes the bounded answer; it is validated on the DBMS.

Usage: python scripts/recheck_bounds.py BENCH RELAX.jsonl OUT.jsonl [--strengthen S.jsonl]
           [--from-bound 2] [--bounds 3 4] [--only @SAMPLE.txt] [--workers 40]
           [--timeout 1800] [--dbms mysql] [--shard K/N] [--resume]
"""
import argparse
import collections
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def check(task):
    pair, line, kind, k, bound, timeout_ms, dbms, names = task
    from flipsql import FlipChecker
    from flipsql.validate import validate
    from scripts.run_prover import cases_for
    t0 = time.time()
    out = dict(line=line, kind=kind, k=k, bound=bound)
    sql1, sql2 = pair['pair']
    schema, cases = cases_for(pair, *names)
    atoms = next(a for kd, kk, a in cases if kd == kind and kk == k)
    ch = FlipChecker(schema, sql1, sql2, atoms, bound=bound, timeout_ms=timeout_ms)
    w = ch.separating(atoms)
    if w is None:
        out['result'] = 'eq'
    else:
        out['result'] = 'neq'
        out['witness'] = w.instance
        try:
            v = validate(ch.schema, w.instance, sql1, sql2, atoms, ordered=ch.list_semantics, dbms=dbms)
            out['validation'] = v.status
        except Exception as e:  # noqa: BLE001
            out['validation'] = f'validation_error: {type(e).__name__}'
    out['secs'] = round(time.time() - t0, 2)
    return out


def main():
    from flipsql import runner
    from scripts.run_prover import cases_for
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--strengthen', default=None)
    ap.add_argument('--from-bound', type=int, default=2)
    ap.add_argument('--bounds', type=int, nargs='+', default=[3, 4])
    ap.add_argument('--only-file', default=None, help='same as --only @FILE')
    ap.add_argument('--dbms', default='postgres')
    runner.add_arguments(ap, workers=40, timeout=1800)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))

    pairs = [json.loads(line) for line in open(args.bench)]
    only = runner.parse_only('@' + args.only_file if args.only_file else args.only)
    only = None if only is None else set(only)
    srows = {}
    if args.strengthen:
        srows = {r['line']: r for r in map(json.loads, open(args.strengthen))}
    kinds = {'eq0', 'eq_sigma', 'eq_str'}
    tasks = []
    for r in map(json.loads, open(args.relax)):
        if r['bound'] != args.from_bound or (only is not None and r['line'] not in only):
            continue
        names = (r, srows.get(r['line']), kinds)
        _, cases = cases_for(pairs[r['line']], *names)
        for kind, k, _ in cases:
            for b in args.bounds:
                tasks.append((pairs[r['line']], r['line'], kind, k, b, args.timeout * 1000, args.dbms, names))
    tasks.sort(key=lambda t: t[4])  # smaller bounds first

    def failed(t, why):
        return dict(line=t[1], kind=t[2], k=t[3], bound=t[4], result=why)

    def checked(t):
        try:
            return check(t)
        except Exception as e:  # noqa: BLE001
            return failed(t, f'error: {type(e).__name__}: {e}'[:200])

    start = time.time()
    runner.run(tasks, checked, args.out, workers=args.workers, timeout=args.timeout,
               key=lambda t: (t[1], t[2], t[3], t[4]), record_key=lambda r: (r['line'], r['kind'], r['k'], r['bound']),
               on_timeout=lambda t, r: failed(t, 'timeout'), on_crash=lambda t, r: r if 'result' in r else failed(t, 'crash'),
               shard_spec=args.shard, resume=args.resume)
    rows = [json.loads(line) for line in open(args.out)]
    tally = collections.Counter((r['kind'], r['bound'], r['result'].split(':')[0], r.get('validation')) for r in rows)
    for k, v in sorted(tally.items(), key=str):
        print(' ', k, v)
    print(f'finished in {time.time() - start:.0f}s')


if __name__ == '__main__':
    main()
