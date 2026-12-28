# SPDX-License-Identifier: MIT
# ruff: noqa: E501
"""Cross-check of every correction to VeriEQL's encoding: the original failing pair of each
defect (supplement/reproductions) and variations of it, on random databases with at
most N rows, on every DBMS that accepts the pair. The corrected encoding must agree with the
DBMS on every database, in both directions, or report the pair as unsupported. OPERATORS
does the same for the other SQL operators, with negative constants, zeros and NULLs.

Usage: python scripts/check_every_fix.py [COUNT]   (default 150 databases per pair and DBMS)
"""
import collections
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE,
                *(os.path.join(HERE, '..', *d, 'reproductions', '_harness') for d in (('paper_a', 'supplement'), ('supplement',)))]
from conformance_check import check_pair  # noqa: E402

E = {'E': {'ID': 'INT', 'X': 'INT', 'D': 'DATE', 'N': 'VARCHAR', 'P': 'NUMERIC'}, 'F': {'ID': 'INT', 'Y': 'INT'}}
L = 'SELECT A.ID, B.K FROM E AS A LEFT JOIN ({}) AS B ON A.ID = B.ID'
VARIANTS = {  # id: pairs that exercise the corrected construct in other positions
    'X4a': [('SELECT ID FROM E WHERE X <=> ID', 'SELECT ID FROM E WHERE X = ID OR (X IS NULL AND ID IS NULL)'),
            ('SELECT ID FROM E WHERE NOT (X <=> 1)', 'SELECT ID FROM E WHERE X <> 1'),
            ('SELECT E.ID FROM E JOIN F ON E.ID <=> F.ID', 'SELECT E.ID FROM E JOIN F ON E.ID = F.ID')],
    'X4b': [('SELECT ID FROM E WHERE X IS NOT DISTINCT FROM NULL', 'SELECT ID FROM E WHERE X IS NULL'),
            ('SELECT ID FROM E WHERE X IS DISTINCT FROM 1', 'SELECT ID FROM E WHERE X <> 1'),
            ("SELECT ID FROM E WHERE N IS NOT 'a'", "SELECT ID FROM E WHERE N <> 'a'")],
    'X4c': [('SELECT ID FROM E WHERE (ID, X) NOT IN (SELECT ID, Y FROM F)', 'SELECT ID FROM E WHERE ID NOT IN (SELECT ID FROM F)'),
            ('SELECT ID FROM E WHERE (ID, X) IN (SELECT ID, Y FROM F)', 'SELECT E.ID FROM E JOIN F ON E.ID = F.ID AND X = Y'),
            ('SELECT ID FROM E WHERE NOT ((ID, X) IN (SELECT ID, Y FROM F))', 'SELECT ID FROM E WHERE (ID, X) NOT IN (SELECT ID, Y FROM F)')],
    'X4d': [('SELECT ID FROM E WHERE COALESCE(X, 0) = 0', 'SELECT ID FROM E WHERE X = 0'),
            ('SELECT COALESCE(X, ID) AS R FROM E', 'SELECT X AS R FROM E')],
    'X4e': [('SELECT ID, X AS K FROM E ORDER BY K', 'SELECT ID, X AS K FROM E ORDER BY X')],
    'X6': [('SELECT ID, COUNT(*) AS C FROM E WHERE X = 1 GROUP BY ID ORDER BY COUNT(*) DESC, ID LIMIT 1',
            'SELECT ID, COUNT(*) AS C FROM E WHERE X = 1 GROUP BY ID ORDER BY ID LIMIT 1')],
    'X7': [('SELECT ID FROM E EXCEPT SELECT ID FROM F', 'SELECT DISTINCT ID FROM E WHERE ID NOT IN (SELECT ID FROM F)'),
           ('SELECT X FROM E EXCEPT SELECT Y FROM F', 'SELECT DISTINCT X FROM E')],
    'X8': [('SELECT DISTINCT COUNT(*) AS C FROM E ORDER BY C LIMIT 1', 'SELECT COUNT(*) AS C FROM E'),
           ('SELECT COUNT(*) AS C FROM E ORDER BY COUNT(*) LIMIT 1', 'SELECT COUNT(ID) AS C FROM E'),
           ('SELECT MAX(X) AS M FROM E ORDER BY MAX(X) DESC LIMIT 1', 'SELECT X AS M FROM E ORDER BY X DESC LIMIT 1')],
    'X10': [('SELECT ID, COUNT(*) AS C FROM E GROUP BY ID ORDER BY COUNT(*), ID', 'SELECT ID, COUNT(*) AS C FROM E GROUP BY ID ORDER BY ID'),
            ('SELECT ID, SUM(X), MAX(X) FROM E GROUP BY ID ORDER BY SUM(X), ID', 'SELECT ID, SUM(X), MAX(X) FROM E GROUP BY ID ORDER BY MAX(X), ID')],
    'X11': [('SELECT ABS(X) AS S, ID FROM E ORDER BY S, ID', 'SELECT ABS(X) AS S, ID FROM E ORDER BY X, ID'),
            ('SELECT X + 1 AS S, ID FROM E ORDER BY 1, 2', 'SELECT X + 1 AS S, ID FROM E ORDER BY X, ID')],
    'X12': [(L.format('SELECT ID, 1 AS K FROM E'), L.format('SELECT ID, 1 AS K FROM E WHERE X = 1')),
            (L.format("SELECT ID, 'a' AS K FROM F"), "SELECT E.ID, 'a' AS K FROM E LEFT JOIN F ON E.ID = F.ID"),
            (L.format('SELECT ID, TRUE AS K FROM F'), 'SELECT E.ID, F.ID = F.ID AS K FROM E LEFT JOIN F ON E.ID = F.ID'),
            (L.format('SELECT ID, 1 AS K FROM F GROUP BY ID HAVING COUNT(*) > 1'), L.format('SELECT ID, 1 AS K FROM F GROUP BY ID')),
            ('SELECT A.ID, B.K FROM (SELECT ID, 1 AS K FROM F) AS B RIGHT JOIN E AS A ON A.ID = B.ID', L.format('SELECT ID, 1 AS K FROM F')),
            ("SELECT 'a' AS K, COUNT(ID) AS C FROM E", "SELECT 'a' AS K, SUM(CASE WHEN ID IS NULL THEN 0 ELSE 1 END) AS C FROM E"),
            ("SELECT 'a' AS K, COUNT(*) AS C FROM E UNION ALL SELECT 'b' AS K, COUNT(*) AS C FROM F",
             "SELECT 'a' AS K, COUNT(ID) AS C FROM E UNION ALL SELECT 'b' AS K, COUNT(ID) AS C FROM F"),
            ("SELECT ID, 'a' AS K, SUM(X) AS S FROM E GROUP BY ID, K", "SELECT ID, 'a' AS K, MAX(X) AS S FROM E GROUP BY ID"),
            ("SELECT ID, 5 AS K FROM E ORDER BY K, ID", 'SELECT ID, 5 AS K FROM E ORDER BY ID DESC'),
            ("SELECT ID, 1 AS K FROM E UNION SELECT ID, 2 AS K FROM F", 'SELECT ID, 1 AS K FROM E UNION ALL SELECT ID, 2 AS K FROM F'),
            ('SELECT ID, 5 AS X FROM E', 'SELECT ID, X FROM E'),
            ('SELECT ID, X AS A, NULL AS B FROM E WHERE X = 1 UNION ALL SELECT ID, NULL AS A, X AS B FROM E WHERE X = 2',
             'SELECT ID, X AS A, NULL AS B FROM E WHERE X IN (1, 2)'),
            ('SELECT ID, MAX(A) AS A FROM (SELECT ID, NULL AS A FROM E UNION ALL SELECT ID, Y AS A FROM F) AS T GROUP BY ID',
             'SELECT ID, MAX(Y) AS A FROM F GROUP BY ID')],
    'X13': [('SELECT A.ID, E.X FROM (SELECT ID, MIN(X) AS X FROM E GROUP BY ID) AS A LEFT JOIN E ON A.ID = E.ID AND A.X = E.X',
             'SELECT ID, X FROM E WHERE (ID, X) IN (SELECT ID, MIN(X) FROM E GROUP BY ID)'),
            ('SELECT A.X, B.X AS Z FROM (SELECT ID, MAX(X) AS X FROM E GROUP BY ID) AS A JOIN E AS B ON A.ID = B.ID',
             'SELECT B.X, B.X AS Z FROM E AS B WHERE ID IS NOT NULL'),
            ('SELECT A.X FROM (SELECT X + 1 AS X FROM E) AS A JOIN (SELECT X FROM E) AS B ON A.X = B.X',
             'SELECT A.X FROM E AS A JOIN E AS B ON A.X = B.X'),
            ('SELECT A.D FROM (SELECT ID, MIN(D) AS D FROM E GROUP BY ID) AS A LEFT JOIN E ON A.ID = E.ID AND A.D = E.D',
             'SELECT D FROM E'),
            ('SELECT A.X FROM (SELECT ID, X FROM E) AS A LEFT JOIN (SELECT ID, SUM(X) AS X FROM E GROUP BY ID) AS B ON A.ID = B.ID WHERE B.X > A.X',
             'SELECT X FROM E WHERE X < 0'),
            ('SELECT A.X FROM E AS A JOIN (SELECT ID, 0.5 AS M, MAX(X) AS X FROM E GROUP BY ID) AS B ON A.ID = B.ID', 'SELECT X FROM E')],
    'X14': [('SELECT ID FROM (SELECT ID, AVG(X) AS M FROM E GROUP BY ID) AS A WHERE M > 1 AND M < 2', 'SELECT ID FROM E WHERE 1 = 0'),
            ('SELECT AVG(X) AS M FROM E', 'SELECT MAX(X) AS M FROM E'),
            ('SELECT ID, 0.5 * X AS M FROM E', 'SELECT ID, X / 2.0 AS M FROM E'),
            ('SELECT ID FROM E WHERE P > 1', 'SELECT ID FROM E WHERE P >= 2'),
            ('SELECT SUM(P) AS S FROM E', 'SELECT SUM(P) AS S FROM E WHERE P <> 0.5'),
            ('SELECT ID, M FROM (SELECT ID, CASE WHEN X > 1 THEN 0.76 ELSE 1 END AS M FROM E) AS A', 'SELECT ID, 1 AS M FROM E'),
            ('SELECT A.ID, B.M FROM E AS A LEFT JOIN (SELECT ID, AVG(X) AS M FROM E GROUP BY ID) AS B ON A.ID = B.ID',
             'SELECT ID, X AS M FROM E'),
            ('SELECT ID, AVG(X) AS M FROM E GROUP BY ID UNION SELECT ID, 1 AS M FROM F', 'SELECT ID, AVG(X) AS M FROM E GROUP BY ID'),
            ('SELECT ID FROM E WHERE MOD(X, 2) = 1 AND P > 0.5', 'SELECT ID FROM E WHERE X = 1 AND P > 0.5')],
    'X15': [('SELECT ID FROM E WHERE X IS NOT TRUE', 'SELECT ID FROM E WHERE X = 0'),
            ('SELECT ID FROM E WHERE (X = 1) IS NOT TRUE', 'SELECT ID FROM E WHERE X <> 1'),
            ('SELECT ID FROM E WHERE (X = 1) IS NOT FALSE', 'SELECT ID FROM E WHERE X = 1'),
            ('SELECT ID FROM E WHERE X IS FALSE', 'SELECT ID FROM E WHERE X <> 1'),
            ('SELECT ID FROM E WHERE (X = 1) IS TRUE', 'SELECT ID FROM E WHERE (X = 1) IS FALSE'),
            ('SELECT A.ID FROM E AS A LEFT JOIN (SELECT ID, TRUE AS K FROM F) AS B ON A.ID = B.ID WHERE B.K IS NOT TRUE',
             'SELECT ID FROM E WHERE ID NOT IN (SELECT ID FROM F)')],
    'X16': [('SELECT ID FROM E WHERE X = (SELECT Y FROM F WHERE ID = 1 ORDER BY Y DESC LIMIT 1)',
             'SELECT ID FROM E WHERE X = (SELECT MAX(Y) FROM F WHERE ID = 1)'),
            ('SELECT ID FROM E WHERE X < (SELECT Y FROM F WHERE ID = 1 ORDER BY Y LIMIT 1)', 'SELECT ID FROM E'),
            ('SELECT ID FROM E WHERE X > (SELECT AVG(Y) FROM F WHERE ID = 2)', 'SELECT ID FROM E WHERE X > 1'),
            ('SELECT ID FROM E WHERE NOT (X = (SELECT Y FROM F WHERE ID = 1 ORDER BY Y LIMIT 1))', 'SELECT ID FROM E')],
    'X18': [("SELECT CASE WHEN X > 1 THEN 'a' ELSE 'b' END AS K, COUNT(*) AS C FROM E GROUP BY K",
             "SELECT CASE WHEN X > 1 THEN 'a' ELSE 'b' END AS K, COUNT(*) AS C FROM E GROUP BY CASE WHEN X > 1 THEN 'a' ELSE 'b' END"),
            ('SELECT X + 1 AS K, SUM(ID) AS C FROM E GROUP BY K', 'SELECT X + 1 AS K, SUM(ID) AS C FROM E GROUP BY X'),
            ('SELECT ABS(X) AS K, COUNT(*) AS C FROM E GROUP BY K', 'SELECT ABS(X) AS K, COUNT(*) AS C FROM E GROUP BY X')],
    'X21': [('SELECT IFNULL(X, 0) AS K, COUNT(*) AS C FROM E GROUP BY IFNULL(X, 0)', 'SELECT K, COUNT(*) AS C FROM (SELECT IFNULL(X, 0) AS K FROM E) AS T GROUP BY K'),
            ('SELECT CASE WHEN X > 1 THEN 1 ELSE 0 END AS K FROM E GROUP BY K', 'SELECT DISTINCT CASE WHEN X > 1 THEN 1 ELSE 0 END AS K FROM E'),
            ('SELECT A.ID, CASE WHEN B.Y > 1 THEN 1 ELSE 0 END AS K FROM E AS A LEFT JOIN F AS B ON A.ID = B.ID GROUP BY 1, 2',
             'SELECT DISTINCT A.ID, CASE WHEN B.Y > 1 THEN 1 ELSE 0 END AS K FROM E AS A LEFT JOIN F AS B ON A.ID = B.ID')],
    'X20': [("SELECT ID, 'b' AS X, COUNT(*) AS A FROM E GROUP BY ID HAVING COUNT(DISTINCT X) = 2", "SELECT ID, 'b' AS X, COUNT(*) AS A FROM E GROUP BY ID HAVING MIN(X) <> MAX(X)"),
            ('SELECT ID, 1 AS X FROM E GROUP BY ID HAVING COUNT(X) = 2', 'SELECT ID, 1 AS X FROM E GROUP BY ID'),
            ('SELECT ID, ID + 1 AS X FROM E GROUP BY ID HAVING SUM(X + 1) > 3', 'SELECT ID, ID + 1 AS X FROM E GROUP BY ID HAVING SUM(E.X) + COUNT(E.X) > 3'),
            ('SELECT ID, NULL AS X FROM E GROUP BY ID HAVING COUNT(X) > 0', 'SELECT ID, NULL AS X FROM E GROUP BY ID HAVING MAX(E.X) IS NOT NULL')],
    'X19': [('SELECT ID FROM E WHERE MOD(X, 2) = 1 OR X = -3', 'SELECT ID FROM E WHERE X IN (1, 3, -3)'),
            ('SELECT MOD(X, -2) AS K FROM E WHERE X <> -3 OR X = -3', 'SELECT MOD(X, 2) AS K FROM E WHERE X IS NOT NULL')],
    'X9d': [("SELECT MIN(N) AS M FROM E WHERE N IN ('a', 'b')", "SELECT MAX(N) AS M FROM E WHERE N IN ('a', 'b')"),
            ("SELECT ID, MIN(N) AS M FROM E WHERE N IN ('b', 'c') GROUP BY ID HAVING COUNT(DISTINCT N) = 2", "SELECT ID, 'b' AS M FROM E WHERE N IN ('b', 'c') GROUP BY ID HAVING COUNT(DISTINCT N) = 2"),
            ("SELECT A.ID FROM E AS A, E AS B WHERE A.N < B.N AND A.N = 'c' AND B.N = 'a'", 'SELECT ID FROM E WHERE 1 = 0'),
            ("SELECT N FROM E WHERE N IN ('a', 'b', 'c') ORDER BY N DESC LIMIT 1", "SELECT N FROM E WHERE N IN ('a', 'b', 'c') ORDER BY N LIMIT 1"),
            ("SELECT CASE WHEN X > 1 THEN 'High' ELSE 'Low' END AS K FROM E ORDER BY K LIMIT 1", "SELECT CASE WHEN X > 1 THEN 'High' ELSE 'Low' END AS K FROM E ORDER BY K DESC LIMIT 1")],
    'X22': [('SELECT DISTINCT X FROM E ORDER BY X DESC LIMIT 2', 'SELECT X FROM E GROUP BY X ORDER BY X DESC LIMIT 2'),
            ('SELECT DISTINCT E.X AS V, F.Y FROM E, F ORDER BY V, 2 DESC LIMIT 3', 'SELECT E.X AS V, F.Y FROM E, F GROUP BY E.X, F.Y ORDER BY E.X, F.Y DESC LIMIT 3'),
            ('SELECT DISTINCT E.X FROM E JOIN F ON E.ID = F.ID ORDER BY E.X LIMIT 2', 'SELECT E.X FROM E JOIN F ON E.ID = F.ID ORDER BY E.X LIMIT 2'),
            ('SELECT COUNT(*) AS C FROM (SELECT DISTINCT X FROM E ORDER BY X LIMIT 2) AS T', 'SELECT COUNT(*) AS C FROM (SELECT X FROM E ORDER BY X LIMIT 2) AS T')],
    'X23': [('SELECT X FROM E ORDER BY X LIMIT 1, 1', 'SELECT X FROM E ORDER BY X LIMIT 1 OFFSET 1'),
            ('SELECT X FROM E ORDER BY X DESC LIMIT 1, 2', 'SELECT X FROM E ORDER BY X DESC LIMIT 2'),
            ('SELECT DISTINCT X FROM E ORDER BY X LIMIT 1, 1', 'SELECT DISTINCT X FROM E ORDER BY X LIMIT 0, 1'),
            ('SELECT X, COUNT(*) AS C FROM E GROUP BY X ORDER BY X LIMIT 1, 1', 'SELECT X, COUNT(*) AS C FROM E GROUP BY X ORDER BY X DESC LIMIT 1, 1'),
            ('SELECT ID FROM E WHERE X = (SELECT Y FROM F ORDER BY Y LIMIT 1, 1)', 'SELECT ID FROM E WHERE X = (SELECT Y FROM F ORDER BY Y LIMIT 1)')],
    'X17': [("SELECT ID FROM E WHERE D = '1959-03-01'", "SELECT ID FROM E WHERE D <= '1959-03-01'"),
            ("SELECT ID FROM E WHERE D > '1959-03-01'", 'SELECT ID FROM E WHERE D IS NOT NULL')],
}
GUARDS = [('text = number', 'SELECT E.ID FROM E JOIN F ON E.N = F.Y'), ('text IN number', 'SELECT ID FROM E WHERE N IN (SELECT Y FROM F)'), ('GROUPING SETS', 'SELECT ID FROM E GROUP BY GROUPING SETS(ID, X)'), ('integer /', 'SELECT ID FROM E WHERE X / 2 = 1'), ('MOD', 'SELECT MOD(P, 2) AS ID FROM E'), ('INTERSECT ALL', 'SELECT ID FROM E INTERSECT ALL SELECT ID FROM F'),
          ('date condition', 'SELECT ID FROM E WHERE D'), ('text condition', 'SELECT ID FROM E WHERE N'), ('chained', 'SELECT ID FROM E WHERE 1 < X < 3'), ('SUM(text)', 'SELECT SUM(N) AS ID FROM E'),
          ('HAVING', 'SELECT COUNT(*) AS ID FROM E HAVING COUNT(*) > 1'), ('OFFSET', 'SELECT ID FROM (SELECT ID FROM E ORDER BY ID) AS A LIMIT 1 OFFSET 1'),
          ('FILTER', "SELECT COUNT(DISTINCT X) FILTER (WHERE N = 'a') AS ID FROM E"), ('text/date', "SELECT ID FROM E WHERE N = '2019-09-09'"), ('X9a', "SELECT ID FROM E WHERE N > 'a'"), ('X9b', "SELECT ID FROM E WHERE N = '52'"), ('X9b', 'SELECT ID FROM E WHERE E.N = 52'),
          ('X9c', "SELECT ID FROM E WHERE D > '2024-01-01 10:00:00'"), ('X4d', 'SELECT ID FROM E WHERE COALESCE(X = 1, TRUE)'),
          ('X4e', 'SELECT ID AS X FROM E ORDER BY X'), ('date', 'SELECT ID FROM E WHERE D + 1 = D'), ('date', 'SELECT ID FROM E WHERE D - D = 1'),
          ('number/string', "SELECT ID FROM E WHERE X <> 'NULL'"), ('IF', 'SELECT ID FROM E WHERE IF(X = 1, ID, 0)'),
          ('subquery', 'SELECT ID FROM E WHERE X = (SELECT Y FROM F)'), ('CAST', 'SELECT CAST(X / 2 AS INTEGER) AS ID FROM E'),
          ('STR_TO_DATE', "SELECT ID FROM E WHERE D > STR_TO_DATE('2019-07-27', '%Y-%M-%D')"),
          ('ROUND', 'SELECT ID FROM E GROUP BY ID HAVING ROUND(AVG(X), 0) = 1'), ('BOOL_AND', 'SELECT BOOL_AND(X = 1) AS ID FROM E'),
          ('USING', 'SELECT F.ID FROM E LEFT JOIN F USING (ID)'), ('X22', 'SELECT DISTINCT * FROM E ORDER BY X LIMIT 2'),
          ('X22', 'SELECT DISTINCT X FROM E ORDER BY ID LIMIT 2'), ('X23', 'SELECT ID FROM (SELECT ID FROM E ORDER BY ID) AS A LIMIT 1, 1')]

# the filter keeps every row and only puts negative constants into the data
H = ' WHERE X <> -3 OR X = -3 OR Y = -2 OR X IS NULL'
OPERATORS = [
    ('SELECT MOD(X, 2) AS R FROM E'+H,'SELECT X AS R FROM E'),
    ('SELECT X % 3 AS R FROM E'+H,'SELECT Y AS R FROM E'),
    ('SELECT MOD(X, Y) AS R FROM E'+H,'SELECT X AS R FROM E'),
    ('SELECT MOD(P, 2) AS R FROM E','SELECT P AS R FROM E'),
    ('SELECT ABS(X) AS R FROM E'+H,'SELECT X AS R FROM E'),
    ('SELECT P / X AS R FROM E'+H,'SELECT P AS R FROM E'),
    ('SELECT P / 0 AS R FROM E','SELECT P AS R FROM E'),
    ('SELECT NULLIF(X, 1) AS R FROM E','SELECT X AS R FROM E'),
    ('SELECT -X AS R FROM E','SELECT X AS R FROM E'),
    ('SELECT X - Y - 1 AS R FROM E','SELECT X - (Y - 1) AS R FROM E'),
    ('SELECT X * Y AS R FROM E','SELECT X + Y AS R FROM E'),
    ('SELECT POWER(X, 2) AS R FROM E','SELECT X * X AS R FROM E'),
    ('SELECT CASE WHEN X > 1 THEN 1 END AS R FROM E','SELECT CASE WHEN X > 1 THEN 1 ELSE 0 END AS R FROM E'),
    ('SELECT CASE X WHEN 1 THEN 5 WHEN NULL THEN 6 ELSE 7 END AS R FROM E','SELECT CASE WHEN X = 1 THEN 5 ELSE 7 END AS R FROM E'),
    ('SELECT ID FROM E WHERE X BETWEEN 2 AND 1','SELECT ID FROM E WHERE X BETWEEN 1 AND 2'),
    ('SELECT ID FROM E WHERE X NOT BETWEEN 1 AND Y','SELECT ID FROM E WHERE X < 1'),
    ('SELECT ID FROM E WHERE X IN (1, NULL)','SELECT ID FROM E WHERE X = 1'),
    ('SELECT ID FROM E WHERE X NOT IN (1, NULL)','SELECT ID FROM E WHERE X <> 1'),
    ('SELECT ID FROM E WHERE NOT (X = 1 OR Y = 1)','SELECT ID FROM E WHERE X <> 1 AND Y <> 1'),
    ('SELECT ID FROM E WHERE (X = 1 AND Y = 1) IS NULL','SELECT ID FROM E WHERE X IS NULL OR Y IS NULL'),
    ('SELECT ID FROM E WHERE X = 1 IS NOT NULL','SELECT ID FROM E WHERE X = 1'),
    ('SELECT COUNT(*) AS C, COUNT(X) AS A, COUNT(DISTINCT X) AS B FROM E','SELECT COUNT(X) AS C, COUNT(X) AS A, COUNT(X) AS B FROM E'),
    ('SELECT SUM(DISTINCT X) AS R FROM E','SELECT SUM(X) AS R FROM E'),
    ('SELECT AVG(DISTINCT X) AS R FROM E','SELECT AVG(X) AS R FROM E'),
    ('SELECT MIN(X) AS R, MAX(Y) AS T FROM E','SELECT MAX(X) AS R, MIN(Y) AS T FROM E'),
    ('SELECT MIN(D) AS R FROM E','SELECT MAX(D) AS R FROM E'),
    ('SELECT MAX(N) AS R FROM E','SELECT MIN(N) AS R FROM E'),
    ('SELECT SUM(X + Y) AS R FROM E','SELECT SUM(X) + SUM(Y) AS R FROM E'),
    ('SELECT COUNT(DISTINCT X, Y) AS R FROM E','SELECT COUNT(*) AS R FROM E'),
    ('SELECT X, COUNT(*) AS C FROM E GROUP BY X HAVING COUNT(*) > 1','SELECT X, COUNT(X) AS C FROM E GROUP BY X HAVING COUNT(X) > 1'),
    ('SELECT X FROM E GROUP BY X, Y','SELECT DISTINCT X FROM E'),
    ('SELECT X FROM E INTERSECT SELECT Z FROM F','SELECT DISTINCT X FROM E WHERE X IN (SELECT Z FROM F)'),
    ('SELECT X FROM E UNION SELECT Z FROM F','SELECT X FROM E UNION ALL SELECT Z FROM F'),
    ('SELECT E.ID FROM E LEFT JOIN F ON E.ID = F.ID AND F.Z > 1 WHERE F.ID IS NULL','SELECT E.ID FROM E LEFT JOIN F ON E.ID = F.ID WHERE F.Z > 1 OR F.ID IS NULL'),
    ('SELECT E.ID, F.Z FROM E RIGHT JOIN F ON E.ID = F.ID','SELECT F.ID, F.Z FROM F'),
    ('SELECT E.ID FROM E NATURAL JOIN F','SELECT E.ID FROM E JOIN F USING (ID)'),
    ('SELECT E.ID FROM E CROSS JOIN F','SELECT E.ID FROM E, F WHERE E.ID = F.ID'),
    ('SELECT E.ID, F.ID AS I FROM E FULL JOIN F ON E.ID = F.ID','SELECT E.ID, F.ID AS I FROM E LEFT JOIN F ON E.ID = F.ID'),
    ('SELECT ID FROM E ORDER BY X, ID','SELECT ID FROM E ORDER BY X DESC, ID'),
    ('SELECT ID FROM E ORDER BY D DESC, ID LIMIT 1','SELECT ID FROM E ORDER BY D, ID LIMIT 1'),
    ('SELECT ID FROM E ORDER BY N, ID LIMIT 1','SELECT ID FROM E ORDER BY ID LIMIT 1'),
    ('SELECT ID FROM E WHERE B','SELECT ID FROM E WHERE NOT B'),
    ('SELECT ID FROM E WHERE B = TRUE','SELECT ID FROM E WHERE B IS NOT FALSE'),
    ('SELECT ID FROM E WHERE X','SELECT ID FROM E WHERE X = 1'),
    ('SELECT ID FROM E WHERE NOT X','SELECT ID FROM E WHERE X = 0'),
    ('SELECT ID FROM E WHERE X = 1 XOR Y = 1','SELECT ID FROM E WHERE X = 1 OR Y = 1'),
    ('SELECT IFNULL(X, 0) AS R FROM E','SELECT X AS R FROM E'),
    ('SELECT COALESCE(X, Y, 1) AS R FROM E','SELECT COALESCE(Y, X, 1) AS R FROM E'),
    ('SELECT IF(X > 1, X, Y) AS R FROM E','SELECT X AS R FROM E'),
    ('SELECT ID FROM E WHERE EXISTS (SELECT * FROM F WHERE F.ID = E.ID)','SELECT E.ID FROM E JOIN F ON E.ID = F.ID'),
    ('SELECT ID FROM E WHERE NOT EXISTS (SELECT 1 FROM F WHERE F.ID = E.ID AND F.Z > 1)','SELECT ID FROM E WHERE ID NOT IN (SELECT ID FROM F WHERE Z > 1)'),
    ('SELECT ID FROM E WHERE X > ALL (SELECT Z FROM F)','SELECT ID FROM E WHERE X > (SELECT MAX(Z) FROM F)'),
    ('SELECT ID FROM E WHERE X = ANY (SELECT Z FROM F)','SELECT ID FROM E WHERE X IN (SELECT Z FROM F)'),
    ("SELECT YEAR(D) AS R FROM E","SELECT MONTH(D) AS R FROM E"),
    ("SELECT ID FROM E WHERE YEAR(D) = 2020","SELECT ID FROM E WHERE D >= '2020-01-01' AND D <= '2020-12-31'"),
    ("SELECT ID FROM E WHERE MONTH(D) = 2","SELECT ID FROM E WHERE D >= '2020-02-01'"),
    ("SELECT DATEDIFF(D, '2020-01-01') AS R FROM E","SELECT 1 AS R FROM E"),
    ("SELECT DATE_ADD(D, INTERVAL 1 MONTH) AS R FROM E","SELECT DATE_ADD(D, INTERVAL 30 DAY) AS R FROM E"),
    ("SELECT DATE_FORMAT(D, '%Y-%M') AS R FROM E","SELECT D AS R FROM E"),
    ("SELECT LEFT(D, 7) AS R FROM E","SELECT D AS R FROM E"),
    ("SELECT UPPER(N) AS R FROM E","SELECT N AS R FROM E"),
    ("SELECT CONCAT(N, 'x') AS R FROM E","SELECT N AS R FROM E"),
    ("SELECT LENGTH(N) AS R FROM E","SELECT 1 AS R FROM E"),
    ("SELECT FLOOR(P) AS R FROM E","SELECT P AS R FROM E"),
    ("SELECT CEIL(P) AS R FROM E","SELECT P AS R FROM E"),
    ("SELECT TRUNCATE(P, 0) AS R FROM E","SELECT P AS R FROM E"),
    ("SELECT GREATEST(X, Y) AS R FROM E","SELECT X AS R FROM E"),
    ("SELECT LEAST(X, Y) AS R FROM E","SELECT X AS R FROM E"),
    ("SELECT STDDEV(X) AS R FROM E","SELECT X AS R FROM E"),
    ("SELECT CAST(X AS CHAR) AS R FROM E","SELECT X AS R FROM E"),
    ("SELECT CAST(N AS SIGNED) AS R FROM E","SELECT X AS R FROM E"),
    ("SELECT CAST(X AS DECIMAL(10,2)) AS R FROM E","SELECT X AS R FROM E"),
    ("SELECT CAST(X AS REAL) / 2 AS R FROM E","SELECT X * 0.5 AS R FROM E"),
    ("SELECT ID FROM E WHERE X IS TRUE","SELECT ID FROM E WHERE X = 1"),
    ("SELECT ID FROM E WHERE X IS FALSE","SELECT ID FROM E WHERE X <> 1"),
    ("SELECT DISTINCT X, Y FROM E ORDER BY X LIMIT 1","SELECT X, Y FROM E ORDER BY X LIMIT 1"),
    ("SELECT ID FROM E WHERE (X, Y) = (1, 2)","SELECT ID FROM E WHERE X = 1 OR Y = 2"),
    ("SELECT ID FROM E WHERE X & 1","SELECT ID FROM E WHERE X = 1"),
    ("SELECT ID FROM E WHERE N = N","SELECT ID FROM E"),
    ("SELECT E.ID FROM E JOIN F ON E.X = F.Z OR E.Y = F.Z","SELECT E.ID FROM E JOIN F ON E.X = F.Z"),
    ("SELECT X FROM E EXCEPT ALL SELECT Z FROM F","SELECT X FROM E"),
    ("SELECT X FROM E INTERSECT ALL SELECT Z FROM F","SELECT X FROM E")]
O = {'E': {'ID': 'INT', 'X': 'INT', 'Y': 'INT', 'P': 'REAL', 'D': 'DATE', 'N': 'VARCHAR', 'B': 'BOOLEAN'}, 'F': {'ID': 'INT', 'Z': 'INT'}}

REJECTED = ('X4d', 'X4e', 'X9a', 'X9b', 'X9c', 'C2', 'C3')  # defects that are not corrected: the checker refuses these constructs


def main(count):
    from verieql_cases import CASES
    pairs = [(cid, c['q1'], c['q2'], c['schema'], min(c['bound'], 3)) for cid, c in CASES.items()]
    pairs += [(cid, a, b, E, 2) for cid, ps in VARIANTS.items() for a, b in ps]
    pairs += [('op0', a, b, O, 2) for a, b in OPERATORS]
    pairs.sort(key=lambda p: (int(''.join(filter(str.isdigit, p[0]))), p[0]))
    failed, total, slips, tested = 0, 0, 0, collections.Counter()
    slip = re.compile(r'(Attribute|Type|Key|Index|Value|Name)Error|Z3Exception')  # a crash, not a deliberate refusal
    for cid, a, b, schema, bound in pairs:
        cells, agreed = [], 0
        for dbms in ('mysql', 'postgres', 'sqlite'):
            r = check_pair({'pair': {'schema': schema, 'pair': [a, b]}, 'line': 0,
                            'opt': {'dbms': dbms, 'count': count, 'seed': 7, 'bound': bound}})
            n = r.get('counts', {})
            compared = n.get('same', 0) + n.get('differ', 0)
            total += compared
            agreed += r['status'] == 'agrees' and compared > 0
            if r['status'] == 'unsupported' and slip.search(r.get('error', '')):
                slips += 1
                cells.append('encoder error: ' + r['error'][:90])
                continue
            if r['status'] in ('agrees', 'unsupported', 'inconclusive', 'nondeterministic'):
                cells.append({'agrees': f"agrees on {compared} ({n.get('differ', 0)} differ)", 'unsupported': 'reported as unsupported',
                              'inconclusive': 'not valid there', 'nondeterministic': 'nondeterministic there'}[r['status']])
            else:
                failed += 1
                cells.append('FAILS ' + json.dumps({k: v for k, v in n.items()}) + ' ' + json.dumps((r.get('bad') or [r['status'], r.get('error')])[0])[:400])
        tested[cid] += agreed
        print(f"{cid:4s} {a[:88]}  ~  {b[:60]}\n       " + '; '.join(f'{d}: {c}' for d, c in zip(('MySQL', 'PostgreSQL', 'SQLite', ''), cells)))
    from flipsql import FlipChecker, UnsupportedPair
    os.environ['FLIP_DBMS'] = 'sqlite'
    for name, q in GUARDS:
        try:
            FlipChecker(E, q, 'SELECT ID FROM E', [], bound=1)
            failed += 1
            print(f'guard {name}: FAILS, not rejected: {q}')
        except UnsupportedPair as e:
            print(f"guard {name}: rejected ({str(e).split('Error: ')[-1][:70]}): {q[:80]}")
    for cid, k in tested.items():  # a corrected construct must really be compared somewhere
        if cid not in ('op0', *REJECTED) and not k:
            failed += 1
            print(f'{cid}: FAILS, compared on no DBMS')
    failed += slips
    print(f'\n{len(pairs)} pairs, {total} comparisons with a DBMS, {len(GUARDS)} guards, {slips} encoder errors, {failed} failures')
    return failed


if __name__ == '__main__':
    sys.exit(bool(main(int(sys.argv[1]) if len(sys.argv) > 1 else 150)))
