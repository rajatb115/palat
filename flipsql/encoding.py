# SPDX-License-Identifier: MIT
"""SMT encoding of constraint atoms over VeriEQL's symbolic base tables.

Semantics follow Definition 1 of the rev3 note (not VeriEQL's own encoding, see
NOTES.md, finding 2):
  * a tuple constrains nothing when it is absent (DELETED), so the encoding is
    correct for "at most N rows per relation";
  * CHECK passes on UNKNOWN; comparisons with NULL are UNKNOWN;
  * UNIQUE treats NULLs as distinct, UNIQUE NULLS NOT DISTINCT as equal;
  * inclusion dependencies follow foreign-key MATCH SIMPLE (a NULL referencing
    value is exempt).
"""
import itertools

from z3 import BoolVal, IntVal, RealVal

from . import atoms as A
from ._verieql import And, Not, Or, Implies, Z3_CONTEXT

_TRUE = BoolVal(True, ctx=Z3_CONTEXT)
_FALSE = BoolVal(False, ctx=Z3_CONTEXT)

_OPS = {
    'lt': lambda a, b: a < b,
    'lte': lambda a, b: a <= b,
    'gt': lambda a, b: a > b,
    'gte': lambda a, b: a >= b,
    'eq': lambda a, b: a == b,
    'neq': lambda a, b: a != b,
}


def _conj(fs):
    fs = list(fs)
    return _TRUE if not fs else (fs[0] if len(fs) == 1 else And(*fs))


def _disj(fs):
    fs = list(fs)
    return _FALSE if not fs else (fs[0] if len(fs) == 1 else Or(*fs))


class ConstraintEncoder:
    def __init__(self, env):
        self.env = env
        self.deleted = env.DELETED_FUNCTION

    # ------------------------------------------------------------ helpers
    def tuples(self, table):
        return self.env.base_databases[table.upper()].tuples

    def _attr(self, table, column):
        base = self.env.base_databases[table.upper()]
        for attr in base.attributes:
            if attr.name == column.upper():
                return attr
        raise KeyError(f'{table}.{column}')

    def present(self, t):
        return Not(self.deleted(t.SORT))

    def null(self, table, column, t):
        return self._attr(table, column).NULL(t.SORT)

    def value(self, table, column, t):
        return self._attr(table, column).VALUE(t.SORT)

    def const(self, v):
        if isinstance(v, bool):
            return IntVal(str(int(v)), ctx=Z3_CONTEXT)
        if isinstance(v, int):
            return IntVal(str(v), ctx=Z3_CONTEXT)
        if isinstance(v, float):
            return RealVal(str(v), ctx=Z3_CONTEXT)
        if isinstance(v, str):
            # same mechanism VeriEQL uses for string literals in queries
            from formulas.expressions.symbol import FSymbol
            return self.env._declare_value(FSymbol(v.upper()), register=True)
        raise TypeError(v)

    # ------------------------------------------------------------ CHECK predicates
    def _term(self, table, term, t):
        """(is_null, value) of a term on tuple t."""
        if isinstance(term, A.Col):
            return self.null(table, term.name, t), self.value(table, term.name, t)
        if term.value is None:
            return _TRUE, IntVal('0', ctx=Z3_CONTEXT)
        return _FALSE, self.const(term.value)

    def truth(self, table, pred, t):
        """Return (T, F): pred is TRUE / FALSE on t; neither means UNKNOWN."""
        if isinstance(pred, A.Cmp):
            n1, v1 = self._term(table, pred.left, t)
            n2, v2 = self._term(table, pred.right, t)
            known = And(Not(n1), Not(n2))
            holds = _OPS[pred.op](v1, v2)
            return And(known, holds), And(known, Not(holds))
        if isinstance(pred, A.BoolOp):
            parts = [self.truth(table, a, t) for a in pred.args]
            if pred.op == 'and':
                return _conj(p[0] for p in parts), _disj(p[1] for p in parts)
            return _disj(p[0] for p in parts), _conj(p[1] for p in parts)
        if isinstance(pred, A.Neg):
            tr, fa = self.truth(table, pred.arg, t)
            return fa, tr
        if isinstance(pred, A.InList):
            n, v = self.null(table, pred.col.name, t), self.value(table, pred.col.name, t)
            member = _disj(v == self.const(x) for x in pred.values)
            return And(Not(n), member), And(Not(n), Not(member))
        if isinstance(pred, A.Between):
            n, v = self.null(table, pred.col.name, t), self.value(table, pred.col.name, t)
            inside = And(self.const(pred.low) <= v, v <= self.const(pred.high))
            return And(Not(n), inside), And(Not(n), Not(inside))
        raise TypeError(pred)

    # ------------------------------------------------------------ atoms
    def encode(self, atom):
        if isinstance(atom, A.NotNull):
            return _conj(
                Implies(self.present(t), Not(self.null(atom.table, atom.column, t)))
                for t in self.tuples(atom.table))

        if isinstance(atom, A.Unique):
            out = []
            for t, u in itertools.combinations(self.tuples(atom.table), 2):
                same = []
                for c in atom.columns:
                    nt, nu = self.null(atom.table, c, t), self.null(atom.table, c, u)
                    eq = self.value(atom.table, c, t) == self.value(atom.table, c, u)
                    if atom.nulls_distinct:
                        same.append(And(Not(nt), Not(nu), eq))
                    else:
                        same.append(Or(And(nt, nu), And(Not(nt), Not(nu), eq)))
                out.append(Not(And(self.present(t), self.present(u), *same)))
            return _conj(out)

        if isinstance(atom, A.Inclusion):
            out = []
            for t in self.tuples(atom.table):
                all_known = [Not(self.null(atom.table, c, t)) for c in atom.columns]
                matches = []
                for s in self.tuples(atom.ref_table):
                    eqs = [And(Not(self.null(atom.ref_table, d, s)),
                               self.value(atom.table, c, t) == self.value(atom.ref_table, d, s))
                           for c, d in zip(atom.columns, atom.ref_columns)]
                    matches.append(And(self.present(s), *eqs))
                out.append(Implies(And(self.present(t), *all_known), _disj(matches)))
            return _conj(out)

        if isinstance(atom, A.Check):
            return _conj(
                Implies(self.present(t), Not(self.truth(atom.table, atom.pred, t)[1]))
                for t in self.tuples(atom.table))

        raise TypeError(atom)
