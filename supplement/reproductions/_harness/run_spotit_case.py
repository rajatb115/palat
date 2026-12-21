# SPDX-License-Identifier: MIT
"""X5: SpotIt's VeriEQL fork (commit fb1bdaa) on NOT IN versus correlated NOT EXISTS.
Runs the fork's own Environment.analyze; the counterexample is executed on PostgreSQL."""
import os
import sys

os.environ['VERIEQL_DIR'] = os.environ.get(
    'SPOTIT_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), *['..'] * 5, 'external', 'spotit-verieql'))
from harness import run_on, same, split_counterexample, verieql, version  # noqa: E402

schema = {'R': {'A': 'INT'}, 'S': {'B': 'INT'}}
constraints = [{'not_null': {'value': 'R__A'}}, {'not_null': {'value': 'S__B'}}]
q1 = 'SELECT A FROM R WHERE A NOT IN (SELECT B FROM S)'
q2 = 'SELECT A FROM R WHERE NOT EXISTS (SELECT 1 FROM S WHERE S.B = R.A)'
print(f'Q1: {q1}\nQ2: {q2}\nconstraints: NOT NULL (R.A), NOT NULL (S.B)')
for bound in (1, 2):
    r = verieql(schema, q1, q2, bound, constraints)
    print(f'SpotIt fork, bound {bound}: {r["verdict"]}')
    if r['verdict'] == 'NEQ' and r['counterexample']:
        setup = split_counterexample(r['counterexample'])
        print('  counterexample:\n    ' + ';\n    '.join(setup) + ';')
        for d in ('postgres', 'sqlite'):
            a, b = run_on(d, setup, [q1, q2])
            print(f'  {version(d)}: Q1 -> {a}; Q2 -> {b}; {"identical" if same(a, b, False) else "DIFFERENT"}')
r = verieql(schema, q2, q2, 2, constraints)
print(f'control: NOT EXISTS query against itself, bound 2: {r["verdict"]}')
q3 = 'SELECT R.A FROM R WHERE NOT EXISTS (SELECT S.B FROM S WHERE S.B = R.A)'
r = verieql(schema, q1, q3, 2, constraints)
print(f'contrast: the same NOT EXISTS selecting S.B instead of the constant 1, bound 2: {r["verdict"]}')
print('why: with NOT NULL on R.A and S.B, NOT IN and NOT EXISTS have the same result')
