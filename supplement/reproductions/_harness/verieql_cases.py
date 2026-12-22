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
}
