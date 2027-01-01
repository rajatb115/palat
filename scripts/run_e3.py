# SPDX-License-Identifier: MIT
"""E3: scalability and ablations on synthetic families.

Families (theory section of the paper):
  setcover m n   strengthening; Q1 = SELECT X FROM T, Q2 = ... WHERE X IS NULL OR X NOT IN (1..m),
                 pool CHK(X NOT IN S_i) for n random sets (Theorem "minimum strengthening")
  2cnf v c       relaxation; X(X1..Xv), Q2 drops the rows with every Xi in {0,1}, Sigma = one
                 CHECK per clause of an unsatisfiable random 2-CNF (Theorem "minimum relaxation")
  chain k p      join elimination over a chain of k joins (T0 -> T1 -> ... -> Tk), p padding
                 columns per table (selected, with NOT NULL in Sigma): relaxation with Sigma =
                 keys, foreign keys and NOT NULL; strengthening from Sigma = padding only
Methods: strengthening - Algorithm 2, its ablations (strengthen.ABLATIONS), B1 exhaustive,
B2 greedy; relaxation - Algorithm 1, MaxSMT minimum, enumeration of all MCSs, B1 exhaustive.
Each (instance, method) runs in its own process with a timeout.

Usage:
  python scripts/run_e3.py OUT [--workers 12] [--timeout 300] [--families setcover,2cnf,chain_relax,chain_strengthen]
      [--shard K/N] [--resume]
  python scripts/run_e3.py --summarize OUT
"""
import argparse
import collections
import itertools
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import atoms as A  # noqa: E402

N_BOUND = 2


# ---------------------------------------------------------------- instances
def setcover(m, n, seed, density=0.3):
    rnd = random.Random(seed * 1000 + m * 31 + n)
    sets = [sorted(j for j in range(1, m + 1) if rnd.random() < density) for _ in range(n)]
    for j in range(1, m + 1):  # every element is covered
        if not any(j in s for s in sets):
            rnd.choice(sets).append(j)
    sets = list(dict.fromkeys(tuple(sorted(set(s))) or (rnd.randint(1, m),) for s in sets))  # distinct atoms
    schema = {'T': {'X': 'INT'}}
    q1 = 'SELECT X FROM T'
    q2 = 'SELECT X FROM T WHERE X IS NULL OR X NOT IN (' + ', '.join(map(str, range(1, m + 1))) + ')'
    pool = [A.Check('T', A.Neg(A.InList(A.Col('X'), tuple(s)))) for s in sets]
    return dict(schema=schema, q1=q1, q2=q2, sigma=[], pool=pool, optimum=_set_cover_optimum(m, sets))


def _set_cover_optimum(m, sets):
    """Minimum number of sets covering 1..m (brute force by size, bitmasks)."""
    full = (1 << m) - 1
    masks = [sum(1 << (j - 1) for j in s) for s in sets]
    for k in range(1, len(sets) + 1):
        for combo in itertools.combinations(masks, k):
            acc = 0
            for x in combo:
                acc |= x
            if acc == full:
                return k
    return None


def _unsatisfied(v, clauses):
    """For every assignment of v variables, the number of clauses it falsifies."""
    for bits in range(1 << v):
        yield sum(not any(((bits >> i) & 1) == pos for i, pos in cl) for cl in clauses)


def two_cnf(v, c, seed):
    rnd = random.Random(seed * 1000 + v * 31 + c)
    for _ in range(1000):
        clauses = []
        for _ in range(c):
            a, b = rnd.sample(range(v), 2)
            clauses.append(((a, rnd.random() < 0.5), (b, rnd.random() < 0.5)))
        clauses = list(dict.fromkeys(clauses))
        if min(_unsatisfied(v, clauses)) > 0:
            break
    else:
        return None
    cols = [f'X{i + 1}' for i in range(v)]
    schema = {'X': {col: 'INT' for col in cols}}
    q1 = 'SELECT ' + ', '.join(cols) + ' FROM X'
    q2 = q1 + ' WHERE ' + ' OR '.join(f'{col} IS NULL OR {col} NOT IN (0, 1)' for col in cols)
    sigma = [A.Check('X', A.BoolOp('or', tuple(A.Cmp('eq', A.Col(cols[i]), A.Const(1 if pos else 0))
                                             for i, pos in cl))) for cl in clauses]
    return dict(schema=schema, q1=q1, q2=q2, sigma=sigma, pool=[], optimum=min(_unsatisfied(v, clauses)))


def chain(k, p, strengthen_mode):
    tables = [f'T{i}' for i in range(k + 1)]
    pad = [f'C{j}' for j in range(1, p + 1)]
    schema = {t: {'ID': 'INT', 'P': 'INT', 'V': 'INT', **{c: 'INT' for c in pad}} for t in tables}
    sel = ', '.join(f'T0.{c}' for c in ['V'] + pad)
    joins = ' '.join(f'JOIN T{i + 1} ON T{i}.P = T{i + 1}.ID' for i in range(k))
    q1, q2 = f'SELECT {sel} FROM T0 {joins}', f'SELECT {sel} FROM T0'
    link = []
    for i in range(k):
        link += [A.NotNull(f'T{i}', 'P'), A.Inclusion(f'T{i}', ('P',), f'T{i + 1}', ('ID',)),
                 A.Unique(f'T{i + 1}', ('ID',))]
    padding = [A.NotNull('T0', c) for c in pad]
    if strengthen_mode:
        from flipsql.candidates import template_pool
        return dict(schema=schema, q1=q1, q2=q2, sigma=padding,
                    pool=template_pool(schema, q1, q2, padding), optimum=3 * k)
    return dict(schema=schema, q1=q1, q2=q2, sigma=link + padding, pool=[], optimum=1)


GRID = {
    'setcover': [dict(m=m, n=n, seed=s) for m in (4, 8, 16, 24) for n in (4, 8, 16, 24, 32) for s in range(3)],
    '2cnf': [dict(v=v, c=3 * v, seed=s) for v in (4, 6, 8, 10, 12, 14, 16) for s in range(3)],
    'chain_relax': [dict(k=k, p=p) for k in (1, 2, 3, 4, 5) for p in (0, 4, 8, 16)],
    'chain_strengthen': [dict(k=k, p=p) for k in (1, 2, 3, 4, 5) for p in (0, 4, 8)],
}
STRENGTHEN_METHODS = ['alg2'] + ['alg2-' + a for a in
                                 ('no_kill_sets', 'no_doubling', 'no_admissibility', 'greedy_hs', 'no_incremental')] + ['b1', 'b2']
RELAX_METHODS = ['alg1', 'maxsmt', 'enum', 'b1']


def build(family, params):
    if family == 'setcover':
        return setcover(**params)
    if family == '2cnf':
        return two_cnf(**params)
    return chain(params['k'], params['p'], family == 'chain_strengthen')


def run_one(family, params, method, timeout_s):
    from flipsql import FlipChecker
    from flipsql.baselines import b1_exhaustive_relax, b1_exhaustive_strengthen, b2_greedy_strengthen
    from flipsql.relax import enumerate_minimal_relaxations, minimal_relax, minimum_relax
    from flipsql.strengthen import _Oracles, strengthen
    inst = build(family, params)
    if inst is None:
        return {'status': 'no_instance'}
    t0 = time.time()
    s, q1, q2, sigma, pool = inst['schema'], inst['q1'], inst['q2'], inst['sigma'], inst['pool']
    out = {'n_sigma': len(sigma), 'n_pool': len(pool), 'optimum': inst['optimum']}
    deadline = time.time() + timeout_s - 5
    if family in ('setcover', 'chain_strengthen'):
        if method.startswith('alg2'):
            ab = [method.split('-', 1)[1]] if '-' in method else []
            r = strengthen(s, q1, q2, sigma, pool, n0=1, n_max=N_BOUND, M=N_BOUND, ablate=ab)
            out.update(status=r.status, size=len(r.delta), calls=r.calls, iterations=r.iterations,
                       kill_sets=r.kill_sets)
            if 'no_admissibility' in ab and r.status == 'Bounded':
                ch = FlipChecker(s, q1, q2, sigma + r.delta, bound=N_BOUND)
                out['admissible'] = ch.admissible(sigma + r.delta) is not None
        else:
            orc = _Oracles(s, q1, q2, sigma, pool, N_BOUND)
            fn = b1_exhaustive_strengthen if method == 'b1' else b2_greedy_strengthen
            r = fn(orc, sigma, pool, N_BOUND, deadline=deadline)
            out.update(status=r['status'], size=len(r['answer']), calls=r['calls'])
    else:
        ch = FlipChecker(s, q1, q2, sigma, bound=N_BOUND)
        build_s = time.time() - t0
        if method == 'alg1':
            r = minimal_relax(ch, sigma)
            out.update(status='found', size=len(r.removed))
        elif method == 'maxsmt':
            r = minimum_relax(ch, sigma)
            out.update(status='found', size=len(r.removed))
        elif method == 'enum':
            rs = enumerate_minimal_relaxations(ch, sigma, limit=500)
            out.update(status='found', n_mcs=len(rs), size=min((len(m) for m, _ in rs), default=None))
        else:
            r = b1_exhaustive_relax(ch, sigma, deadline=deadline, all_minimal=False)
            out.update(status=r['status'], size=len(r['answer']))
        out.update(calls=ch.stats.calls, build_s=round(build_s, 3))
    out['secs'] = round(time.time() - t0, 3)
    return out


def summarize(path):
    recs = list(map(json.loads, open(path)))
    by = collections.defaultdict(list)
    for r in recs:
        key = {'setcover': ('n', 'm'), '2cnf': ('v',), 'chain_relax': ('k', 'p'),
               'chain_strengthen': ('k', 'p')}[r['family']]
        by[(r['family'], tuple(r['params'][k] for k in key), r['method'])].append(r)
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None  # noqa: E731
    print(f'# {path}: {len(recs)} runs')
    print(f'{"family":18s} {"params":10s} {"method":22s} {"ok":>5s} {"secs":>8s} {"calls":>7s} {"size/opt":>8s}')
    for (fam, params, method), rs in sorted(by.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        ok = [r for r in rs if r.get('status') in ('Bounded', 'found')]
        ratio = [r['size'] / r['optimum'] for r in ok if r.get('size') is not None and r.get('optimum')]
        extra = ''
        if any('admissible' in r for r in ok):
            extra = f'  inadmissible {sum(not r["admissible"] for r in ok if "admissible" in r)}'
        print(f'{fam:18s} {str(params):10s} {method:22s} {len(ok):2d}/{len(rs):<2d} '
              f'{med([r["secs"] for r in ok]) or 0:8.2f} {med([r.get("calls", 0) for r in ok]) or 0:7d} '
              f'{(sum(ratio) / len(ratio)) if ratio else float("nan"):8.2f}{extra}')


def main():
    from flipsql import runner
    if len(sys.argv) > 2 and sys.argv[1] == '--summarize':
        summarize(sys.argv[2])
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--families', default='setcover,2cnf,chain_relax,chain_strengthen')
    runner.add_arguments(ap, workers=12, timeout=300, only=False)
    args = ap.parse_args()
    tasks = []
    for fam in args.families.split(','):
        methods = RELAX_METHODS if fam in ('2cnf', 'chain_relax') else STRENGTHEN_METHODS
        tasks += [(fam, p, m) for p in GRID[fam] for m in methods]
    key = lambda t: (t[0], json.dumps(t[1], sort_keys=True), t[2])  # noqa: E731

    def decorate(t, res):
        res.update(family=t[0], params=t[1], method=t[2])

    runner.run(tasks, lambda t: run_one(*t, args.timeout), args.out, workers=args.workers, timeout=args.timeout,
               key=key, record_key=lambda r: (r['family'], json.dumps(r['params'], sort_keys=True), r['method']),
               decorate=decorate, on_timeout=lambda t, r: {'status': 'timeout', 'secs': args.timeout},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
