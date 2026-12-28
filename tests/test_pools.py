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


def test_an_alias_can_stand_for_two_tables():
    """T is EMP in one subquery and DEPT in the other; both tables' columns are candidates."""
    from flipsql.candidates import query_columns
    schema = {'EMP': {'ID': 'INT', 'A': 'INT'}, 'DEPT': {'ID': 'INT', 'B': 'INT'}}
    q = 'SELECT ID FROM EMP WHERE ID IN (SELECT T.A FROM EMP T) AND ID IN (SELECT T.B FROM DEPT T WHERE T.B > 3)'
    _, cols, _, comparisons = query_columns(schema, q, 'SELECT ID FROM EMP')
    assert ('EMP', 'A') in cols and ('DEPT', 'B') in cols
    assert comparisons == [(('DEPT', 'B'), 'gt', 3)]


def test_keywords_literals_and_columns_are_no_tables():
    from flipsql.convert import referenced_tables
    schema = {'ORDER': {}, 'LOAN': {}, 'SCHOOLS': {}, 'FRPM': {}}
    q = "SELECT T1.SCHOOLS FROM FRPM AS T1 WHERE T1.KIND = 'LOAN' ORDER BY T1.X LIMIT 1"
    assert referenced_tables(schema, q) == {'FRPM'}
    assert referenced_tables(schema, 'SELECT * FROM ORDER ORDER BY X') == {'ORDER'}
    assert referenced_tables(schema, 'SELECT * FROM "ORDER", LOAN GROUP BY X') == {'ORDER', 'LOAN'}
