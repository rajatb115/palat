# SPDX-License-Identifier: MIT
"""Bounded equivalence oracle with one selector literal per constraint atom.

    H = Sem_N(Q1) /\\ Sem_N(Q2) /\\ Diff        (VeriEQL's query encoding)
    for every atom c:  s_c -> Enc_N(c)          (our encoding, encoding.py)

``separating(active)`` asks whether some instance with at most N rows per relation
satisfies the atoms in ``active`` and separates the two queries; it solves under the
assumptions {s_c : c in active}, so one solver instance answers every subset query.
"""
from __future__ import annotations

import contextlib
import io
import itertools
import os
import time
from dataclasses import dataclass, field

import z3
from z3 import Bool, BoolVal, Function, Int, IntVal, RealSort, RealVal, ToReal, is_true, sat, unknown, unsat

from ._verieql import DIALECT, And, Environment, FOrderByTable, Implies, Not, Or, Scope, Z3_CONTEXT, vq_utils
from .atoms import atom_columns
from .encoding import ConstraintEncoder
from .textorder import order_literals


def _real_function(env, attribute):
    function = Function(f'{attribute}__Real', env.TupleSort, RealSort(ctx=Z3_CONTEXT))
    env.register_function(vq_utils.__pos_hash__(attribute), function)
    attribute.VALUE = function
    return function


def create_tables(env, schema, numeric, bound):
    """Symbolic tables with ``bound`` rows each; the columns in ``numeric`` {(table, column)}
    hold reals, all others integers."""
    declare_function, declare_value = env._declare_function, env._declare_value
    for table, cols in schema.items():
        if any((table, c) in numeric for c in cols):
            sorts = itertools.cycle(RealSort(ctx=Z3_CONTEXT) if (table, c) in numeric else None for c in cols)
            env._declare_function = lambda a, input_sorts=None, table=table: \
                _real_function(env, a) if (table, a.name) in numeric else declare_function(a, input_sorts)
            # create_database declares one value per column, row by row
            env._declare_value = lambda a, sort=None, register=False, sorts=sorts: declare_value(
                a, next(sorts) if sort is None and isinstance(a, str) else sort, register)
        env.create_database(attributes=cols, bound_size=bound, name=table)
        env._declare_function, env._declare_value = declare_function, declare_value


class Solver(z3.Solver):
    """A Z3 solver that remembers the formulas it was given (``given``). After a check, ``assertions()`` can return
    Z3's internal version of them, with auxiliary constants (k!0, ...) that no model contains (LeetCode 1084,
    line 8176), so a copy of a solver and the test of a model must use the original formulas."""

    def __init__(self, *args, **kwargs):
        self.given, self.levels = [], []
        super().__init__(*args, **kwargs)

    def add(self, *formulas):
        super().add(*formulas)
        self.given.extend(formulas)

    def push(self):
        super().push()
        self.levels.append(len(self.given))

    def pop(self):
        super().pop()
        del self.given[self.levels.pop():]


# 1: for two aggregates without GROUP BY, result-admissibility asks for a row that reaches one of them (supplement, Part IV,
# "Vacuous answers for aggregates"); 0: Definition 2.3 as it is
STRICT_ADMISSIBILITY = os.environ.get('FLIP_STRICT_ADM', '0') != '0'


class UnsupportedPair(Exception):
    """VeriEQL cannot encode the pair (parser or feature not supported)."""


@dataclass
class Witness:
    """A separating instance: {table: [row dict]}, NULL is None."""
    instance: dict
    bound: int

    def pretty(self):
        lines = []
        for table, rows in self.instance.items():
            body = ', '.join('(' + ', '.join('NULL' if v is None else repr(v) for v in r.values()) + ')'
                             for r in rows) or '(empty)'
            lines.append(f'{table} = {body}')
        return '; '.join(lines)


@dataclass
class Stats:
    calls: int = 0
    solve_time: float = 0.0
    build_time: float = 0.0
    fresh_retries: int = 0
    fresh_hits: int = 0
    interrupted: int = 0  # checks that ran into a time limit (see _usable)
    invalid_models: int = 0  # sat answers whose model violates the assertions
    log: list = field(default_factory=list)


class FlipChecker:
    def __init__(self, schema: dict, sql1: str, sql2: str, atoms, bound: int,
                 dialect=DIALECT.ALL, exact_size: bool = False, timeout_ms: int | None = None,
                 fresh_retry_ms: int | None = None, fresh_cap_ms: int | None = None):
        """schema: {table: {column: type}}; atoms: iterable of flipsql.atoms atoms.

        exact_size=True reproduces VeriEQL's convention (every relation has exactly
        ``bound`` rows); the default allows absent rows (at most ``bound`` rows).
        fresh_retry_ms: if set, a subset query that takes longer than this on the shared
        incremental solver is tried on a fresh solver for at most as long, then resumed on
        the shared one (Z3 can stall on a query after earlier assumption-based calls that a
        fresh solver answers at once; other slow queries are just slow, see _check).
        fresh_cap_ms: the fresh solver's time limit (default: fresh_retry_ms).
        FLIP_FRESH_RETRY (seconds) gives fresh_retry_ms a default, for the scripts without the option.
        The environment variable FLIP_DBMS (mysql, postgres, sqlite; runner.set_dialect) names
        the target DBMS: queries that mean something else there are rejected (integer division,
        the order of NULL). Without it, MySQL's meaning is assumed.
        """
        self._options = dict(dialect=dialect, exact_size=exact_size, timeout_ms=timeout_ms, fresh_retry_ms=fresh_retry_ms, fresh_cap_ms=fresh_cap_ms)
        t0 = time.time()
        self.schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
        self.sql = (sql1, sql2)
        self.atoms = list(atoms)
        self.bound = bound
        self.stats = Stats()
        self._quiet = contextlib.redirect_stdout(io.StringIO())
        with self._quiet:
            self.env = Environment(generate_code=False, timer=False, show_counterexample=False,
                                   dialect=dialect)
            self._create_tables(sql1, sql2, bound)
            if not exact_size:
                self._allow_absent_rows()
            encoder = ConstraintEncoder(self.env)
            encoded = [encoder.encode(a) for a in self.atoms]  # may register literals
            hard = self._query_formula(sql1, sql2)
        self.timeout_ms = timeout_ms
        if fresh_retry_ms is None and os.environ.get('FLIP_FRESH_RETRY'):
            fresh_retry_ms = 1000 * int(os.environ['FLIP_FRESH_RETRY'])
        self.fresh_retry_ms = fresh_retry_ms
        self.fresh_cap_ms = fresh_cap_ms or fresh_retry_ms
        self.solver = Solver(ctx=Z3_CONTEXT)
        if timeout_ms:
            self.solver.set('timeout', timeout_ms)
        self.hard = [hard]
        self.selector = {}
        self.encoded = {}
        for i, (atom, formula) in enumerate(zip(self.atoms, encoded)):
            s = Bool(f'sel_{i}', ctx=Z3_CONTEXT)
            self.selector[atom] = s
            self.encoded[atom] = formula
            self.hard.append(Implies(s, formula))
        if os.environ.get('FLIP_DYADIC'):
            self.hard = self.hard + self._dyadic()
        self.solver.add(*self.hard)
        self.stats.build_time = time.time() - t0

    # ------------------------------------------------------------ construction
    def _create_tables(self, sql1, sql2, bound):
        """Create the symbolic tables. VeriEQL's columns are functions from tuples to
        integers, so a row with a non-integer value (0.5 AS R, AVG(X) AS A, a price of 0.5)
        makes the premise contradictory and is never considered (bug X14). Non-integer base
        columns get real values, and if a query can compute a non-integer, so do all
        computed and renamed columns; other pairs keep the integer encoding."""
        from .rewrite import fractional, is_decimal, limited_cast, nullsafe_eq, numeric_columns
        env = self.env
        try:
            asts = [env.parse_sql_query(nullsafe_eq(q)) for q in (sql1, sql2)]
        except Exception:  # noqa: BLE001  (reported by _query_formula)
            asts = []
        numeric = numeric_columns(asts, self.schema)
        self.real_columns = bool(numeric) or any(fractional(a) or limited_cast(a, os.environ.get('FLIP_DBMS')) for a in asts)
        # a constraint can force a non-integer into a column the queries do not read (0 < P < 1)
        numeric |= {(t, c) for a in self.atoms for t, c in atom_columns(a) if is_decimal(self.schema.get(t, {}).get(c))}
        create_tables(env, self.schema, numeric, bound)
        if self.real_columns:
            env._declare_function = lambda a, input_sorts=None: _real_function(env, a)

    def _allow_absent_rows(self):
        base = {self.env.DELETED_FUNCTION(t.SORT).get_id()
                for table in self.env.base_databases.values() for t in table.tuples}
        kept = []
        for fact in self.env.DBMS_facts:
            if fact.decl().name() == 'not' and fact.arg(0).get_id() in base:
                continue
            kept.append(fact)
        self.env.DBMS_facts[:] = kept

    def _dyadic(self):
        """Restrict decimal columns to values that a double holds exactly (multiples of 1/1024).
        Only for finding another witness (FLIP_DYADIC, set by run_relax_benchmark.py when the DBMS
        refutes one because of floating-point rounding); "no witness" means nothing then."""
        out = []
        for table in self.env.base_databases.values():
            for t in table.tuples:
                for a in table.attributes:
                    v = a.VALUE(t.SORT)
                    if v.is_real():
                        n = Int(f'dyadic_{a}_{t.SORT}', ctx=Z3_CONTEXT)
                        out += [v * RealVal('1024', ctx=Z3_CONTEXT) == ToReal(n), n <= IntVal(str(2 ** 45), ctx=Z3_CONTEXT), n >= IntVal(str(-2 ** 45), ctx=Z3_CONTEXT)]
        return out

    def _query_formula(self, sql1, sql2):
        """Mirror of Environment.analyze/compare without solving; returns H."""
        env = self.env
        from .rewrite import (_Bail, bare_columns, clashing_texts, drop_single_row_order, intersect_after_union,
                              limit_after_distinct, limit_with_offset, nullsafe_eq, order_by_aliases, order_by_expressions,
                              reject_dialect, reject_misencoded, rewrite_exists, round_outside, rounded_distinct, rounding_inside)
        dbms = os.environ.get('FLIP_DBMS')
        try:
            asts = [env.parse_sql_query(nullsafe_eq(q)) for q in (sql1, sql2)]
        except Exception as e:  # noqa: BLE001
            raise UnsupportedPair(f'parse: {e}') from e
        if dbms != 'sqlite' and any(intersect_after_union(q) for q in (sql1, sql2)):
            raise UnsupportedPair('INTERSECT after UNION or EXCEPT without parentheses')
        clash = clashing_texts(self._constants(), dbms)
        if clash:
            raise UnsupportedPair(f'the texts {clash[0]!r} and {clash[1]!r} differ only in case or accents')
        asts = [limit_with_offset(ast)[0] for ast in asts]
        for k, ast in enumerate(asts, start=1):
            reason = reject_misencoded(ast, self.schema) or reject_dialect(ast, self.schema, dbms)
            if reason:
                raise UnsupportedPair(f'encode query {k}: NotSupportedError: {reason}')
        self.exists_rewritten = 0
        asts = [drop_single_row_order(ast)[0] for ast in asts]
        try:
            asts = [limit_after_distinct(ast)[0] for ast in asts]
            asts = [order_by_aliases(ast)[0] for ast in asts]
            asts = [order_by_expressions(ast)[0] for ast in asts]
        except _Bail as e:
            raise UnsupportedPair(f'encode: NotSupportedError: {e}') from e
        # SQLite-only nondeterminism under the constraints given here (see rewrite.bare_columns)
        self.bare_column = next((r for r in (bare_columns(a, self.atoms, self.schema) for a in asts) if r), None)
        for k, ast in enumerate(asts):
            asts[k], done, _ = rewrite_exists(ast, self.schema)
            self.exists_rewritten += done
        asts = [round_outside(ast, self.schema) for ast in asts]
        distinct = [rounded_distinct(ast) for ast in asts]
        env.exact_rounding = any(map(rounding_inside, asts)) or (any(distinct) and 'FLIP_EXACT_ROUND' in os.environ)
        tables, formulas = [], []
        for idx, ast in enumerate(asts, start=1):
            try:
                with Scope(env, f'SCOPE{idx}') as scope:
                    ctx = scope.analyze(ast)
                    table, result = scope.visit(ctx)
                    if scope.orderby_constraints is not None:
                        last = env.databases[list(env.databases)[-1]]
                        last2 = env.databases[list(env.databases)[-2]]
                        if isinstance(last, FOrderByTable):
                            env.orderby_constraints.append(scope.orderby_constraints)
                        elif isinstance(last2, FOrderByTable):
                            env.orderby_constraints.append(scope.orderby_constraints)
                        else:
                            env.orderby_constraints.append(None)
                    else:
                        env.orderby_constraints.append(None)
            except Exception as e:  # noqa: BLE001
                raise UnsupportedPair(f'encode query {idx}: {type(e).__name__}: {e}') from e
            tables.append(table)
            formulas.append(result)
        lhs = list(tables[0].values())[0]
        rhs = list(tables[1].values())[0]
        if lhs.name != 'DELETED_TUPLE' and rhs.name != 'DELETED_TUPLE' and \
                len(lhs.attributes) != len(rhs.attributes):
            raise UnsupportedPair('different number of output columns')
        self._texts = order_literals(env, self._literals, dbms)
        try:
            equivalent = env.verifier.run(
                *tables, *formulas, lhs.attributes, rhs.attributes,
                orderby_constraints=env.orderby_constraints,
                bound_constraints=env.bound_constraints,
            )
        except Exception as e:  # noqa: BLE001
            raise UnsupportedPair(f'verifier: {type(e).__name__}: {e}') from e
        self.list_semantics = all(c is not None for c in env.orderby_constraints[:2])
        # pieces for admissibility checks: the query semantics without the difference
        premise = list(env.DBMS_facts)
        for fs in formulas:
            premise.extend(snippet.code for snippet in fs)
        if env.bound_constraints:
            premise.extend(env.bound_constraints)
        self._premise = premise
        self._result_tuples = [list(tables[0].values()), list(tables[1].values())]
        difference = Not(equivalent)
        if distinct[0] != distinct[1] and not env.exact_rounding:
            # the verifier's formula contains the premise, so the other case must repeat it
            difference = And(*premise, Or(difference, self._rounded_together(self._result_tuples[distinct.index(True)])))
        return difference

    def _rounded_together(self, tuples):
        """Two rows of SELECT DISTINCT that differ only in rounded columns, so they may be one row in SQL."""
        from formulas.expressions.uniter_functions.round import FRound
        gone, pairs = self.env.DELETED_FUNCTION, []
        for s, t in itertools.combinations(tuples, 2):
            same = [Not(gone(s.SORT)), Not(gone(t.SORT))]
            for a, b in zip(s.attributes, t.attributes):
                if not isinstance(getattr(a, 'uninterpreted_func', None), FRound):
                    x, y = a.NULL(s.SORT), b.NULL(t.SORT)
                    same.append(Or(And(x, y), And(Not(x), Not(y), a.VALUE(s.SORT) == b.VALUE(t.SORT))))
            pairs.append(And(*same))
        return Or(*pairs) if pairs else BoolVal(False, ctx=Z3_CONTEXT)

    # ------------------------------------------------------------ oracle
    def separating(self, active) -> Witness | None:
        """A separating instance satisfying ``active`` (within the bound), or None."""
        active = list(active)
        t0 = time.time()
        self.solver = self._usable(self.solver)
        res, solver = self._check(self.solver, [self.selector[a] for a in active])
        dt = time.time() - t0
        self.stats.calls += 1
        self.stats.solve_time += dt
        self.stats.log.append(([str(a) for a in active], str(res), round(dt, 3)))
        if res == unsat:
            return None
        if res == unknown:
            raise TimeoutError(f'solver returned unknown: {solver.reason_unknown()}')
        assert res == sat
        return Witness(self._decode(solver.model()), self.bound)

    def _usable(self, solver):
        """``solver``, or a new one with the same assertions if a check on it ran into the time limit. After
        such an interruption Z3 4.12.1 can answer sat with a model that violates the assertions (LeetCode
        1364; tests/test_edge_constraints.py), so no solver is asked again."""
        if not getattr(solver, 'interrupted', False):
            return solver
        new = Solver(ctx=Z3_CONTEXT)
        if self.timeout_ms:
            new.set('timeout', self.timeout_ms)
        new.add(*solver.given)
        return new

    def _ask(self, solver, assumptions, limit=None):
        """One check, with a time limit of its own (ms) if given."""
        if limit is not None:
            solver.set('timeout', limit)
        res = solver.check(*assumptions)
        if limit is not None:
            solver.set('timeout', self.timeout_ms or 4294967295)
        if res == unknown:
            solver.interrupted = True
        elif res == sat and self.stats.interrupted and not self._model_is_valid(solver, assumptions):
            self.stats.invalid_models += 1  # not expected with clean solvers
            return unknown
        self.stats.interrupted += res == unknown
        return res

    def _check(self, solver, assumptions):
        """Check ``assumptions`` on the shared ``solver``. On a stall past ``fresh_retry_ms``, try a new
        solver with the same assertions for at most ``fresh_cap_ms``; if that also stalls, another one for
        the rest of ``timeout_ms`` (a slow query loses its first ``fresh_retry_ms`` plus the second attempt).
        Returns (result, the solver that produced it)."""
        full = self.timeout_ms or 4294967295
        if not self.fresh_retry_ms or self.fresh_retry_ms >= full:
            return self._ask(solver, assumptions), solver
        t0 = time.time()
        res = self._ask(solver, assumptions, self.fresh_retry_ms)
        if res != unknown:
            return res, solver
        self.stats.fresh_retries += 1
        fresh = self._usable(solver)
        res = self._ask(fresh, assumptions, min(self.fresh_cap_ms, full))
        if res != unknown:
            self.stats.fresh_hits += 1
            return res, fresh
        left = full - int((time.time() - t0) * 1000)
        if left <= 0:
            return res, fresh
        last = self._usable(solver)
        return self._ask(last, assumptions, left), last

    @staticmethod
    def _model_is_valid(solver, assumptions):
        m = solver.model()
        return all(is_true(m.eval(f, model_completion=True)) for f in [*solver.given, *assumptions])

    def equivalent(self, active) -> bool:
        return self.separating(active) is None

    def satisfied_atoms(self, model):
        """Atoms whose encoding holds in a model (used to grow kept sets cheaply)."""
        return [a for a in self.atoms
                if is_true(model.eval(self.encoded[a], model_completion=True))]

    def solve(self, active, extra=()):
        """Like ``separating`` but under additional hard formulas; returns the model."""
        t0 = time.time()
        self.solver = self._usable(self.solver)
        self.solver.push()
        try:
            for f in extra:
                self.solver.add(f)
            res, solver = self._check(self.solver, [self.selector[a] for a in active])
            model = solver.model() if res == sat else None
        finally:
            self.solver.pop()
        self.stats.calls += 1
        self.stats.solve_time += time.time() - t0
        if res == unknown:
            raise TimeoutError('solver returned unknown')
        return model

    def admissible(self, active, result=True, tables=None):
        """(Result-)admissibility within this checker's bound (Definition 2.3 of the paper):
        an instance satisfying ``active`` in which every relation in ``tables`` (default:
        those the queries reference) is non-empty and, if ``result``, Q1 or Q2 returns a
        non-empty result. Returns a witness instance or None. With STRICT_ADMISSIBILITY, two
        aggregates without GROUP BY must also have a row that reaches one of them."""
        from ._verieql import And as _And, Or as _Or
        from .convert import referenced_tables
        if result and STRICT_ADMISSIBILITY:
            # both queries are aggregates without GROUP BY: their results are never empty, so ask for a row that reaches one of them
            from .aggregate_input import input_query
            if not hasattr(self, '_input_checker'):
                inputs = [input_query(q) for q in self.sql]
                self._input_checker = None if None in inputs else FlipChecker(
                    self.schema, *inputs, self.atoms, bound=self.bound, **self._options)
            if self._input_checker is not None:
                names = sorted(tables if tables is not None else referenced_tables(self.schema, *self.sql))
                calls, t0 = self._input_checker.stats.calls, time.time()
                try:
                    return self._input_checker.admissible(active, True, names)
                finally:
                    self.stats.calls += self._input_checker.stats.calls - calls
                    self.stats.solve_time += time.time() - t0
        if not hasattr(self, '_adm_solver'):
            s = Solver(ctx=Z3_CONTEXT)
            if self.timeout_ms:
                s.set('timeout', self.timeout_ms)
            s.add(*self._premise)
            s.add(*self.hard[1:])  # selector implications only, not the difference
            self._adm_solver = s
            self._adm_flags = {}
        names = sorted(tables if tables is not None else referenced_tables(self.schema, *self.sql))
        self._adm_solver = self._usable(self._adm_solver)
        key = (tuple(names), result)
        if key not in self._adm_flags:  # one guarded formula per variant, enabled by a flag
            flag = Bool(f'adm_{len(self._adm_flags)}', ctx=Z3_CONTEXT)
            nonempty = [_Or(*[Not(self.env.DELETED_FUNCTION(t.SORT))
                              for t in self.env.base_databases[n].tuples]) for n in names]
            if result:
                nonempty.append(_Or(*[Not(self.env.DELETED_FUNCTION(t.SORT))
                                      for ts in self._result_tuples for t in ts]))
            self._adm_solver.add(Implies(flag, _And(*nonempty) if len(nonempty) > 1 else nonempty[0]))
            self._adm_flags[key] = flag
        t0 = time.time()
        res, solver = self._check(self._adm_solver, [self._adm_flags[key]] + [self.selector[a] for a in active])
        self.stats.calls += 1
        self.stats.solve_time += time.time() - t0
        if res == unknown:
            raise TimeoutError('admissibility check returned unknown')
        return self._decode(solver.model()) if res == sat else None

    def decode(self, model) -> Witness:
        return Witness(self._decode(model), self.bound)

    def max_kept(self, atoms, weights=None, extra=()):
        """Partial MaxSMT: a separating instance keeping a maximum-weight subset of
        ``atoms``; returns (model, kept) or (None, None) if H itself is unsatisfiable."""
        from z3 import Optimize
        opt = Optimize(ctx=Z3_CONTEXT)
        if self.timeout_ms:
            opt.set('timeout', self.timeout_ms)
        opt.add(*self.hard)
        for f in extra:
            opt.add(f)
        for a in atoms:
            opt.add_soft(self.selector[a], (weights or {}).get(a, 1))
        t0 = time.time()
        res = opt.check()
        self.stats.calls += 1
        self.stats.solve_time += time.time() - t0
        if res == unsat:
            return None, None
        if res == unknown:
            raise TimeoutError('optimizer returned unknown')
        model = opt.model()
        kept = [a for a in atoms if is_true(model.eval(self.selector[a], model_completion=True))]
        return model, kept

    def _decode(self, model):
        inst = {}
        for name, table in self.env.base_databases.items():
            rows = []
            for t in table.tuples:
                if is_true(model.eval(self.env.DELETED_FUNCTION(t.SORT), model_completion=True)):
                    continue
                row = {}
                for attr in table.attributes:
                    if is_true(model.eval(attr.NULL(t.SORT), model_completion=True)):
                        row[attr.name] = None
                        continue
                    v = model.eval(attr.VALUE(t.SORT), model_completion=True)
                    v = v.as_long() if v.is_int() else float(v.as_fraction())
                    if str(self.schema[name].get(attr.name, 'INT')).upper().startswith(('VARCHAR', 'TEXT', 'CHAR', 'ENUM')):
                        v = self._string_value(v)
                    row[attr.name] = v
                rows.append(row)
            inst[name] = rows
        return inst

    def _string_value(self, v):
        """VeriEQL encodes strings as integers; recover literal names where known.

        VeriEQL upper-cases string literals ('foo' and 'FOO' are the same symbol), so the
        spelling is taken from the queries when a literal matches case-insensitively."""
        return self._texts.get(v, f's{v}')

    def _constants(self):
        """The text constants of the queries (without column names in quotes) and of the constraints."""
        import re
        texts = [re.sub(r"\bAS\s+'[^']*'", ' ', q, flags=re.I) for q in self.sql] + [str(a) for a in self.atoms]
        return {t.replace("''", "'") for text in texts for t in re.findall(r"'((?:[^']|'')*)'", text)}

    @property
    def _literals(self):
        import re
        if not hasattr(self, '_literal_map'):
            self._literal_map = {}
            for q in self.sql:
                for lit in re.findall(r"'((?:[^']|'')*)'", q):
                    self._literal_map.setdefault(lit.upper(), lit)
        return self._literal_map
