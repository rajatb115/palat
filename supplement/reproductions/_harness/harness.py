# SPDX-License-Identifier: MIT
"""Reproduction harness for the bug reports (unmodified upstream tools only).

``verieql`` runs upstream VeriEQL (commit 493cbb8, imported from its own source tree,
without PALAT's patches) on a pair at a bound and returns its verdict and, for NEQ, the
counterexample database it generates (VeriEQL's own code generator). ``run_on`` executes a
setup script and the two queries on SQLite, PostgreSQL or MySQL and returns their results,
so a report can show what the DBMS actually computes.

Configuration (environment variables): VERIEQL_DIR (default: external/verieql next to the repository),
PG_DSN or FLIP_PG_DSN (default: a local test cluster in flip/ next to the repository), MYSQL_SOCKET or
FLIP_MYSQL_SOCKET.
"""
from __future__ import annotations

import contextlib
import io
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_UP = [os.path.abspath(os.path.join(HERE, *['..'] * n)) for n in (4, 5)]  # supplement/ or paper_a/supplement/
ROOT = next((d for d in _UP if os.path.isdir(os.path.join(d, 'external'))), _UP[0])  # the directory holding the repository
VERIEQL_DIR = os.environ.get('VERIEQL_DIR', os.path.join(ROOT, 'external', 'verieql'))
PG_DSN = os.environ.get('PG_DSN') or os.environ.get('FLIP_PG_DSN') or (
    f"host={os.path.join(ROOT, 'flip', '.pgdata')} port=55432 user=flip dbname=flip")
MYSQL_SOCKET = os.environ.get('MYSQL_SOCKET') or os.environ.get('FLIP_MYSQL_SOCKET') or \
    os.path.join(ROOT, 'flip', '.mysqldata', 'mysql.sock')


def verieql(schema, q1, q2, bound, constraints=(), dialect='ALL'):
    """Upstream VeriEQL: {'verdict': 'EQU' | 'NEQ' | 'ERROR: ...', 'counterexample': SQL or None}."""
    if VERIEQL_DIR not in sys.path:
        sys.path.insert(0, VERIEQL_DIR)
    for m in [m for m in sys.modules if m.startswith('flipsql')]:
        raise RuntimeError(f'{m} is loaded: PALAT patches VeriEQL, the reproduction must not import it')
    from constants import DIALECT
    from environment import Environment
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            with Environment(generate_code=True, timer=False, show_counterexample=True,
                             dialect=getattr(DIALECT, dialect)) as env:
                for name, attrs in schema.items():
                    env.create_database(attributes=attrs, bound_size=bound, name=name)
                if constraints:
                    env.add_constraints(list(constraints))
                env.save_checkpoints()
                res = env.analyze(q1, q2)
                code = env.sql_code
    except Exception as e:  # noqa: BLE001
        return {'verdict': f'ERROR: {type(e).__name__}: {e}'[:300], 'counterexample': None}
    if res is True:
        return {'verdict': 'EQU', 'counterexample': None}
    return {'verdict': 'NEQ', 'counterexample': code if isinstance(code, str) else None}


def split_counterexample(code):
    """VeriEQL's generated code: CREATE/INSERT statements, then the two queries."""
    stmts = [s.strip() for s in code.split(';') if s.strip()]
    setup = [s for s in stmts if s.upper().startswith(('CREATE', 'INSERT'))]
    return setup


def _rows(cur):
    return [tuple(r) for r in cur.fetchall()]


def run_on(dbms, setup, queries):
    """Execute setup statements, then each query; returns a list of row lists (or error strings)."""
    results = []
    if dbms == 'sqlite':
        conn = sqlite3.connect(':memory:')
        cur = conn.cursor()
        for s in setup:
            cur.execute(s)
        for q in queries:
            try:
                cur.execute(q)
                results.append(_rows(cur))
            except Exception as e:  # noqa: BLE001
                results.append(f'ERROR {e}')
        conn.close()
    elif dbms == 'postgres':
        import psycopg
        with psycopg.connect(PG_DSN, autocommit=False) as conn:
            cur = conn.cursor()
            cur.execute('CREATE SCHEMA IF NOT EXISTS bugrepro; SET search_path TO bugrepro')
            try:
                for s in setup:
                    cur.execute(s)
                for q in queries:
                    cur.execute('SAVEPOINT q')
                    try:
                        cur.execute(q)
                        results.append(_rows(cur))
                    except Exception as e:  # noqa: BLE001
                        cur.execute('ROLLBACK TO SAVEPOINT q')
                        results.append(f'ERROR {str(e).splitlines()[0]}')
            finally:
                conn.rollback()
    elif dbms == 'mysql':
        import pymysql
        conn = pymysql.connect(unix_socket=MYSQL_SOCKET, user='root', autocommit=True)
        cur = conn.cursor()
        cur.execute('DROP DATABASE IF EXISTS bugrepro')
        cur.execute('CREATE DATABASE bugrepro')
        cur.execute('USE bugrepro')
        try:
            for s in setup:
                cur.execute(s)
            for q in queries:
                try:
                    cur.execute(q)
                    results.append(_rows(cur))
                except Exception as e:  # noqa: BLE001
                    results.append(f'ERROR {e}')
        finally:
            cur.execute('DROP DATABASE IF EXISTS bugrepro')
            conn.close()
    else:
        raise ValueError(dbms)
    return results


def version(dbms):
    if dbms == 'sqlite':
        return f'SQLite {sqlite3.sqlite_version}'
    if dbms == 'postgres':
        import psycopg
        with psycopg.connect(PG_DSN) as conn:
            return conn.execute('SELECT version()').fetchone()[0].split(' on ')[0]
    import pymysql
    conn = pymysql.connect(unix_socket=MYSQL_SOCKET, user='root')
    v = conn.cursor()
    v.execute('SELECT VERSION()')
    out = 'MySQL ' + v.fetchone()[0]
    conn.close()
    return out


def same(a, b, ordered):
    if isinstance(a, str) or isinstance(b, str):
        return False
    return a == b if ordered else sorted(map(repr, a)) == sorted(map(repr, b))
