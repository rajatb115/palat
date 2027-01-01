# SPDX-License-Identifier: MIT
"""Cost versus strength among strengthening answers (experiment E6).

``ImplicationChecker`` decides, within a bound, whether one set of atoms implies another
over a schema (every instance with at most N rows per relation that satisfies the premise
satisfies the conclusion). For row-local atoms (NN, CHECK) without inclusion atoms in the
premise one row per table suffices, so the bounded answer is exact; otherwise it is
bounded, like every other answer of the tool.

``pareto`` orders answers by (weight, strength): A is at least as weak as B when
Sigma + B implies A; ``weakest`` breaks ties between answers of equal weight by strength. ``weaken_constants`` moves CHECK thresholds as far as sufficiency
allows (supplement, Part I, Proposition "Constant weakening": sufficiency is monotone in the
threshold, so galloping plus binary search finds the weakest one).
"""
from __future__ import annotations

import contextlib
import io
import os

from z3 import unknown, unsat

from . import atoms as A
from ._verieql import DIALECT, And, Environment, Not, Z3_CONTEXT
from .checker import Solver, create_tables
from .encoding import ConstraintEncoder
from .rewrite import is_decimal
from .textorder import order_literals


class ImplicationChecker:
    def __init__(self, schema, atoms, bound=3, timeout_ms=None):
        with contextlib.redirect_stdout(io.StringIO()):
            self.env = env = Environment(generate_code=False, timer=False, show_counterexample=False,
                                         dialect=DIALECT.ALL)
            tables = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
            create_tables(env, tables, {(t, c) for t, cs in tables.items() for c, ty in cs.items() if is_decimal(ty)}, bound)
            base = {env.DELETED_FUNCTION(t.SORT).get_id()
                    for table in env.base_databases.values() for t in table.tuples}
            env.DBMS_facts[:] = [f for f in env.DBMS_facts  # allow absent rows (at most N)
                                 if not (f.decl().name() == 'not' and f.arg(0).get_id() in base)]
            enc = ConstraintEncoder(env)
            self.encoded = {a: enc.encode(a) for a in atoms}
        order_literals(env, dbms=os.environ.get('FLIP_DBMS'))
        self.solver = Solver(ctx=Z3_CONTEXT)
        self.timeout_ms = timeout_ms or 4294967295
        self.solver.set('timeout', self.timeout_ms)
        self.solver.add(*env.DBMS_facts)
        self.calls = 0

    def implies(self, premise, conclusion):
        """True / False within the bound, None on a solver timeout."""
        conclusion = [self.encoded[c] for c in conclusion]
        if not conclusion:
            return True
        res = None
        self.solver.push()
        try:
            for a in premise:
                self.solver.add(self.encoded[a])
            self.solver.add(Not(And(*conclusion)) if len(conclusion) > 1 else Not(conclusion[0]))
            res = self.solver.check()
        finally:
            self.solver.pop()
            if res == unknown:  # Z3 can answer wrongly after an interrupted check (FlipChecker._usable)
                new = Solver(ctx=Z3_CONTEXT)
                new.set('timeout', self.timeout_ms)
                new.add(*self.solver.given)
                self.solver = new
        self.calls += 1
        return None if res == unknown else res == unsat


def compare(imp, sigma, answers):
    """weaker[i][j]: Sigma + answers[j] implies answers[i] (i is at least as weak as j)."""
    n = len(answers)
    weaker = [[i == j for j in range(n)] for i in range(n)]
    for i in range(n):
        for j in range(n):
            if i != j:
                weaker[i][j] = imp.implies(list(sigma) + list(answers[j]), answers[i])
    return weaker


def pareto(weights, weaker):
    """Indices of answers no other answer dominates: j dominates i when w_j <= w_i, j is at
    least as weak as i, and j is strictly better in one of the two."""
    n = len(weights)

    def dominates(j, i):
        if not (weights[j] <= weights[i] and weaker[j][i] is True):
            return False
        return weights[j] < weights[i] or weaker[i][j] is not True

    return [i for i in range(n) if not any(dominates(j, i) for j in range(n) if j != i)]


def weakest(imp, sigma, answers, prefer=None):
    """Strength-aware tie-break among answers of equal weight: the index of an answer that
    no other answer is strictly weaker than (modulo Sigma, within the checker's bound).
    ``prefer`` (e.g. Algorithm 2's own answer) is kept when it qualifies; otherwise the
    qualifying answer strictly weaker than the most others, then the first. Returns
    (index, weaker matrix)."""
    n = len(answers)
    if n <= 1:
        return 0, [[True]] * n
    weaker = compare(imp, sigma, answers)
    strictly = lambda j, i: weaker[j][i] is True and weaker[i][j] is False  # noqa: E731
    ok = [i for i in range(n) if not any(strictly(j, i) for j in range(n) if j != i)]
    if prefer in ok:
        return prefer, weaker
    if not ok:  # only with unknown comparisons in a cycle; keep the preference
        return (prefer if prefer is not None else 0), weaker
    return max(ok, key=lambda i: (sum(strictly(i, j) for j in range(n)), -i)), weaker


def thresholds(answer):
    """CHECK atoms of the form col op integer with op in < <= > >=."""
    out = []
    for a in answer:
        if isinstance(a, A.Check) and isinstance(a.pred, A.Cmp) and a.pred.op in ('gt', 'gte', 'lt', 'lte') \
                and isinstance(a.pred.left, A.Col) and isinstance(a.pred.right, A.Const) \
                and isinstance(a.pred.right.value, int) and not isinstance(a.pred.right.value, bool):
            out.append(a)
    return out


def _with_constant(atom, k):
    return A.Check(atom.table, A.Cmp(atom.pred.op, atom.pred.left, A.Const(k)))


def weaken_constants(sufficient, answer, limit=1 << 20):
    """For each threshold atom of ``answer`` (in turn, keeping earlier moves), the weakest
    constant that keeps ``answer`` sufficient. ``sufficient(atoms)`` is the oracle.
    Returns (new answer, [(old atom, new atom, distance or None if past the limit)])."""
    answer = list(answer)
    moves = []
    for atom in thresholds(answer):
        k0 = atom.pred.right.value
        step = -1 if atom.pred.op in ('gt', 'gte') else 1  # direction that weakens
        rest = [a for a in answer if a != atom]

        def ok(d):
            return sufficient(rest + [_with_constant(atom, k0 + step * d)])

        good, d = 0, 1
        while d <= limit and ok(d):
            good, d = d, 2 * d
        if d > limit:
            new = _with_constant(atom, k0 + step * good)
            answer = rest + [new]
            moves.append((atom, new, None))
            continue
        bad = d
        while bad - good > 1:  # ok(good), not ok(bad)
            mid = (good + bad) // 2
            if ok(mid):
                good = mid
            else:
                bad = mid
        new = _with_constant(atom, k0 + step * good)
        answer = rest + [new]
        moves.append((atom, new, good))
    return answer, moves
