# SPDX-License-Identifier: MIT
"""Validate witnesses by executing both queries on a real DBMS.

Backends: PostgreSQL 17 (default; Calcite, the note's examples), MySQL 8.0 (LeetCode,
whose queries are written for MySQL) and SQLite (BIRD). The target dialect must match the
benchmark. SQLite cannot add constraints to a filled table, so only UNIQUE is declared
there (as a unique index); every atom is still checked in Python.

Status of a witness:
  confirmed     it satisfies every active atom and the two queries' outcomes differ
  refuted       it satisfies the atoms but both queries return the same outcome
                (a spurious counterexample: the encoding is wrong somewhere)
  violates      it violates an active atom (checked in Python, independently of the
                SMT encoding, and by the DBMS where the atom is declarable)
  nondeterministic  a query has LIMIT and its outcome on the witness changes under another
                legal tie-breaking of its ORDER BY (random tie-breakers, several runs),
                so the witness does not determine the outcome (Assumption 1 of the note)
  inconclusive  the DBMS cannot run a query (syntax, unknown function, typing, ...);
                ``error`` holds the first such message. On MySQL, error 1055
                (ONLY_FULL_GROUP_BY) can depend on the declared keys: see static_errors.

Outcomes are bags of rows, or lists when both queries are ordered. A runtime error
(division by zero in PostgreSQL, a scalar subquery with several rows, ...) is a
legitimate outcome.
"""
from __future__ import annotations

import collections
import os
import uuid
from dataclasses import dataclass

from . import atoms as A

_HERE = os.path.dirname(os.path.abspath(__file__))
PG_DSN = os.environ.get(
    'FLIP_PG_DSN', f'host={os.path.join(_HERE, "..", ".pgdata")} port=55432 user=flip dbname=flip')
MYSQL_SOCKET = os.environ.get('FLIP_MYSQL_SOCKET', os.path.join(_HERE, '..', '.mysqldata', 'mysql.sock'))


@dataclass
class Validation:
    status: str
    violated_atoms: list
    declared_in_dbms: list
    not_declarable: list
    outcome1: object
    outcome2: object
    dbms: str = 'postgres'
    error: str = None

    @property
    def confirmed(self):
        return self.status == 'confirmed'

    def summary(self):
        return (f'{self.status.upper()} [{self.dbms}]: Q1 -> {self.outcome1!r}, Q2 -> {self.outcome2!r}'
                + (f'; violated {self.violated_atoms}' if self.violated_atoms else ''))


def _norm(v):
    if v is None or isinstance(v, (int, str, bool)):
        return int(v) if isinstance(v, bool) else v
    if isinstance(v, bytes):
        return v.decode()
    try:
        f = float(v)
        return int(f) if f.is_integer() else round(f, 9)
    except (TypeError, ValueError):
        return str(v)


def _outcome(rows, ordered):
    rows = [tuple(_norm(v) for v in r) for r in rows]
    return rows if ordered else sorted(collections.Counter(rows).items(), key=repr)


def _base_type(t):
    t = str(t or 'INT').upper()
    if t in ('BOOLEAN', 'BOOL'):
        return 'BOOLEAN'
    if t == 'DATE':
        return 'DATE'
    if t.startswith(('VARCHAR', 'TEXT', 'CHAR', 'ENUM')):
        return 'TEXT'
    if t in ('FLOAT', 'REAL', 'DOUBLE', 'DECIMAL', 'NUMERIC'):
        return 'NUMERIC'
    return 'INTEGER'


def _value(v, base):
    if v is None:
        return None
    if base == 'BOOLEAN':
        return bool(v)
    if base == 'DATE':
        from ._verieql import vq_utils
        return vq_utils.int_to_strptime(int(v))
    if base == 'TEXT':
        return str(v)
    return v


def pg_compat(sql):
    """Calcite emits identifiers such as $f2 and $g_0, which PostgreSQL only accepts
    quoted; quoting every occurrence the same way keeps references consistent."""
    import re
    return re.sub(r'(?<![\w"$])\$([A-Za-z_]\w*)', r'"$\1"', sql)


# ---------------------------------------------------------------- backends
class _Postgres:
    name = 'postgres'
    types = {'BOOLEAN': 'BOOLEAN', 'DATE': 'DATE', 'TEXT': 'TEXT', 'NUMERIC': 'NUMERIC', 'INTEGER': 'INTEGER'}
    violation = ('contains null values', 'is violated by some row', 'could not create unique index',
                 'violates foreign key constraint', 'violates check constraint')

    def __enter__(self):
        import psycopg
        self.psycopg = psycopg
        self.conn = psycopg.connect(PG_DSN, autocommit=False)
        self.cur = self.conn.cursor()
        return self

    def __exit__(self, *exc):
        self.conn.rollback()
        self.conn.close()

    def sql(self, q):
        return pg_compat(q)

    def execute(self, stmt, params=None):
        self.cur.execute(stmt, params)

    def try_execute(self, stmt):
        """Run in a savepoint; return (rows or None, error message, error class)."""
        self.cur.execute('SAVEPOINT s')
        try:
            self.cur.execute(stmt)
            rows = self.cur.fetchall() if self.cur.description else None
            self.cur.execute('RELEASE SAVEPOINT s')
            return rows, None, None
        except self.psycopg.Error as e:
            self.cur.execute('ROLLBACK TO SAVEPOINT s')
            state = e.sqlstate or ''
            return None, f'ERROR {state}: {e.diag.message_primary or e}', \
                ('static' if state[:2] in ('42', '0A') else 'runtime')

    def ddl(self, atom, types):
        return atom.ddl()


class _MySQL:
    name = 'mysql'
    types = {'BOOLEAN': 'BOOLEAN', 'DATE': 'DATE', 'TEXT': 'VARCHAR(255)', 'NUMERIC': 'DECIMAL(30,10)',
             'INTEGER': 'BIGINT'}
    violation = ('Invalid use of NULL value', 'Duplicate entry', 'foreign key constraint fails',
                 'is violated', 'Data truncated')
    runtime_errors = {1242, 1690, 1365}  # subquery returns >1 row, out of range, division by 0

    def __enter__(self):
        import pymysql
        self.pymysql = pymysql
        self.conn = pymysql.connect(unix_socket=MYSQL_SOCKET, user='root', autocommit=True)
        self.cur = self.conn.cursor()
        self.cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        self.db = 'w_' + uuid.uuid4().hex[:16]
        # MySQL 8.0's default: case-insensitive, trailing spaces significant (NO PAD);
        # the server here defaults to utf8mb3_general_ci (PAD SPACE). Decision D19.
        self.cur.execute(f'CREATE DATABASE {self.db} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci')
        self.cur.execute(f'USE {self.db}')
        return self

    def __exit__(self, *exc):
        try:
            self.cur.execute(f'DROP DATABASE IF EXISTS {self.db}')
        finally:
            self.conn.close()

    def sql(self, q):
        return q

    def execute(self, stmt, params=None):
        self.cur.execute(stmt, params)

    def try_execute(self, stmt):
        try:
            self.cur.execute(stmt)
            return (self.cur.fetchall() if self.cur.description else None), None, None
        except self.pymysql.MySQLError as e:
            code = e.args[0] if e.args else 0
            return None, f'ERROR {code}: {e.args[1] if len(e.args) > 1 else e}', \
                ('runtime' if code in self.runtime_errors else 'static')

    def ddl(self, atom, types):
        if isinstance(atom, A.NotNull):
            return f'ALTER TABLE {atom.table} MODIFY COLUMN {atom.column} {types[atom.table][atom.column]} NOT NULL'
        if isinstance(atom, A.Unique) and not atom.nulls_distinct:
            return None  # MySQL has no UNIQUE NULLS NOT DISTINCT
        return atom.ddl()


class _SQLite:
    name = 'sqlite'
    param = '?'
    types = {'BOOLEAN': 'INTEGER', 'DATE': 'TEXT', 'TEXT': 'TEXT', 'NUMERIC': 'REAL', 'INTEGER': 'INTEGER'}
    violation = ('UNIQUE constraint failed',)

    def __enter__(self):
        import sqlite3
        self.sqlite3 = sqlite3
        self.conn = sqlite3.connect(':memory:')
        self.cur = self.conn.cursor()
        self.n_index = 0
        return self

    def __exit__(self, *exc):
        self.conn.close()

    def sql(self, q):
        """SpotIt's normalization yields identifiers SQLite cannot parse unquoted: names
        starting with a digit, and the table ORDER of BIRD's financial database."""
        import re
        q = re.sub(r'(?<![\w"\'])(\d+_[A-Z0-9_]*[A-Z_][A-Z0-9_]*)', r'"\1"', q)
        q = re.sub(r'\b(FROM|JOIN)\s+ORDER\b', r'\1 "ORDER"', q)
        return re.sub(r'(?<![\w"])ORDER\.', '"ORDER".', q)

    def ident(self, name):
        return f'"{name}"'

    def adapt(self, v, base):
        if base == 'NUMERIC' and isinstance(v, int):
            return float(v)  # SQLite integers are 64-bit
        return v

    def execute(self, stmt, params=None):
        self.cur.execute(stmt, params or ())

    def try_execute(self, stmt):
        try:
            self.cur.execute(stmt)
            return (self.cur.fetchall() if self.cur.description else None), None, None
        except self.sqlite3.Error as e:
            msg = str(e)
            return None, f'ERROR {type(e).__name__}: {msg}', ('runtime' if 'overflow' in msg else 'static')

    def ddl(self, atom, types):
        if isinstance(atom, A.Unique) and atom.nulls_distinct:  # SQLite: NULLs are distinct
            self.n_index += 1
            return (f'CREATE UNIQUE INDEX flip_u{self.n_index} ON "{atom.table}" '
                    f"({', '.join(self.ident(c) for c in atom.columns)})")
        return None


BACKENDS = {'postgres': _Postgres, 'mysql': _MySQL, 'sqlite': _SQLite}


def validate(schema, instance, sql1, sql2, active_atoms, ordered=False, dbms='postgres'):
    backend = BACKENDS[dbms]()
    violated = [str(a) for a in A.violated(active_atoms, instance)]
    outcomes, static_error = [], None
    with backend as db:
        declared, not_declarable, dbms_violated = _load(db, schema, instance, active_atoms)
        violated += dbms_violated
        for q in (sql1, sql2):
            rows, err, kind = db.try_execute(db.sql(q))
            if err is None:
                outcomes.append(_outcome(rows or [], ordered))
            else:
                if kind == 'static' and static_error is None:
                    static_error = err
                outcomes.append(err if kind == 'static' else 'ERROR (runtime)')
    if violated:
        status = 'violates'
    elif static_error is not None:
        status = 'inconclusive'
    elif _order_sensitive(dbms, schema, instance, active_atoms, (sql1, sql2), ordered, outcomes):
        status = 'nondeterministic'
    elif outcomes[0] != outcomes[1]:
        status = 'confirmed'
    else:
        status = 'refuted'
    return Validation(status, violated, declared, not_declarable, outcomes[0], outcomes[1], db.name,
                      static_error)


RANDOM_FN = {'sqlite': 'RANDOM()', 'postgres': 'random()', 'mysql': 'RAND()'}


def random_tiebreak(sql, fn='RANDOM()', top_order=False):
    """Append a random tie-breaker to every ORDER BY that is followed by LIMIT (and add
    ORDER BY fn to a LIMIT without ORDER BY), at the same parenthesis depth; with
    top_order, also to a top-level ORDER BY without LIMIT (needed when results are
    compared as lists). SQL allows any row order consistent with the ORDER BY keys, so
    these are legal evaluations."""
    import re
    toks = [(m.start(), m.group()) for m in re.finditer(r"'(?:[^']|'')*'|\"[^\"]*\"|\(|\)|\bSELECT\b|\bORDER\s+BY\b|\bLIMIT\b",
                                                        sql, re.I)]
    depth, inserts, stack = 0, [], [{'order': False}]
    top_limited = False
    for pos, t in toks:
        u = t.upper()
        if t == '(':
            depth += 1
            stack.append({'order': False})
        elif t == ')':
            depth -= 1
            stack.pop()
            if not stack:
                stack.append({'order': False})
        elif u == 'SELECT':
            stack[-1] = {'order': False}
        elif u.startswith('ORDER'):
            stack[-1]['order'] = True
            if depth == 0:
                top_limited = False
        elif u == 'LIMIT':
            inserts.append((pos, f', {fn} ' if stack[-1]['order'] else f'ORDER BY {fn} '))
            if depth == 0:
                top_limited = True
    if top_order and depth == 0 and stack[-1]['order'] and not top_limited:
        end = len(sql.rstrip().rstrip(';').rstrip())
        inserts.append((end, f', {fn}'))
    for pos, text in sorted(inserts, reverse=True):
        sql = sql[:pos] + text + sql[pos:]
    return sql


def _permuted(instance, k):
    """The instance with every table's rows rotated by k (k = -1: reversed)."""
    out = {}
    for t, rows in instance.items():
        rows = list(rows)
        out[t] = rows[::-1] if k < 0 else (rows[k % len(rows):] + rows[:k % len(rows)] if rows else rows)
    return out


def _order_sensitive(dbms, schema, instance, atoms, sqls, ordered, outcomes, runs=12):
    """Does a query give another outcome under another legal evaluation: another
    tie-breaking of ORDER BY (with LIMIT, or at the top level when results are compared
    as lists), or another physical row order (SQLite's bare columns in aggregate
    queries take their value from an arbitrary row of the group)? A tie-broken query
    that the DBMS rejects (e.g. compound SELECT) is not evidence either way."""
    import re
    probes = []
    for i, q in enumerate(sqls):
        if re.search(r'\bLIMIT\b', q, re.I) or (ordered and re.search(r'\bORDER\s+BY\b', q, re.I)):
            probes.append((i, random_tiebreak(q, RANDOM_FN[dbms], top_order=ordered), runs))
    if probes:
        with BACKENDS[dbms]() as db:
            _load(db, schema, instance, atoms)
            for i, q, n in probes:
                q = db.sql(q)
                for _ in range(n):
                    rows, err, kind = db.try_execute(q)
                    if err is not None:
                        break
                    if _outcome(rows or [], ordered) != outcomes[i]:
                        return True
    if any(len(rows) > 1 for rows in instance.values()):
        for k in (-1, 1):
            with BACKENDS[dbms]() as db:
                try:
                    _load(db, schema, _permuted(instance, k), atoms)
                except Exception:  # noqa: BLE001  (e.g. a self-referencing key in another order)
                    continue
                for i, q in enumerate(sqls):
                    rows, err, kind = db.try_execute(db.sql(q))
                    got = _outcome(rows or [], ordered) if err is None else \
                        (err if kind == 'static' else 'ERROR (runtime)')
                    if got != outcomes[i]:
                        return True
    return False


def _load(db, schema, instance, atoms):
    """Create the tables, insert the instance, declare the atoms.
    Returns (declared, not declarable, violated according to the DBMS)."""
    declared, not_declarable, violated = [], [], []
    types = {t: {c: db.types[_base_type(ty)] for c, ty in cols.items()} for t, cols in schema.items()}
    ident = getattr(db, 'ident', lambda n: n)
    adapt = getattr(db, 'adapt', lambda v, base: v)
    ph = getattr(db, 'param', '%s')
    for table, cols in types.items():
        db.execute(f"CREATE TABLE {ident(table)} ({', '.join(f'{ident(c)} {t}' for c, t in cols.items())})")
        for row in instance.get(table, []):
            names = list(row)
            db.execute(f"INSERT INTO {ident(table)} ({', '.join(map(ident, names))}) "
                       f"VALUES ({', '.join([ph] * len(names))})",
                       [adapt(_value(row[n], _base_type(schema[table].get(n))), _base_type(schema[table].get(n)))
                        for n in names])
    for atom in sorted(atoms, key=lambda a: not isinstance(a, A.Unique)):
        stmt = db.ddl(atom, types)
        if stmt is None:
            not_declarable.append(f'{atom} (not supported by {db.name})')
            continue
        _, err, _ = db.try_execute(stmt)
        if err is None:
            declared.append(str(atom))
        elif any(m in err for m in db.violation):
            violated.append(f'{atom} (DBMS: {err})')
        else:
            not_declarable.append(f'{atom} ({err})')
    return declared, not_declarable, violated


def static_errors(schema, sqls, atoms, dbms='postgres'):
    """Compile-time errors of each query on empty tables with the atoms declared (None
    where the query runs). MySQL's ONLY_FULL_GROUP_BY check (error 1055) uses functional
    dependencies from declared keys, so dropping a key can make a valid query invalid."""
    out = []
    with BACKENDS[dbms]() as db:
        _load(db, schema, {}, atoms)
        for q in sqls:
            _, err, kind = db.try_execute(db.sql(q))
            out.append(err if kind == 'static' else None)
    return out


def validate_postgres(schema, instance, sql1, sql2, active_atoms, ordered=False):
    return validate(schema, instance, sql1, sql2, active_atoms, ordered, 'postgres')


def validate_mysql(schema, instance, sql1, sql2, active_atoms, ordered=False):
    return validate(schema, instance, sql1, sql2, active_atoms, ordered, 'mysql')
