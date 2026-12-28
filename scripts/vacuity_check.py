# SPDX-License-Identifier: MIT
"""Is the encoding of a pair contradictory? If the semantics formulas of the two queries
have no model at all, or none in which every row of every table exists, "equivalent" is
vacuous: no witness can expose it, so witness validation never does.

Usage: python scripts/vacuity_check.py BENCH RELAX.jsonl[.gz] OUT.jsonl [--bound 2] [--workers 16]
           [--timeout 120] [--only ...] [--shard K/N] [--resume]
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))


def check(task):
    from z3 import Solver, sat, unsat
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql._verieql import Not, Z3_CONTEXT
    from flipsql.convert import restrict
    pair, bound = task['pair'], task['bound']
    schema, _, _ = restrict(pair['schema'], [], *pair['pair'])
    try:
        ch = FlipChecker(schema, *pair['pair'], [], bound=bound, timeout_ms=30000)
    except UnsupportedPair as e:
        return {'status': 'unsupported', 'error': str(e)[:200]}
    s = Solver(ctx=Z3_CONTEXT)
    s.set('timeout', 30000)
    s.add(*ch._premise)
    if s.check() == unsat:
        return {'status': 'contradictory'}
    s.add(*[Not(ch.env.DELETED_FUNCTION(t.SORT)) for table in ch.env.base_databases.values() for t in table.tuples])
    r = s.check()
    return {'status': 'ok' if r == sat else 'contradictory_full' if r == unsat else 'unknown'}


def main():
    from flipsql import runner
    from random_check import read
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--bound', type=int, default=2)
    runner.add_arguments(ap, workers=16, timeout=120)
    a = ap.parse_args()
    if getattr(a, 'bench', None):
        runner.set_dialect(a.bench, getattr(a, 'dbms', None))
    pairs = [json.loads(line) for line in open(a.bench)]
    status = {r['line']: r['status'] for r in read(a.relax) if r.get('bound') == a.bound}
    done = ('eq_without_constraints', 'relaxed', 'neq_under_sigma', 'timeout')
    only = runner.parse_only(a.only)
    tasks = [{'line': k, 'pair': pairs[k], 'bound': a.bound} for k, v in sorted(status.items())
             if v in done and (only is None or k in set(only))]

    def decorate(task, rec):
        rec.update(line=task['line'], file=task['pair'].get('file'), relax=status[task['line']])
    runner.run(tasks, check, a.out, workers=a.workers, timeout=a.timeout, key=lambda t: t['line'],
               record_key=lambda r: r['line'], decorate=decorate, shard_spec=a.shard, resume=a.resume, progress=1000)
    print(collections.Counter((r['relax'], r['status']) for r in read(a.out)))


if __name__ == '__main__':
    main()
