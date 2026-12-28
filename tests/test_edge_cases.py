# SPDX-License-Identifier: MIT
"""Corners found by scripts/edge_cases.py: rounded values that a query uses itself, casts to a small
DECIMAL, NULLIF, decimal constants, and the constructs that are refused."""
import pytest

from flipsql import FlipChecker, UnsupportedPair

S = {'E': {'ID': 'INT', 'X': 'INT', 'N': 'VARCHAR', 'P': 'NUMERIC', 'D': 'DATE'}, 'F': {'ID': 'INT'}, 'G': {'ID': 'INT'}}


def equivalent(q1, q2, bound=2):
    return FlipChecker(S, q1, q2, [], bound=bound, timeout_ms=60000).separating([]) is None


@pytest.fixture(autouse=True)
def mysql(monkeypatch):
    monkeypatch.setenv('FLIP_DBMS', 'mysql')


@pytest.mark.parametrize('q1, q2, equal', [
    ('SELECT DISTINCT ROUND(P, 0) AS R FROM E', 'SELECT ROUND(P, 0) AS R FROM E GROUP BY P', False),
    ('SELECT DISTINCT ROUND(P, 0) AS R FROM E', 'SELECT ROUND(P, 0) AS R FROM E GROUP BY ROUND(P, 0)', True),
    ('SELECT ROUND(P, 0) AS R FROM E UNION SELECT ROUND(P, 0) AS R FROM E', 'SELECT DISTINCT ROUND(P, 0) AS R FROM E', True),
    ('SELECT IFNULL(ROUND(P, 0), 0) AS R FROM E WHERE X = 1', 'SELECT IFNULL(ROUND(P, 0), 0) AS R FROM E', False),
    ('SELECT ABS(ROUND(P, 0)) AS R FROM E', 'SELECT ABS(P) AS R FROM E', False),
    ('SELECT IFNULL(ROUND(P, 0), 0) AS R FROM E', 'SELECT ROUND(IFNULL(P, 0), 0) AS R FROM E', True),
    ('SELECT R FROM (SELECT ROUND(P, 0) AS R FROM E) AS T', 'SELECT P AS R FROM E', False),
    ('SELECT ROUND(P, 0) AS R FROM E', 'SELECT ROUND(P, 0) AS R FROM E WHERE P = P OR P IS NULL', True),
    ('SELECT ROUND(0.5, 0) AS R FROM E', 'SELECT 1 AS R FROM E', True),
    ('SELECT ROUND(-2.5, 0) AS R FROM E', 'SELECT -3 AS R FROM E', True),
])
def test_rounded_value_inside_the_query(q1, q2, equal):
    assert equivalent(q1, q2) is equal


def test_rounding_of_the_output_only_is_compared_before_rounding():
    from flipsql._verieql import Environment, DIALECT
    from flipsql.rewrite import rounding_inside
    parse = Environment(generate_code=False, timer=False, show_counterexample=False, dialect=DIALECT.ALL).parse_sql_query
    assert not rounding_inside(parse('SELECT X, ROUND(AVG(P), 2) AS R FROM E GROUP BY 1 ORDER BY X'))
    assert not rounding_inside(parse('SELECT ROUND(P, 0) AS R FROM E UNION ALL SELECT ROUND(P, 1) AS R FROM E'))
    assert not rounding_inside(parse('SELECT X FROM E'))
    assert not rounding_inside(parse('SELECT DISTINCT X, ROUND(P, 0) AS R FROM E'))  # see rounded_distinct
    for q in ('SELECT X, ROUND(P, 2) AS R FROM E ORDER BY R', 'SELECT X, ROUND(P, 2) AS R FROM E ORDER BY 2',
              'SELECT ROUND(P, 2) + 1 AS R FROM E', 'SELECT X FROM E WHERE ROUND(P, 0) = 1',
              'SELECT X FROM E JOIN F ON ROUND(P, 0) = F.ID', 'SELECT CASE WHEN X = 1 THEN ROUND(P, 0) END AS R FROM E'):
        assert rounding_inside(parse(q)), q


def test_cast_to_a_small_decimal(monkeypatch):
    small, wide = 'SELECT CAST(P AS DECIMAL(3, 1)) AS R FROM E', 'SELECT ROUND(P, 1) AS R FROM E'
    assert not equivalent(small, wide)  # MySQL returns 99.9 for 100
    assert not equivalent(small.replace('P', 'X', 1), wide.replace('P', 'X', 1))
    assert equivalent(small + ' WHERE P BETWEEN 0 AND 99', wide + ' WHERE P BETWEEN 0 AND 99')
    assert equivalent('SELECT CAST(P AS DECIMAL) AS R FROM E WHERE P < 9 AND P > 0', 'SELECT ROUND(P, 0) AS R FROM E WHERE P < 9 AND P > 0')
    monkeypatch.setenv('FLIP_DBMS', 'postgres')
    assert equivalent('SELECT CAST(P AS DECIMAL) AS R FROM E', 'SELECT P AS R FROM E')  # keeps every digit
    monkeypatch.setenv('FLIP_DBMS', 'sqlite')
    with pytest.raises(UnsupportedPair):
        equivalent(small, wide)


def test_nullif_with_a_null_second_argument():
    assert equivalent('SELECT NULLIF(X, ID) AS R FROM E', 'SELECT CASE WHEN X = ID THEN NULL ELSE X END AS R FROM E')
    assert equivalent('SELECT NULLIF(X, NULL) AS R FROM E', 'SELECT X AS R FROM E')
    assert not equivalent('SELECT NULLIF(X, ID) AS R FROM E', 'SELECT X AS R FROM E')


def test_decimal_constants(monkeypatch):
    q1, q2 = 'SELECT ID FROM E WHERE P > 0.1 + 0.2', 'SELECT ID FROM E WHERE P > 0.3'
    assert equivalent(q1, q2)
    monkeypatch.setenv('FLIP_DBMS', 'sqlite')
    assert not equivalent(q1, q2)  # doubles


def test_refused(monkeypatch):
    def refused(q1, q2='SELECT ID FROM E'):
        with pytest.raises(UnsupportedPair):
            equivalent(q1, q2)
    mixed = 'SELECT ID FROM E UNION SELECT ID FROM F INTERSECT SELECT ID FROM G'
    refused(mixed)
    assert equivalent('SELECT ID FROM E UNION (SELECT ID FROM F INTERSECT SELECT ID FROM G)',
                      '(SELECT ID FROM F INTERSECT SELECT ID FROM G) UNION SELECT ID FROM E')
    assert equivalent("SELECT ID FROM E WHERE N = 'UNION' OR N = 'INTERSECT'", "SELECT ID FROM E WHERE N = 'INTERSECT' OR N = 'UNION'")
    refused("SELECT ID FROM E WHERE N = 'é'", "SELECT ID FROM E WHERE N = 'e'")
    refused("SELECT ID FROM E WHERE X > 2147483648")
    refused('SELECT IFNULL(ROUND(P, 0), 0) AS R FROM E', 'SELECT IFNULL(P, 0) AS R FROM E')  # ROUND in one query only
    monkeypatch.setenv('FLIP_DBMS', 'sqlite')
    assert equivalent(mixed, '(SELECT ID FROM E UNION SELECT ID FROM F) INTERSECT SELECT ID FROM G')  # from left to right
    refused("SELECT ID FROM E WHERE N = 'a'", "SELECT ID FROM E WHERE N = 'A'")
    refused("SELECT ID FROM E WHERE D = '2020-2-29'")


def test_round_moves_out_of_a_case_only_if_no_other_branch_changes():
    from flipsql._verieql import Environment, DIALECT
    from flipsql.rewrite import round_outside
    parse = Environment(generate_code=False, timer=False, show_counterexample=False, dialect=DIALECT.ALL).parse_sql_query
    out = lambda e: round_outside(parse(f'SELECT {e} AS R FROM E'), S)['select']['value']  # noqa: E731
    for e in ('IFNULL(ROUND(P, 2), 0)', 'COALESCE(ROUND(P, 2), 0.25, NULL)', 'CASE WHEN X = 1 THEN X ELSE ROUND(P, 0) END',
              'IF(X = 1, ROUND(P, 1), IF(X = 2, ROUND(P + 1, 1), 0))', 'CASE WHEN X = 1 THEN ROUND(P, 0) END'):
        assert set(out(e)) == {'round'}, e
    hidden = 'SELECT CASE WHEN ID = 1 THEN X ELSE ROUND(P, 0) END AS X FROM {}'  # the alias X does not hide the column X
    assert set(round_outside(parse(hidden.format('E')), S)['select']['value']) == {'round'}
    assert set(round_outside(parse(hidden.format('(SELECT ID, MAX(X) AS X, P FROM E) AS T')), S)['select']['value']) == {'round'}
    assert set(round_outside(parse(hidden.format('(SELECT ID, X * 0.5 AS X, P FROM E) AS T')), S)['select']['value']) == {'case'}
    for e in ('IFNULL(ROUND(P, 0), 0.5)', 'IFNULL(ROUND(P, 0), P)', 'CASE WHEN X = 1 THEN ROUND(P, 0) ELSE ROUND(P, 1) END',
              'IFNULL(ROUND(P, -1), 5)', 'IF(ROUND(P, 0) = 1, 1, 0)', 'NULLIF(ROUND(P, 0), 0)', 'IFNULL(P, 0)'):
        assert set(out(e)) != {'round'}, e


def test_distinct_rounded_column():
    """A different project has another row, so rounding cannot merge rows of the first pair; in the second it can."""
    q = 'SELECT {}X, ROUND(AVG(P), 1) AS R FROM E GROUP BY X'
    assert equivalent(q.format(''), q.format('DISTINCT '))
    q = 'SELECT {}ROUND(AVG(P), 1) AS R FROM E GROUP BY X'
    assert not equivalent(q.format(''), q.format('DISTINCT '))
    assert equivalent(q.format('DISTINCT '), q.format('DISTINCT ') + ', X')
