# SPDX-License-Identifier: MIT
"""k* counts the occurrences of a table in one FROM clause (scripts/kstar_stats.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
from kstar_stats import blocks, from_counts  # noqa: E402


def k(sql, *tables):
    return max(from_counts(b, set(tables)) for b in blocks(sql))


def test_kstar():
    assert k('SELECT * FROM ATOM AS ATOM1 JOIN BOND ON ATOM1.X = BOND.Y AND ATOM1.Z = 1', 'ATOM', 'BOND') == 1
    assert k('SELECT * FROM ATOM A JOIN ATOM B ON A.X = B.X', 'ATOM') == 2
    assert k('SELECT * FROM ATOM, ATOM B', 'ATOM') == 2
    assert k('SELECT * FROM ATOM WHERE X IN (SELECT X FROM ATOM)', 'ATOM') == 1
    assert k('SELECT * FROM "ORDER" JOIN ORDER O ON O.X = 1 ORDER BY O.X', 'ORDER') == 2
    assert k('SELECT X FROM ATOM UNION SELECT X FROM ATOM', 'ATOM') == 1
    assert k('SELECT * FROM MEMBER T1 JOIN ZIP_CODE T2 ON T1.ZIP = T2.ZIP_CODE', 'MEMBER', 'ZIP_CODE') == 1
