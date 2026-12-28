# SPDX-License-Identifier: MIT
"""Regression tests for the corrections to VeriEQL's query encoding (finding F13) and
MySQL-specific validation (decision D19, finding F11). Every witness must be confirmed
on MySQL 8.0, and pairs equivalent in SQL must be reported equivalent."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import FlipChecker, UnsupportedPair, atoms as A  # noqa: E402
from flipsql.validate import MYSQL_SOCKET, static_errors, validate  # noqa: E402

BOUND = int(os.environ.get('FLIP_BOUND', '2'))
needs_mysql = pytest.mark.skipif(not os.path.exists(MYSQL_SOCKET), reason='MySQL server not running')

T = {'T': {'A': 'INT', 'B': 'INT'}, 'U': {'A': 'INT', 'B': 'INT'}}


def label(q1, q2, schema=T, atoms=(), bound=BOUND):
    ch = FlipChecker(schema, q1, q2, list(atoms), bound=bound)
    return ch, ch.separating(list(atoms))


def confirmed_on_mysql(ch, w, atoms=()):
    v = validate(ch.schema, w.instance, *ch.sql, list(atoms), ordered=ch.list_semantics, dbms='mysql')
    assert v.confirmed, v.summary()


def test_nullsafe_equality_is_not_its_negation():
    ch, w = label('SELECT A FROM T WHERE NOT (B <=> 2)', 'SELECT A FROM T WHERE B <> 2 OR B IS NULL')
    assert w is None
    ch, w = label('SELECT A FROM T WHERE B <=> 2', 'SELECT A FROM T WHERE B = 2')
    assert w is None
    ch, w = label('SELECT A FROM T WHERE B <=> A', 'SELECT A FROM T WHERE B = A')
    assert w is not None  # both NULL
    ch, w = label('SELECT A FROM T WHERE NOT (B <=> NULL)', 'SELECT A FROM T WHERE B IS NOT NULL')
    assert w is None  # LeetCode pair 9072
    ch, w = label('SELECT A FROM T WHERE B <=> null', 'SELECT A FROM T WHERE B IS NULL')
    assert w is None


@pytest.mark.parametrize('p, q', [
    ('B IS NOT DISTINCT FROM NULL', 'B IS NULL'),
    ('B is not distinct from (null)', 'B IS NULL'),
    ('B <=> (NULL)', 'B IS NULL'),
    ('B IS DISTINCT FROM NULL', 'B IS NOT NULL'),
    ('B IS DISTINCT FROM 2', 'B <> 2 OR B IS NULL'),
    ('B IS NOT DISTINCT FROM NULL AND A = 1', 'B IS NULL AND A = 1'),
])
def test_nullsafe_comparison_with_null(p, q):
    """X4b: the parser reads x IS NOT DISTINCT FROM NULL as x IS NOT NULL."""
    assert label(f'SELECT A FROM T WHERE {p}', f'SELECT A FROM T WHERE {q}')[1] is None
    assert label(f'SELECT A FROM T WHERE {p}', f'SELECT A FROM T WHERE NOT ({q})')[1] is not None


@pytest.mark.parametrize('p', ['NULL <=> B', '(NULL) <=> B', 'NULL IS NOT DISTINCT FROM B', 'NULL IS DISTINCT FROM B'])
def test_nullsafe_comparison_with_null_on_the_left_is_rejected(p):
    with pytest.raises(UnsupportedPair, match='NULL as its left operand'):
        FlipChecker(T, f'SELECT A FROM T WHERE {p}', 'SELECT A FROM T', [], bound=1)


def test_coalesce_over_booleans_is_rejected():
    with pytest.raises(UnsupportedPair, match='COALESCE over Boolean'):
        FlipChecker(T, 'SELECT A FROM T WHERE COALESCE(B != 2, TRUE)', 'SELECT A FROM T', [], bound=1)
    FlipChecker(T, 'SELECT COALESCE(A, B) FROM T', 'SELECT A FROM T', [], bound=1)  # still supported


@needs_mysql
@pytest.mark.parametrize('q2', [
    'SELECT A FROM T WHERE A NOT IN (SELECT A FROM U)',
    'SELECT A FROM T WHERE NOT ((A, B) IN (SELECT A, B FROM U WHERE A = 0))',
    'SELECT A FROM T',
])
def test_row_value_not_in_witnesses_are_real(q2):
    ch, w = label('SELECT A FROM T WHERE (A, B) NOT IN (SELECT A, B FROM U)', q2)
    assert w is not None
    confirmed_on_mysql(ch, w)


def test_row_value_in_and_not_in_are_complementary():
    ch, w = label('SELECT A FROM T WHERE NOT ((A, B) IN (SELECT A, B FROM U))',
                  'SELECT A FROM T WHERE (A, B) NOT IN (SELECT A, B FROM U)')
    assert w is None


@needs_mysql
def test_row_value_not_in_partial_null():
    """(1, 0) NOT IN {(1, NULL)} is NULL in SQL, not TRUE (LeetCode pair 13062)."""
    ch, w = label('SELECT A FROM T WHERE (A, B) NOT IN (SELECT A, B FROM U)',
                  'SELECT A FROM T WHERE A NOT IN (SELECT A FROM U WHERE B IS NULL) '
                  'AND (A, B) NOT IN (SELECT A, B FROM U WHERE B IS NOT NULL)',
                  atoms=[A.NotNull('T', 'A'), A.NotNull('T', 'B'), A.NotNull('U', 'A')])
    if w is not None:
        confirmed_on_mysql(ch, w, [A.NotNull('T', 'A'), A.NotNull('T', 'B'), A.NotNull('U', 'A')])


@needs_mysql
def test_mysql_trailing_spaces_are_significant():
    """MySQL 8.0's default collation is NO PAD: 'IPHONE' <> 'IPHONE ' (LeetCode pair 6985)."""
    s = {'P': {'ID': 'INT', 'NAME': 'VARCHAR(10)'}}
    ch, w = label("SELECT ID FROM P WHERE NAME = 'IPHONE'", "SELECT ID FROM P WHERE NAME = 'IPHONE '", schema=s)
    assert w is not None
    confirmed_on_mysql(ch, w)


@needs_mysql
def test_dropping_key_breaks_only_full_group_by():
    s = {'E': {'ID': 'INT', 'NAME': 'VARCHAR(10)', 'D': 'INT'}}
    q = 'SELECT ID, NAME, COUNT(*) FROM E GROUP BY ID'
    key = [A.Unique('E', ('ID',)), A.NotNull('E', 'ID')]
    assert static_errors(s, [q], key, 'mysql') == [None]
    assert static_errors(s, [q], key[1:], 'mysql')[0].startswith('ERROR 1055')


def test_order_by_alias_shadowing_a_column_is_rejected():
    """LeetCode pair 4845: MySQL orders by the alias FOLLOWER (= B.FOLLOWEE)."""
    s = {'FOLLOW': {'FOLLOWEE': 'VARCHAR', 'FOLLOWER': 'VARCHAR'}}
    with pytest.raises(UnsupportedPair, match='both an alias and a column'):
        FlipChecker(s, 'SELECT FOLLOWEE AS FOLLOWER FROM FOLLOW ORDER BY FOLLOWER',
                    'SELECT FOLLOWEE FROM FOLLOW ORDER BY FOLLOWEE', [], bound=1)
    FlipChecker(s, 'SELECT FOLLOWEE AS F FROM FOLLOW ORDER BY F',  # no shadowing: still supported
                'SELECT FOLLOWEE FROM FOLLOW ORDER BY FOLLOWEE', [], bound=1)
    FlipChecker(s, 'SELECT F.FOLLOWER AS FOLLOWER FROM FOLLOW F ORDER BY FOLLOWER',
                'SELECT FOLLOWER FROM FOLLOW ORDER BY FOLLOWER', [], bound=1)
    FlipChecker(s, 'SELECT FOLLOWEE AS FOLLOWER, COUNT(*) FROM FOLLOW GROUP BY FOLLOWER',  # GROUP BY: column
                'SELECT FOLLOWEE, COUNT(*) FROM FOLLOW GROUP BY FOLLOWER', [], bound=1)


G = {'R': {'X': 'INT', 'Y': 'INT'}, 'U': {'X': 'INT'}}
NO_R = [A.Check('R', A.Cmp('eq', A.Col('Y'), A.Const(2))), A.NotNull('R', 'Y')]  # no row has Y = 1


EMPTY1, EMPTY2 = 'SELECT R.X FROM R WHERE R.X <> R.X', 'SELECT R.X, R.X FROM R WHERE R.X <> R.X'


@pytest.mark.parametrize('q, empty, atoms', [
    ('SELECT R.X, COUNT(*) FROM R WHERE R.Y = 1 GROUP BY R.X ORDER BY COUNT(*) DESC LIMIT 1', EMPTY2, NO_R),
    ('SELECT COUNT(*) FROM R WHERE R.Y = 1 GROUP BY R.X ORDER BY COUNT(*) LIMIT 1', EMPTY1, NO_R),
    ('SELECT R.X, COUNT(*) FROM R GROUP BY R.X HAVING COUNT(*) > 5 ORDER BY R.X LIMIT 1', EMPTY2, []),
    ('SELECT T.X FROM (SELECT R.X, COUNT(*) FROM R WHERE R.Y = 1 GROUP BY R.X ORDER BY COUNT(*) LIMIT 1) T',
     EMPTY1, NO_R),
    ('SELECT U.X FROM U JOIN (SELECT R.X FROM R WHERE R.Y = 1 GROUP BY R.X LIMIT 1) AS T ON U.X = T.X',
     EMPTY1, NO_R),
])
def test_grouped_limit_has_no_row_for_empty_groups(q, empty, atoms):
    """Bug X6: with LIMIT, VeriEQL projected a grouped table as an ungrouped aggregate and
    added the row of an aggregate over no rows (COUNT = 0), so these queries were not
    equivalent to an always-empty query."""
    assert FlipChecker(G, q, empty, atoms, bound=BOUND).equivalent(atoms)


def test_grouped_limit_keeps_its_rows():
    ch = FlipChecker(G, 'SELECT R.X, COUNT(*) FROM R GROUP BY R.X ORDER BY COUNT(*) DESC, R.X LIMIT 1',
                     'SELECT R.X, COUNT(*) FROM R GROUP BY R.X ORDER BY COUNT(*) DESC, R.X LIMIT 2', [], bound=BOUND)
    w = ch.separating([])
    assert w is not None
    v = validate(ch.schema, w.instance, *ch.sql, [], ordered=ch.list_semantics, dbms='sqlite')
    assert v.confirmed, v.summary()


def test_except_removes_every_copy():
    """Bug X7: VeriEQL computed EXCEPT as DISTINCT(L EXCEPT ALL R)."""
    s = {'A': {'E': 'INT', 'K': 'INT'}, 'B': {'E': 'INT'}}
    q1 = 'SELECT A.E FROM A EXCEPT SELECT B.E FROM B'
    q2 = 'SELECT DISTINCT A.E FROM A WHERE A.E NOT IN (SELECT B.E FROM B)'
    nn = [A.NotNull('A', 'E'), A.NotNull('B', 'E')]
    ch = FlipChecker(s, q1, q2, nn, bound=BOUND)
    assert ch.equivalent(nn)
    w = ch.separating([])  # without NOT NULL they differ (NULL NOT IN ... is UNKNOWN)
    v = validate(ch.schema, w.instance, q1, q2, [], ordered=ch.list_semantics, dbms='sqlite')
    assert v.confirmed, v.summary()


@pytest.mark.parametrize('q, reason', [
    ("SELECT N.I FROM N WHERE N.S > 'B'", 'string literal'),
    ("SELECT N.I FROM N WHERE N.S BETWEEN '2014' AND '2015'", 'text and a number'),  # parsed as integers
    ("SELECT N.I FROM N WHERE N.S BETWEEN 2014 AND 2015", 'text and a number'),
    ("SELECT N.I FROM N WHERE N.S IN ('5', '7')", 'text and a number'),  # was proved = (N.S = '7')
    ("SELECT N.I FROM N WHERE N.S = '05'", 'text and a number'),
    ("SELECT N.I FROM N WHERE N.D = '2010-07-19 19:39:08'", 'datetime'),
    ("SELECT N.I FROM N WHERE N.D = '2010-07-19 19:39:08.0'", 'datetime'),
])
def test_misencoded_literal_comparisons_are_rejected(q, reason):
    """String order is not lexicographic in VeriEQL, and a DATE is a day number."""
    s = {'N': {'I': 'INTEGER', 'S': 'VARCHAR', 'D': 'DATE'}}
    with pytest.raises(UnsupportedPair, match=reason):
        FlipChecker(s, q, 'SELECT N.I FROM N', [], bound=1)


def test_supported_literal_comparisons():
    s = {'N': {'I': 'INTEGER', 'S': 'VARCHAR', 'D': 'DATE'}}
    for q in ("SELECT N.I FROM N WHERE N.D > '2010-01-01'", "SELECT N.I FROM N WHERE N.I > '5'",
              "SELECT N.I FROM N WHERE N.S = 'B'", "SELECT N.I FROM N WHERE N.I BETWEEN 1 AND 3"):
        FlipChecker(s, q, 'SELECT N.I FROM N', [], bound=1)


@pytest.mark.parametrize('q1, q2', [
    ('SELECT COUNT(*) FROM R ORDER BY R.X LIMIT 1', 'SELECT COUNT(*) FROM R'),
    ('SELECT MIN(R.Y) FROM R ORDER BY R.X DESC LIMIT 1', 'SELECT MIN(R.Y) FROM R'),
    ('SELECT COUNT(*) FROM R ORDER BY COUNT(*) LIMIT 1', 'SELECT COUNT(*) FROM R'),
])
def test_ungrouped_aggregate_ignores_order_and_limit(q1, q2):
    """Bug X8: VeriEQL applied LIMIT to the input rows of an aggregate without GROUP BY."""
    assert FlipChecker(G, q1, q2, [], bound=BOUND).equivalent([])


def test_offset_on_ungrouped_aggregate_is_rejected():
    with pytest.raises(UnsupportedPair, match='OFFSET'):
        FlipChecker(G, 'SELECT COUNT(*) FROM R ORDER BY R.X LIMIT 1 OFFSET 1', 'SELECT COUNT(*) FROM R', [], bound=1)


@pytest.mark.parametrize('q, keyed, bare', [
    ('SELECT L.NAME, COUNT(M.ID) FROM M JOIN L ON M.LID = L.ID GROUP BY L.ID', False, True),
    ('SELECT L.NAME, COUNT(M.ID) FROM M JOIN L ON M.LID = L.ID GROUP BY L.ID', True, False),
    ('SELECT L.NAME, COUNT(M.ID) FROM M JOIN L ON M.LID = L.ID GROUP BY M.LID', True, True),
    ('SELECT T.LID, MAX(T.C) FROM (SELECT M.LID, COUNT(M.ID) AS C FROM M GROUP BY M.LID) AS T', True, True),
    ('SELECT COUNT(M.ID), L.NAME FROM M JOIN L ON M.LID = L.ID', True, True),
    ('SELECT L.NAME, T.C FROM L JOIN (SELECT LID, MAX(C) AS C FROM (SELECT LID, COUNT(ID) AS C FROM M GROUP BY LID) '
     'AS S) AS T ON T.LID = L.ID', True, True),  # unqualified inside derived tables
    ('SELECT T.LID FROM (SELECT LID, COUNT(ID) AS C FROM M GROUP BY LID ORDER BY C DESC LIMIT 1) AS T', True, False),
    ('SELECT L.NAME, COUNT(M.ID) AS C FROM M JOIN L ON M.LID = L.ID GROUP BY L.NAME ORDER BY C DESC', False, False),
    ('SELECT COUNT(M.ID) FROM M JOIN L ON M.LID = L.ID ORDER BY L.NAME DESC LIMIT 1', False, False),
])
def test_bare_columns(q, keyed, bare):
    """SQLite's bare columns take their value from an arbitrary row of the group."""
    s = {'L': {'ID': 'INT', 'NAME': 'VARCHAR'}, 'M': {'ID': 'INT', 'LID': 'INT'}}
    atoms = [A.Unique('L', ('ID',)), A.NotNull('L', 'ID')] if keyed else []
    assert bool(FlipChecker(s, q, q, atoms, bound=1).bare_column) == bare


def test_aggregate_order_key_uses_the_select_alias():
    """Bug X10: VeriEQL ordered by an aggregate expression wrongly once groups differ in
    size (N >= 3); ordering by the alias of the same SELECT item is correct."""
    s = {'Y': {'ID': 'INT', 'V': 'INT'}}
    q1 = 'SELECT Y.ID, COUNT(*) FROM Y GROUP BY Y.ID ORDER BY COUNT(*) DESC LIMIT 1'
    q2 = 'SELECT Y.ID, COUNT(*) FROM Y GROUP BY Y.ID ORDER BY COUNT(*) DESC, Y.ID LIMIT 1'
    ch = FlipChecker(s, q1, q2, [], bound=3)
    w = ch.separating([])  # they differ only on ties
    assert validate(ch.schema, w.instance, q1, q2, [], ordered=ch.list_semantics, dbms='sqlite').status == \
        'nondeterministic'
    with pytest.raises(UnsupportedPair, match='not selected'):
        FlipChecker(s, 'SELECT Y.ID FROM Y GROUP BY Y.ID ORDER BY COUNT(*) DESC LIMIT 1', q1, [], bound=1)


# ---- X12-X15: wrong "equivalent" answers, found by scripts/random_check.py. A contradictory
# premise makes every pair equivalent, so each query is compared with an obviously different one.
E2 = {'E': {'ID': 'INT', 'X': 'INT', 'D': 'DATE', 'N': 'VARCHAR', 'P': 'NUMERIC'}}
L = 'SELECT A.ID FROM E AS A LEFT JOIN ({}) AS B ON A.ID = B.ID'


def differs(q1, q2, bound=2):
    ch, w = label(q1, q2, schema=E2, bound=bound)
    return w is not None


@pytest.mark.parametrize('sub', [
    'SELECT ID, 1 AS F FROM E', "SELECT ID, 'x' AS F FROM E", 'SELECT ID, TRUE AS F FROM E',  # X12
    'SELECT ID, MIN(X) AS X FROM E GROUP BY ID',                                               # X13
    'SELECT ID, 0.5 AS F FROM E', 'SELECT ID, X / 2 AS F FROM E', 'SELECT ID, AVG(X) AS F FROM E GROUP BY ID',  # X14
])
def test_premise_is_not_contradictory(sub):
    assert differs(L.format(sub), 'SELECT 7 AS ID FROM E')


@pytest.mark.parametrize('q1, q2', [
    # X12: an aggregate over an empty table keeps a constant select item
    ("SELECT 'a' AS K, COUNT(ID) AS C FROM E", "SELECT 'a' AS K, SUM(CASE WHEN ID IS NOT NULL THEN 1 ELSE 0 END) AS C FROM E"),
    # X13: the renamed minimum and the column it is computed from are different columns
    ('SELECT A.ID FROM (SELECT ID, MIN(X) AS X FROM E GROUP BY ID) AS A LEFT JOIN E ON A.ID = E.ID AND A.X = E.X',
     'SELECT ID FROM E WHERE (ID, X) IN (SELECT ID, MIN(X) FROM E GROUP BY ID)'),
    # X14: a value between two integers
    ('SELECT ID FROM (SELECT ID, AVG(X) AS M FROM E GROUP BY ID) AS A WHERE M > 1 AND M < 2', 'SELECT ID FROM E WHERE 1 = 0'),
    ('SELECT ID FROM E WHERE P > 5', 'SELECT ID FROM E WHERE P >= 6'),
])
def test_wrong_equivalences_are_gone(q1, q2):
    assert differs(q1, q2)


@pytest.mark.parametrize('q1, q2', [
    ("SELECT ID, 'a' AS K, SUM(X) AS S FROM E GROUP BY ID, K", "SELECT ID, 'a' AS K, SUM(X) AS S FROM E GROUP BY ID"),
    ("SELECT ID, 'a' AS K FROM E ORDER BY K, ID", "SELECT ID, 'a' AS K FROM E ORDER BY ID"),
    ('SELECT ID, 5 AS K FROM E GROUP BY ID HAVING K > 4', 'SELECT ID, 5 AS K FROM E GROUP BY ID'),
    ('SELECT ID FROM E WHERE X IS NOT TRUE', 'SELECT ID FROM E WHERE X = 0 OR X IS NULL'),  # X15
    (L.format('SELECT ID, TRUE AS F FROM E WHERE X = 1') + ' WHERE B.F IS NOT TRUE',
     L.format('SELECT ID, 1 AS F FROM E WHERE X = 1') + ' WHERE B.F IS NULL'),
    ('SELECT ID FROM E WHERE X > 5', 'SELECT ID FROM E WHERE X >= 6'),
    ('SELECT SUM(B) / COUNT(B) AS R FROM (SELECT (ID = X) AS B FROM E) AS A',
     'SELECT AVG(CASE WHEN ID = X THEN 1 WHEN ID <> X THEN 0 END) AS R FROM E'),
])
def test_real_equivalences_are_kept(q1, q2):
    assert not differs(q1, q2)


@pytest.mark.parametrize('q, reason', [
    ('SELECT ID FROM E WHERE D + 1 = D', 'arithmetic on a DATE'),
    ('SELECT ID FROM (SELECT ID, MIN(D) AS M FROM E GROUP BY ID) AS A WHERE M + 1 > 5', 'arithmetic on a DATE'),
    ("SELECT ID FROM E WHERE X != 'NULL'", 'number and a string'),
    ('SELECT A.ID FROM E AS A JOIN E AS B ON IF(A.ID = B.ID, A.ID, NULL)', 'as a condition'),
    ("SELECT ID FROM E WHERE X = (SELECT X FROM E WHERE N = 'x')", 'several rows'),
    ('SELECT CAST(AVG(X) AS INTEGER) AS ID FROM E', 'CAST of a non-integer'),
    ("SELECT ID FROM E WHERE D > STR_TO_DATE('2019-07-27', '%Y-%M-%D')", 'STR_TO_DATE'),
    ("SELECT ID FROM E WHERE X IN (SELECT CASE WHEN X = 1 THEN X ELSE '' END FROM E)", 'mixes numbers and strings'),
    ('SELECT ID FROM (SELECT ID, ROUND(X / 3, 0) AS R FROM E) AS A WHERE R = 0', 'ROUND inside'),
])
def test_dialect_dependent_constructs_are_rejected(q, reason):
    with pytest.raises(UnsupportedPair, match=reason):
        FlipChecker(E2, q, 'SELECT ID FROM E', [], bound=1)


@pytest.mark.parametrize('q', [
    'SELECT ID FROM E WHERE DATE_ADD(D, INTERVAL 1 DAY) = D', 'SELECT ID FROM E WHERE X = (SELECT MAX(X) FROM E)',
    'SELECT ID FROM E WHERE X = (SELECT X FROM E ORDER BY X LIMIT 1)', 'SELECT CAST(X AS INTEGER) AS ID FROM E',
])
def test_supported_constructs_stay_supported(q):
    FlipChecker(E2, q, 'SELECT ID FROM E', [], bound=1)


def test_text_compared_with_a_number_is_rejected_without_a_qualifier():
    for q in ("SELECT ID FROM E WHERE N = '52'", 'SELECT ID FROM E WHERE N = 52', "SELECT E.ID FROM E WHERE E.N = '52'"):
        with pytest.raises(UnsupportedPair, match='text and a number'):
            FlipChecker(E2, q, 'SELECT ID FROM E', [], bound=1)


def test_sqlite_is_not_value_is_null_safe():
    """BIRD pair 3028: in SQLite, N IS NOT 'x' is true for a NULL."""
    assert not differs("SELECT ID FROM E WHERE N IS NOT 'x'", "SELECT ID FROM E WHERE N <> 'x' OR N IS NULL")
    assert not differs("SELECT ID FROM E WHERE X IS 5", 'SELECT ID FROM E WHERE X = 5')
    assert differs("SELECT ID FROM E WHERE N IS NOT 'x'", "SELECT ID FROM E WHERE N <> 'x'")


@pytest.mark.parametrize('q, reason', [
    ('SELECT A.ID FROM E LEFT JOIN E AS A USING (ID)', 'USING'), ('SELECT B.ID FROM E AS B RIGHT JOIN E AS A USING (ID)', 'USING'),
    ('SELECT ID, BOOL_AND(X > 1) AS B FROM E GROUP BY ID', 'BOOL_AND'), ('SELECT SUM(CAST(NULL AS DECIMAL(9, 2))) AS ID FROM E', 'constant NULL'),
    ('SELECT ID FROM (SELECT ID FROM E ORDER BY ID) AS A LIMIT 1 OFFSET 1', 'OFFSET'), ('SELECT ID FROM E WHERE 1 < X < 3', 'chained'),
    ('SELECT SUM(N) AS ID FROM E', 'text column'),
    ("SELECT COUNT(DISTINCT X) FILTER (WHERE N = 'x') AS ID FROM E", 'FILTER'),
])
def test_rare_misencoded_constructs_are_rejected(q, reason):
    with pytest.raises(UnsupportedPair, match=reason):
        FlipChecker(E2, q, 'SELECT ID FROM E', [], bound=1)


def test_using_on_the_preserved_side_stays_supported():
    FlipChecker(E2, 'SELECT B.ID FROM E AS B LEFT JOIN E AS A USING (ID)', 'SELECT ID FROM E', [], bound=1)
    FlipChecker(E2, 'SELECT A.ID FROM E AS B JOIN E AS A USING (ID)', 'SELECT ID FROM E', [], bound=1)


@pytest.mark.parametrize('q1, q2, same', [  # X16: a scalar subquery without a row is NULL
    ('SELECT ID FROM E WHERE X = (SELECT X FROM E WHERE ID = 5 ORDER BY X LIMIT 1) OR ID = 7',
     'SELECT ID FROM E WHERE X = (SELECT MIN(X) FROM E WHERE ID = 5 AND X IS NOT NULL) OR ID = 7', False),
    ('SELECT ID FROM E WHERE X = (SELECT X FROM E ORDER BY X DESC LIMIT 1)', 'SELECT ID FROM E WHERE X = (SELECT MAX(X) FROM E)', True),
    ('SELECT ID FROM E WHERE X = (SELECT X FROM E WHERE ID = 5 ORDER BY X LIMIT 1) IS NULL', 'SELECT ID FROM E WHERE 1 = 0', False),
    ("SELECT ID FROM E WHERE D = '1959-03-01'", 'SELECT ID FROM E WHERE 1 = 0', False),  # X17: dates before 1970
    ("SELECT ID FROM E WHERE D < '1970-01-01'", 'SELECT ID FROM E WHERE 1 = 0', False),
])
def test_empty_scalar_subqueries_and_early_dates(q1, q2, same):
    assert differs(q1, q2) != same


def test_text_compared_with_a_date_is_rejected():
    with pytest.raises(UnsupportedPair, match='text and a date'):
        FlipChecker(E2, "SELECT ID FROM E WHERE N = '2019-09-09'", 'SELECT ID FROM E', [], bound=1)


@pytest.mark.parametrize('q1, q2, same', [
    ("SELECT CASE WHEN X > 1 THEN 'a' ELSE 'b' END AS K, COUNT(*) AS C FROM E GROUP BY K",  # X18
     "SELECT CASE WHEN X > 1 THEN 'a' ELSE 'b' END AS K, COUNT(*) AS C FROM E GROUP BY 1", True),
    ('SELECT ID, X AS A, NULL AS B FROM E WHERE X = 1 UNION ALL SELECT ID, NULL AS A, X AS B FROM E WHERE X = 2',  # X12
     'SELECT ID, X AS A, NULL AS B FROM E WHERE X IN (1, 2)', False),
    ('SELECT A.ID FROM E AS A JOIN (SELECT ID, 0.5 AS M, MAX(X) AS X FROM E GROUP BY ID) AS B ON A.ID = B.ID',  # X13
     'SELECT ID FROM E WHERE X IS NOT NULL AND ID IS NOT NULL', False),
])
def test_aliases_of_computed_and_null_columns(q1, q2, same):
    assert differs(q1, q2) != same


# ---- found in the code review of 23 December 2026
P2 = {'E': {'ID': 'INT', 'X': 'INT', 'P': 'REAL', 'D': 'DATE', 'N': 'VARCHAR'}}


def differs2(q1, q2, atoms=(), bound=2):
    return FlipChecker(P2, q1, q2, list(atoms), bound=bound).separating(list(atoms)) is not None


@pytest.mark.parametrize('q1, q2, same', [
    ('SELECT ID FROM E WHERE MOD(X, 2) = 1', 'SELECT ID FROM E WHERE MOD(X, 2) IN (1, -1)', False),  # X19: -3 % 2 = -1
    ('SELECT MOD(X, -2) AS K FROM E', 'SELECT MOD(X, 2) AS K FROM E', True),
    ('SELECT ID FROM E WHERE X IS FALSE', 'SELECT ID FROM E WHERE X = 0', True),  # X15
    ('SELECT ID FROM E WHERE X IS FALSE', 'SELECT ID FROM E WHERE X <> 1', False),
    ('SELECT DISTINCT COUNT(*) AS C FROM E ORDER BY C LIMIT 1', 'SELECT COUNT(*) AS C FROM E', True),  # X8 with DISTINCT
])
def test_review_encoding_fixes(q1, q2, same):
    assert differs2(q1, q2) != same


@pytest.mark.parametrize('dbms, q, reason', [
    (None, 'SELECT ID FROM E WHERE D', 'as a condition'), (None, 'SELECT ID FROM E WHERE NOT N', 'as a condition'),
    (None, 'SELECT ID FROM E GROUP BY GROUPING SETS(ID, X)', 'GROUPING SETS'),
    (None, "SELECT T.ID FROM (SELECT ID, CASE WHEN X IS NOT NULL THEN X END AS K FROM E) AS T WHERE T.K <> 'NULL'", 'a number and a string'),
    (None, "SELECT T.ID FROM (SELECT ID, SUM(X) AS K FROM E GROUP BY ID) AS T WHERE T.K = 'a'", 'a number and a string'),
    (None, "SELECT CASE WHEN X = 1 THEN TRUE ELSE '' END AS ID FROM E", 'mixes numbers and strings'), (None, 'SELECT MOD(P, 2) AS ID FROM E', 'MOD'), (None, 'SELECT ID FROM E INTERSECT ALL SELECT X FROM E', 'INTERSECT ALL'),
    ('sqlite', 'SELECT ID FROM E WHERE X / 2 = 1', 'division'), ('postgres', 'SELECT SUM(X) / COUNT(X) AS ID FROM E', 'division'),
    ('postgres', 'SELECT ID FROM E ORDER BY ID LIMIT 1', 'NULL is its largest'),
])
def test_review_guards(dbms, q, reason, monkeypatch):
    monkeypatch.delenv('FLIP_DBMS', raising=False)
    if dbms:
        monkeypatch.setenv('FLIP_DBMS', dbms)
    with pytest.raises(UnsupportedPair, match=reason):
        FlipChecker(P2, q, 'SELECT ID FROM E', [], bound=1)


def test_exact_division_stays_supported(monkeypatch):
    monkeypatch.setenv('FLIP_DBMS', 'sqlite')
    FlipChecker(P2, 'SELECT P / 2 AS ID FROM E', 'SELECT SUM(X) * 1.5 / COUNT(X) AS ID FROM E', [], bound=1)
    monkeypatch.setenv('FLIP_DBMS', 'mysql')
    FlipChecker(P2, 'SELECT X / 2 AS ID FROM E', 'SELECT ID FROM E', [], bound=1)


def test_checks_on_decimal_columns_allow_non_integers():
    """0 < P < 1 has no integer solution, but a DBMS stores 0.5, also when no query reads P."""
    from flipsql.strength import ImplicationChecker
    small = A.Check('E', A.BoolOp('and', (A.Cmp('gt', A.Col('P'), A.Const(0)), A.Cmp('lt', A.Col('P'), A.Const(1)))))
    sigma = [small, A.NotNull('E', 'P')]
    assert differs2('SELECT ID FROM E', 'SELECT ID FROM E WHERE X = 1', sigma)
    empty = A.Check('E', A.Cmp('gt', A.Col('P'), A.Const(1)))
    assert ImplicationChecker(P2, sigma + [empty], bound=2).implies(sigma, [empty]) is not True


def test_bare_column_under_distinct():
    from flipsql.rewrite import bare_columns
    ast = {'select_distinct': {'value': 'E__X'}, 'from': 'E', 'groupby': {'value': 'E__ID'}}
    assert bare_columns(ast, [], P2) == 'bare column E.X'
    assert bare_columns(ast, [A.Unique('E', ('ID',)), A.NotNull('E', 'ID')], P2) is None


def test_unknown_from_the_hitting_set_solver_is_a_timeout(monkeypatch):
    from flipsql import strengthen as S
    monkeypatch.setattr(S.Optimize, 'check', lambda self, *a: S.unknown)
    with pytest.raises(TimeoutError):
        S._hitting_set([A.NotNull('E', 'ID')], {}, [], [], [], False)


def test_exact_rounding_finds_a_visible_difference(monkeypatch):
    """LeetCode pair 20889: the queries differ before rounding (1 and 0.5) but not after. Linear
    arithmetic only: averages under exact rounding can keep the solver busy for minutes."""
    from flipsql import runner
    q1, q2 = 'SELECT ID, ROUND(X / 10, 0) AS K FROM E', 'SELECT ID, ROUND(X * 0, 0) AS K FROM E'
    small = [A.Check('E', A.Between(A.Col('X'), 0, 1))]
    monkeypatch.setenv('FLIP_DBMS', 'mysql')
    assert differs2(q1, q2, small)  # 0.1 and 0, before rounding
    calls = []

    def run():
        calls.append(1)
        return {'differs': differs2(q1, q2, small)}
    out = runner.exact_round_if(lambda r: r['differs'], run, (q1, q2))
    assert out == {'differs': False, 'exact_round': True} and len(calls) == 2
    assert differs2(q1, q2)  # e.g. 1 and 0
    assert runner.exact_round_if(lambda r: True, lambda: {'n': 1}, ('SELECT 1', 'SELECT 1')) == {'n': 1}


@pytest.mark.parametrize('value, digits, expected', [('5/2', 0, 3), ('-5/2', 0, -3), ('1/3', 2, '33/100'), ('-1/3', 1, '-3/10'), ('149', -2, 100)])
def test_rounding_is_half_away_from_zero(value, digits, expected):
    from z3 import simplify
    from flipsql._patches import _rounded, constants
    assert simplify(_rounded(constants.RealVal(value), digits) == constants.RealVal(str(expected)))


@pytest.mark.parametrize('q1, q2, same', [  # X20: an alias must not hide the column inside a HAVING aggregate
    ('SELECT ID, 1 AS X FROM E GROUP BY ID HAVING COUNT(DISTINCT X) = 2', 'SELECT ID, 1 AS X FROM E GROUP BY ID HAVING MIN(E.X) <> MAX(E.X)', True),
    ('SELECT ID, 1 AS X FROM E GROUP BY ID HAVING COUNT(DISTINCT X) = 2', 'SELECT ID, 1 AS X FROM E WHERE 1 = 0', False),
    ('SELECT ID, ID + 1 AS X FROM E GROUP BY ID HAVING SUM(X + 1) > 3', 'SELECT ID, ID + 1 AS Z FROM E GROUP BY ID HAVING SUM(X + 1) > 3', True),
    ('SELECT ID, NULL AS X FROM E GROUP BY ID HAVING COUNT(X) > 0', 'SELECT ID, NULL AS X FROM E WHERE 1 = 0', False),
])
def test_alias_does_not_hide_a_column_in_having(q1, q2, same):
    assert differs2(q1, q2) != same


@pytest.mark.parametrize('q, bare', [
    ('SELECT X + 1 AS K, COUNT(*) AS C FROM E GROUP BY K', None), ('SELECT X + 1 AS K, COUNT(*) AS C FROM E GROUP BY 1', None),
    ('SELECT ABS(X) AS K FROM E GROUP BY ABS(X)', None), ('SELECT E.X + 1 AS K FROM E GROUP BY X + 1', None),
    ('SELECT X FROM E GROUP BY ABS(X)', 'bare column E.X'), ('SELECT ABS(X) AS K, X FROM E GROUP BY K', 'bare column E.X'),
    ('SELECT ID FROM E GROUP BY ID ORDER BY X', 'bare column E.X'), ('SELECT ID, X + ID AS K FROM E GROUP BY ID, X', None),
])
def test_grouped_expressions_and_bare_columns(q, bare):
    """SQLite takes a column that is neither grouped nor aggregated from an arbitrary row."""
    assert FlipChecker(P2, q, q, [], bound=1).bare_column == bare


@pytest.mark.parametrize('digits, same', [(0, True), (1, True), (2, False)])
def test_exact_rounding_uses_the_number_of_digits(digits, same, monkeypatch):
    """0.04 and 0 are equal after rounding to 0 or 1 digits, not after rounding to 2."""
    monkeypatch.setenv('FLIP_DBMS', 'mysql')
    monkeypatch.setenv('FLIP_EXACT_ROUND', '1')
    small = [A.Check('E', A.InList(A.Col('X'), (0, 4))), A.NotNull('E', 'X')]
    q = 'SELECT ID, ROUND({}, %d) AS K FROM E' % digits
    assert differs2(q.format('X / 100'), q.format('X * 0'), small) != same


def test_accented_literals_are_read_back():
    """BIRD pair 3848: reading the witness failed on 'HUITI\u00c8ME \u00c9DITION'."""
    q = "SELECT ID FROM E WHERE N = 'HUITI\u00c8ME \u00c9DITION'"
    w = FlipChecker(P2, q, 'SELECT ID FROM E', [], bound=1).separating([])
    assert w is not None
    w = FlipChecker(P2, q, 'SELECT ID FROM E WHERE 1 = 0', [], bound=1).separating([])
    assert w.instance['E'][0]['N'] == 'HUITI\u00c8ME \u00c9DITION'


@pytest.mark.parametrize('e', ['IFNULL(X, 0)', 'IFNULL(X, 5)', 'CASE WHEN X > 1 THEN 1 ELSE 0 END', "CASE WHEN X > 1 THEN 'a' ELSE N END", 'IF(X = 1, ID, 2)'])
def test_group_by_case_uses_its_value(e):
    """X21: a constant branch is a value, not the position of a SELECT item."""
    assert not differs2(f'SELECT {e} AS K, COUNT(*) AS C FROM E GROUP BY {e}', f'SELECT K, COUNT(*) AS C FROM (SELECT {e} AS K FROM E) AS T GROUP BY K')
    assert not differs2(f'SELECT {e} AS K FROM E GROUP BY K', f'SELECT DISTINCT {e} AS K FROM E')
    assert differs2(f'SELECT {e} AS K FROM E GROUP BY K', f'SELECT {e} AS K FROM E')


def test_text_alias_compared_with_a_string_stays_supported():
    FlipChecker(P2, "SELECT T.ID FROM (SELECT ID, CASE WHEN X > 1 THEN N END AS K FROM E) AS T WHERE T.K <> 'NULL'", 'SELECT ID FROM E', [], bound=1)


@pytest.mark.parametrize('q', ['SELECT A.ID FROM E AS A JOIN E AS B ON A.N = B.X', 'SELECT ID FROM E WHERE N IN (SELECT X FROM E)',
                               'SELECT ID FROM E WHERE X <> N', 'SELECT ID FROM E WHERE X NOT IN (SELECT DISTINCT N FROM E)'])
def test_text_against_number_columns_is_rejected(q):
    """BIRD pair 3478 joins CARDS.MULTIVERSEID (text) with FOREIGN_DATA.MULTIVERSEID (number)."""
    with pytest.raises(UnsupportedPair, match='text column and a number column'):
        FlipChecker(P2, q, 'SELECT ID FROM E', [], bound=1)
    FlipChecker(P2, 'SELECT A.ID FROM E AS A JOIN E AS B ON A.X = B.P AND A.N = B.N', 'SELECT ID FROM E', [], bound=1)


def test_text_against_number_uses_the_table_of_the_column():
    schema = {'C': {'M': 'VARCHAR', 'N': 'VARCHAR'}, 'F': {'M': 'INT', 'N': 'VARCHAR'}}
    for q in ('SELECT A.N FROM F AS A JOIN C AS B ON A.M = B.M', 'SELECT N FROM F JOIN C USING (M)', 'SELECT F.N FROM F WHERE F.M IN (SELECT C.M FROM C)'):
        with pytest.raises(UnsupportedPair, match='text column and a number column'):
            FlipChecker(schema, q, 'SELECT N FROM F', [], bound=1)
    for q in ('SELECT A.N FROM F AS A JOIN F AS B ON A.M = B.M', 'SELECT A.N FROM F AS A JOIN C AS B ON A.N = B.N', 'SELECT C.N FROM C WHERE C.M = C.N'):
        FlipChecker(schema, q, 'SELECT F.N FROM F', [], bound=1)


def test_dyadic_witnesses_are_exact_in_floating_point(monkeypatch):
    """BIRD pair 10413: 1.475 / 10 = 1.6225 / 11, but the floating-point quotients differ."""
    q1, q2 = 'SELECT ID FROM E WHERE P < 0.5', 'SELECT ID FROM E WHERE P < 0.25'
    small = [A.Check('E', A.Between(A.Col('P'), 0.3, 0.33))]
    monkeypatch.setenv('FLIP_DYADIC', '1')
    ch = FlipChecker(P2, q1, q2, small, bound=1)
    p = ch.separating(small).instance['E'][0]['P']
    assert float(p) * 1024 == int(float(p) * 1024) and 0.3 <= p <= 0.33
