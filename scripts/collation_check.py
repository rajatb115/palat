# SPDX-License-Identifier: MIT
"""Does flipsql.textorder.text_key give the order of texts of the DBMSs?

Compares random pairs of the text constants of the benchmarks, and all pairs of two-character
texts that differ in one printable ASCII character, with MySQL, PostgreSQL and SQLite.

Usage: python scripts/collation_check.py BENCH [BENCH ...] [--pairs 20000] [--seed 0]
"""
import argparse
import json
import os
import random
import re
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def main():
    import psycopg
    import pymysql
    from flipsql.textorder import text_key
    from flipsql.validate import MYSQL_SOCKET, PG_DSN
    ap = argparse.ArgumentParser()
    ap.add_argument('bench', nargs='+')
    ap.add_argument('--pairs', type=int, default=20000)
    ap.add_argument('--seed', type=int, default=0)
    a = ap.parse_args()
    texts = {lit.replace("''", "'") for f in a.bench for line in open(f) for q in json.loads(line)['pair']
             for lit in re.findall(r"'((?:[^']|'')*)'", q)}
    texts = sorted(t for t in texts if len(t) <= 200)
    rng = random.Random(a.seed)
    pairs = [(rng.choice(texts), rng.choice(texts)) for _ in range(a.pairs)]
    chars = [chr(c) for c in range(32, 127)]
    pairs += [('x' + c, 'x' + d) for c in chars for d in chars] + [(c + 'x', 'x') for c in chars]
    my = pymysql.connect(unix_socket=MYSQL_SOCKET, user='root', charset='utf8mb4').cursor()
    my.execute('SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci')
    pg, lite = psycopg.connect(PG_DSN), sqlite3.connect(':memory:')
    case = 'CASE WHEN {0} < {0} THEN -1 WHEN {0} = {0} THEN 0 ELSE 1 END'

    def ask(run, mark, part):
        return run('SELECT ' + ','.join([case.format(mark)] * len(part)), [x for p in part for x in p * 2])

    def mysql(sql, args):
        my.execute(sql, args)
        return my.fetchone()
    failures = 0
    for dbms, run, mark in (('mysql', mysql, '%s'), ('postgres', lambda q, v: pg.execute(q, v).fetchone(), '%s::text'),
                            ('sqlite', lambda q, v: lite.execute(q, v).fetchone(), '?')):
        bad = []
        for i in range(0, len(pairs), 100):
            part = pairs[i:i + 100]
            for (s, t), want in zip(part, ask(run, mark, part)):
                x, y = text_key(s, dbms), text_key(t, dbms)
                if (x > y) - (x < y) != want:
                    bad.append((s, t, want))
        print(f'{dbms}: {len(pairs)} comparisons, {len(bad)} wrong', bad[:5])
        failures += len(bad)
    sys.exit(bool(failures))


if __name__ == '__main__':
    main()
