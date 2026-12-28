# SPDX-License-Identifier: MIT
"""The VeriEQL defects, one case each (see ../README.md for the index).

kind 'spurious_neq': VeriEQL reports NEQ, and its own counterexample gives identical
results on the DBMS. kind 'wrong_equ': VeriEQL reports EQU, and ``db`` (setup statements)
gives different results on the DBMS. ``ordered``: compare results as lists (top-level
ORDER BY), else as bags.
"""
T = {'T': {'A': 'INT', 'B': 'INT'}, 'U': {'A': 'INT', 'B': 'INT'}}

CASES = {
    'X4a': dict(
        title='MySQL null-safe equality `a <=> b` is encoded as its negation',
        schema=T, dialect='MYSQL', bound=2, kind='spurious_neq', dbms=['mysql'], ordered=False,
        q1='SELECT A FROM T WHERE B <=> 2', q2='SELECT A FROM T WHERE B = 2',
        why="For a non-NULL literal, `B <=> 2` is TRUE exactly when `B = 2` is TRUE (both are "
            "not TRUE when B is NULL), so the queries are equivalent."),
    'X4b': dict(
        title='`x IS NOT DISTINCT FROM NULL` is read as `x IS NOT NULL`',
        schema=T, dialect='ALL', bound=2, kind='wrong_equ', dbms=['postgres'], ordered=False,
        q1='SELECT A FROM T WHERE B IS NOT DISTINCT FROM NULL', q2='SELECT A FROM T WHERE B IS NOT NULL',
        db=['CREATE TABLE T (A INTEGER, B INTEGER)', 'CREATE TABLE U (A INTEGER, B INTEGER)',
            'INSERT INTO T VALUES (1, NULL)'],
        why="`B IS NOT DISTINCT FROM NULL` means `B IS NULL`, the opposite of `B IS NOT NULL`."),
    'X4c': dict(
        title='row-value `(a, b) NOT IN (subquery)` is two-valued when a compared value is NULL',
        schema=T, dialect='ALL', bound=2, kind='wrong_equ', dbms=['postgres', 'mysql'], ordered=False,
        constraints=[{'not_null': {'value': 'T__A'}}, {'not_null': {'value': 'T__B'}}, {'not_null': {'value': 'U__A'}}],
        q1='SELECT A FROM T WHERE (A, B) NOT IN (SELECT A, B FROM U)',
        q2='SELECT A FROM T WHERE (A, B) NOT IN (SELECT A, B FROM U WHERE B IS NOT NULL)',
        db=['CREATE TABLE T (A INTEGER NOT NULL, B INTEGER NOT NULL)', 'CREATE TABLE U (A INTEGER NOT NULL, B INTEGER)',
            'INSERT INTO T VALUES (1, 0)', 'INSERT INTO U VALUES (1, NULL)'],
        why="`(1, 0) NOT IN {(1, NULL)}` is UNKNOWN in SQL (`1 = 1 AND 0 = NULL` is UNKNOWN), so "
            "Q1 drops the row, while Q2's subquery is empty and Q2 keeps it."),
    'X4d': dict(
        title='`COALESCE` over a Boolean argument ignores the argument\'s value',
        schema=T, dialect='ALL', bound=2, kind='wrong_equ', dbms=['postgres', 'mysql'], ordered=False,
        q1='SELECT A FROM T WHERE COALESCE(B <> 2, TRUE)', q2='SELECT A FROM T',
        db=['CREATE TABLE T (A INTEGER, B INTEGER)', 'CREATE TABLE U (A INTEGER, B INTEGER)',
            'INSERT INTO T VALUES (1, 2)'],
        why="For B = 2, `COALESCE(B <> 2, TRUE)` is FALSE, so Q1 drops the row."),
    'X4e': dict(
        title='an `ORDER BY` name that is both a select-list alias and a column is resolved to the column',
        schema={'FOLLOW': {'FOLLOWEE': 'INT', 'FOLLOWER': 'INT'}}, dialect='ALL', bound=2,
        kind='spurious_neq', dbms=['mysql', 'postgres'], ordered=True,
        q1='SELECT FOLLOWEE AS FOLLOWER FROM FOLLOW ORDER BY FOLLOWER',
        q2='SELECT FOLLOWEE FROM FOLLOW ORDER BY FOLLOWEE',
        why="In ORDER BY, an output-column name takes precedence over an input column (SQL-92; "
            "MySQL and PostgreSQL), so both queries sort by FOLLOWEE."),
    'X6': dict(
        title='a grouped query with `LIMIT` returns a row (an aggregate over no rows) when no group qualifies',
        schema={'R': {'X': 'INT', 'Y': 'INT'}}, dialect='ALL', bound=2, kind='spurious_neq',
        dbms=['postgres', 'sqlite'], ordered=False,
        constraints=[{'eq': [{'value': 'R__Y'}, 2]}, {'not_null': {'value': 'R__Y'}}],
        q1='SELECT R.X, COUNT(*) FROM R WHERE R.Y = 1 GROUP BY R.X ORDER BY R.X LIMIT 1',
        q2='SELECT R.X, R.X FROM R WHERE R.X <> R.X',
        why="With CHECK (Y = 2) no row has Y = 1, so the grouped query has no group and returns "
            "no row; Q2 is always empty."),
    'X7': dict(
        title='`EXCEPT` is computed as `DISTINCT(L EXCEPT ALL R)` instead of `DISTINCT(L) EXCEPT ALL R`',
        schema={'A': {'E': 'INT', 'K': 'INT'}, 'B': {'E': 'INT'}}, dialect='ALL', bound=2,
        kind='spurious_neq', dbms=['postgres', 'sqlite'], ordered=False,
        constraints=[{'not_null': {'value': 'A__E'}}, {'not_null': {'value': 'B__E'}}],
        q1='SELECT A.E FROM A EXCEPT SELECT B.E FROM B',
        q2='SELECT DISTINCT A.E FROM A WHERE A.E NOT IN (SELECT B.E FROM B)',
        why="With non-NULL E both return the distinct values of A.E that do not occur in B.E; "
            "EXCEPT removes every copy of a value that occurs in B."),
    'X8': dict(
        title='an aggregate without `GROUP BY` applies `ORDER BY ... LIMIT` to its input rows',
        schema={'R': {'X': 'INT', 'Y': 'INT'}}, dialect='ALL', bound=2, kind='spurious_neq',
        dbms=['postgres', 'sqlite'], ordered=False,
        q1='SELECT COUNT(*) FROM R ORDER BY COUNT(*) LIMIT 1', q2='SELECT COUNT(*) FROM R',
        why="An aggregate without GROUP BY returns exactly one row; ORDER BY and LIMIT 1 apply to "
            "that row and change nothing."),
    'X9a': dict(
        title='string comparisons (`<`, `>`, `BETWEEN`) do not follow lexicographic order',
        schema={'N': {'I': 'INT', 'S': 'VARCHAR'}}, dialect='ALL', bound=2, kind='spurious_neq',
        dbms=['postgres', 'sqlite'], ordered=False,
        q1="SELECT N.I FROM N WHERE N.S > 'B'", q2="SELECT N.I FROM N WHERE N.S > 'B' AND N.S <> 'A'",
        why="'A' < 'B' in every collation, so `S > 'B'` implies `S <> 'A'`."),
    'X9b': dict(
        title='a numeric-looking string literal is parsed as a number and never equals a text value',
        schema={'N': {'I': 'INT', 'S': 'VARCHAR'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['postgres', 'sqlite'], ordered=False,
        q1="SELECT N.I FROM N WHERE N.S IN ('5', '7')", q2="SELECT N.I FROM N WHERE N.S = '7'",
        db=['CREATE TABLE N (I INTEGER, S VARCHAR(10))', "INSERT INTO N VALUES (1, '5')"],
        why="The row with S = '5' satisfies Q1 but not Q2."),
    'X9c': dict(
        title='a datetime literal is truncated to its date',
        schema={'N': {'I': 'INT', 'D': 'DATE'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['mysql', 'postgres'], ordered=False,
        q1="SELECT N.I FROM N WHERE N.D = '2010-01-01 10:00:00'", q2="SELECT N.I FROM N WHERE N.D = '2010-01-01'",
        db={'mysql': ['CREATE TABLE N (I INTEGER, D DATETIME)', "INSERT INTO N VALUES (1, '2010-01-01 00:00:00')"],
            'postgres': ['CREATE TABLE N (I INTEGER, D TIMESTAMP)', "INSERT INTO N VALUES (1, '2010-01-01 00:00:00')"]},
        why="Midnight on 2010-01-01 equals '2010-01-01' but not '2010-01-01 10:00:00' (shown with a "
            "DATETIME column, the type of the BIRD columns where this occurred)."),
    'X10': dict(
        title='ordering grouped rows by an aggregate expression (`ORDER BY COUNT(*)`) misorders groups of different sizes',
        schema={'Y': {'ID': 'INT', 'V': 'INT'}}, dialect='ALL', bound=3, kind='spurious_neq',
        dbms=['postgres', 'sqlite'], ordered=True,
        q1='SELECT Y.ID, COUNT(*) FROM Y GROUP BY Y.ID ORDER BY COUNT(*) DESC LIMIT 1',
        q2='SELECT Y.ID, COUNT(*) FROM Y GROUP BY Y.ID ORDER BY COUNT(*) DESC, Y.ID LIMIT 1',
        why="The queries differ only when two groups tie on COUNT(*); on a database without a tie "
            "they return the same row."),
    'X10b': dict(
        title='the defect of X10 on a pair that is equivalent',
        schema={'Y': {'ID': 'INT', 'V': 'INT'}}, dialect='ALL', bound=3, kind='spurious_neq',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=True,
        q1='SELECT COUNT(*) FROM Y GROUP BY Y.ID ORDER BY COUNT(*)',
        q2='SELECT COUNT(*) FROM Y GROUP BY Y.ID ORDER BY COUNT(*), Y.ID',
        why="Both queries return only the sorted counts; the extra key Y.ID can only swap equal counts."),
    'X11': dict(
        title='`ORDER BY` the alias (or position) of a computed select item orders by another value',
        schema={'P': {'X': 'INT'}}, dialect='ALL', bound=3, kind='spurious_neq',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=True,
        q1='SELECT ABS(X) AS S FROM P ORDER BY S', q2='SELECT ABS(X) AS S FROM P ORDER BY ABS(X)',
        why="`ORDER BY S` sorts by the output column S = ABS(X), which is what `ORDER BY ABS(X)` "
            "sorts by. Also with `ORDER BY 1`, other expressions (X + 1, 0 - X), DESC, a second "
            "key, and SELECT DISTINCT ... LIMIT; not with GROUP BY or DISTINCT without LIMIT."),
    'X12': dict(
        title='a constant select item makes any query with an outer join "equivalent" to any other',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=2, kind='wrong_equ', dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT A.ID FROM E AS A LEFT JOIN (SELECT ID, 1 AS F FROM E) AS B ON A.ID = B.ID', q2='SELECT 7 AS ID FROM E',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, 0), (2, 0)'],
        why="The NULL flag of a constant column is the literal FALSE (encoder.py, _find_select_expressions), but the "
            "NULL-extended row of the outer join sets it to TRUE. The premise is contradictory, so every pair is EQU. "
            "Next to an aggregate, only the instances with an empty input are excluded: SELECT COUNT(*) AS C, 1 AS F "
            "FROM E WHERE X = 1 is EQU to the same query with GROUP BY X."),
    'X13': dict(
        title='two columns with the same name on both sides of a join are one symbol',
        schema={'E': {'ID': 'INT', 'D': 'DATE'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT A.ID FROM (SELECT ID, MIN(D) AS D FROM E GROUP BY ID) AS A LEFT JOIN E ON A.ID = E.ID AND A.D = E.D',
        q2='SELECT 7 AS ID FROM E',
        db=['CREATE TABLE E (ID INT, D DATE)', "INSERT INTO E VALUES (1, '2024-01-01'), (2, '2024-01-01')"],
        why="MIN(D) AS D of the derived table and the base column D are the same Z3 function E__D of the joined row "
            "(alias_check compares attribute objects, not symbols). The NULL-extended row would need D to be NULL and "
            "MIN(D) at once, so the premise is contradictory on every full instance and the pair is EQU."),
    'X14': dict(
        title='a computed column cannot hold a non-integer value',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=2, kind='wrong_equ', dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT ID FROM (SELECT ID, AVG(X) AS M FROM E GROUP BY ID) AS A WHERE M > 1 AND M < 2',
        q2='SELECT ID FROM E WHERE 1 = 0',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, 1), (1, 2)'],
        why="Columns are functions into the integers (environment.py, VarSort), so AVG(X) = 1.5 contradicts the column's "
            "sort and the instance is excluded. The same holds for X / 2 and for decimal constants."),
    'X15': dict(
        title='`x IS NOT TRUE` is inverted for a number',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=1, kind='wrong_equ', dbms=['mysql', 'sqlite'], ordered=False,
        q1='SELECT ID FROM E WHERE X IS NOT TRUE AND X IS NOT NULL', q2='SELECT ID FROM E WHERE X <> 0',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, 0)'],
        why="visitor.py (FIsNotTruePredicate) replaces the value by x = 0 and then negates it, so the predicate holds "
            "for the non-zero numbers."),
    'X16': dict(
        title='a scalar subquery without a row excludes the instance',
        schema={'E': {'ID': 'INT', 'X': 'INT'}, 'F': {'Y': 'INT'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False, constraints=[{'primary': [{'value': 'F__Y'}]}],
        q1='SELECT ID FROM E WHERE X >= (SELECT Y FROM F WHERE Y = 5)', q2='SELECT ID FROM E WHERE X >= 5',
        db=['CREATE TABLE E (ID INT, X INT)', 'CREATE TABLE F (Y INT PRIMARY KEY)', 'INSERT INTO E VALUES (1, 6)'],
        why="A scalar subquery without a row is NULL. visitor.py (_table_to_value) instead adds the constraint that it "
            "has exactly one row, so every database with an empty F, or without the row Y = 5, is excluded. "
            "(Y is the primary key, so the subquery never returns two rows.)"),
    'X17': dict(
        title='dates before 1970-01-01 are excluded without a message',
        schema={'E': {'ID': 'INT', 'D': 'DATE'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1="SELECT ID FROM E WHERE D < '1970-01-01'", q2='SELECT ID FROM E WHERE 1 = 0',
        db=['CREATE TABLE E (ID INT, D DATE)', "INSERT INTO E VALUES (1, '1959-03-01')"],
        why="constants.py sets DATE_LOWER_BOUND to day 1 = 1970-01-01, and environment.py requires every date to be at "
            "least that. This is a limit of the value domain rather than a slip, but neither the README nor the VeriEQL "
            "paper mentions it, and the queries may name an earlier date."),
    'X18': dict(
        title='GROUP BY the alias of an expression groups by an unconstrained value',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=2, kind='spurious_neq',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT X + 1 AS K, COUNT(*) AS C FROM E GROUP BY K', q2='SELECT X + 1 AS K, COUNT(*) AS C FROM E GROUP BY X + 1',
        why="encoder.py (_replace_clause) resolves the alias K to the output column, which has no value on the input rows. "
            "The same problem for ORDER BY was issue 3, fixed in 7017a8c; GROUP BY was not changed. A plain column with "
            "an alias (X AS K ... GROUP BY K) is handled correctly."),
    'X19': dict(
        title='MOD of a negative number has the wrong sign',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=1, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT ID FROM E WHERE MOD(X, 2) = 1', q2='SELECT ID FROM E WHERE MOD(X, 2) <> 0',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, -3)'],
        why="visitor.py (FModPredicate) uses Z3's integer remainder, which is never negative: -3 % 2 is 1 there and -1 in "
            "SQL. MOD(x, 0) is also wrong: it is NULL in MySQL and SQLite and some integer in the encoding."),
    'X20': dict(
        title='a constant select item hides the column of the same name inside HAVING',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT ID, 1 AS X FROM E GROUP BY ID HAVING COUNT(DISTINCT X) = 2', q2='SELECT ID, 1 AS X FROM E WHERE 1 = 0',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, 0), (1, 5)'],
        why="SQL aggregates the input column. encoder.py looks up the name in the SELECT list first, for COUNT and for "
            "expressions inside an aggregate, also when it is written E.X."),
    'X21': dict(
        title='GROUP BY a CASE or IFNULL reads a constant branch as a column position',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=2, kind='spurious_neq',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT CASE WHEN X > 1 THEN 1 ELSE 0 END AS K FROM E GROUP BY CASE WHEN X > 1 THEN 1 ELSE 0 END',
        q2='SELECT DISTINCT CASE WHEN X > 1 THEN 1 ELSE 0 END AS K FROM E',
        why="encoder.py (_linear_case_groupby) splits the rows by branch and replaces a constant branch k by the k-th SELECT "
            "item, as in GROUP BY 1 (0 gives the last item, a large constant an error). The key is then unconstrained."),
    'X9d': dict(
        title='two text constants are ordered by their hash values, which change from run to run',
        schema={'E': {'ID': 'INT', 'N': 'VARCHAR(10)'}, 'F': {'ID': 'INT', 'N': 'VARCHAR(10)'}}, dialect='ALL', bound=1, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False, seed='1',
        q1="SELECT E.ID FROM E, F WHERE E.N = 'APPLE' AND F.N = 'PEAR' AND E.N < F.N", q2='SELECT E.ID FROM E, F WHERE 1 = 0',
        db=['CREATE TABLE E (ID INT, N VARCHAR(10))', 'CREATE TABLE F (ID INT, N VARCHAR(10))',
            "INSERT INTO E VALUES (1, 'APPLE')", "INSERT INTO F VALUES (1, 'PEAR')"],
        why="environment.py (_declare_value) fixes a text constant to Python's hash of it. The order of two constants is "
            "therefore random, and differs between runs unless PYTHONHASHSEED is set (1 gives the wrong order here). It "
            "affects <, MIN, MAX and ORDER BY on text columns; X9a is the same cause with a constant in the comparison."),
    'X22': dict(
        title='SELECT DISTINCT ... LIMIT k takes k rows before it removes duplicates',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=3, kind='wrong_equ',
        dbms=['postgres', 'mysql', 'sqlite'], ordered=False,
        q1='SELECT DISTINCT X FROM E ORDER BY X LIMIT 2', q2='SELECT DISTINCT X FROM (SELECT X FROM E ORDER BY X LIMIT 2) AS T',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, 0), (2, 0), (3, 5)'],
        why="SQL removes duplicates first, so Q1 returns 0 and 5. VeriEQL limits the ordered input rows and then applies "
            "DISTINCT, which is Q2. With LIMIT 1 both give the same row. As for X6, VeriEQL's paper excludes LIMIT."),
    'X23': dict(
        title='LIMIT offset, count skips the offset twice',
        schema={'E': {'ID': 'INT', 'X': 'INT'}}, dialect='ALL', bound=2, kind='wrong_equ',
        dbms=['mysql', 'sqlite'], ordered=False,
        q1='SELECT X FROM E ORDER BY X LIMIT 1, 1', q2='SELECT X FROM E WHERE 1 = 0',
        db=['CREATE TABLE E (ID INT, X INT)', 'INSERT INTO E VALUES (1, 0), (2, 5)'],
        why="encoder.py applies the limit after sorting (parse_orderby_clause) and again at the end of the block "
            "(parse_slice_clause). The second step skips the offset once more, so LIMIT 1, 1 never returns a row. "
            "LIMIT 1 OFFSET 1 is encoded correctly; OFFSET 1 without LIMIT has the same problem. As for X6, VeriEQL's "
            "paper excludes LIMIT."),
}


# Corner cases from hand-written tests (scripts/edge_cases.py); not among the 23 defects counted in the paper.
_E = {'E': {'ID': 'INT', 'X': 'INT', 'N': 'VARCHAR', 'P': 'NUMERIC'}, 'F': {'ID': 'INT'}, 'G': {'ID': 'INT'}}
_ONE = "(1, 1, 'a', 1)"


def _corner(title, q1, q2, kind, dbms, why, rows=_ONE):
    return dict(title=title, schema=_E, dialect='ALL', bound=2, kind=kind, dbms=dbms, ordered=False, q1=q1, q2=q2, why=why,
                db=['CREATE TABLE E (ID INT, X INT, N VARCHAR(20), P DECIMAL(10, 2))', 'CREATE TABLE F (ID INT)',
                    'CREATE TABLE G (ID INT)', 'INSERT INTO E VALUES ' + rows])


CASES['C1'] = _corner(
    'NULLIF(a, b) can be NULL when b is NULL', 'SELECT NULLIF(X, ID) AS R FROM E',
    'SELECT CASE WHEN X = ID THEN NULL ELSE X END AS R FROM E', 'spurious_neq', ['postgres', 'mysql', 'sqlite'],
    "visitors/visitor.py (FNullIfPredicate) compares the two values without looking at the NULL flag of the second "
    "argument, whose value is arbitrary when it is NULL.")
CASES['C2'] = _corner(
    'INTERSECT does not bind tighter than UNION', 'SELECT ID FROM E UNION SELECT ID FROM F INTERSECT SELECT ID FROM G',
    'SELECT ID FROM G INTERSECT (SELECT ID FROM E UNION SELECT ID FROM F)', 'wrong_equ', ['postgres', 'mysql'],
    "The parser (mo_sql_parsing) returns (E UNION F) INTERSECT G. The SQL standard, PostgreSQL and MySQL evaluate "
    "INTERSECT first; SQLite evaluates from left to right, so there the answer is right.")
CASES['C3'] = _corner(
    'text constants that differ only in letter case are one value', "SELECT ID FROM E WHERE N = 'a'",
    "SELECT ID FROM E WHERE N = 'A'", 'wrong_equ', ['postgres', 'sqlite'],
    "environment.py (analyze) turns the whole query into upper case, including its text constants, if generate_code "
    "is on, as in VeriEQL's own command-line programs. With MySQL's default collation the answer is right.")
CASES['C4'] = _corner(
    'text constants that the collation treats as equal are different values', "SELECT ID FROM E WHERE N = '\u00e9' AND N = 'e'",
    'SELECT ID FROM E WHERE 1 = 0', 'wrong_equ', ['mysql'],
    "A text constant is the hash of its characters, so e and e-acute are different values. MySQL's default collation "
    "(utf8mb4_0900_ai_ci) ignores accents and letter case.", "(1, 1, 'e', 1)")
CASES['C5'] = _corner(
    'ROUND inside a query is ignored', 'SELECT DISTINCT ROUND(P, 0) AS R FROM E',
    'SELECT ROUND(P, 0) AS R FROM E GROUP BY P', 'wrong_equ', ['postgres', 'mysql', 'sqlite'],
    "encoder.py attaches ROUND to the expression as a label, and environment.py (compare) only compares the labels of the "
    "two outputs. DISTINCT, comparisons and functions such as IFNULL therefore see the value before rounding.",
    "(1, 1, 'a', 0.6), (2, 2, 'a', 1)")
CASES['C6'] = _corner(
    'CAST to DECIMAL(p, s) ignores p', 'SELECT CAST(X AS DECIMAL(4, 2)) AS R FROM E', 'SELECT ROUND(X, 2) AS R FROM E',
    'wrong_equ', ['mysql'],
    "encoder.py encodes the cast as ROUND(x, s). MySQL limits the value to the largest DECIMAL(p, s), here 99.99, with a "
    "warning; PostgreSQL raises an error.", "(1, 100, 'a', 1)")
