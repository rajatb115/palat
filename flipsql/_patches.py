# SPDX-License-Identifier: CC-BY-NC-SA-4.0
# Adapted from VeriEQL (https://github.com/VeriEQL/VeriEQL), CC BY-NC-SA 4.0; see LICENSING.md.
"""Corrections to VeriEQL's query encoding, applied when flipsql loads VeriEQL.

Each one fixes a defect that MySQL validation exposed as a refuted witness (research
log, finding F13). Upstream VeriEQL itself stays unmodified (pinned commit).

1. [NOT] IN against a subquery, with a row value (a, b, ...) on the left. VeriEQL makes
   the predicate NULL whenever any left component is NULL (IN) or only when a whole row
   is NULL (NOT IN). SQL three-valued logic: the predicate is TRUE / FALSE / NULL when
   some row is definitely equal / no row is possibly equal / otherwise, where a row is
   possibly equal if every component pair is equal or has a NULL side. For one column
   this coincides with VeriEQL's encoding.

2. Aggregates in the SELECT list of a grouped query with LIMIT (bug X6). VeriEQL
   projects a grouped table per group only if the table is a GROUP BY table or an
   ORDER BY over one; LIMIT wraps it once more, so the projection falls back to the
   ungrouped-aggregate case and adds the row an aggregate returns on empty input
   (COUNT = 0), which LIMIT then keeps. The test now looks through LIMIT and ORDER BY.

3. EXCEPT (bug X7). VeriEQL computes DISTINCT(L EXCEPT ALL R), which keeps a value that
   occurs twice in L and once in R; SQL's EXCEPT is DISTINCT(L) EXCEPT ALL R.
"""
from __future__ import annotations

from visitors import _methods  # noqa: E402  (VeriEQL's visitor registry)
from visitors.visitor import Visitor  # noqa: E402
from formulas.columns import FAttribute  # noqa: E402
from formulas.expressions import FExpressionTuple, FInPredicate, FNotInPredicate  # noqa: E402
from errors import NotSupportedError  # noqa: E402
from utils import is_uninterpreted_func  # noqa: E402
from constants import And, Or, Not, Z3_FALSE  # noqa: E402
from formulas.tables import projection_table  # noqa: E402
from formulas.tables.groupby_tables.groupby_table import FGroupByTable  # noqa: E402
from formulas.tables.limit_table import FLimitTable  # noqa: E402
from formulas.tables.order_by_table import FOrderByTable  # noqa: E402
from formulas.tuples.projection_tuple import FProjectionTuple  # noqa: E402
from formulas.tables.distinct_table import FDistinctTable  # noqa: E402
from formulas.tables.except_all_table import FExceptAllTable  # noqa: E402
from formulas.tables.except_table import FExceptTable  # noqa: E402
from encoder import Encoder  # noqa: E402

_KEY = 'visitors.visitor.Visitor'


def _any(fs):
    return Or(*fs) if fs else Z3_FALSE


def _membership(self, formulas, args, kwargs):
    """(definitely in, possibly in) for the left row value against the subquery rows."""
    src = []
    for attr in formulas[0]:
        if is_uninterpreted_func(attr):
            raise NotSupportedError('[NOT] IN does not support uninterpreted functions.')
        if isinstance(attr, FAttribute) and attr.EXPR is not None:
            src.append(attr.__expr__(args, **kwargs))
        else:
            src.append(self.visit(attr)(args, **kwargs))
    table = self.visit(formulas.operands[1])
    definitely, possibly = [], []
    for row in table.values():
        alive = Not(self._DEL(row.SORT))
        eq, maybe = [alive], [alive]
        for s, dst in zip(src, row.attributes):
            d = self.visit(dst)(row.SORT)
            eq.append(And(Not(s.NULL), Not(d.NULL), s.VALUE == d.VALUE))
            maybe.append(Or(s.NULL, d.NULL, s.VALUE == d.VALUE))
        definitely.append(And(*eq))
        possibly.append(And(*maybe))
    return _any(definitely), _any(possibly)


def _in(self, formulas, **kwargs):
    def _f(args, **kw):
        d, p = _membership(self, formulas, args, kw)
        return FExpressionTuple(And(Not(d), p), d)
    return _f


def _not_in(self, formulas, **kwargs):
    def _f(args, **kw):
        d, p = _membership(self, formulas, args, kw)
        return FExpressionTuple(And(Not(d), p), Not(d))
    return _f


def _grouped(table):
    """A GROUP BY table, possibly under ORDER BY and LIMIT."""
    while isinstance(table, (FLimitTable, FOrderByTable)):
        table = table.fathers[0]
    return isinstance(table, FGroupByTable)


def _projection(scope, table, condition, name):
    if _grouped(table) and not isinstance(table, FGroupByTable) and \
            not (isinstance(table, FOrderByTable) and isinstance(table.fathers[0], FGroupByTable)):
        new_table = []
        for tuple in table:
            curr_tuple = FProjectionTuple(tuple, condition, name=scope._get_new_tuple_name())
            scope.register_tuple(curr_tuple.name, curr_tuple)
            curr_tuple.SORT = scope._declare_tuple_sort(curr_tuple.name)
            new_table.append(curr_tuple)
        return new_table, False
    return _orig_projection(scope, table, condition, name)


def _is_fake_projection(self, table, dst_attributes):
    return not _grouped(table) and all(not attr.require_tuples and attr.EXPR is None for attr in dst_attributes)


def _parse_except_clause(self, except_clauses, except_all=False, ctx=None):
    tables = [self.analyze(clause).prev_database for clause in except_clauses]
    if except_all:
        table = FExceptAllTable(self.scope, tables)
    else:
        tables[0] = FDistinctTable(self.scope, tables[0], [None, tables[0].attributes])
        table = FExceptTable(self.scope, tables)
    ctx.prev_database = table
    ctx.attributes = table.attributes
    return ctx


_orig_projection = projection_table._projection


def apply():
    _methods[(_KEY, FInPredicate)] = _in
    _methods[(_KEY, FNotInPredicate)] = _not_in
    projection_table._projection = _projection
    Encoder._is_fake_projection = _is_fake_projection
    Encoder.parse_except_clause = _parse_except_clause


assert any(k[0] == _KEY for k in _methods), 'VeriEQL visitor registry layout changed'
apply()
