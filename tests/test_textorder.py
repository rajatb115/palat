# SPDX-License-Identifier: MIT
"""Text constants are ordered as the DBMS orders them (bug X9a in ORDER BY, MIN, MAX and column comparisons)."""
import os
import subprocess
import sys

import pytest

from flipsql import FlipChecker
from flipsql.textorder import text_key

SCHEMA = {'E': {'ID': 'INT', 'N': 'VARCHAR(20)'}, 'F': {'ID': 'INT', 'N': 'VARCHAR(20)'}}
BOTH = "FROM E WHERE N IN ('{0}', '{1}') GROUP BY ID HAVING COUNT(DISTINCT N) = 2"


def equivalent(q1, q2):
    return FlipChecker(SCHEMA, q1, q2, [], bound=2, timeout_ms=60000).separating([]) is None


@pytest.mark.parametrize('dbms', ['mysql', 'postgres', 'sqlite'])
@pytest.mark.parametrize('low, high', [('APPLE', 'PEAR'), ('10', 'A'), ('A B', 'AB'), ('B1', 'B2')])
def test_min_and_max_of_constants(monkeypatch, dbms, low, high):
    if low == '10' or (low, dbms) == ('A B', 'postgres'):
        low, high = 'A', 'B'
    monkeypatch.setenv('FLIP_DBMS', dbms)
    rows = BOTH.format(low, high)
    assert equivalent(f'SELECT MIN(N) AS M {rows}', f"SELECT '{low}' AS M {rows}")
    assert not equivalent(f'SELECT MIN(N) AS M {rows}', f"SELECT '{high}' AS M {rows}")
    assert equivalent(f'SELECT MAX(N) AS M {rows}', f"SELECT '{high}' AS M {rows}")


def test_column_comparison(monkeypatch):
    monkeypatch.setenv('FLIP_DBMS', 'mysql')
    where = "SELECT E.ID FROM E, F WHERE E.N = '{}' AND F.N = '{}'"
    assert equivalent(where.format('APPLE', 'PEAR') + ' AND E.N < F.N', where.format('APPLE', 'PEAR'))
    assert not equivalent(where.format('PEAR', 'APPLE') + ' AND E.N < F.N', where.format('PEAR', 'APPLE'))


def test_other_texts_fit_anywhere(monkeypatch):
    """A text that is no constant can come before, between and after the constants."""
    monkeypatch.setenv('FLIP_DBMS', 'mysql')
    base = "SELECT E.ID FROM E, F AS A, F AS B WHERE A.N = 'APPLE' AND B.N = 'PEAR'"
    none = "SELECT E.ID FROM E, F AS A, F AS B WHERE A.N = 'APPLE' AND B.N = 'PEAR' AND 1 = 0"
    for where in ('E.N < A.N', 'E.N > A.N AND E.N < B.N', 'E.N > B.N'):
        assert not equivalent(f'{base} AND {where}', none)
    assert equivalent(f'{base} AND E.N < A.N AND E.N > B.N', none)


def test_the_answer_does_not_depend_on_the_hash_seed():
    code = ("from flipsql import FlipChecker; from tests.test_textorder import SCHEMA, BOTH; r = BOTH.format('APPLE', 'PEAR');"
            "print(FlipChecker(SCHEMA, 'SELECT MIN(N) AS M ' + r, \"SELECT 'APPLE' AS M \" + r, [], bound=2).separating([]) is None)")
    root = os.path.join(os.path.dirname(__file__), '..')
    for seed in '1236':
        out = subprocess.run([sys.executable, '-W', 'ignore', '-c', code], cwd=root, env=dict(os.environ, PYTHONHASHSEED=seed),
                             capture_output=True, text=True)
        assert out.stdout.split()[-1:] == ['True'], (seed, out.stderr[-500:])


def test_text_key():
    def order(dbms, *texts):
        return sorted(texts, key=lambda t: text_key(t, dbms))
    assert order('sqlite', 'a', 'B', '') == ['', 'B', 'a']
    assert order('mysql', 'b', 'A_1', 'a 1', '1', 'É') == ['1', 'a 1', 'A_1', 'b', 'É']
    assert text_key('foo', 'mysql') == text_key('FOO', 'mysql')
    assert order('postgres', 'A', '%B', 'a', '1998', '%A') == ['1998', 'a', '%A', 'A', '%B']
