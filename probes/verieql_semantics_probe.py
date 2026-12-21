# SPDX-License-Identifier: MIT
"""Probe how VeriEQL encodes CHECK-like and foreign-key constraints w.r.t. NULL.

Each probe compares `rows with NULL in the column` against an always-empty query.
Equivalent  => the constraint forbids NULL in that column.
SQL semantics (Definition 1 of the note): CHECK passes on UNKNOWN, FK (MATCH SIMPLE)
ignores rows with a NULL referencing value, so SQL expects NON-equivalent in every probe.
"""
import contextlib
import io
import sys

sys.path.insert(0, __import__('os').environ.get('VERIEQL_DIR', __import__('os').path.join(__import__('os').path.dirname(__file__), '..', '..', 'external', 'verieql')))
from constants import DIALECT  # noqa: E402
from environment import Environment  # noqa: E402


def check(schema, constraints, sql1, sql2, bound=2):
    with contextlib.redirect_stdout(io.StringIO()):
        with Environment(generate_code=False, timer=False, show_counterexample=False,
                         dialect=DIALECT.MYSQL) as env:
            for name, attrs in schema.items():
                env.create_database(attributes=attrs, bound_size=bound, name=name)
            env.add_constraints(constraints)
            env.save_checkpoints()
            result = env.analyze(sql1, sql2)
    return 'Eq' if result is True else 'Neq'


T = {'T': {'X': 'INT'}}
EMPTY_T = "SELECT X FROM T WHERE X <> X"
NULL_T = "SELECT X FROM T WHERE X IS NULL"
probes = [
    ('no constraint', T, [], NULL_T, EMPTY_T),
    ('CHECK x > 5', T, [{'gt': [{'value': 'T__X'}, 5]}], NULL_T, EMPTY_T),
    ('CHECK x <> 6', T, [{'neq': [{'value': 'T__X'}, 6]}], NULL_T, EMPTY_T),
    ('x IN {1,2}', T, [{'in': [{'value': 'T__X'}, [1, 2]]}], NULL_T, EMPTY_T),
]
RS = {'R': {'A': 'INT'}, 'S': {'B': 'INT'}}
probes.append((
    'FK R.a -> S.b, PK S.b', RS,
    [{'primary': [{'value': 'S__B'}]}, {'foreign': [{'value': 'R__A'}, {'value': 'S__B'}]}],
    "SELECT A FROM R WHERE A IS NULL", "SELECT A FROM R WHERE A <> A",
))

for name, schema, cs, q1, q2 in probes:
    print(f'{name:24s} -> {check(schema, cs, q1, q2)}   (SQL semantics: Neq)')
