# SPDX-License-Identifier: MIT
"""Query-driven candidate pools for strengthening (note, Section "Candidate generation").

A lightweight, syntactic version of the note's template table:
  every column the queries reference      -> NN, UQ, UQ=
  join equality  A.x = B.y                -> IND(A[x] <= B[y]), IND(B[y] <= A[x])
  comparison     col op c (integer c)     -> CHK(col op' c') for op' in {<>, >, >=, <, <=},
                                             c' in {c-1, c, c+1}
Column references are resolved through FROM-clause aliases; an unqualified column is
attributed to every referenced table that has it. Candidates already in Sigma are
dropped. The templates are heuristics: every candidate is still verified.
"""
from __future__ import annotations

import re

from . import atoms as A
from .convert import referenced_tables

_KW = {'SELECT', 'FROM', 'WHERE', 'AND', 'OR', 'NOT', 'IN', 'ON', 'AS', 'JOIN', 'LEFT', 'RIGHT',
       'INNER', 'OUTER', 'FULL', 'CROSS', 'GROUP', 'BY', 'ORDER', 'HAVING', 'LIMIT', 'UNION', 'ALL',
       'DISTINCT', 'EXISTS', 'IS', 'NULL', 'CASE', 'WHEN', 'THEN', 'ELSE', 'END', 'WITH', 'USING'}
_CMP = {'=': 'eq', '<>': 'neq', '!=': 'neq', '>': 'gt', '>=': 'gte', '<': 'lt', '<=': 'lte'}


def _aliases(sql, schema):
    """alias -> tables, from 'TABLE [AS] ALIAS' occurrences (plus table -> table). An alias can stand for
    different tables in different subqueries; it then stands for all of them."""
    u = sql.upper()
    out = {t: {t} for t in schema}
    for m in re.finditer(r'\b([A-Z_][A-Z0-9_]*)(?=\s+(?:AS\s+)?([A-Z_][A-Z0-9_]*)\b)', u):
        t, a = m.group(1), m.group(2)
        if t in schema and a not in _KW and a not in schema:
            out.setdefault(a, set()).add(t)
    return out


def _resolve(ref, aliases, schema, tables):
    """'E.DID' or 'DID' -> [(table, column)]."""
    if '.' in ref:
        a, c = ref.split('.', 1)
        return [(t, c) for t in sorted(aliases.get(a, ())) if t in tables and c in schema[t]]
    return [(t, ref) for t in tables if ref in schema[t]]


def query_columns(schema, sql1, sql2):
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    tables = referenced_tables(schema, sql1, sql2)
    cols, joins, comparisons = set(), set(), set()
    for sql in (sql1, sql2):
        u = sql.upper()
        al = _aliases(u, schema)
        for ref in re.findall(r'\b([A-Z_][A-Z0-9_]*(?:\.[A-Z_][A-Z0-9_]*)?)\b', u):
            if ref.split('.')[-1] in _KW:
                continue
            cols.update(_resolve(ref, al, schema, tables))
        ident = r'([A-Z_][A-Z0-9_]*(?:\.[A-Z_][A-Z0-9_]*)?)'
        for m in re.finditer(ident + r'\s*=\s*' + ident, u):
            for l in _resolve(m.group(1), al, schema, tables):
                for r in _resolve(m.group(2), al, schema, tables):
                    if l != r:
                        joins.add((l, r))
        for m in re.finditer(ident + r'\s*(<>|!=|>=|<=|=|>|<)\s*(-?\d+)\b', u):
            for col in _resolve(m.group(1), al, schema, tables):
                comparisons.add((col, _CMP[m.group(2)], int(m.group(3))))
        for m in re.finditer(r'(-?\d+)\s*(<>|!=|>=|<=|=|>|<)\s*' + ident, u):
            for col in _resolve(m.group(3), al, schema, tables):
                comparisons.add((col, _CMP[m.group(2)], int(m.group(1))))
    return schema, sorted(cols), sorted(joins), sorted(comparisons)


def template_pool(schema, sql1, sql2, sigma=(), checks=True):
    schema, cols, joins, comparisons = query_columns(schema, sql1, sql2)
    pool = []

    def add(a):
        if a not in pool and a not in sigma:
            pool.append(a)

    for t, c in cols:
        add(A.NotNull(t, c))
        add(A.Unique(t, (c,)))
        add(A.Unique(t, (c,), nulls_distinct=False))
    for (t1, c1), (t2, c2) in joins:
        add(A.Inclusion(t1, (c1,), t2, (c2,)))
        add(A.Inclusion(t2, (c2,), t1, (c1,)))
    if checks:
        for (t, c), _, k in comparisons:
            if str(schema[t][c]).upper() not in ('INT', 'INTEGER'):
                continue
            for op in ('neq', 'gt', 'gte', 'lt', 'lte'):
                for v in (k - 1, k, k + 1):
                    add(A.Check(t, A.Cmp(op, A.Col(c), A.Const(v))))
    return pool


def _type_class(ty):
    u = str(ty).upper()
    if u in ('INT', 'INTEGER', 'BIGINT', 'SMALLINT'):
        return 'int'
    if u in ('REAL', 'FLOAT', 'DOUBLE', 'NUMERIC', 'DECIMAL'):
        return 'real'
    if 'DATE' in u or 'TIME' in u:
        return 'date'
    return 'text'


def query_constants(sql1, sql2):
    """Integer literals of both queries (not inside identifiers)."""
    return sorted({int(m) for q in (sql1, sql2) for m in re.findall(r'(?<![A-Za-z0-9_.])(-?\d+)(?![A-Za-z0-9_.])', q)})


def reference_pool(schema, sql1, sql2, sigma=(), checks=True, max_constants=12):
    """Pool P4 of experiment E4: a large enumerated pool over the referenced columns.
      every referenced column                -> NN, UQ, UQ=
      every pair of referenced columns of a table          -> UQ over both
      every ordered pair of same-typed referenced columns  -> IND
      every referenced integer column x every integer constant k of the queries
                                             -> CHK(col op k') for the five ops, k' in {k-1, k, k+1}
    It contains the template pool P1 (template_pool), so P1's answers are P4 answers."""
    import itertools
    schema_u, cols, _, _ = query_columns(schema, sql1, sql2)
    pool = list(template_pool(schema, sql1, sql2, sigma, checks=checks))

    def add(a):
        if a not in pool and a not in sigma:
            pool.append(a)

    for t, c in cols:
        add(A.NotNull(t, c))
        add(A.Unique(t, (c,)))
        add(A.Unique(t, (c,), nulls_distinct=False))
    for (t1, c1), (t2, c2) in itertools.combinations(cols, 2):
        if t1 == t2:
            add(A.Unique(t1, (c1, c2)))
    for (t1, c1), (t2, c2) in itertools.permutations(cols, 2):
        if _type_class(schema_u[t1][c1]) == _type_class(schema_u[t2][c2]):
            add(A.Inclusion(t1, (c1,), t2, (c2,)))
    if checks:
        consts = query_constants(sql1, sql2)[:max_constants]
        for t, c in cols:
            if str(schema_u[t][c]).upper() not in ('INT', 'INTEGER'):
                continue
            for k in consts:
                for op in ('neq', 'gt', 'gte', 'lt', 'lte'):
                    for v in (k - 1, k, k + 1):
                        add(A.Check(t, A.Cmp(op, A.Col(c), A.Const(v))))
    return pool


def witness_proposals(instance, schema, cols, checks=True):
    """Pool P2 of experiment E4: atoms over the referenced columns ``cols`` that the
    separating instance violates (so each proposal excludes it)."""
    out = []
    schema_u = {t.upper(): {c.upper(): ty for c, ty in cs.items()} for t, cs in schema.items()}
    rows = {t: instance.get(t, []) for t in {t for t, _ in cols}}
    for t, c in cols:
        vals = [r[c] for r in rows[t]]
        if any(v is None for v in vals):
            out.append(A.NotNull(t, c))
        known = [v for v in vals if v is not None]
        if len(known) != len(set(known)):
            out.append(A.Unique(t, (c,)))
        if len(vals) != len(set(vals)):
            out.append(A.Unique(t, (c,), nulls_distinct=False))
        if checks and str(schema_u[t][c]).upper() in ('INT', 'INTEGER'):
            for v in sorted(set(known)):
                if isinstance(v, int) and not isinstance(v, bool):
                    for op in ('neq', 'gt', 'lt'):
                        out.append(A.Check(t, A.Cmp(op, A.Col(c), A.Const(v))))
    for (t1, c1) in cols:
        for (t2, c2) in cols:
            if (t1, c1) != (t2, c2) and _type_class(schema_u[t1][c1]) == _type_class(schema_u[t2][c2]):
                a = A.Inclusion(t1, (c1,), t2, (c2,))
                if not a.holds(instance):
                    out.append(a)
    return [a for a in out if not a.holds(instance)]
