# SPDX-License-Identifier: MIT
"""Convert VeriEQL benchmark constraints into flipsql atoms.

VeriEQL's constraint dicts are read with SQL DDL meaning (Definition 2.1 of the paper):
  primary [a]        -> UQ(T, a) + NN(T, a);  primary [a, b] -> UQ(T, a, b) + NN each
  foreign [R.a, S.b] -> IND(R[a] <= S[b])   (MATCH SIMPLE; VeriEQL's own encoding is
                         stronger, see Section 5 of the paper)
  not_null           -> NN
  gt/gte/lt/lte/eq/neq, in, between on columns of one table -> CHECK
inc, consec, imply and cross-table comparisons have no single-table DDL counterpart and
are reported as unsupported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import atoms as A


@dataclass
class Converted:
    atoms: list
    unsupported: list = field(default_factory=list)  # raw dicts we could not express
    provenance: dict = field(default_factory=dict)  # atom -> source constraint (as text)


def _split(ref):
    """'EMP__DEPTNO' -> ('EMP', 'DEPTNO')."""
    table, _, column = ref.partition('__')
    return table.upper(), column.upper()


def _date_to_int(s):
    from ._verieql import vq_utils
    return vq_utils.strptime_to_int(s)


def _value(x):
    """A constant operand, or None if x is not a constant."""
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (int, float)):
        return x
    if isinstance(x, dict) and 'literal' in x:
        return str(x['literal'])
    if isinstance(x, dict) and 'date' in x:
        return _date_to_int(x['date'])
    if isinstance(x, str) and re.fullmatch(r'\d{4}-\d{1,2}-\d{1,2}', x):
        return _date_to_int(x)
    return None


def _column(x):
    if isinstance(x, dict) and 'value' in x:
        return _split(x['value'])
    return None


class Unsupported(Exception):
    pass


def _check(op, args):
    if op in ('gt', 'gte', 'lt', 'lte', 'eq', 'neq'):
        left, right = args
        lc, rc = _column(left), _column(right)
        if lc and rc:
            if lc[0] != rc[0]:
                raise Unsupported('cross-table comparison')
            return lc[0], A.Cmp(op, A.Col(lc[1]), A.Col(rc[1]))
        if lc and _value(right) is not None:
            return lc[0], A.Cmp(op, A.Col(lc[1]), A.Const(_value(right)))
        if rc and _value(left) is not None:
            return rc[0], A.Cmp(op, A.Const(_value(left)), A.Col(rc[1]))
        raise Unsupported(f'operands of {op}')
    if op == 'in':
        col, values = args
        c = _column(col)
        # plain strings in a value list are string constants (SpotIt+'s mined categories)
        vals = tuple(v if isinstance(v, str) and _value(v) is None else _value(v) for v in values)
        if c is None or any(v is None for v in vals):
            raise Unsupported('in')
        return c[0], A.InList(A.Col(c[1]), vals)
    if op == 'between':
        col, lo, hi = args
        c = _column(col)
        if c is None or _value(lo) is None or _value(hi) is None:
            raise Unsupported('between')
        return c[0], A.Between(A.Col(c[1]), _value(lo), _value(hi))
    raise Unsupported(op)


def convert(constraints) -> Converted:
    out = Converted(atoms=[])

    def add(atom, src):
        if atom not in out.provenance:
            out.atoms.append(atom)
            out.provenance[atom] = src

    for c in constraints or []:
        op = next(iter(c))
        args = c[op]
        src = f'{op}{args}'
        try:
            if op == 'primary':
                cols = [_split(a['value']) for a in args]
                tables = {t for t, _ in cols}
                if len(tables) != 1:
                    raise Unsupported('primary key over several tables')
                table = tables.pop()
                add(A.Unique(table, tuple(col for _, col in cols)), src)
                for _, col in cols:
                    add(A.NotNull(table, col), src)
            elif op == 'foreign':
                if len(args) != 2:
                    raise Unsupported('foreign key over several columns')
                (rt, rc), (st, sc) = _split(args[0]['value']), _split(args[1]['value'])
                add(A.Inclusion(rt, (rc,), st, (sc,)), src)
            elif op == 'not_null':
                add(A.NotNull(*_split(args['value'])), src)
            else:
                table, pred = _check(op, args)
                add(A.Check(table, pred), src)
        except Unsupported:
            out.unsupported.append(c)
    return out


def tables_of(atom):
    if isinstance(atom, A.Inclusion):
        return {atom.table, atom.ref_table}
    return {atom.table}


def referenced_tables(schema, *queries):
    """Tables whose names occur as identifiers in the queries (heuristic, upper case). The words of
    ORDER BY and GROUP BY (BIRD has a table ORDER), string literals and qualified names (T.SCHOOLS)
    are no tables."""
    text = ' '.join(re.sub(r"'(?:[^']|'')*'", "''", q.upper()) for q in queries)
    text = re.sub(r'\b(?:ORDER|GROUP)\s+BY\b', ' ', text)
    tokens = set(re.findall(r'(?<![\w.$])[A-Z_][A-Z0-9_$]*', text))
    return {t for t in schema if t.upper() in tokens}


def restrict(schema, atoms, sql1, sql2):
    """Keep the tables the queries reference plus everything reachable through inclusion
    dependencies, and the atoms over those tables. Atoms over other tables cannot affect
    the queries' outputs."""
    tables = referenced_tables(schema, sql1, sql2)
    # a referenced table's rows can force rows in the target of its inclusion
    # dependencies, so the targets matter; the converse does not hold
    changed = True
    while changed:
        changed = False
        for a in atoms:
            if isinstance(a, A.Inclusion) and a.table in tables and a.ref_table not in tables:
                tables.add(a.ref_table)
                changed = True
    schema2 = {t: cols for t, cols in schema.items() if t.upper() in tables}
    atoms2 = [a for a in atoms if tables_of(a) <= tables]
    return schema2, atoms2, tables
