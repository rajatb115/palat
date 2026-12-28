# SPDX-License-Identifier: MIT
"""LIMIT offset, count skips the offset once (bug X23)."""
import pytest

from flipsql import FlipChecker, UnsupportedPair
from flipsql.rewrite import NO_LIMIT, limit_with_offset

SCHEMA = {'E': {'ID': 'INT', 'X': 'INT'}, 'F': {'ID': 'INT', 'Y': 'INT'}}


@pytest.fixture(autouse=True)
def sqlite(monkeypatch):
    monkeypatch.setenv('FLIP_DBMS', 'sqlite')


def equivalent(q1, q2, bound=3):
    return FlipChecker(SCHEMA, q1, q2, [], bound=bound, timeout_ms=60000).separating([]) is None


@pytest.mark.parametrize('q', ['SELECT X FROM E ORDER BY X {}', 'SELECT DISTINCT X FROM E ORDER BY X DESC {}',
                               'SELECT X, COUNT(*) AS C FROM E GROUP BY X ORDER BY X {}',
                               'SELECT X FROM (SELECT X FROM E ORDER BY X {}) AS T'])
def test_both_spellings_agree(q):
    for a, b in ((0, 1), (1, 1), (1, 2), (2, 1)):
        assert equivalent(q.format(f'LIMIT {a}, {b}'), q.format(f'LIMIT {b} OFFSET {a}'))


def test_the_offset_is_skipped_once():
    q = 'SELECT X FROM E ORDER BY X LIMIT 1, 1'
    assert not equivalent(q, 'SELECT X FROM E WHERE 1 = 0', bound=2)  # was "equivalent"
    assert not equivalent(q, 'SELECT X FROM E ORDER BY X LIMIT 2, 1')
    assert equivalent('SELECT X FROM E ORDER BY X LIMIT 3, 1', 'SELECT X FROM E WHERE 1 = 0')


def test_union():
    u = 'SELECT X FROM E UNION ALL SELECT Y FROM F ORDER BY X '
    assert equivalent(u + 'LIMIT 1, 1', u + 'LIMIT 1 OFFSET 1', bound=2)
    assert not equivalent(u + 'LIMIT 1, 1', u + 'LIMIT 1', bound=2)


def test_offset_alone(monkeypatch):
    monkeypatch.setenv('FLIP_DBMS', 'mysql')
    q = 'SELECT X FROM E ORDER BY X OFFSET 1'
    assert equivalent(q, 'SELECT X FROM E ORDER BY X LIMIT 9 OFFSET 1')
    assert not equivalent(q, 'SELECT X FROM E ORDER BY X LIMIT 9 OFFSET 2')


def test_scalar_subquery_with_one_row():
    q = 'SELECT ID FROM E WHERE X = (SELECT Y FROM F ORDER BY Y DESC LIMIT 0, 1)'
    assert equivalent(q, 'SELECT ID FROM E WHERE X = (SELECT MAX(Y) FROM F)', bound=2)


@pytest.mark.parametrize('q', ['SELECT X FROM E LIMIT 1, 1', 'SELECT COUNT(*) AS X FROM E LIMIT 1, 1'])
def test_refused(q):
    with pytest.raises(UnsupportedPair):
        FlipChecker(SCHEMA, q, 'SELECT X FROM E', [], bound=2)


def test_ast():
    q = {'select': {'value': 'X'}, 'from': 'E', 'orderby': {'value': 'X'}}
    assert limit_with_offset({**q, 'limit': [2, 5]}) == ({**q, 'limit': 5, 'offset': 2}, 1)
    assert limit_with_offset({**q, 'limit': [0, 5]}) == ({**q, 'limit': 5}, 1)
    assert limit_with_offset({**q, 'offset': 2}) == ({**q, 'offset': 2, 'limit': NO_LIMIT}, 1)
    plain = {**q, 'limit': 5, 'offset': 2}
    assert limit_with_offset(plain) == (plain, 0)
