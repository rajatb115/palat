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
import time
from dataclasses import dataclass, field

from z3 import Bool, Solver, is_true, sat, unknown, unsat

from ._verieql import DIALECT, Environment, FOrderByTable, Implies, Not, Scope, Z3_CONTEXT
from .encoding import ConstraintEncoder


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
    invalid_models: int = 0  # fallback sat answers whose model violates the assertions (see _valid)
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
        """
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
            for table, cols in self.schema.items():
                self.env.create_database(attributes=cols, bound_size=bound, name=table)
            if not exact_size:
                self._allow_absent_rows()
            encoder = ConstraintEncoder(self.env)
            encoded = [encoder.encode(a) for a in self.atoms]  # may register literals
            hard = self._query_formula(sql1, sql2)
        self.timeout_ms = timeout_ms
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
        self.solver.add(*self.hard)
        self.stats.build_time = time.time() - t0

    # ------------------------------------------------------------ construction
    def _allow_absent_rows(self):
        base = {self.env.DELETED_FUNCTION(t.SORT).get_id()
                for table in self.env.base_databases.values() for t in table.tuples}
        kept = []
        for fact in self.env.DBMS_facts:
            if fact.decl().name() == 'not' and fact.arg(0).get_id() in base:
                continue
            kept.append(fact)
        self.env.DBMS_facts[:] = kept

    def _query_formula(self, sql1, sql2):
        """Mirror of Environment.analyze/compare without solving; returns H."""
        env = self.env
        from .rewrite import (_Bail, bare_columns, drop_single_row_order, nullsafe_eq, order_by_aliases,
                              order_by_expressions, reject_misencoded, rewrite_exists)
        try:
            asts = [env.parse_sql_query(nullsafe_eq(q)) for q in (sql1, sql2)]
        except Exception as e:  # noqa: BLE001
            raise UnsupportedPair(f'parse: {e}') from e
        for k, ast in enumerate(asts, start=1):
            reason = reject_misencoded(ast, self.schema)
            if reason:
                raise UnsupportedPair(f'encode query {k}: NotSupportedError: {reason}')
        self.exists_rewritten = 0
        asts = [drop_single_row_order(ast)[0] for ast in asts]
        try:
            asts = [order_by_aliases(ast)[0] for ast in asts]
            asts = [order_by_expressions(ast)[0] for ast in asts]
        except _Bail as e:
            raise UnsupportedPair(f'encode: NotSupportedError: {e}') from e
        # SQLite-only nondeterminism under the constraints given here (see rewrite.bare_columns)
        self.bare_column = next((r for r in (bare_columns(a, self.atoms, self.schema) for a in asts) if r), None)
        for k, ast in enumerate(asts):
            asts[k], done, _ = rewrite_exists(ast, self.schema)
            self.exists_rewritten += done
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
        return Not(equivalent)

    # ------------------------------------------------------------ oracle
    def separating(self, active) -> Witness | None:
        """A separating instance satisfying ``active`` (within the bound), or None."""
        active = list(active)
        t0 = time.time()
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

    def _check(self, solver, assumptions):
        """Check ``assumptions`` on the shared ``solver``. On a stall past
        ``fresh_retry_ms``, try a fresh solver with the same assertions for at most
        ``fresh_cap_ms``; if that also stalls, go back to the shared solver for the rest
        of ``timeout_ms`` (Z3 restarts the search, so a slow query loses its first
        ``fresh_retry_ms`` plus the fresh attempt).
        Returns (result, the solver that produced it)."""
        if not self.fresh_retry_ms:
            return solver.check(*assumptions), solver
        full = self.timeout_ms or 4294967295
        short = min(self.fresh_retry_ms, full)
        if short == full:
            return solver.check(*assumptions), solver
        t0 = time.time()
        solver.set('timeout', short)
        try:
            res = solver.check(*assumptions)
        finally:
            solver.set('timeout', full)
        if res != unknown:
            return res, solver
        self.stats.fresh_retries += 1
        fresh = Solver(ctx=Z3_CONTEXT)
        fresh.set('timeout', min(self.fresh_cap_ms, full))
        fresh.add(*solver.assertions())
        res = fresh.check(*assumptions)
        if res != unknown:
            self.stats.fresh_hits += 1
            return self._valid(res, fresh, solver, assumptions), fresh
        left = full - int((time.time() - t0) * 1000)
        if left <= 0:
            return res, fresh
        solver.set('timeout', left)
        try:
            res = solver.check(*assumptions)
        finally:
            solver.set('timeout', full)
        return self._valid(res, solver, solver, assumptions), solver

    def _valid(self, res, answered, shared, assumptions):
        """A sat answer from the fallback path, kept only if its model satisfies every assertion
        of ``shared`` and every assumption. Z3 4.12.1 can return sat with a model that violates
        the assertions after a check interrupted by a timeout and resumed (LeetCode 1364,
        research log R37); such an answer is turned into unknown, i.e. a timeout."""
        if res != sat:
            return res
        m = answered.model()
        if all(is_true(m.eval(f, model_completion=True)) for f in [*shared.assertions(), *assumptions]):
            return res
        self.stats.invalid_models += 1
        return unknown

    def equivalent(self, active) -> bool:
        return self.separating(active) is None

    def satisfied_atoms(self, model):
        """Atoms whose encoding holds in a model (used to grow kept sets cheaply)."""
        return [a for a in self.atoms
                if is_true(model.eval(self.encoded[a], model_completion=True))]

    def solve(self, active, extra=()):
        """Like ``separating`` but under additional hard formulas; returns the model."""
        t0 = time.time()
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
        """(Result-)admissibility within this checker's bound (Definition 4 of the note):
        an instance satisfying ``active`` in which every relation in ``tables`` (default:
        those the queries reference) is non-empty and, if ``result``, Q1 or Q2 returns a
        non-empty result. Returns a witness instance or None."""
        from z3 import Solver as _Solver
        from ._verieql import And as _And, Or as _Or
        from .convert import referenced_tables
        if not hasattr(self, '_adm_solver'):
            s = _Solver(ctx=Z3_CONTEXT)
            if self.timeout_ms:
                s.set('timeout', self.timeout_ms)
            s.add(*self._premise)
            s.add(*self.hard[1:])  # selector implications only, not the difference
            self._adm_solver = s
            self._adm_flags = {}
        names = sorted(tables if tables is not None else referenced_tables(self.schema, *self.sql))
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
        var = self.env.variables.get(v) if isinstance(v, int) else None
        if var is not None:
            s = str(var)
            if s.startswith('String_'):
                s = s[7:]
            s = s.split('__')[0]
            return self._literals.get(s.upper(), s)
        return f's{v}'

    @property
    def _literals(self):
        import re
        if not hasattr(self, '_literal_map'):
            self._literal_map = {}
            for q in self.sql:
                for lit in re.findall(r"'((?:[^']|'')*)'", q):
                    self._literal_map.setdefault(lit.upper(), lit)
        return self._literal_map
