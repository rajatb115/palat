# SPDX-License-Identifier: MIT
"""Do the three evaluators of a constraint agree? For random databases (which need not satisfy
anything), every declared constraint and every candidate of the template pool is evaluated by
(1) the SMT encoding (encoding.py), (2) Python (atoms.holds), and (3) the DBMS, by declaring the
constraint on the filled tables where its dialect allows it. All must give the same answer.

Usage: python scripts/constraint_check.py BENCH OUT.jsonl --dbms D [--count 10] [--sample K] [--seed 0]
           [--workers 24] [--timeout 300] [--only ...] [--shard K/N] [--resume]
"""
import argparse
import collections
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
from conformance_check import Fixer  # noqa: E402
from random_check import domains, generate, read, table_order  # noqa: E402
from run_relax_benchmark import kind  # noqa: E402


def check_pair(task):
    from z3 import Solver, sat, unsat
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql._verieql import Z3_CONTEXT
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.validate import BACKENDS, _load
    pair, opt = task['pair'], task['opt']
    os.environ['FLIP_DBMS'] = opt['dbms']
    sqls = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *sqls)
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    atoms = list(sigma) + template_pool(schema, *sqls, sigma)
    try:
        ch = FlipChecker(schema, *sqls, atoms, bound=2, timeout_ms=20000)
    except UnsupportedPair as e:
        return {'status': 'unsupported', 'error': str(e)[:200]}
    solver = Solver(ctx=Z3_CONTEXT)
    solver.set('timeout', 10000)
    solver.add(*ch.env.DBMS_facts)
    fixer = Fixer(ch, opt['dbms'], random.Random(f"{opt['seed']}/slots/{task['line']}"))
    # string constants of the constraints are spelled as in the constraint
    rng = random.Random(f"{opt['seed']}/{task['line']}")
    dom, order = domains(schema, sqls, atoms), table_order(schema, atoms)
    n, bad = collections.Counter(), []
    for _ in range(opt['count']):
        inst = generate(rng, schema, [], dom, order, 2)
        if inst is None:  # a query without tables
            continue
        facts = fixer.facts(inst)
        solver.push()
        solver.add(*facts)
        if solver.check() != sat:
            n['no model'] += 1
            solver.pop()
            continue
        for a in atoms:
            r = solver.check(ch.encoded[a])
            if r not in (sat, unsat):
                n['unknown'] += 1
                continue
            smt, py = r == sat, a.holds(inst)
            with BACKENDS[opt['dbms']]() as db:
                try:
                    declared, _, violated = _load(db, schema, inst, [a])
                    dbms = True if declared else False if violated else None
                except Exception:  # noqa: BLE001
                    dbms = None
            n[f'{kind(a)} {"holds" if py else "violated"}'] += 1
            n['judged by the DBMS'] += dbms is not None
            if smt != py or (dbms is not None and dbms != py):
                n['disagree'] += 1
                if len(bad) < 3:
                    bad.append({'atom': str(a), 'smt': smt, 'python': py, 'dbms': dbms, 'table': inst.get(a.table)})
        solver.pop()
    return {'status': 'disagree' if n['disagree'] or n['no model'] else 'agrees', 'counts': dict(n), 'bad': bad}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('out')
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--count', type=int, default=10)
    ap.add_argument('--sample', type=int, default=None)
    ap.add_argument('--seed', type=int, default=0)
    runner.add_arguments(ap, workers=24, timeout=300)
    a = ap.parse_args()
    if getattr(a, 'bench', None):
        runner.set_dialect(a.bench, getattr(a, 'dbms', None))
    pairs = [json.loads(line) for line in open(a.bench)]
    lines = runner.parse_only(a.only) or list(range(len(pairs)))
    if a.sample is not None and len(lines) > a.sample:
        lines = sorted(random.Random(a.seed).sample(lines, a.sample))
    opt = {k: getattr(a, k) for k in ('dbms', 'count', 'seed')}

    def decorate(task, rec):
        rec.update(line=task['line'], file=task['pair'].get('file'))
    runner.run([{'line': k, 'pair': pairs[k], 'opt': opt} for k in lines], check_pair, a.out, workers=a.workers,
               timeout=a.timeout, key=lambda t: t['line'], record_key=lambda r: r['line'], decorate=decorate,
               shard_spec=a.shard, resume=a.resume, progress=500)
    rs, total = read(a.out), collections.Counter()
    for r in rs:
        total.update(r.get('counts', {}))
    print(dict(collections.Counter(r['status'] for r in rs).most_common()), dict(total.most_common()))


if __name__ == '__main__':
    main()
