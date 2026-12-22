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
