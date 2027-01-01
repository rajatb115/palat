# SPDX-License-Identifier: MIT
"""Probe how VeriEQL encodes CHECK-like and foreign-key constraints w.r.t. NULL, and what its bound means.

Each probe compares `rows with NULL in the column` against an always-empty query.
Equivalent  => the constraint forbids NULL in that column.
SQL semantics (Definition 2.1 of the paper): CHECK passes on UNKNOWN, FK (MATCH SIMPLE)
ignores rows with a NULL referencing value, so SQL expects NON-equivalent in every probe.
The last probe compares R with the cross join of R and S at bound 1: the two differ exactly on databases
with an empty S. Equivalent => the tool only considers databases in which S has a row.
Set VERIEQL_DIR to probe another version (e.g. release v1.0) or SpotIt+'s fork.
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
    ('x BETWEEN 0 AND 5', T, [{'between': [{'value': 'T__X'}, 0, 5]}], NULL_T, EMPTY_T),
    ('x IN {1,2}', T, [{'in': [{'value': 'T__X'}, [1, 2]]}], NULL_T, EMPTY_T),
]
RS = {'R': {'A': 'INT'}, 'S': {'B': 'INT'}}
probes.append((
    'FK R.a -> S.b, PK S.b', RS,
    [{'primary': [{'value': 'S__B'}]}, {'foreign': [{'value': 'R__A'}, {'value': 'S__B'}]}],
    "SELECT A FROM R WHERE A IS NULL", "SELECT A FROM R WHERE A <> A",
))
NULL_R, EMPTY_R = "SELECT A FROM R WHERE A IS NULL", "SELECT A FROM R WHERE A <> A"
probes.append(('FK R.a -> S.b, S.b nullable', RS, [{'foreign': [{'value': 'R__A'}, {'value': 'S__B'}]}], NULL_R, EMPTY_R))
R2 = {'R': {'A': 'INT', 'C': 'INT'}}
for op, sign in (('eq', '='), ('neq', '<>'), ('lt', '<')):
    probes.append((f'CHECK a {sign} c (two columns)', R2, [{op: [{'value': 'R__A'}, {'value': 'R__C'}]}], NULL_R, EMPTY_R))

for name, schema, cs, q1, q2 in probes:
    print(f'{name:30s} -> {check(schema, cs, q1, q2)}   (SQL semantics: Neq)')
print(f"{'at most 1 row: empty S':30s} -> {check(RS, [], 'SELECT R.A FROM R', 'SELECT R.A FROM R CROSS JOIN S', bound=1)}"
      '   (at most N rows: Neq)')
