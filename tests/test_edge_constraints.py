# SPDX-License-Identifier: MIT
"""Borderline constraint sets and searches: every constraint kind on all tiny databases with NULLs (formula,
Python and DBMS must agree), and the searches on empty, duplicate, contradictory and cyclic constraint sets,
against brute force."""
import itertools
import os

import pytest

from flipsql import FlipChecker, minimal_relax
from flipsql import atoms as A
from flipsql.convert import convert
from flipsql.relax import all_minimal_relaxations_bruteforce, enumerate_minimal_relaxations, minimum_relax
from flipsql.strengthen import all_minimal_sufficient_bruteforce, enumerate_strengthenings, strengthen

S = {'R': {'A': 'INT', 'B': 'INT'}, 'S': {'A': 'INT', 'B': 'INT'}}
c, v = A.Col, A.Const
NN, UQ = A.NotNull('R', 'A'), A.Unique('R', ('A',))
ATOMS = [
    NN, UQ, A.Unique('R', ('A',), nulls_distinct=False), A.Unique('R', ('A', 'B')), A.Unique('R', ('A', 'B'), nulls_distinct=False),
    A.Inclusion('R', ('A',), 'S', ('A',)), A.Inclusion('R', ('A',), 'R', ('B',)), A.Inclusion('R', ('A', 'B'), 'S', ('A', 'B')),
    A.Inclusion('R', ('A', 'B'), 'S', ('B', 'A')), A.Inclusion('R', ('A',), 'R', ('A',)),
    A.Check('R', A.Cmp('lt', c('A'), c('B'))), A.Check('R', A.Cmp('neq', c('A'), v(0))), A.Check('R', A.Cmp('eq', c('A'), c('A'))),
    A.Check('R', A.InList(c('A'), (0,))), A.Check('R', A.InList(c('A'), (0, 1))), A.Check('R', A.Between(c('A'), 0, 0)), A.Check('R', A.Between(c('A'), 1, 0)),
]


def databases():
    values = (None, 0, 1)
    rows = [dict(A=a, B=b) for a in values for b in values]
    for r in itertools.chain(([],), ([x] for x in rows), (list(p) for p in itertools.combinations_with_replacement(rows, 2))):
        for s in ([], [rows[4]], [rows[1], rows[8]], [rows[0], rows[5]]):
            yield {'R': r, 'S': s}


@pytest.fixture(scope='module')
def checker():
    return FlipChecker(S, 'SELECT R.A FROM R, S', 'SELECT R.B FROM R, S', ATOMS, bound=2, timeout_ms=30000)


@pytest.mark.parametrize('dbms', ['sqlite', 'postgres', 'mysql'])
def test_every_constraint_on_every_tiny_database(checker, dbms):
    """formula == atoms.holds == what the DBMS says when the constraint is declared on the filled tables"""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
    from conformance_check import Fixer
    from z3 import Solver, sat
    from flipsql._verieql import Z3_CONTEXT
    from flipsql.validate import BACKENDS, _load
    try:
        BACKENDS[dbms]().__enter__().__exit__(None, None, None)
    except Exception:  # noqa: BLE001
        pytest.skip(f'no {dbms}')
    solver = Solver(ctx=Z3_CONTEXT)
    solver.add(*checker.env.DBMS_facts)
    fixer, judged = Fixer(checker, dbms), 0
    dbs = list(databases())
    for i, inst in enumerate(dbs):
        if dbms != 'sqlite' and i % 9:  # one CREATE TABLE per constraint: slow on the servers
            continue
        solver.push()
        solver.add(*fixer.facts(inst))
        assert solver.check() == sat
        for a in ATOMS:
            holds = a.holds(inst)
            assert (solver.check(checker.encoded[a]) == sat) == holds, (str(a), inst)
            with BACKENDS[dbms]() as db:
                declared, _, violated = _load(db, S, inst, [a])
            if declared or violated:
                judged += 1
                assert bool(declared) == holds, (dbms, str(a), inst, violated)
        solver.pop()
    assert judged > 100


KEY = 'SELECT DISTINCT A FROM R', 'SELECT A FROM R'
JOIN = 'SELECT R.B FROM R JOIN S ON R.A = S.A', 'SELECT B FROM R'
FALSE = A.Check('R', A.Cmp('lt', c('A'), c('A')))
IND, UQS = A.Inclusion('R', ('A',), 'S', ('A',)), A.Unique('S', ('A',))
RELAX = [
    (KEY, []), (KEY, [UQ]), (KEY, [NN, UQ]), (KEY, [UQ, A.Unique('R', ('A',), nulls_distinct=False)]), (KEY, [NN, UQ, A.Unique('R', ('A', 'B'))]),
    (KEY, [NN, FALSE, UQ]),                                                                  # NN and FALSE: R is empty
    (KEY, [A.Check('R', A.InList(c('A'), (1,))), NN, UQ]), (KEY, [A.Unique('R', ('B',)), UQ, NN]),
    (JOIN, [NN, IND, UQS]), (JOIN, [NN, IND, UQS, A.NotNull('S', 'A'), A.Inclusion('S', ('A',), 'R', ('A',))]),        # a cycle of inclusions
    (JOIN, [NN, IND, UQS, A.Inclusion('R', ('A',), 'R', ('B',))]),                          # a reference to the same table
    (('SELECT A FROM R', 'SELECT A FROM R'), [NN, UQ]), (('SELECT A FROM R', 'SELECT B FROM R'), [NN]),
    (('SELECT A FROM R', 'SELECT B FROM R'), [A.Check('R', A.Cmp('eq', c('A'), c('B'))), NN, A.NotNull('R', 'B')]),
    (('SELECT A FROM R WHERE A = A', 'SELECT A FROM R'), [NN]), (('SELECT A FROM R WHERE 1 = 0', 'SELECT A FROM R'), [NN, FALSE]),
]


@pytest.mark.parametrize('n', [1, 2])
@pytest.mark.parametrize('k', range(len(RELAX)))
def test_relaxations_equal_brute_force(k, n):
    (q1, q2), sigma = RELAX[k]
    ch = FlipChecker(S, q1, q2, sigma, bound=n, timeout_ms=30000)
    if ch.separating(sigma) is not None:
        assert [set(m) for m, _ in enumerate_minimal_relaxations(ch, sigma)] == [set()]
        assert minimal_relax(ch, sigma).status == minimum_relax(ch, sigma).status == 'already_neq'
        return
    want = {frozenset(m) for m in all_minimal_relaxations_bruteforce(ch, sigma)}
    got = enumerate_minimal_relaxations(ch, sigma)
    assert {m for m, _ in got} == want and len(got) == len(want)
    one, least = minimal_relax(ch, sigma), minimum_relax(ch, sigma)
    if not want:
        assert one.status == least.status == 'infeasible'
        return
    assert frozenset(one.removed) in want and len(least.removed) == min(map(len, want))
    for m, w in got:  # the witness satisfies exactly what is kept, and some removed constraint is violated
        assert not A.violated([a for a in sigma if a not in m], w.instance) and A.violated(list(m), w.instance)


POOL = [NN, UQ, IND, UQS, A.NotNull('S', 'A'), A.Check('R', A.Cmp('eq', c('A'), c('B'))), A.Check('R', A.Cmp('gt', c('A'), v(5)))]
STRENGTHEN = [
    (KEY, [], POOL), (KEY, [NN], POOL), (KEY, [], []), (KEY, [NN, UQ], POOL), (JOIN, [], POOL), (JOIN, [IND], POOL),
    (('SELECT A FROM R', 'SELECT B FROM R'), [], POOL), (('SELECT A FROM R WHERE A < 3', 'SELECT A FROM R WHERE 1 = 0'), [], POOL),
    (('SELECT A FROM R', 'SELECT A FROM R'), [], POOL), (('SELECT A FROM R', 'SELECT A + 1 AS A FROM R'), [], POOL),
]


@pytest.mark.parametrize('k', range(len(STRENGTHEN)))
def test_strengthenings_equal_brute_force(k):
    (q1, q2), sigma, pool = STRENGTHEN[k]
    best = strengthen(S, q1, q2, sigma, pool, n_max=2, M=2, timeout_ms=30000)
    if FlipChecker(S, q1, q2, sigma, bound=2, timeout_ms=30000).separating(sigma) is None:
        assert best.status == 'already_eq' and best.delta == []
        return
    want = {frozenset(d) for d in all_minimal_sufficient_bruteforce(S, q1, q2, sigma, pool, N=2, M=2)}
    found, info = enumerate_strengthenings(S, q1, q2, sigma, pool, N=2, M=2, timeout_ms=30000)
    assert set(found) == want and len(found) == len(want) and info['stop'] != 'limit'
    if want:
        assert best.status == 'Bounded' and frozenset(best.delta) in want and len(best.delta) == min(map(len, want))
    else:
        assert best.status == 'Infeasible'


def test_a_timeout_is_never_an_answer():
    """With 1 ms the solver may finish or not; if it answers, the answer is the right one."""
    pairs = [(KEY, [NN, UQ], True), (JOIN, [NN, IND, UQS], True), (KEY, [NN], False), (JOIN, [IND, UQS], False)]
    late = 0
    for (q1, q2), sigma, equal in pairs:
        for retry in (None, 1):
            ch = FlipChecker(S, q1, q2, sigma, bound=3, timeout_ms=1, fresh_retry_ms=retry)
            for _ in range(3):
                try:
                    assert (ch.separating(sigma) is None) is equal
                except TimeoutError:
                    late += 1
    assert late >= 0


def test_bounds():
    """N = 1 cannot see duplicates; larger bounds do; no rows at all is not a bound."""
    assert FlipChecker(S, *KEY, [], bound=1).separating([]) is None
    assert FlipChecker(S, *KEY, [], bound=2).separating([]) is not None
    for bad in (0, -1):
        with pytest.raises(Exception):
            FlipChecker(S, *KEY, [], bound=bad)


def test_convert_corners():
    assert convert(None).atoms == convert([]).atoms == []
    one = {'not_null': {'value': 'R__A'}}
    assert convert([one, one]).atoms == [NN]  # a duplicate counts once
    key = convert([{'primary': [{'value': 'R__A'}, {'value': 'R__B'}]}]).atoms
    assert set(key) == {A.Unique('R', ('A', 'B')), NN, A.NotNull('R', 'B')}
    for odd in ({'primary': [{'value': 'R__A'}, {'value': 'S__A'}]}, {'gt': [{'value': 'R__A'}, {'value': 'S__A'}]}, {'unknown': 1},
                {'foreign': [{'value': 'R__A'}, {'value': 'S__A'}, {'value': 'R__B'}, {'value': 'S__B'}]}):
        res = convert([odd])
        assert res.atoms == [] and res.unsupported == [odd], odd


def test_a_copy_of_a_solver_uses_the_original_formulas():
    """After a check, Z3 can return its internal version of the assertions, with constants that no model contains."""
    from z3 import Bool
    from flipsql._verieql import Implies, Not, Or, Z3_CONTEXT
    from flipsql.checker import Solver
    a, b, c = (Bool(x, ctx=Z3_CONTEXT) for x in 'abc')
    s = Solver(ctx=Z3_CONTEXT)
    s.add(Or(a, b), Implies(a, c))
    s.push()
    s.add(Not(a))
    s.push()
    s.add(Not(c))
    assert [str(f) for f in s.given] == ['Or(a, b)', 'Implies(a, c)', 'Not(a)', 'Not(c)']
    s.pop()
    s.pop()
    assert [str(f) for f in s.given] == ['Or(a, b)', 'Implies(a, c)'] == [str(f) for f in s.assertions()]
