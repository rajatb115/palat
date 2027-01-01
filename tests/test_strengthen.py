# SPDX-License-Identifier: MIT
"""Strengthening direction on the worked examples: Algorithm 2 of the paper and Algorithm 3 of the supplement."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from flipsql import atoms as A  # noqa: E402
from flipsql.strengthen import (  # noqa: E402
    all_minimal_sufficient_bruteforce, enumerate_strengthenings, strengthen)
import test_worked_examples as W  # noqa: E402

N = int(os.environ.get('FLIP_BOUND', '2'))
M = 2

IND_RS = A.Inclusion('R', ('A',), 'S', ('B',))
UQ_RA, UQ_SB = A.Unique('R', ('A',)), A.Unique('S', ('B',))
POOL_NOTIN = [W.NN_RA, W.NN_SB, IND_RS, UQ_RA, UQ_SB]


def fs(*xs):
    return frozenset(xs)


def test_notin_minimal_sufficient_sets_without_admissibility():
    got = set(all_minimal_sufficient_bruteforce(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN,
                                                N=N, M=M, admissible=False))
    assert got == {fs(W.NN_RA, W.NN_SB), fs(IND_RS, W.NN_RA)}


def test_notin_enumeration_excludes_result_inadmissible():
    found, info = enumerate_strengthenings(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, N=N, M=M)
    assert info['stop'] == 'complete'
    assert set(found) == {fs(W.NN_RA, W.NN_SB)}
    assert set(found) == set(all_minimal_sufficient_bruteforce(
        W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, N=N, M=M))
    assert info['blocked'] >= 1  # {IND, NN(R.a)} was blocked by result-admissibility


def test_notin_algorithm2():
    r = strengthen(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, n0=1, n_max=N, M=M)
    assert r.status == 'Bounded' and set(r.delta) == {W.NN_RA, W.NN_SB}


def test_notin_realizable():
    found, _ = enumerate_strengthenings(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN,
                                        N=N, M=M, realizable=True)
    assert set(found) == {fs(W.NN_RA, W.NN_SB)}


def test_cost_vs_strength_example():
    """Example 'Cost and strength conflict': x > 5 vs x > 7."""
    ca, cb, cc = W.chk('gt', 7), W.chk('neq', 6), W.chk('neq', 7)
    q2 = 'SELECT X FROM T WHERE X > 7'
    r = strengthen(W.X, W.RANGE_Q1, q2, [], [ca, cb, cc], n0=1, n_max=N, M=M)
    assert set(r.delta) == {ca}
    found, info = enumerate_strengthenings(W.X, W.RANGE_Q1, q2, [], [ca, cb, cc], N=N, M=M)
    assert found == [fs(ca), fs(cb, cc)]  # non-decreasing weight order
    assert info['stop'] == 'complete'


def test_weakest_range_constraint():
    """Prop. 'Weakest constraint for a range filter': CHK(x <= 5) is not result-admissible."""
    pool = [W.chk('neq', 6), W.chk('lte', 5), W.chk('gt', 6)]
    found, _ = enumerate_strengthenings(W.X, W.RANGE_Q1, W.RANGE_Q2, [], pool, N=N, M=M)
    assert set(found) == {fs(pool[0]), fs(pool[2])}
    no_adm = set(all_minimal_sufficient_bruteforce(W.X, W.RANGE_Q1, W.RANGE_Q2, [], pool, N=N, M=M,
                                                   admissible=False))
    assert no_adm == {fs(p) for p in pool}


@pytest.mark.skipif(N < 2, reason='needs two dept rows')
def test_join_elimination_needs_all_three():
    pool = [W.IND_ED, W.UQ_D, W.NN_ED]
    found, _ = enumerate_strengthenings(W.EMP, W.JOIN_Q1, W.JOIN_Q2, [], pool, N=N, M=M)
    assert set(found) == {fs(*pool)}


@pytest.mark.skipif(N < 2, reason='needs two rows')
def test_distinct_uq_eq_is_cheapest():
    pool = [W.UQ_TD, W.NN_TD, W.UQEQ_TD]
    found, _ = enumerate_strengthenings(W.T, W.DIST_Q1, W.DIST_Q2, [], pool, N=N, M=M)
    assert found == [fs(W.UQEQ_TD), fs(W.UQ_TD, W.NN_TD)]


# ---------------------------------------------------------------- template pools
from flipsql.candidates import template_pool  # noqa: E402


def test_template_pool_notin_recovers_note_answer():
    pool = template_pool(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2)
    found, info = enumerate_strengthenings(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], pool, N=N, M=M)
    assert info['stop'] == 'complete'
    assert fs(W.NN_RA, W.NN_SB) in found
    assert all(len(f) >= 2 for f in found)


@pytest.mark.skipif(N < 2, reason='needs two dept rows')
def test_template_pool_join_recovers_note_answer():
    pool = template_pool(W.EMP, W.JOIN_Q1, W.JOIN_Q2)
    found, info = enumerate_strengthenings(W.EMP, W.JOIN_Q1, W.JOIN_Q2, [], pool, N=N, M=M)
    assert info['stop'] == 'complete'
    assert fs(W.IND_ED, W.UQ_D, W.NN_ED) in found
    # UNIQUE NULLS NOT DISTINCT on dept.id works as well
    assert fs(W.IND_ED, A.Unique('DEPT', ('ID',), False), W.NN_ED) in found


def test_ablations_find_sufficient_sets():
    from flipsql import FlipChecker
    from flipsql import atoms as A
    from flipsql.strengthen import ABLATIONS, strengthen
    S = {'T': {'X': 'INT'}}
    q1, q2 = 'SELECT X FROM T WHERE X > 5', 'SELECT X FROM T WHERE X > 7'
    pool = [A.Check('T', A.Cmp(op, A.Col('X'), A.Const(k))) for op in ('neq', 'gt', 'lt') for k in (5, 6, 7, 8)]
    base = strengthen(S, q1, q2, [], pool, n_max=2, M=2)
    assert base.status == 'Bounded'
    for ab in ABLATIONS:
        r = strengthen(S, q1, q2, [], pool, n_max=2, M=2, ablate=[ab])
        assert r.status == 'Bounded', ab
        assert FlipChecker(S, q1, q2, r.delta, bound=2).separating(r.delta) is None, ab
        if ab != 'greedy_hs':
            assert len(r.delta) == len(base.delta), ab


def test_loop_witnesses_validated_on_dbms():
    """With a DBMS given, every kill-set witness is executed there (both algorithms) and the
    answers are unchanged when all of them are confirmed."""
    from flipsql.strengthen import _Oracles
    orc = _Oracles(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, M, dbms='postgres')
    r = strengthen(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, n0=1, n_max=N, M=M, oracles=orc)
    assert r.status == 'Bounded' and set(r.delta) == {W.NN_RA, W.NN_SB}
    assert set(orc.validation) == {'confirmed'} and sum(orc.validation.values()) == r.kill_sets
    found, info = enumerate_strengthenings(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, N=N, M=M,
                                           oracles=_Oracles(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [],
                                                            POOL_NOTIN, M, dbms='postgres'))
    assert set(found) == {fs(W.NN_RA, W.NN_SB)}
    assert set(info['validation']) == {'confirmed'} and sum(info['validation'].values()) == info['kill_sets']


def test_refuted_loop_witness_stops_the_pair(monkeypatch):
    from flipsql import validate as V
    from flipsql.strengthen import WitnessRefuted, _Oracles

    class Fake:
        status = 'refuted'
    monkeypatch.setattr(V, 'validate', lambda *a, **k: Fake())
    orc = _Oracles(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, M, dbms='postgres')
    with pytest.raises(WitnessRefuted):
        strengthen(W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [], POOL_NOTIN, n0=1, n_max=N, M=M, oracles=orc)
    assert orc.validation == {'refuted': 1}
