# SPDX-License-Identifier: MIT
"""QED translation guards (finding F15): QED must never prove a pair that is
non-equivalent under SQL semantics, and must still prove simple equivalent pairs."""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import atoms as A, prover  # noqa: E402

needs_qed = pytest.mark.skipif(not (os.path.exists(prover.PROVER) and os.path.exists(prover.PARSER_JAR)),
                               reason='QED not built')
S = {'A': {'I': 'INT', 'J': 'INT', 'K': 'INT'}, 'B': {'X': 'INT', 'Y': 'INT'}}


def qed(atoms, q1, q2):
    tr = prover.translate(S, atoms, q1, q2)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'case.sql')
        with open(path, 'w') as f:
            f.write(tr.text)
        prover.parse_files([path])
        return prover.prove(path[:-4] + '.json')


def test_count_over_nullable_column_is_unsupported():
    with pytest.raises(prover.Unsupported, match='COUNT'):
        prover.translate(S, [], 'SELECT COUNT(A.J) FROM A', 'SELECT COUNT(*) FROM A')
    prover.translate(S, [A.NotNull('A', 'J')], 'SELECT COUNT(A.J) FROM A', 'SELECT COUNT(*) FROM A')
    with pytest.raises(prover.Unsupported, match='COUNT'):  # outer join can make J NULL
        prover.translate(S, [A.NotNull('A', 'J')], 'SELECT COUNT(A.J) FROM B LEFT JOIN A ON A.I = B.X',
                         'SELECT COUNT(*) FROM B')


def test_nullable_unique_and_foreign_keys_are_dropped():
    tr = prover.translate(S, [A.Unique('A', ('I',)), A.Inclusion('B', ('X',), 'A', ('I',))],
                          'SELECT A.I FROM A', 'SELECT A.I FROM A')
    assert 'UNIQUE' not in tr.text and len(tr.dropped) == 2
    tr = prover.translate(S, [A.Unique('A', ('I',)), A.NotNull('A', 'I')], 'SELECT A.I FROM A', 'SELECT A.I FROM A',
                          keys=True)
    assert 'UNIQUE (I)' in tr.text and 'I INTEGER NOT NULL' in tr.text
    tr = prover.translate(S, [A.Unique('A', ('I',)), A.NotNull('A', 'I')], 'SELECT A.I FROM A', 'SELECT A.I FROM A')
    assert 'UNIQUE' not in tr.text  # keys off by default


@needs_qed
@pytest.mark.parametrize('atoms,q1,q2', [
    ([], 'SELECT A.I FROM A WHERE A.J NOT IN (SELECT B.Y FROM B)',
     'SELECT A.I FROM A WHERE NOT EXISTS (SELECT * FROM B WHERE B.Y = A.J)'),
    ([A.Unique('A', ('I',))], 'SELECT DISTINCT A.I FROM A', 'SELECT A.I FROM A'),
    ([], 'SELECT A.I FROM A WHERE A.J = 1 OR A.J <> 1', 'SELECT A.I FROM A'),
    ([A.Check('A', A.Cmp('gt', A.Col('J'), A.Const(5)))], 'SELECT A.I FROM A WHERE A.J > 3', 'SELECT A.I FROM A'),
    ([], 'SELECT A.I FROM A ORDER BY A.I', 'SELECT A.I FROM A ORDER BY A.I DESC'),
])
def test_qed_does_not_prove_non_equivalent_pairs(atoms, q1, q2):
    assert qed(atoms, q1, q2) != 'proved'


@needs_qed
@pytest.mark.parametrize('atoms,q1,q2', [
    ([A.NotNull('A', 'J'), A.NotNull('B', 'Y')], 'SELECT A.I FROM A WHERE A.J NOT IN (SELECT B.Y FROM B)',
     'SELECT A.I FROM A WHERE NOT EXISTS (SELECT * FROM B WHERE B.Y = A.J)'),
    ([], 'SELECT A.I FROM A WHERE A.J = 1', 'SELECT A.I FROM A WHERE 1 = A.J'),
])
def test_qed_proves_equivalent_pairs(atoms, q1, q2):
    assert qed(atoms, q1, q2) == 'proved'


def test_mysql_to_calcite_rewrite():
    out = prover.mysql_to_calcite(
        "SELECT IF(A.X != 1, \"yes\", IFNULL(B.VALUE, 0)) AS RESULT, EXTRACT(YEAR FROM D) "
        "FROM T WHERE T.TIMESTAMP > 'it''s != x' GROUP BY RESULT", {'VALUE', 'TIMESTAMP', 'D', 'X'})
    assert "CASE WHEN A.X <> 1 THEN  'yes' ELSE  COALESCE(B.\"VALUE\", 0) END" in out
    assert 'AS "RESULT"' in out and 'GROUP BY "RESULT"' in out
    assert 'EXTRACT(YEAR FROM D)' in out and 'T."TIMESTAMP"' in out
    assert "'it''s != x'" in out  # literals untouched


@needs_qed
def test_rewritten_mysql_pairs():
    s = {'T': {'ID': 'INT', 'VALUE': 'INT'}}
    tr = prover.translate(s, [], 'SELECT IFNULL(T.VALUE, 0) FROM T', 'SELECT COALESCE(T.VALUE, 0) FROM T')
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'case.sql')
        open(path, 'w').write(tr.text)
        prover.parse_files([path])
        assert prover.prove(path[:-4] + '.json') == 'proved'


@needs_qed
def test_key_bug_is_avoided():
    """probes/qed_key_bug.sql: with keys passed QED proves a non-equivalent pair."""
    s = {'CUSTOMERS': {'CUSTOMER_ID': 'INT', 'CUSTOMER_NAME': 'VARCHAR'},
         'ORDERS': {'ORDER_ID': 'INT', 'CUSTOMER_ID': 'INT', 'PRODUCT_NAME': 'VARCHAR'}}
    w = ' WHERE ' + ' AND '.join(f"CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = '{p}')"
                                 for p in ('A', 'B'))
    atoms = [A.NotNull('CUSTOMERS', 'CUSTOMER_ID'), A.NotNull('ORDERS', 'ORDER_ID'), A.Unique('ORDERS', ('ORDER_ID',))]
    tr = prover.translate(s, atoms, 'SELECT CUSTOMER_ID FROM CUSTOMERS' + w, 'SELECT DISTINCT CUSTOMER_ID FROM CUSTOMERS' + w)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'case.sql')
        open(path, 'w').write(tr.text)
        prover.parse_files([path])
        assert prover.prove(path[:-4] + '.json') != 'proved'
    tr = prover.translate(s, atoms, 'SELECT CUSTOMER_ID FROM CUSTOMERS' + w, 'SELECT DISTINCT CUSTOMER_ID FROM CUSTOMERS' + w,
                          keys=True)
    with tempfile.TemporaryDirectory() as d:  # the bug itself: delete this half once QED is fixed
        path = os.path.join(d, 'case.sql')
        open(path, 'w').write(tr.text)
        prover.parse_files([path])
        assert prover.prove(path[:-4] + '.json') == 'proved'
