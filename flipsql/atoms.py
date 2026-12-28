# SPDX-License-Identifier: MIT
"""Atomic integrity constraints with SQL semantics (Definition 1 of the rev3 note).

Each atom can
  * describe itself (``str``) and render DDL (``ddl``),
  * be evaluated on a concrete instance in plain Python (``holds``), which gives an
    oracle that is independent of the SMT encoding.

An instance is ``{table: [row, ...]}`` with ``row = {column: value}``; ``None`` is NULL.
Table and column names are upper case, as in VeriEQL.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any, Union


# ---------------------------------------------------------------- CHECK predicates
@dataclass(frozen=True)
class Col:
    name: str

    def __str__(self):
        return self.name


@dataclass(frozen=True)
class Const:
    value: Any

    def __str__(self):
        return f"'{self.value}'" if isinstance(self.value, str) else str(self.value)


Term = Union[Col, Const]

_CMP = {
    'lt': ('<', lambda a, b: a < b),
    'lte': ('<=', lambda a, b: a <= b),
    'gt': ('>', lambda a, b: a > b),
    'gte': ('>=', lambda a, b: a >= b),
    'eq': ('=', lambda a, b: a == b),
    'neq': ('<>', lambda a, b: a != b),
}


@dataclass(frozen=True)
class Cmp:
    op: str  # one of _CMP
    left: Term
    right: Term

    def __str__(self):
        return f'{self.left} {_CMP[self.op][0]} {self.right}'


@dataclass(frozen=True)
class BoolOp:
    op: str  # 'and' | 'or'
    args: tuple

    def __str__(self):
        return '(' + f' {self.op.upper()} '.join(map(str, self.args)) + ')'


@dataclass(frozen=True)
class Neg:
    arg: Any

    def __str__(self):
        return f'NOT ({self.arg})'


@dataclass(frozen=True)
class InList:
    col: Col
    values: tuple

    def __str__(self):
        return f"{self.col} IN ({', '.join(str(Const(v)) for v in self.values)})"


@dataclass(frozen=True)
class Between:
    col: Col
    low: Any
    high: Any

    def __str__(self):
        return f'{self.col} BETWEEN {Const(self.low)} AND {Const(self.high)}'


Pred = Union[Cmp, BoolOp, Neg, InList, Between]


def eval3(pred: Pred, row: dict):
    """Three-valued evaluation: True, False or None (UNKNOWN)."""
    def term(t):
        return row[t.name] if isinstance(t, Col) else t.value

    if isinstance(pred, Cmp):
        a, b = term(pred.left), term(pred.right)
        return None if a is None or b is None else _CMP[pred.op][1](a, b)
    if isinstance(pred, BoolOp):
        vals = [eval3(a, row) for a in pred.args]
        if pred.op == 'and':
            return False if False in vals else (None if None in vals else True)
        return True if True in vals else (None if None in vals else False)
    if isinstance(pred, Neg):
        v = eval3(pred.arg, row)
        return None if v is None else not v
    if isinstance(pred, InList):
        x = row[pred.col.name]
        if x is None:
            return None
        return any(x == v for v in pred.values)
    if isinstance(pred, Between):
        x = row[pred.col.name]
        return None if x is None else pred.low <= x <= pred.high
    raise TypeError(pred)


# ---------------------------------------------------------------- atoms
@dataclass(frozen=True)
class NotNull:
    table: str
    column: str

    def __str__(self):
        return f'NN({self.table}.{self.column})'

    def ddl(self):
        return f'ALTER TABLE {self.table} ALTER COLUMN {self.column} SET NOT NULL'

    def holds(self, inst):
        return all(r[self.column] is not None for r in inst.get(self.table, []))


@dataclass(frozen=True)
class Unique:
    """UNIQUE; ``nulls_distinct=False`` is UQ_= (UNIQUE NULLS NOT DISTINCT)."""
    table: str
    columns: tuple
    nulls_distinct: bool = True

    def __str__(self):
        tag = 'UQ' if self.nulls_distinct else 'UQ='
        return f"{tag}({self.table}.{','.join(self.columns)})"

    def ddl(self):
        nd = '' if self.nulls_distinct else ' NULLS NOT DISTINCT'
        return f"ALTER TABLE {self.table} ADD UNIQUE{nd} ({', '.join(self.columns)})"

    def holds(self, inst):
        rows = inst.get(self.table, [])
        for r, s in itertools.combinations(rows, 2):
            vr = [r[c] for c in self.columns]
            vs = [s[c] for c in self.columns]
            if self.nulls_distinct:
                if None not in vr and None not in vs and vr == vs:
                    return False
            elif vr == vs:  # NULL treated as equal to NULL
                return False
        return True


@dataclass(frozen=True)
class Inclusion:
    """IND(R[X] <= S[Y]) with foreign-key MATCH SIMPLE semantics."""
    table: str
    columns: tuple
    ref_table: str
    ref_columns: tuple

    def __str__(self):
        return (f"IND({self.table}.{','.join(self.columns)} <= "
                f"{self.ref_table}.{','.join(self.ref_columns)})")

    def ddl(self):
        return (f"ALTER TABLE {self.table} ADD FOREIGN KEY ({', '.join(self.columns)}) "
                f"REFERENCES {self.ref_table} ({', '.join(self.ref_columns)})")

    def holds(self, inst):
        targets = {tuple(s[c] for c in self.ref_columns) for s in inst.get(self.ref_table, [])}
        for r in inst.get(self.table, []):
            v = tuple(r[c] for c in self.columns)
            if None in v:
                continue  # MATCH SIMPLE: a NULL referencing value is exempt
            if v not in targets:
                return False
        return True


@dataclass(frozen=True)
class Check:
    """CHECK(pred): no row makes pred FALSE (UNKNOWN passes)."""
    table: str
    pred: Pred

    def __str__(self):
        return f'CHK({self.table}: {self.pred})'

    def ddl(self):
        return f'ALTER TABLE {self.table} ADD CHECK ({self.pred})'

    def holds(self, inst):
        return all(eval3(self.pred, r) is not False for r in inst.get(self.table, []))


Atom = Union[NotNull, Unique, Inclusion, Check]


def pred_columns(pred):
    """Names of the columns a CHECK predicate reads."""
    if isinstance(pred, Col):
        return {pred.name}
    if isinstance(pred, Cmp):
        return pred_columns(pred.left) | pred_columns(pred.right)
    if isinstance(pred, BoolOp):
        return set().union(*map(pred_columns, pred.args))
    if isinstance(pred, Neg):
        return pred_columns(pred.arg)
    if isinstance(pred, (InList, Between)):
        return {pred.col.name}
    return set()


def atom_columns(atom):
    """{(table, column)} an atom constrains."""
    if isinstance(atom, NotNull):
        return {(atom.table, atom.column)}
    if isinstance(atom, Unique):
        return {(atom.table, c) for c in atom.columns}
    if isinstance(atom, Inclusion):
        return {(atom.table, c) for c in atom.columns} | {(atom.ref_table, c) for c in atom.ref_columns}
    return {(atom.table, c) for c in pred_columns(atom.pred)}


def is_uniqueness_on(atom, table, columns):
    return isinstance(atom, Unique) and atom.table == table and tuple(atom.columns) == tuple(columns)


def violated(atoms, inst):
    """viol(D): the atoms that the instance violates."""
    return [a for a in atoms if not a.holds(inst)]
