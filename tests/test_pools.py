# SPDX-License-Identifier: MIT
from flipsql import FlipChecker
from flipsql import atoms as A
from flipsql.candidates import query_columns, reference_pool, template_pool, witness_proposals
from flipsql.strengthen import strengthen_cex

S = {'T': {'X': 'INT', 'Y': 'INT'}, 'U': {'X': 'INT', 'Z': 'TEXT'}}
Q1, Q2 = 'SELECT X FROM T WHERE X > 5', 'SELECT X FROM T WHERE X > 7'


def test_reference_pool_contains_templates():
    q1 = 'SELECT T.X, T.Y FROM T JOIN U ON T.X = U.X WHERE T.Y > 3'
    p1, p5 = template_pool(S, q1, q1), reference_pool(S, q1, q1)
    assert set(p1) <= set(p5) and len(p5) > len(p1)
    assert A.Unique('T', ('X', 'Y')) in p5
    assert A.Check('T', A.Cmp('lt', A.Col('X'), A.Const(4))) in p5


def test_witness_proposals_exclude_the_witness():
    _, cols, _, _ = query_columns(S, Q1, Q2)
    inst = {'T': [{'X': 6, 'Y': None}, {'X': 6, 'Y': 1}]}
    props = witness_proposals(inst, S, cols)
    assert props and all(not a.holds(inst) for a in props)
    assert A.Unique('T', ('X',)) in props and A.Check('T', A.Cmp('neq', A.Col('X'), A.Const(6))) in props


def test_counterexample_driven_strengthening():
    _, cols, _, _ = query_columns(S, Q1, Q2)
    res, n_pool = strengthen_cex(S, Q1, Q2, [], lambda d: witness_proposals(d, S, cols), N=2, M=2)
    assert res.status == 'Bounded' and n_pool > 0
    assert FlipChecker(S, Q1, Q2, res.delta, bound=2).separating(res.delta) is None
