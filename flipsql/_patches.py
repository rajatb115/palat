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

4. Constant select items, e.g. 1 AS I (bug X12). VeriEQL makes the column's NULL flag the
   literal FALSE, for every tuple. The NULL-extended row of an outer join and the row that
   an aggregate returns on empty input must set it to NULL, so the premise is
   contradictory (outer join: every pair is "equivalent") or excludes the empty input
   (aggregate). The column now has its
   own NULL flag and value, which the projection constrains, and an aggregate query's
   constants keep their value on empty input. The same holds for NULL AS I, whose flag was
   the literal TRUE, also when a UNION puts another branch's values into the column. No witness can expose this defect; random
   testing did (scripts/random_check.py, scripts/vacuity_check.py).

5. Columns with the same name on both sides of a join (bug X13), e.g. a derived table
   SELECT K, MIN(D) AS D FROM T GROUP BY K joined with T. Both D columns became the same
   function of the joined tuple, which forces them to be equal, or the premise to be
   contradictory. The right one is now renamed, as VeriEQL does for equal attributes.

6. Non-integer values (bug X14): FlipChecker._create_tables gives computed columns real
   values where a query can compute a non-integer; MOD accepts them here.

7. x IS NOT TRUE and x IS FALSE for a number (bug X15). For the first, VeriEQL sets the value
   to x = 0 and then negates it, so the predicate is TRUE exactly for the non-zero numbers;
   the second is wrong as well.

8. A scalar subquery without a row (bug X16). VeriEQL asserts that it returns exactly one
   row, so databases on which it returns none are never considered; its value is NULL.

9. Dates before 1970 (bug X17). VeriEQL bounds DATE columns from below by 1970-01-01, so
   WHERE BIRTHDAY = '1959-03-01' never holds; the bound is now 1000-01-01, MySQL's.

10. GROUP BY the alias of an expression, e.g. CASE ... END AS K ... GROUP BY K (bug X18).
   VeriEQL groups by the alias column, whose value on the input rows is unconstrained.

11. MOD of a negative number (bug X19): -3 % 2 is -1 in SQL, 1 in Z3.

12. ROUND(e, k) of an output column. VeriEQL compares e and requires the same k in both
   queries, which is sound for "equivalent" but may report a difference that rounding
   removes (AVG = 1 and SUM / COUNT = 0.5 are both 1 after ROUND(., 0)). With the
   environment variable FLIP_EXACT_ROUND the rounded values are compared (half away from
   zero, as the DBMSs do). The drivers set it only to repeat a pair with a refuted witness,
   because rounding makes the formulas much harder.

13. A name inside an aggregate of HAVING (bug X20) that is both a column and a SELECT alias,
   as in SELECT ID, 'b' AS X ... GROUP BY ID HAVING COUNT(DISTINCT X) = 2. SQL aggregates the
   column; VeriEQL looks up SELECT items first for COUNT and for expressions.

14. GROUP BY a CASE, IF or IFNULL with a constant branch (bug X21). VeriEQL splits the rows by
   branch and reads a constant branch as a column position (THEN 0: the last SELECT item), so
   rows with equal keys may fall into different groups. The key is now the value of the CASE.

15. ROUND(e, k) whose value the query uses itself (SELECT DISTINCT, UNION, GROUP BY, ORDER BY, IFNULL,
   a derived table, ...; rewrite.rounding_inside). VeriEQL keeps the exact value of e there, so DISTINCT
   counts 0.6 and 1 as two values, or it forgets ROUND. If one of the queries does this, both are encoded
   with exact rounding (half away from zero) in place. That is slow, so rewrite.round_outside first moves
   ROUND out of IFNULL and CASE, and for SELECT DISTINCT the checker looks for two rows that differ only
   in a rounded column. CAST(e AS DECIMAL(p, s)) is ROUND(e, s), cut at the largest value of the type,
   which MySQL returns for a larger number.

16. NULLIF(a, b): NULL if a = b is TRUE. VeriEQL compares the values without looking whether b is NULL.

17. Arithmetic on decimal constants, 0.1 + 0.2: exact in MySQL and PostgreSQL. VeriEQL adds Python floats.
"""
from __future__ import annotations

import datetime
import os
import sys
from fractions import Fraction

from z3 import z3core
from z3 import ArithRef, Const, FuncDeclRef, Function, ToInt, ToReal, is_bool  # noqa: E402
from visitors import _methods  # noqa: E402  (VeriEQL's visitor registry)
from visitors.dump_tuple import DumpTuple  # noqa: E402
from visitors.interm_function import IntermFunc  # noqa: E402
from visitors.visitor import Visitor  # noqa: E402
from formulas.columns import FAttribute  # noqa: E402
from formulas.expressions import FExpressionTuple, FInPredicate, FNotInPredicate  # noqa: E402
from formulas.expressions.expression import FExpression  # noqa: E402
from formulas.expressions.predicates.case_predicate import FCasePredicate  # noqa: E402
from errors import NotSupportedError  # noqa: E402
from utils import CodeSnippet, __pos_hash__, is_uninterpreted_func, uuid_hash  # noqa: E402
from formulas.tables.alias_table import FAliasTable  # noqa: E402
from formulas.tables.base_table import FBaseTable  # noqa: E402
from formulas.tables.join_tables import _utils as _join_utils  # noqa: E402
from formulas.expressions.digits import FDigits  # noqa: E402
from formulas.expressions.null import FNull  # noqa: E402
from formulas.expressions.predicates import FIsFalsePredicate, FIsNotTruePredicate
from formulas.expressions.predicates.mod_predicate import FModPredicate  # noqa: E402
from formulas.expressions.predicates.nullif_predicate import FNullIfPredicate  # noqa: E402
from formulas.tuples.projection_pity_tuple import FProjectionPityTuple  # noqa: E402
import constants  # noqa: E402
import environment  # noqa: E402
from constants import And, If, Implies, Or, Not, Sum, Z3_0, Z3_1, Z3_FALSE, Z3_NULL_VALUE, Z3_TRUE  # noqa: E402
from formulas.tables import projection_table  # noqa: E402
from formulas.tables.groupby_tables.groupby_table import FGroupByTable  # noqa: E402
from formulas.tables.limit_table import FLimitTable  # noqa: E402
from formulas.tables.order_by_table import FOrderByTable  # noqa: E402
from formulas.tuples.projection_tuple import FProjectionTuple  # noqa: E402
from formulas.tables.distinct_table import FDistinctTable  # noqa: E402
from formulas.tables.except_all_table import FExceptAllTable  # noqa: E402
from formulas.tables.except_table import FExceptTable  # noqa: E402
import encoder  # noqa: E402
from encoder import Encoder  # noqa: E402
from context import GroupbyContext  # noqa: E402
from formulas.expressions.uniter_functions.round import FRound  # noqa: E402
from verifiers.verifier import Verifier  # noqa: E402
from .rewrite import rounding_args  # noqa: E402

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


def _own_null_flag(self, attr, table):
    """Give the column of a constant (NULL flag = literal FALSE, VALUE = the constant) or of a
    constant NULL (flag = literal TRUE) functions of its own; its EXPR is the constant, so the
    projection still fixes both. They get fresh names, and equal the constant on the rows of
    ``table`` too, because GROUP BY, HAVING and ORDER BY can use the alias before the projection."""
    literal = getattr(attr.NULL, 'description', None) if type(attr) is FAttribute else None
    if literal == 'False' and isinstance(attr.VALUE, IntermFunc):
        value = attr.EXPR if attr.EXPR is not None else attr.VALUE(None)
    elif literal == 'True':
        value = None
    else:
        return attr
    env = self.scope.environment
    env.constant_columns = getattr(env, 'constant_columns', 0) + 1
    name = f'{attr}__const{env.constant_columns}'
    flag = Const(f'{name}__String', env.StringSort)
    function = Function(name, env.TupleSort, attr.VALUE.range() if value is None else value.sort())
    attr.__STRING_SORT__ = flag
    attr.NULL = IntermFunc(z3_function=lambda x, **kwargs: env.NULL(x, flag), description=f'{env.NULL}(?, {flag})')
    attr.VALUE = function
    env.functions[__pos_hash__(attr)] = function
    rows = [t.SORT for t in table or [] if getattr(t, 'SORT', None) is not None]
    if value is None:
        attr.EXPR = FNull()
        attr.EXPR_CALL = lambda *args, **kwargs: FExpressionTuple(Z3_TRUE, Z3_NULL_VALUE)
        code = [env.NULL(t, flag) for t in rows]
    else:
        attr.EXPR = value
        attr.EXPR_CALL = lambda *args, **kwargs: FExpressionTuple(Z3_FALSE, value)
        code = [And(Not(env.NULL(t, flag)), function(t) == value) for t in rows]
    if code:
        self.scope.register_formulas(CodeSnippet(code=And(*code), docstring=f'{name} := {value}', docstring_first=True))
    return attr


_AGGREGATES = {'count', 'sum', 'avg', 'min', 'max', 'bool_and', 'bool_or'}


class FRoundValue(FModPredicate):
    """ROUND(expression, digits) as a value; ``limit`` is the largest number the result type holds. Without
    digits only the limit applies."""

    def __init__(self, expression, digits, limit=None):
        super().__init__(expression, digits)
        self.digits, self.limit = digits, limit

    def __str__(self):
        return f'ROUND_{self.digits}_{self.limit}_{self.operands[0]}'


def _constant_rounded(value, digits, limit):
    """ROUND of a constant. SQLite rounds the double, whose value is a little off (1.005 is below 1.005)."""
    x = Fraction(value) if os.environ.get('FLIP_DBMS') == 'sqlite' else Fraction(repr(value))
    scale = Fraction(10) ** digits
    y = (abs(x) * scale + Fraction(1, 2)).__floor__() / scale * (1 if x >= 0 else -1)
    y = y if limit is None else max(min(y, limit), -limit)
    return FDigits(int(y) if y.denominator == 1 else float(y))


def _round_value(self, formulas, **kwargs):
    def _f(*args, **kw):
        e = self.visit(formulas[0])(*args, **kw)
        value = If(e.VALUE, Z3_1, Z3_0) if is_bool(e.VALUE) else e.VALUE
        if not isinstance(value, ArithRef):
            raise NotSupportedError('ROUND of a constant expression')
        if formulas.digits is not None and (value.is_real() or formulas.digits < 0):
            value = _rounded(value, formulas.digits)
        if formulas.limit is not None:
            top, bottom = (constants.RealVal(str(sign * formulas.limit)) for sign in (1, -1))
            value = If(value > top, top, If(value < bottom, bottom, value))
        return FExpressionTuple(e.NULL, value)
    return _f


def _nullif(self, formulas, **kwargs):
    def _f(*args, **kw):
        a, b = (self.visit(f)(*args, **kw) for f in formulas.operands)
        return FExpressionTuple(Or(a.NULL, And(Not(b.NULL), a.VALUE == b.VALUE)), a.VALUE)
    return _f


def _eval_operation(operator, operands):
    # (a value with 16 or more digits is the result of a division, not a constant that somebody wrote)
    values = [getattr(o, 'value', None) for o in operands]
    if operator.abbr in ('add', 'sub', 'mul') and any(type(v) is float for v in values) and \
            all(type(v) in (int, float) and len(repr(v)) <= 17 for v in values) and os.environ.get('FLIP_DBMS') != 'sqlite':
        return FDigits(float(operator.value(*(Fraction(repr(v)) for v in values))))
    return _orig_eval_operation(operator, operands)


def _parse_rounding(self, expr, ctx, **kwargs):
    """ROUND and CAST ... AS DECIMAL; None for any other expression."""
    args = rounding_args(expr, os.environ.get('FLIP_DBMS'))
    if args is None:
        return None
    inner, digits, limit = args
    value = self.parse_expression(inner, ctx, **kwargs)
    if digits is None:  # DECIMAL without digits keeps every digit on PostgreSQL
        return value
    if isinstance(value, FDigits) and type(value.value) in (int, float) and type(digits) is int:
        return _constant_rounded(value.value, digits, limit)
    if getattr(self.scope.environment, 'exact_rounding', False):
        if type(digits) is not int:
            raise NotSupportedError('ROUND with a computed number of digits')
        return FNull() if isinstance(value, FNull) else FRoundValue(value, digits, limit)
    if limit is not None and not isinstance(value, FNull):
        value = FRoundValue(value, None, limit)  # below the limit, ROUND(e) = ROUND(min(e, limit))
    value.uninterpreted_func = FRound(digits)
    return value


def _parse_expression(self, expr, ctx, **kwargs):
    if isinstance(expr, dict):
        rounding = _parse_rounding(self, expr, ctx, **kwargs)
        if rounding is not None:
            return rounding
    outer = getattr(self, '_having_from', None)
    if isinstance(expr, dict) and set(expr) & _AGGREGATES and getattr(ctx, 'groupby_ctx', None) is not None \
            and ctx.from_clause is not None:
        self._having_from = ctx.from_clause.attributes
    try:
        return _orig_parse_expression(self, expr, ctx, **kwargs)
    finally:
        self._having_from = outer


def _find_select_expressions(self, selected_attrs, ctx, *args, **kwargs):
    columns = getattr(self, '_having_from', None)
    if columns is not None and isinstance(selected_attrs, str) and isinstance(ctx, GroupbyContext) and selected_attrs in columns:
        return [columns[columns.index(selected_attrs)]]
    # VeriEQL calls this recursively and re-aliases the inner result, so only the outermost
    # call returns the final columns
    outermost = not getattr(self, '_in_select', False)
    self._in_select = True
    try:
        attributes = _orig_find_select_expressions(self, selected_attrs, ctx, *args, **kwargs)
    finally:
        if outermost:
            self._in_select = False
    if not outermost or not hasattr(ctx, 'prev_database'):  # a HAVING clause, not a select list
        return attributes
    return [_own_null_flag(self, a, ctx.prev_database) for a in attributes]


def _alias_check(scope, tables, name):
    """Rename the right side's columns that clash with the left side's (from VeriEQL). VeriEQL
    compares attribute objects, but two different attributes can have the same name and thus
    the same Z3 function, e.g. MIN(D) AS D of a derived table over T, joined with T."""
    lhs, rhs = tables

    def symbols(a):  # an alias (LTBL.D) keeps the value function and NULL flag of the column it renames
        return {a.VALUE.name() if isinstance(a.VALUE, FuncDeclRef) else str(a), getattr(a.NULL, 'description', str(a))}
    taken = set().union(*map(symbols, lhs.attributes))
    if not any(symbols(a) & taken and a not in lhs.attributes for a in rhs.attributes):
        return _orig_alias_check(scope, tables, name)
    old, new = rhs.attributes, list(rhs.attributes)
    for i, attr in enumerate(old):
        if symbols(attr) & taken or attr in lhs.attributes:
            new[i] = scope.declare_attribute(name=f'{name}_AS_{attr.prefix}', literal=attr.name, _uuid=uuid_hash())
            new[i]._sugar_full_name = str(attr)
            new[i]._sugar_name = attr.name
    return [lhs, FAliasTable(scope, rhs, [old, new], name=f'Alias_created_for_{rhs.name}', alias_attributes=True)]


def _tuple_eq(self, other):
    """A real-valued column can equal a Boolean value (Z3 casts Booleans only to integers)."""
    if isinstance(other, FExpressionTuple) and isinstance(self.VALUE, ArithRef) and self.VALUE.is_real() \
            and is_bool(other.VALUE):
        other = FExpressionTuple(other.NULL, If(other.VALUE, Z3_1, Z3_0))
    return _orig_tuple_eq(self, other)


def _table_to_value(self, formulas, **kwargs):
    """A scalar subquery (from VeriEQL): its value, or NULL if it returns no row. Subqueries
    that may return several rows are rejected in rewrite.reject_dialect."""
    if len(formulas.attributes) != 1:
        raise NotImplementedError
    attribute = self.visit(formulas.attributes[0])
    self.visit(formulas)
    sorts = [t.SORT for t in formulas]
    self.scope.register_formulas(formulas=CodeSnippet(
        code=Sum(*[If(self._DEL(t), Z3_0, Z3_1) for t in sorts]) <= Z3_1,
        docstring=f'at most one row in the scalar subquery {formulas.name}', docstring_first=True))
    alive = [(Not(self._DEL(t)), attribute(t)) for t in sorts]
    null, value = Not(_any([a for a, _ in alive])), alive[-1][1].VALUE
    for a, cell in alive:
        null, value = If(a, cell.NULL, null), If(a, cell.VALUE, value)
    return FExpressionTuple(null, value)


def _is_not_true(self, condition, **kwargs):
    def _f(*args, **kw):
        t = self.visit(condition.value)(*args, **kw)
        value = t.VALUE if is_bool(t.VALUE) else t.VALUE != Z3_0
        return FExpressionTuple(Z3_FALSE, Or(t.NULL, Not(value)))
    return _f


def _is_false(self, condition, **kwargs):
    if isinstance(condition.value, FBaseTable):
        return _orig_is_false(self, condition, **kwargs)

    def _f(*args, **kw):
        t = self.visit(condition.value)(*args, **kw)
        value = t.VALUE if is_bool(t.VALUE) else t.VALUE != Z3_0
        return FExpressionTuple(Z3_FALSE, And(Not(t.NULL), Not(value)))
    return _f


def _mod(self, formulas, **kwargs):
    """The remainder has the sign of the dividend in SQL (Z3's is never negative), and is
    NULL for a zero divisor. Non-integer operands are rejected in rewrite.reject_dialect."""
    def _f(*args, **kw):
        a, b = (self.visit(f)(*args, **kw) for f in (formulas[0], formulas[1]))
        x, y = (ToInt(v) if isinstance(v, ArithRef) and v.is_real() else v if isinstance(v, ArithRef) else
                constants.IntVal(str(int(v))) for v in (a.VALUE, b.VALUE))
        size = If(y < Z3_0, -y, y)
        return FExpressionTuple(Or(a.NULL, b.NULL, y == Z3_0), If(x < Z3_0, -((-x) % size), x % size))
    return _f


def _replace_clause(self, clauses, ctx, group_by=False, **kwargs):
    """GROUP BY the alias of an expression groups by the expression, as GROUP BY 1 does."""
    out = _orig_replace_clause(self, clauses, ctx, group_by=group_by, **kwargs)
    if group_by and isinstance(out, list):
        out = [c.EXPR if type(c) is FAttribute and isinstance(c.EXPR, (FExpression, FCasePredicate)) else c for c in out]
    return out


def _linear_case_groupby(self, groupby_clause, select_clause):
    """One group key per grouped expression; the CASE is evaluated like any other expression."""
    return [tuple((None, clause) for clause in groupby_clause)]


def _pity_tuple(self, curr_tuple, **kwargs):
    """The row of an aggregate query without GROUP BY on empty input (from VeriEQL's visitor;
    constants keep their value instead of becoming NULL)."""
    prev_tuples = kwargs.pop('prev_tuples')
    prev_sorts = [t.SORT for t in prev_tuples]
    sort = curr_tuple.SORT
    mapping = []
    for attr in curr_tuple.attributes:
        if not (is_uninterpreted_func(attr) or isinstance(attr, FAttribute)):
            raise NotImplementedError
        if getattr(attr, 'require_tuples', False):
            if getattr(attr.EXPR, 'require_tuples', False):
                mapping.append(attr.many_to_one_mapping(prev_sorts, sort, **kwargs))
            else:
                mapping.append(self.visit(attr)(sort) == self.visit(attr.EXPR)(prev_sorts, **kwargs))
        elif isinstance(attr, FAttribute) and isinstance(attr.EXPR, (ArithRef, FDigits)):
            value = attr.EXPR if isinstance(attr.EXPR, ArithRef) else attr.__expr__(sort).VALUE
            t = self.visit(attr)(sort)
            mapping += [Not(t.NULL), t.VALUE == value]
        else:
            t = self.visit(attr)(sort)
            mapping.append(And(t.NULL, t.VALUE == Z3_NULL_VALUE))
    empty = And(*[self._DEL(t) for t in prev_sorts])
    code = And(Implies(empty, And(Not(self._DEL(sort)), *mapping)), Implies(Not(empty), self._DEL(sort)))
    self.scope.register_formulas(CodeSnippet(code=code, docstring=str(curr_tuple), docstring_first=True))
    dump = DumpTuple(name=curr_tuple.name, sort=sort, attributes=curr_tuple.attributes, parent_sorts=prev_tuples)
    self.scope.register_dump_tuple(dump.name, dump)
    return dump


def round_digits(func):
    """k of ROUND(e, k). (FRound.decimals returns the wrong operand.)"""
    return getattr(func[1], 'value', func[1])


def _rounded(value, digits):
    """ROUND(value, digits), half away from zero."""
    scale = constants.RealVal(str(Fraction(10) ** digits))
    x = (ToReal(value) if value.is_int() else value) * scale
    half = constants.RealVal('1/2')
    return If(x >= constants.RealVal('0'), ToReal(ToInt(x + half)), -ToReal(ToInt(half - x))) / scale


def _tuple_values(self, tuples, attributes, cmp_funcs):
    rows = _orig_tuple_values(self, tuples, attributes, cmp_funcs)
    if os.environ.get('FLIP_EXACT_ROUND'):
        for row in rows:
            for cell, attribute in zip(row[1:], attributes):
                func = getattr(attribute, 'uninterpreted_func', None)
                if isinstance(cell, list) and isinstance(func, FRound) and isinstance(cell[1], ArithRef):
                    digits = round_digits(func)
                    if float(digits) != int(digits):
                        raise NotSupportedError('ROUND with a non-integer number of digits')
                    cell[1] = _rounded(cell[1], int(digits))
    return rows


_orig_tuple_values = Verifier.tuple_values
_orig_projection = projection_table._projection
_orig_find_select_expressions = Encoder._find_select_expressions
_orig_replace_clause = Encoder._replace_clause
_orig_parse_expression = Encoder.parse_expression
_orig_alias_check = _join_utils.alias_check
_orig_tuple_eq = FExpressionTuple.__eq__
_orig_is_false = _methods[(_KEY, FIsFalsePredicate)]
_orig_eval_operation = encoder.eval_operation
_JOINS = [m for m in list(sys.modules.values())
          if getattr(m, '__name__', '').startswith('formulas.tables') and getattr(m, 'alias_check', None) is _orig_alias_check]


def _to_pystr(s):
    """Z3 receives symbol names as Latin-1 (an accented string literal) but returns them as UTF-8."""
    return None if s is None else s.decode('latin-1')


def apply():
    z3core._to_pystr = _to_pystr
    _methods[(_KEY, FInPredicate)] = _in
    _methods[(_KEY, FNotInPredicate)] = _not_in
    projection_table._projection = _projection
    Encoder._is_fake_projection = _is_fake_projection
    Encoder.parse_except_clause = _parse_except_clause
    Encoder._find_select_expressions = _find_select_expressions
    Encoder._replace_clause = _replace_clause
    Encoder.parse_expression = _parse_expression
    Encoder._linear_case_groupby = _linear_case_groupby
    _methods[(_KEY, FProjectionPityTuple)] = _pity_tuple
    _methods[(_KEY, FModPredicate)] = _mod
    _methods[(_KEY, FRoundValue)] = _round_value
    _methods[(_KEY, FNullIfPredicate)] = _nullif
    encoder.eval_operation = _eval_operation
    FExpressionTuple.__eq__ = _tuple_eq
    Visitor._table_to_value = _table_to_value
    for module in (constants, environment):
        module.DATE_LOWER_BOUND = constants.IntVal(str((datetime.datetime(1000, 1, 1) - constants.MIN_DATE).days + 1))
    _methods[(_KEY, FIsNotTruePredicate)] = _is_not_true
    _methods[(_KEY, FIsFalsePredicate)] = _is_false
    Verifier.tuple_values = _tuple_values
    for module in _JOINS:
        module.alias_check = _alias_check


assert any(k[0] == _KEY for k in _methods), 'VeriEQL visitor registry layout changed'
apply()
