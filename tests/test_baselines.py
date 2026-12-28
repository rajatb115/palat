# SPDX-License-Identifier: MIT
"""Baselines of experiment E2 agree with the algorithms on the note's worked examples."""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from flipsql import FlipChecker, baselines as B  # noqa: E402
from flipsql.candidates import template_pool  # noqa: E402
from flipsql.relax import enumerate_minimal_relaxations  # noqa: E402
from flipsql.strengthen import _Oracles, strengthen  # noqa: E402
import test_worked_examples as W  # noqa: E402
from test_strengthen import POOL_NOTIN  # noqa: E402

N, M = 2, 2
CASES = [
    (W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, POOL_NOTIN),
    (W.EMP, W.JOIN_Q1, W.JOIN_Q2, [W.IND_ED, W.UQ_D, W.NN_ED]),
    (W.T, W.DIST_Q1, W.DIST_Q2, [W.UQ_TD, W.NN_TD, W.UQEQ_TD]),
    (W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, None),  # template pool
]


def orc(schema, q1, q2, pool):
    return _Oracles(schema, q1, q2, [], pool, M)


@pytest.mark.parametrize('case', CASES, ids=range(len(CASES)))
def test_b1_matches_algorithm2_size(case):
    schema, q1, q2, pool = case
    pool = pool if pool is not None else template_pool(schema, q1, q2)
    alg2 = strengthen(schema, q1, q2, [], pool, n0=1, n_max=N, M=M)
    b1 = B.b1_exhaustive_strengthen(orc(schema, q1, q2, pool), [], pool, N)
    assert alg2.status == 'Bounded' and b1['status'] == 'found'
    assert len(b1['answer']) == len(alg2.delta)
    # B1's answer is sufficient and admissible
    o = orc(schema, q1, q2, pool)
    assert o.checker(N).separating(list(b1['answer'])) is None
    assert o.adm.admissible(list(b1['answer'])) is not None


def test_b2_greedy_is_subset_minimal_but_may_be_inadmissible():
    pool = POOL_NOTIN
    r = B.b2_greedy_strengthen(orc(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, pool), [], pool, N)
    assert r['status'] in ('found', 'inadmissible')
    ch = FlipChecker(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, pool, bound=N)
    assert ch.separating(r['answer']) is None
    for c in r['answer']:
        assert ch.separating([x for x in r['answer'] if x is not c]) is not None
    # POOL_NOTIN order: deleting NN(R.a)... leaves {IND, NN(R.a)} or {NN, NN}; the
    # first is not result-admissible (note, Prop. on admissibility)
    if set(r['answer']) == {POOL_NOTIN[2], W.NN_RA}:
        assert r['status'] == 'inadmissible'


def test_b5_add_all():
    pool = [W.IND_ED, W.UQ_D, W.NN_ED]
    r = B.b5_add_all_strengthen(orc(W.EMP, W.JOIN_Q1, W.JOIN_Q2, pool), [], pool, N)
    assert r['status'] == 'found' and len(r['answer']) == 3 and r['calls'] == 2


def test_deadline_is_reported():
    pool = template_pool(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2)
    r = B.b1_exhaustive_strengthen(orc(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, pool), [], pool, N,
                                   deadline=time.time() - 1)
    assert r['status'] == 'timeout'


@pytest.mark.parametrize('case', W.ENUM_CASES[:2] + W.ENUM_CASES[3:], ids=range(5))
def test_b1_relax_matches_enumeration(case):
    schema, q1, q2, sigma, _ = case
    ch = FlipChecker(schema, q1, q2, sigma, bound=N)
    r = B.b1_exhaustive_relax(ch, sigma)
    found = {frozenset(map(str, m)) for m, _ in enumerate_minimal_relaxations(FlipChecker(schema, q1, q2, sigma, bound=N), sigma)}
    assert {frozenset(a) for a in r['all']} == found
    assert len(r['answer']) == min(len(m) for m in found)


@pytest.mark.parametrize('case', W.ENUM_CASES[:2] + W.ENUM_CASES[3:], ids=range(5))
def test_fresh_retry_gives_the_same_relaxations(case):
    """A shared solver that stalls is replaced; answers must not change."""
    from z3 import unknown
    schema, q1, q2, sigma, _ = case
    plain = {frozenset(m) for m, _ in enumerate_minimal_relaxations(FlipChecker(schema, q1, q2, sigma, bound=N), sigma)}

    def stalling():
        ch = FlipChecker(schema, q1, q2, sigma, bound=N, fresh_retry_ms=1000)
        ch.solver.check = lambda *a: unknown
        return ch
    ch = stalling()
    assert {frozenset(m) for m, _ in enumerate_minimal_relaxations(ch, sigma)} == plain
    assert ch.stats.fresh_retries == ch.stats.fresh_hits == 1 <= ch.stats.calls
    ch = stalling()
    assert {frozenset(a) for a in B.b1_exhaustive_relax(ch, sigma)['all']} == {frozenset(map(str, m)) for m in plain}
    assert ch.stats.fresh_retries == ch.stats.fresh_hits == 1 <= ch.stats.calls


@pytest.mark.parametrize('case', CASES[:3], ids=range(3))
def test_both_attempts_after_a_stall_use_new_solvers(case, monkeypatch):
    """The shared solver and the first new one stall on every query: a second new one answers, with the
    same relaxations."""
    from z3 import unknown
    import flipsql.checker as C
    schema, q1, q2, sigma = case[:4]
    plain = {frozenset(m) for m, _ in enumerate_minimal_relaxations(FlipChecker(schema, q1, q2, sigma, bound=N), sigma)}
    made = []

    class Stalling(C.Solver):  # every new solver but each third one stalls: shared, first new, second new
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            made.append(self)
            self.stalls = len(made) % 3 != 0

        def check(self, *a):
            return unknown if self.stalls else super().check(*a)
    monkeypatch.setattr(C, 'Solver', Stalling)
    ch = FlipChecker(schema, q1, q2, sigma, bound=N, fresh_retry_ms=1000)
    assert {frozenset(m) for m, _ in enumerate_minimal_relaxations(ch, sigma)} == plain
    assert ch.stats.fresh_retries == ch.stats.calls > 0 and ch.stats.fresh_hits == 0
    assert ch.stats.interrupted == 2 * ch.stats.calls and ch.stats.invalid_models == 0


def test_an_interrupted_solver_is_not_asked_again():
    """Z3 4.12.1 can answer sat with an invalid model after an interrupted check (LeetCode 1364)."""
    from z3 import unknown
    schema, q1, q2, sigma, _ = W.ENUM_CASES[0]
    for retry in (None, 1000):
        ch = FlipChecker(schema, q1, q2, sigma, bound=N, timeout_ms=20000, fresh_retry_ms=retry)
        first = ch.solver
        first.check = lambda *a: unknown
        if retry is None:
            with pytest.raises(TimeoutError):
                ch.separating([])
        else:
            assert ch.separating([]) is not None and ch.stats.fresh_hits == 1
        first.check = None  # another call would fail
        assert ch.separating([]) is not None and ch.solver is not first


def test_an_invalid_model_is_a_timeout():
    """The second safeguard: once a check was interrupted, every later model is checked."""
    from z3 import Bool, Solver as Z3Solver, sat
    from flipsql._verieql import Z3_CONTEXT
    schema, q1, q2, sigma, _ = W.ENUM_CASES[0]
    ch = FlipChecker(schema, q1, q2, sigma, bound=N, timeout_ms=20000)
    ch.stats.interrupted = 1
    bogus = Z3Solver(ctx=Z3_CONTEXT)
    bogus.add(Bool('unrelated', ctx=Z3_CONTEXT))
    bogus.check()
    ch.solver.check, ch.solver.model = (lambda *a: sat), bogus.model
    with pytest.raises(TimeoutError):
        ch.separating([])
    assert ch.stats.invalid_models == 1


@pytest.mark.parametrize('case', CASES[:3], ids=range(3))
def test_fresh_retry_gives_the_same_strengthening(case):
    """Every bounded and admissibility query answered by a fresh solver: same answer size."""
    from z3 import unknown
    schema, q1, q2, pool = case
    plain = strengthen(schema, q1, q2, [], pool, n0=1, n_max=N, M=M)
    o = _Oracles(schema, q1, q2, [], pool, M, fresh_retry_ms=1000)
    for n in (1, 2):
        o.checker(n)
    for ch in [o.adm, *o.by_bound.values()]:
        ch.solver.check = lambda *a: unknown
    o.adm.admissible([])  # builds the admissibility solver, then make it stall too
    o.adm._adm_solver.check = lambda *a: unknown
    r = strengthen(schema, q1, q2, [], pool, n0=1, n_max=N, M=M, oracles=o)
    assert (r.status, len(r.delta)) == (plain.status, len(plain.delta))
    assert sum(c.stats.fresh_retries for c in [o.adm, *o.by_bound.values()]) > 0
