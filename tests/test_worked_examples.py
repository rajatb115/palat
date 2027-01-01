# SPDX-License-Identifier: MIT
"""Worked examples of the supplement (Part I) as regression tests (relaxation direction).

Every witness is validated on PostgreSQL (``flipsql.validate``): it must satisfy the
kept atoms and the two queries must return different results on it.

Note on Prop. "NOT IN versus NOT EXISTS": upstream VeriEQL does not support EXISTS,
and SpotIt's fork encodes correlated NOT EXISTS incorrectly (spurious counterexamples,
defect X5). We use the LEFT JOIN anti-join, which is equivalent to the
NOT EXISTS query under bag semantics: an R row is output once iff it has no S row
with S.b = R.a.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import FlipChecker, atoms as A, minimal_relax  # noqa: E402
from flipsql.relax import all_minimal_relaxations_bruteforce  # noqa: E402
from flipsql.validate import validate_postgres  # noqa: E402

BOUND = int(os.environ.get('FLIP_BOUND', '2'))


def assert_confirmed(checker, witness, kept):
    v = validate_postgres(checker.schema, witness.instance, *checker.sql, kept,
                          ordered=checker.list_semantics)
    assert v.confirmed, v.summary()
    return v


def relaxations(schema, q1, q2, sigma, bound=BOUND, realizable=False):
    ch = FlipChecker(schema, q1, q2, sigma, bound=bound)
    assert ch.separating(sigma) is None, 'Sigma should make the pair equivalent'
    rel = all_minimal_relaxations_bruteforce(ch, sigma, realizable=realizable)
    # Algorithm 1 must return one of them, from every starting order
    for start in range(len(sigma)):
        order = sigma[start:] + sigma[:start]
        r = minimal_relax(ch, sigma, order=order, realizable=realizable)
        assert r.status == 'relaxed'
        assert frozenset(r.removed) in rel, (r.removed, rel)
        assert_confirmed(ch, r.witness, r.kept)
    return set(rel)


# ---------------------------------------------------------------- NOT IN vs anti-join
NOTIN_SCHEMA = {'R': {'A': 'INT'}, 'S': {'B': 'INT'}}
NOTIN_Q1 = 'SELECT A FROM R WHERE A NOT IN (SELECT B FROM S)'
NOTIN_Q2 = 'SELECT R.A FROM R LEFT JOIN S ON R.A = S.B WHERE S.B IS NULL'
NN_RA, NN_SB = A.NotNull('R', 'A'), A.NotNull('S', 'B')


def test_notin_relaxations():
    rel = relaxations(NOTIN_SCHEMA, NOTIN_Q1, NOTIN_Q2, [NN_RA, NN_SB])
    assert rel == {frozenset({NN_RA}), frozenset({NN_SB})}


def test_notin_no_constraints_is_neq():
    ch = FlipChecker(NOTIN_SCHEMA, NOTIN_Q1, NOTIN_Q2, [], bound=BOUND)
    w = ch.separating([])
    assert w is not None
    assert_confirmed(ch, w, [])


# ---------------------------------------------------------------- join elimination
EMP = {'EMP': {'NAME': 'INT', 'DID': 'INT'}, 'DEPT': {'ID': 'INT'}}
JOIN_Q1 = 'SELECT E.NAME FROM EMP E JOIN DEPT D ON E.DID = D.ID'
JOIN_Q2 = 'SELECT E.NAME FROM EMP E'
IND_ED = A.Inclusion('EMP', ('DID',), 'DEPT', ('ID',))
UQ_D = A.Unique('DEPT', ('ID',))
NN_ED = A.NotNull('EMP', 'DID')


def test_join_elimination_bag_each_singleton():
    rel = relaxations(EMP, JOIN_Q1, JOIN_Q2, [IND_ED, UQ_D, NN_ED])
    assert rel == {frozenset({IND_ED}), frozenset({UQ_D}), frozenset({NN_ED})}


def test_join_elimination_bag_realizable():
    rel = relaxations(EMP, JOIN_Q1, JOIN_Q2, [IND_ED, UQ_D, NN_ED], realizable=True)
    assert rel == {frozenset({IND_ED}), frozenset({NN_ED})}


def test_join_elimination_set_semantics():
    q1 = 'SELECT DISTINCT E.NAME FROM EMP E JOIN DEPT D ON E.DID = D.ID'
    q2 = 'SELECT DISTINCT E.NAME FROM EMP E'
    ch = FlipChecker(EMP, q1, q2, [IND_ED, UQ_D, NN_ED], bound=BOUND)
    assert ch.equivalent([IND_ED, NN_ED])  # UQ not needed under set semantics
    rel = relaxations(EMP, q1, q2, [IND_ED, NN_ED])
    assert rel == {frozenset({IND_ED}), frozenset({NN_ED})}


# ---------------------------------------------------------------- DISTINCT removal
T = {'T': {'D': 'INT'}}
DIST_Q1, DIST_Q2 = 'SELECT DISTINCT D FROM T', 'SELECT D FROM T'
UQ_TD, NN_TD, UQEQ_TD = A.Unique('T', ('D',)), A.NotNull('T', 'D'), A.Unique('T', ('D',), False)


def test_distinct_uq_nn():
    rel = relaxations(T, DIST_Q1, DIST_Q2, [UQ_TD, NN_TD])
    assert rel == {frozenset({UQ_TD}), frozenset({NN_TD})}


def test_distinct_uq_nulls_not_distinct_alone():
    ch = FlipChecker(T, DIST_Q1, DIST_Q2, [UQ_TD, UQEQ_TD], bound=BOUND)
    assert ch.equivalent([UQEQ_TD])
    assert not ch.equivalent([UQ_TD])  # NULLS DISTINCT admits {NULL, NULL}


# ---------------------------------------------------------------- range filters
X = {'T': {'X': 'INT'}}
RANGE_Q1, RANGE_Q2 = 'SELECT X FROM T WHERE X > 5', 'SELECT X FROM T WHERE X > 6'


def chk(op, c):
    return A.Check('T', A.Cmp(op, A.Col('X'), A.Const(c)))


@pytest.mark.parametrize('atom', [chk('neq', 6), chk('lte', 5), chk('gt', 6)])
def test_range_sufficient_checks(atom):
    ch = FlipChecker(X, RANGE_Q1, RANGE_Q2, [atom], bound=BOUND)
    assert ch.equivalent([atom])
    w = ch.separating([])
    assert w is not None
    assert_confirmed(ch, w, [])


def test_range_insufficient_checks():
    for atom in [chk('neq', 7), chk('gte', 6)]:
        ch = FlipChecker(X, RANGE_Q1, RANGE_Q2, [atom], bound=BOUND)
        w = ch.separating([atom])
        assert w is not None, atom
        assert_confirmed(ch, w, [atom])


# ---------------------------------------------------------------- semantics probes
def test_check_does_not_imply_not_null():
    """Under SQL semantics CHECK(x > 5) admits NULL."""
    q1, q2 = 'SELECT X FROM T WHERE X IS NULL', 'SELECT X FROM T WHERE X <> X'
    atom = chk('gt', 5)
    ch = FlipChecker(X, q1, q2, [atom], bound=BOUND)
    w = ch.separating([atom])
    assert w is not None
    assert_confirmed(ch, w, [atom])


def test_fk_does_not_imply_not_null():
    schema = {'R': {'A': 'INT'}, 'S': {'B': 'INT'}}
    q1, q2 = 'SELECT A FROM R WHERE A IS NULL', 'SELECT A FROM R WHERE A <> A'
    sigma = [A.Unique('S', ('B',)), A.NotNull('S', 'B'), A.Inclusion('R', ('A',), 'S', ('B',))]
    ch = FlipChecker(schema, q1, q2, sigma, bound=BOUND)
    w = ch.separating(sigma)
    assert w is not None
    assert_confirmed(ch, w, sigma)


def test_at_most_n_rows_finds_empty_relation_witness():
    """At most N rows, not exactly N: the only separating instances have S empty."""
    q1 = 'SELECT A FROM R WHERE A NOT IN (SELECT B FROM S)'
    q2 = 'SELECT A FROM R WHERE A NOT IN (SELECT B FROM S) AND A IS NOT NULL'
    exact = FlipChecker(NOTIN_SCHEMA, q1, q2, [], bound=BOUND, exact_size=True)
    assert exact.separating([]) is None  # VeriEQL's convention misses it
    ours = FlipChecker(NOTIN_SCHEMA, q1, q2, [], bound=BOUND)
    w = ours.separating([])
    assert w is not None and w.instance['S'] == []
    assert_confirmed(ours, w, [])


# ---------------------------------------------------------------- enumeration and minimum
from flipsql.relax import enumerate_minimal_relaxations, minimum_relax  # noqa: E402

ENUM_CASES = [
    (NOTIN_SCHEMA, NOTIN_Q1, NOTIN_Q2, [NN_RA, NN_SB], False),
    (EMP, JOIN_Q1, JOIN_Q2, [IND_ED, UQ_D, NN_ED], False),
    (EMP, JOIN_Q1, JOIN_Q2, [IND_ED, UQ_D, NN_ED], True),
    (T, DIST_Q1, DIST_Q2, [UQ_TD, NN_TD], False),
    (T, DIST_Q1, DIST_Q2, [UQEQ_TD], False),
    (X, RANGE_Q1, RANGE_Q2, [chk('neq', 6)], False),
]


@pytest.mark.parametrize('case', ENUM_CASES, ids=lambda c: c[1][:25] + (' realizable' if c[4] else ''))
def test_enumeration_matches_bruteforce(case):
    schema, q1, q2, sigma, realizable = case
    ch = FlipChecker(schema, q1, q2, sigma, bound=BOUND)
    brute = set(all_minimal_relaxations_bruteforce(ch, sigma, realizable=realizable))
    found = enumerate_minimal_relaxations(ch, sigma, realizable=realizable)
    assert {m for m, _ in found} == brute
    for mcs, witness in found:
        assert_confirmed(ch, witness, [c for c in sigma if c not in mcs])
    best = minimum_relax(ch, sigma, realizable=realizable)
    assert best.status == 'relaxed'
    assert len(best.removed) == min(len(m) for m in brute)
    assert frozenset(best.removed) in brute
    assert_confirmed(ch, best.witness, best.kept)


def test_enumeration_larger_sigma():
    """Join elimination with irrelevant extra atoms: they never appear in a relaxation."""
    extra = [A.NotNull('EMP', 'NAME'), A.Unique('EMP', ('NAME',)),
             A.Check('EMP', A.Cmp('gte', A.Col('NAME'), A.Const(0)))]
    sigma = [IND_ED, UQ_D, NN_ED] + extra
    ch = FlipChecker(EMP, JOIN_Q1, JOIN_Q2, sigma, bound=BOUND)
    found = {m for m, _ in enumerate_minimal_relaxations(ch, sigma)}
    assert found == set(all_minimal_relaxations_bruteforce(ch, sigma))
    assert found == {frozenset({IND_ED}), frozenset({UQ_D}), frozenset({NN_ED})}


# ---------------------------------------------------------------- EXISTS rewrite
NOTEXISTS_Q2 = 'SELECT A FROM R WHERE NOT EXISTS (SELECT 1 FROM S WHERE S.B = R.A)'


def test_not_exists_note_example():
    """Prop. 'NOT IN versus NOT EXISTS' with the original NOT EXISTS query."""
    rel = relaxations(NOTIN_SCHEMA, NOTIN_Q1, NOTEXISTS_Q2, [NN_RA, NN_SB])
    assert rel == {frozenset({NN_RA}), frozenset({NN_SB})}


@pytest.mark.parametrize('q1,q2', [
    # EXISTS vs IN: equivalent (IN filters, it does not duplicate rows)
    ('SELECT A FROM R WHERE EXISTS (SELECT 1 FROM S WHERE S.B = R.A)',
     'SELECT A FROM R WHERE A IN (SELECT B FROM S)'),
    ('SELECT A FROM R WHERE NOT EXISTS (SELECT 1 FROM S WHERE S.B = R.A AND S.B > 2)',
     'SELECT A FROM R WHERE A NOT IN (SELECT B FROM S WHERE B > 2)'),
    ('SELECT A FROM R WHERE EXISTS (SELECT * FROM S)', 'SELECT A FROM R'),
    ('SELECT A FROM R WHERE NOT EXISTS (SELECT * FROM S WHERE B > 1)', 'SELECT A FROM R'),
])
def test_exists_rewrite_agrees_with_postgres(q1, q2):
    """Whatever the checker says must agree with PostgreSQL: Neq witnesses are confirmed,
    and Eq answers are cross-checked by exhaustive enumeration over a tiny domain."""
    import itertools
    ch = FlipChecker(NOTIN_SCHEMA, q1, q2, [], bound=2)
    assert ch.exists_rewritten >= 1
    w = ch.separating([])
    if w is not None:
        assert_confirmed(ch, w, [])
        return
    dom = [None, 1, 2, 3]
    rows = [()] + [(v,) for v in dom] + list(itertools.combinations_with_replacement(dom, 2))
    for r in rows:
        for s in rows:
            inst = {'R': [{'A': v} for v in r], 'S': [{'B': v} for v in s]}
            from flipsql.validate import validate_postgres as vp
            v = vp(ch.schema, inst, q1, q2, [])
            assert v.status == 'refuted', (inst, v.summary())


# ---------------------------------------------------------------- MySQL backend
def test_mysql_backend_confirms_notin_witnesses():
    from flipsql.validate import validate_mysql
    ch = FlipChecker(NOTIN_SCHEMA, NOTIN_Q1, NOTEXISTS_Q2, [NN_RA, NN_SB], bound=BOUND)
    for kept in ([NN_RA], [NN_SB]):
        w = ch.separating(kept)
        v = validate_mysql(ch.schema, w.instance, NOTIN_Q1, NOTEXISTS_Q2, kept)
        assert v.confirmed, v.summary()
        assert v.declared_in_dbms == [str(kept[0])]
    # a witness that violates a kept atom is caught by MySQL as well as by Python
    v = validate_mysql(ch.schema, {'R': [{'A': None}], 'S': []}, NOTIN_Q1, NOTEXISTS_Q2, [NN_RA])
    assert v.status == 'violates'


def test_exists_with_aggregate_is_not_rewritten():
    """EXISTS (SELECT COUNT(*) ...) is always TRUE; rewriting it like a plain EXISTS is
    wrong (found on Calcite pair 215). It must be left unsupported."""
    from flipsql import UnsupportedPair
    q1 = 'SELECT A FROM R WHERE EXISTS (SELECT COUNT(*) FROM S WHERE S.B = R.A)'
    with pytest.raises(UnsupportedPair):
        FlipChecker(NOTIN_SCHEMA, q1, 'SELECT A FROM R', [], bound=2)


def test_sqlite_backend_confirms_notin_witnesses():
    from flipsql.validate import validate
    ch = FlipChecker(NOTIN_SCHEMA, NOTIN_Q1, NOTEXISTS_Q2, [NN_RA, NN_SB], bound=BOUND)
    for kept in ([NN_RA], [NN_SB]):
        w = ch.separating(kept)
        v = validate(ch.schema, w.instance, NOTIN_Q1, NOTEXISTS_Q2, kept, dbms='sqlite')
        assert v.confirmed, v.summary()
        assert v.not_declarable  # NOT NULL is checked in Python only on SQLite
    v = validate(ch.schema, {'R': [{'A': None}], 'S': []}, NOTIN_Q1, NOTEXISTS_Q2, [NN_RA], dbms='sqlite')
    assert v.status == 'violates'
    # UNIQUE is declared as an index, and a duplicate is caught by SQLite too
    uq = A.Unique('R', ('A',))
    v = validate(ch.schema, {'R': [{'A': 1}, {'A': 1}], 'S': []}, NOTIN_Q1, NOTEXISTS_Q2, [uq], dbms='sqlite')
    assert v.status == 'violates' and any('UNIQUE constraint failed' in x for x in v.violated_atoms)


@pytest.mark.parametrize('dbms', ['sqlite', 'postgres'])
def test_limit_ties_are_nondeterministic(dbms):
    from flipsql.validate import validate
    s = {'T': {'K': 'INT', 'V': 'INT'}}
    q1 = 'SELECT K FROM T ORDER BY V LIMIT 1'
    q2 = 'SELECT K FROM T ORDER BY V, K LIMIT 1'
    tie = {'T': [{'K': 2, 'V': 0}, {'K': 1, 'V': 0}]}
    assert validate(s, tie, q1, q2, [], dbms=dbms).status == 'nondeterministic'
    no_tie = {'T': [{'K': 2, 'V': 0}, {'K': 1, 'V': 1}]}
    assert validate(s, no_tie, q1, q2, [], dbms=dbms).status == 'refuted'


def test_sqlite_quotes_bird_identifiers():
    from flipsql.validate import validate
    s = {'ORDER': {'ORDER_ID': 'INT', '2013_14_X': 'INT'}}
    v = validate(s, {'ORDER': [{'ORDER_ID': 1, '2013_14_X': 5}]}, 'SELECT T.2013_14_X FROM ORDER AS T',
                 'SELECT ORDER.ORDER_ID FROM ORDER', [], dbms='sqlite')
    assert v.status == 'confirmed', v.summary()


def test_group_ties_are_nondeterministic():
    """A tie between groups: SQLite orders groups by key, so row order alone hides it."""
    from flipsql.validate import validate
    s = {'D': {'ID': 'INT', 'NAT': 'VARCHAR'}}
    q1 = 'SELECT NAT FROM D GROUP BY NAT ORDER BY COUNT(ID) DESC LIMIT 1'
    q2 = 'SELECT NAT FROM D GROUP BY NAT ORDER BY COUNT(NAT) DESC LIMIT 1'
    w = {'D': [{'ID': 1, 'NAT': None}, {'ID': 2, 'NAT': 'X'}]}  # Q1: tie 1-1; Q2: X wins
    assert validate(s, w, q1, q2, [], dbms='sqlite').status == 'nondeterministic'


def test_top_level_order_ties_are_nondeterministic():
    """Compared as lists, ties under a top-level ORDER BY without LIMIT can be broken
    either way; a witness that relies on one tie-breaking is nondeterministic."""
    from flipsql.validate import random_tiebreak, validate
    assert random_tiebreak('SELECT A FROM T ORDER BY B;', 'RANDOM()', top_order=True) == \
        'SELECT A FROM T ORDER BY B, RANDOM();'
    assert random_tiebreak('SELECT A FROM T ORDER BY B', 'RANDOM()') == 'SELECT A FROM T ORDER BY B'
    schema = {'T': {'A': 'INT', 'B': 'INT'}}
    inst = {'T': [{'A': 1, 'B': 0}, {'A': 2, 'B': 0}]}
    v = validate(schema, inst, 'SELECT T.A FROM T ORDER BY T.B', 'SELECT T.A FROM T ORDER BY T.B, T.A DESC',
                 [], ordered=True, dbms='sqlite')
    assert v.status == 'nondeterministic', v.summary()


def test_row_order_dependent_queries_are_nondeterministic():
    """A bare column (SQLite) depends on the physical row order of the group."""
    from flipsql.validate import validate
    schema = {'T': {'A': 'INT', 'B': 'INT'}}
    inst = {'T': [{'A': 1, 'B': 0}, {'A': 2, 'B': 0}]}
    v = validate(schema, inst, 'SELECT T.B, T.A FROM T GROUP BY T.B', 'SELECT T.B, MIN(T.A) FROM T GROUP BY T.B',
                 [], dbms='sqlite')
    assert v.status == 'nondeterministic', v.summary()
