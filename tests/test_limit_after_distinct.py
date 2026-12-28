# SPDX-License-Identifier: MIT
"""SELECT DISTINCT ... LIMIT k removes duplicates before it takes k rows (bug X22)."""
import pytest
from mo_sql_parsing import parse

from flipsql import FlipChecker, UnsupportedPair
from flipsql.rewrite import limit_after_distinct

SCHEMA = {'E': {'ID': 'INT', 'X': 'INT'}, 'F': {'ID': 'INT', 'Y': 'INT'}}


def equivalent(q1, q2, bound=3):
    return FlipChecker(SCHEMA, q1, q2, [], bound=bound, timeout_ms=60000).separating([]) is None


@pytest.fixture(autouse=True)
def mysql(monkeypatch):
    monkeypatch.setenv('FLIP_DBMS', 'mysql')


@pytest.mark.parametrize('order', ['X', 'X DESC', '1 DESC', 'E.X'])
def test_duplicates_go_first(order):
    q = f'SELECT DISTINCT X FROM E ORDER BY {order} LIMIT 2'
    direction = 'DESC' if 'DESC' in order else ''
    other = '' if direction else 'DESC'
    assert equivalent(q, f'SELECT X FROM E GROUP BY X ORDER BY X {direction} LIMIT 2')
    assert not equivalent(q, f'SELECT X FROM E GROUP BY X ORDER BY X {other} LIMIT 2')
    assert not equivalent(q, f'SELECT DISTINCT X FROM (SELECT X FROM E ORDER BY X {direction} LIMIT 2) AS T')


def test_join_and_alias():
    q = 'SELECT DISTINCT E.X AS V FROM E JOIN F ON E.ID = F.ID ORDER BY V DESC LIMIT 2'
    same = 'SELECT E.X AS V FROM E JOIN F ON E.ID = F.ID GROUP BY E.X ORDER BY E.X DESC LIMIT 2'
    assert equivalent(q, same, bound=2)
    assert not equivalent(q, same.replace('LIMIT 2', 'LIMIT 1'), bound=2)


def test_inside_a_subquery():
    q = 'SELECT COUNT(*) AS C FROM (SELECT DISTINCT X FROM E ORDER BY X LIMIT 2) AS T'
    assert equivalent(q, 'SELECT COUNT(*) AS C FROM (SELECT X FROM E GROUP BY X ORDER BY X LIMIT 2) AS T')


def test_limit_one_is_left_alone():
    ast = parse('SELECT DISTINCT X FROM E ORDER BY X LIMIT 1')
    assert limit_after_distinct(ast) == (ast, 0)
    ast = parse('SELECT DISTINCT * FROM E ORDER BY X LIMIT 1')
    assert limit_after_distinct(ast) == (ast, 0)


def test_names_and_directions_are_kept():
    new, n = limit_after_distinct(parse('SELECT DISTINCT E.X, ID + 1 AS K FROM E ORDER BY K DESC, E.X LIMIT 5'))
    assert n == 1 and new['limit'] == 5 and 'limit' not in new['from']['value'] and 'orderby' not in new['from']['value']
    assert [i['name'] for i in new['select']] == ['X', 'K']
    assert new['orderby'] == [{'value': 'DISTINCT_1_2', 'sort': 'desc'}, {'value': 'DISTINCT_1_1'}]


@pytest.mark.parametrize('q', ['SELECT DISTINCT * FROM E ORDER BY X LIMIT 2', 'SELECT DISTINCT X FROM E ORDER BY ID LIMIT 2',
                               # SQLite orders a value by any one of its rows (BIRD line 8458)
                               'SELECT DISTINCT X FROM E ORDER BY ID LIMIT 1'])
def test_refused(q):
    with pytest.raises(UnsupportedPair):
        FlipChecker(SCHEMA, q, 'SELECT X FROM E', [], bound=2)
