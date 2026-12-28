# SPDX-License-Identifier: MIT
"""Realizable flips (RQ1): which reported flips are schemas that SQL DDL can declare?

RQ1 works on single atoms: a minimal relaxation may drop a key and keep a foreign key that
references it, and a strengthening may add an inclusion without a key on its target.
This script reports the realizable variant.

Relaxation needs no solver: the minimal realizable relaxations are the inclusion-minimal
closures of the minimal relaxations, where the closure adds every inclusion atom whose
target loses its last uniqueness atom (supplement, Prop. "Realizable relaxations"). An
inclusion atom whose target has no uniqueness atom in Sigma to begin with stays as declared.
The witness of a minimal relaxation is a witness of its closure, which keeps fewer atoms.

Strengthening: a realizable answer of the same weight is Algorithm 2's answer itself when
every inclusion it adds has a key on its target; the other pairs are rerun with
realizable=True (hitting sets in which an added inclusion implies a uniqueness atom on its
target).

Usage:
  python scripts/realizable.py strengthen BENCH RELAX STRENGTHEN OUT --dbms D [--workers 16]
      [--timeout 600] [--fresh-retry 10] [--shard K/N] [--resume]    (the reruns)
  python scripts/realizable.py check BENCH RELAX --sample 200 [--workers 16]
      (compares the closures with the solver's realizable enumeration)
  python scripts/realizable.py summarize RESULTS_DIR
      (reads {b}_relax, {b}_strengthen and {b}_realizable .jsonl.gz)
"""
import argparse
import collections
import gzip
import json
import multiprocessing as mp
import os
import random
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

_IND = re.compile(r'IND\(([^.()]+)\.([^ ()]+) <= ([^.()]+)\.([^ ()]+)\)$')
_UQ = re.compile(r'UQ=?\(([^.()]+)\.([^()]+)\)$')


def load(path):
    op = gzip.open if path.endswith('.gz') else open
    with op(path, 'rt') as f:
        return [json.loads(line) for line in f if line.strip()]


def target(atom):
    """(table, columns) an inclusion atom references, or None. Atoms are strings."""
    m = _IND.match(atom)
    return (m.group(3), m.group(4)) if m else None


def key(atom):
    """(table, columns) of a uniqueness atom, or None."""
    m = _UQ.match(atom)
    return (m.group(1), m.group(2)) if m else None


def keys(atoms):
    return {key(a) for a in atoms} - {None}


def closure(sigma, removed):
    had, have = keys(sigma), keys(a for a in sigma if a not in removed)
    return frozenset(removed) | {a for a in sigma if target(a) in had - have}


def realizable_relaxations(rec):
    cs = {closure(rec['sigma'], m['removed']) for m in rec['mcs']}
    return {c for c in cs if not any(d < c for d in cs)}


def lacks_key(sigma, delta):
    """Does an inclusion atom of delta have no uniqueness atom on its target?"""
    have = keys([*sigma, *delta])
    return any(target(a) is not None and target(a) not in have for a in delta)


def at2(rows):
    return {r['line']: r for r in rows if int(r.get('bound', 2)) == 2}


# ---------------------------------------------------------------- strengthening reruns
def rerun(pair, *args):
    from flipsql import runner
    return runner.exact_round_if(lambda r: r['status'] == 'witness_refuted', lambda: rerun_pair(pair, *args), pair['pair'])


def rerun_pair(pair, timeout_ms, retry_ms, dbms):
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.strengthen import WitnessRefuted, _Oracles, strengthen
    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    pool = template_pool(schema, sql1, sql2, sigma)
    orc = _Oracles(schema, sql1, sql2, sigma, pool, 2, timeout_ms, dbms=dbms, fresh_retry_ms=retry_ms)
    try:
        r = strengthen(schema, sql1, sql2, sigma, pool, n0=1, n_max=2, M=2, realizable=True,
                       timeout_ms=timeout_ms, oracles=orc)
    except WitnessRefuted as e:
        return {'status': 'witness_refuted', 'error': e.status}
    return {'status': r.status, 'add': sorted(map(str, r.delta)), 'calls': r.calls, 'blocked': r.blocked,
            'validation': dict(orc.validation)}


def run_strengthen(args):
    from flipsql import runner
    pairs = load(args.bench)
    rel = at2(load(args.relax))
    recs = {r['line']: r for r in load(args.strengthen) if r['status'] == 'strengthened'}
    lines = [i for i, r in sorted(recs.items()) if lacks_key(rel[i]['sigma'], r['alg2']['add'])]
    print(f'{len(recs)} strengthened pairs, {len(lines)} with an added inclusion that lacks a key')
    runner.run(lines, lambda i: rerun(pairs[i], args.timeout * 1000, args.fresh_retry * 1000, args.dbms), args.out,
               workers=args.workers, timeout=args.timeout, key=lambda i: i, record_key=lambda r: r['line'],
               decorate=lambda i, res: res.update(line=i, alg2=recs[i]['alg2']['add']),
               shard_spec=args.shard, resume=args.resume)


# ---------------------------------------------------------------- closures versus solver
def _compare(task):
    pair, rec = task
    from flipsql import FlipChecker
    from flipsql.convert import convert, restrict
    from flipsql.relax import enumerate_minimal_relaxations
    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    try:
        ch = FlipChecker(schema, sql1, sql2, sigma, bound=2, timeout_ms=120_000, fresh_retry_ms=10_000)
        got = {frozenset(map(str, m)) for m, _ in enumerate_minimal_relaxations(ch, sigma, realizable=True)}
    except TimeoutError:
        return rec['line'], 'timeout'
    return rec['line'], 'equal' if got == realizable_relaxations(rec) else 'DIFFERENT'


def run_check(args):
    pairs = load(args.bench)
    rows = [r for r in at2(load(args.relax)).values() if r['status'] == 'relaxed'
            and all(target(a) is None or target(a) in keys(r['sigma']) for a in r['sigma'])]  # realizable Sigma
    changed = [r for r in rows if realizable_relaxations(r) != {frozenset(m['removed']) for m in r['mcs']}]
    rnd = random.Random(0)
    sample = rnd.sample(changed, min(args.sample, len(changed)))
    with mp.get_context('fork').Pool(args.workers, maxtasksperchild=1) as pool:
        res = pool.map(_compare, [(pairs[r['line']], r) for r in sample], chunksize=1)
    print(f'{args.relax}: {len(rows)} relaxed pairs with a realizable Sigma, {len(changed)} whose relaxations change; '
          f'sample of {len(sample)}: {dict(collections.Counter(s for _, s in res))}')
    for i, s in res:
        if s == 'DIFFERENT':
            print('  different:', i)


# ---------------------------------------------------------------- summary
def summarize(d):
    pct = lambda a, b: f'{a} ({100 * a / max(b, 1):.1f}%)'  # noqa: E731
    for b in ('leetcode', 'calcite', 'bird_declared', 'bird_spotit'):
        rel = at2(load(os.path.join(d, f'{b}_relax.jsonl.gz')))
        rs = [r for r in rel.values() if r['status'] == 'relaxed']
        atom = [[frozenset(m['removed']) for m in r['mcs']] for r in rs]
        real = [realizable_relaxations(r) for r in rs]
        n, m = sum(map(len, atom)), sum(map(len, real))
        ones = lambda xs: sum(len(c) == 1 for x in xs for c in x)  # noqa: E731
        one_drop = sum(len(c) == 1 or (len(keys(c)) == 1 and all(key(a) or target(a) in keys(c) for a in c))
                       for x in real for c in x)
        bad = sum(closure(r['sigma'], c) != c for r, x in zip(rs, atom) for c in x)
        print(f'# {b}: {len(rs)} relaxed pairs')
        print(f'  minimal relaxations over atoms: {n}, of size 1 {pct(ones(atom), n)}; '
              f'not realizable (a kept foreign key loses its key) {pct(bad, n)}')
        print(f'  minimal realizable relaxations: {m}, of size 1 {pct(ones(real), m)}; '
              f'one atom, or one key with the foreign keys that reference it {pct(one_drop, m)}')
        print(f'  sizes {dict(sorted(collections.Counter(len(c) for x in real for c in x).items()))}; '
              f'pairs whose minimum grows {pct(sum(min(map(len, x)) > min(map(len, a)) for x, a in zip(real, atom)), len(rs))}')
        st = [r for r in load(os.path.join(d, f'{b}_strengthen.jsonl.gz')) if r['status'] == 'strengthened']
        need = {r['line'] for r in st if lacks_key(rel[r['line']]['sigma'], r['alg2']['add'])}
        print(f'  strengthened {len(st)}; Algorithm 2 adds an inclusion without a key on its target: {pct(len(need), len(st))}')
        path = os.path.join(d, f'{b}_realizable.jsonl.gz')
        if not os.path.exists(path):
            continue
        out = {r['line']: r for r in load(path)}
        assert set(out) == need, 'reruns and strengthening file do not match'
        ok = [r for r in out.values() if r['status'] == 'Bounded']
        assert not any(lacks_key(rel[r['line']]['sigma'], r['add']) for r in ok)
        grow = collections.Counter(len(r['add']) - len(r['alg2']) for r in ok)
        print(f'  rerun with realizable answers only: {dict(collections.Counter(r["status"] for r in out.values()))}; '
              f'atoms more than Algorithm 2: {dict(sorted(grow.items()))}; '
              f'strengthened by a realizable answer {pct(len(st) - len(need) + len(ok), len(st))} of the strengthened pairs')


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='mode', required=True)
    s = sub.add_parser('strengthen')
    for a in ('bench', 'relax', 'strengthen', 'out'):
        s.add_argument(a)
    s.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    s.add_argument('--fresh-retry', type=int, default=10, metavar='S')
    runner.add_arguments(s, workers=16, timeout=600, only=False)
    c = sub.add_parser('check')
    c.add_argument('bench')
    c.add_argument('relax')
    c.add_argument('--sample', type=int, default=200)
    c.add_argument('--workers', type=int, default=16)
    m = sub.add_parser('summarize')
    m.add_argument('results')
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    if args.mode == 'strengthen':
        run_strengthen(args)
    elif args.mode == 'check':
        run_check(args)
    else:
        summarize(args.results)


if __name__ == '__main__':
    main()
