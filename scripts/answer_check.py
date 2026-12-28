# SPDX-License-Identifier: MIT
"""Checks of the answers themselves on random databases, independent of the solver.

  complete    Relaxation claims to list every minimal relaxation. By duality, the queries must then
              agree under every set of constraints that keeps at least one atom of each relaxation.
              For each relaxed pair, take the minimal such sets (hitting sets of the relaxations) and
              run both queries on random databases that satisfy only this set. A difference within
              the bound means that a relaxation is missing (or that a formula is wrong).
  blocked     Algorithm 2 rejects a candidate set as inadmissible if no database (within M) that
              satisfies it gives a non-empty result. Repeat the search, keep the rejected sets and
              look for such a database at random.
  admissible  For every answer of Algorithm 2, execute the database that shows its admissibility:
              it must satisfy Sigma and the answer, have rows in every referenced table, and give a
              non-empty result.

  vacuous     Is an "equivalent" pair equivalent only because both results are empty on every database
              within the bound (e.g. HAVING COUNT(*) >= 5 with two rows per table)? One solver call:
              a database that satisfies the constraints of the answer and gives a non-empty result.

Usage: python scripts/answer_check.py MODE BENCH RELAX STRENGTHEN OUT.jsonl --dbms mysql
           [--sample N] [--count 150] [--sets 6] [--seed 0] [--workers 24] [--timeout 300]
"""
import argparse
import collections
import itertools
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from random_check import Session, domains, generate, read, table_order  # noqa: E402


def hitting_sets(family, limit):
    """Minimal hitting sets of ``family`` (Berge's algorithm), at most about ``limit`` of them."""
    sets = [frozenset()]
    for f in family:
        new = {s for s in sets if s & f} | {s | {x} for s in sets if not s & f for x in f}
        sets = [s for s in new if not any(t < s for t in new)]
        if len(sets) > 4000:
            sets = sorted(sets, key=len)[:4000]  # still hitting sets of the family so far
    return sorted(sets, key=lambda s: (len(s), sorted(s)))[:limit * 50]


def prepare(pair):
    from flipsql import FlipChecker
    from flipsql.convert import convert, restrict
    sqls = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *sqls)
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    ordered = FlipChecker(schema, *sqls, [], bound=1, timeout_ms=1000).list_semantics
    return schema, sigma, sqls, ordered


def try_databases(schema, active, sqls, ordered, opt, rng, want):
    """Run both queries on random databases that satisfy ``active``; ``want(inst, o1, o2)`` selects
    the ones to report. Returns (status, databases run, first hit)."""
    ses = Session(opt['dbms'], schema, active, sqls, ordered)
    try:
        err = ses.static_error()
        if err:
            return 'inconclusive', 0, err[:160]
        dom, order, ran, seen = domains(schema, sqls, active), table_order(schema, active), 0, set()
        for _ in range(opt['count']):
            inst = generate(rng, schema, active, dom, order, opt['bound'])
            key = json.dumps(inst, sort_keys=True, default=str)
            if inst is None or key in seen:
                continue
            seen.add(key)
            try:
                o1, o2 = ses.outcomes(inst)
            except Exception:  # noqa: BLE001  (the DBMS rejects the instance)
                continue
            ran += 1
            if want(inst, o1, o2):
                return 'hit', ran, inst
        return 'agrees', ran, None
    finally:
        ses.close()


def complete(pair, row, _, opt, rng):
    from flipsql.validate import validate
    schema, sigma, sqls, ordered = prepare(pair)
    by = {str(a): a for a in sigma}
    family = [frozenset(m['removed']) for m in row['mcs']]
    sets = hitting_sets(family, opt['sets'])
    rng.shuffle(sets)
    out = collections.Counter()
    for h in sets[:opt['sets']]:
        active = [by[a] for a in sorted(h)]

        def differs(inst, o1, o2):
            return o1 != o2 and validate(schema, inst, *sqls, active, ordered=ordered, dbms=opt['dbms']).confirmed
        st, ran, hit = try_databases(schema, active, sqls, ordered, opt, rng, differs)
        out[st] += 1
        out['databases'] += ran
        if st == 'hit':
            return {'status': 'MISSING', 'kept': sorted(h), 'instance': hit, 'counts': dict(out)}
    return {'status': 'agrees' if out['agrees'] else 'inconclusive', 'counts': dict(out)}


def blocked(pair, row, srow, opt, rng):
    from flipsql import strengthen as S
    from flipsql.candidates import template_pool
    from flipsql.convert import referenced_tables
    schema, sigma, sqls, ordered = prepare(pair)
    pool = template_pool(schema, *sqls, sigma)
    rejected = []
    orc = S._Oracles(schema, *sqls, sigma, pool, 2, 20000)
    ask = orc.adm.admissible

    def recording(active, *a, **kw):
        w = ask(active, *a, **kw)
        if w is None:
            rejected.append(list(active))
            if len(rejected) >= 40:
                raise TimeoutError
        return w
    orc.adm.admissible = recording
    try:
        S.strengthen(schema, *sqls, sigma, pool, n0=1, n_max=2, M=2, oracles=orc)
    except TimeoutError:
        pass
    tables = referenced_tables(schema, *sqls)
    rng.shuffle(rejected)
    out = collections.Counter()
    empty = repr([])

    def nonempty(inst, o1, o2):
        return all(inst[t] for t in tables) and any(repr(o) != empty and not isinstance(o, str) for o in (o1, o2))
    for active in rejected[:opt['sets']]:
        st, ran, hit = try_databases(schema, active, sqls, ordered, opt, rng, nonempty)
        out[st] += 1
        out['databases'] += ran
        if st == 'hit':
            return {'status': 'WRONGLY REJECTED', 'set': [str(a) for a in active if a not in sigma], 'instance': hit, 'counts': dict(out)}
    return {'status': 'agrees' if out['agrees'] else 'none rejected' if not rejected else 'inconclusive', 'counts': dict(out)}


def admissible(pair, row, srow, opt, rng):
    from flipsql import FlipChecker
    from flipsql import atoms as A
    from flipsql.candidates import template_pool
    from flipsql.convert import referenced_tables
    from flipsql.validate import validate
    schema, sigma, sqls, ordered = prepare(pair)
    by = {str(a): a for a in template_pool(schema, *sqls, sigma)}
    active = sigma + [by[a] for a in srow['alg2']['add']]
    inst = FlipChecker(schema, *sqls, active, bound=2, timeout_ms=60000).admissible(active)
    if inst is None:
        return {'status': 'NOT ADMISSIBLE'}
    if A.violated(active, inst) or not all(inst[t] for t in referenced_tables(schema, *sqls)):
        return {'status': 'BAD DATABASE', 'instance': inst}
    v = validate(schema, inst, *sqls, active, ordered=ordered, dbms=opt['dbms'])
    if v.status == 'inconclusive':
        return {'status': 'inconclusive'}
    if v.status == 'violates':
        return {'status': 'BAD DATABASE', 'instance': inst, 'violated': v.violated_atoms}
    empty = all(not o for o in (v.outcome1, v.outcome2))
    return {'status': 'EMPTY RESULT' if empty else 'agrees', **({'instance': inst} if empty else {}),
            'same': v.outcome1 == v.outcome2}


def vacuous(pair, row, srow, opt, rng):
    from flipsql import FlipChecker
    schema, sigma, sqls, _ = prepare(pair)
    active = sigma if row['status'] == 'relaxed' else []
    out = {}
    for n in range(2, opt['bound'] + 1):
        ch = FlipChecker(schema, *sqls, active, bound=n, timeout_ms=100000)
        out[f'n{n}'] = 'non-empty' if ch.admissible(active, tables=[]) is not None else 'always empty'
        if out[f'n{n}'] == 'non-empty':
            break
    return {'status': out['n2'], **out, 'answer': row['status']}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['complete', 'blocked', 'admissible', 'vacuous'])
    for a in ('bench', 'relax', 'strengthen', 'out'):
        ap.add_argument(a)
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--sample', type=int, default=None)
    ap.add_argument('--count', type=int, default=150, help='random databases per set')
    ap.add_argument('--sets', type=int, default=6, help='sets per pair')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--seed', type=int, default=0)
    runner.add_arguments(ap, workers=24, timeout=300)
    a = ap.parse_args()
    runner.set_dialect(a.bench, a.dbms)
    pairs = [json.loads(line) for line in open(a.bench)]
    rel = {r['line']: r for r in read(a.relax) if int(r.get('bound', 2)) == 2}
    st = {r['line']: r for r in read(a.strengthen)}
    lines = [i for i, r in rel.items() if r['status'] == 'relaxed'] if a.mode == 'complete' else \
        [i for i, r in rel.items() if r['status'] in ('relaxed', 'eq_without_constraints')] if a.mode == 'vacuous' else \
        [i for i, r in st.items() if r['status'] == 'strengthened'] if a.mode == 'admissible' else \
        [i for i, r in st.items() if r['status'] in ('strengthened', 'no_admissible_answer') and r.get('blocked')]
    only = runner.parse_only(a.only)
    lines = sorted(lines if only is None else set(lines) & set(only))
    if a.sample and a.sample < len(lines):
        lines = sorted(random.Random(a.seed).sample(lines, a.sample))
    opt = dict(count=a.count, sets=a.sets, bound=a.bound, dbms=a.dbms)
    fn = globals()[a.mode]
    runner.run(lines, lambda i: fn(pairs[i], rel[i], st.get(i), opt, random.Random(f'{a.seed}/{a.mode}/{i}')), a.out,
               workers=a.workers, timeout=a.timeout, key=lambda i: i, record_key=lambda r: r['line'],
               decorate=lambda i, r: r.update(line=i, file=pairs[i].get('file')), shard_spec=a.shard, resume=a.resume)
    rs = read(a.out)
    dbs = sum(r.get('counts', {}).get('databases', 0) for r in rs)
    print(a.mode, len(rs), 'pairs', dict(collections.Counter(r['status'] for r in rs)), dbs, 'databases')


if __name__ == '__main__':
    main()
