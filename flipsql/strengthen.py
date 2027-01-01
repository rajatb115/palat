# SPDX-License-Identifier: MIT
"""Strengthening (Neq -> Eq): Algorithm 2 of the paper (Strengthen) and Algorithm 3 of the
supplement (EnumStrengthen), i.e. example-driven precondition inference with implicit hitting sets.

Every separating instance D must be excluded by a sufficient set; its kill set is
K_D = {c in pool : D violates c}, computed with the Python evaluator of the atoms
(independent of the SMT encoding). A minimum-weight hitting set of the kill sets that
contains no blocked (inadmissible) set is the next candidate.

Oracles (Section 4.2 of the paper):
  BoundedCheck   FlipChecker.separating at bound N (checkers are cached per bound)
  admissibility  FlipChecker.admissible at the separate bound M
  UnboundedProve run after the loop, on the answer at n_max (prover.py, scripts/run_prover.py),
                 so strengthen() returns 'Bounded' and a proof turns it into 'Confirmed'. This
                 can change the label but not the weight: a set proved at a smaller bound
                 already has the minimum weight.

With a DBMS given to the oracles (``_Oracles(..., dbms=...)``), every separating instance
that yields a kill set is first executed on that DBMS (validate.validate, with Sigma + Delta
declared). A confirmed instance is used as usual. A refuted or violating one is spurious
(the encoding disagrees with the DBMS) and stops the pair with WitnessRefuted. A
nondeterministic (tie-dependent) or inconclusive one is still used, which only excludes
more candidates, and is counted in ``_Oracles.validation`` so that answers resting on such
instances can be identified.
"""
from __future__ import annotations

import collections
from dataclasses import dataclass, field

from z3 import Bool, IntVal, Optimize, is_true, sat, unknown

from . import atoms as A
from .checker import FlipChecker
from ._verieql import Z3_CONTEXT, Implies as ZImplies, Not as ZNot, Or as ZOr, vq_constants


class EncodingMismatch(Exception):
    """The SMT model and the Python evaluator disagree on an atom."""


class WitnessRefuted(Exception):
    """A separating instance of the encoding is refuted or violating on the DBMS."""

    def __init__(self, status, instance, active):
        super().__init__(f'separating instance {status} on the DBMS')
        self.status, self.instance, self.active = status, instance, [str(a) for a in active]


@dataclass
class StrengthenResult:
    status: str  # 'Bounded' | 'Infeasible' | 'already_eq' ('Confirmed' comes from run_prover.py)
    delta: list
    bound: int
    iterations: int
    kill_sets: int
    blocked: int
    calls: int
    witnesses: list = field(default_factory=list)  # separating instances seen

    def summary(self):
        d = '{' + ', '.join(map(str, self.delta)) + '}'
        return (f'{self.status} at N={self.bound}: add {d}  [{self.iterations} iterations, '
                f'{self.kill_sets} kill sets, {self.blocked} blocked, {self.calls} solver calls]')


class _Oracles:
    def __init__(self, schema, sql1, sql2, sigma, pool, M, timeout_ms=None, dbms=None, **kw):
        self.args = (schema, sql1, sql2, list(sigma) + list(pool))
        self.kw = dict(timeout_ms=timeout_ms, **kw)
        self.by_bound = {}
        self.adm = FlipChecker(*self.args, bound=M, **self.kw)
        self.dbms = dbms
        self.validation = collections.Counter()  # status -> number of validated instances

    def validated(self, n, w, active):
        """Execute the separating instance w (from checker(n)) on the DBMS; see the module
        docstring. Returns w, or raises WitnessRefuted."""
        if self.dbms is None or w is None:
            return w
        from .validate import validate
        ch = self.checker(n)
        try:
            st = validate(ch.schema, w.instance, *self.args[1:3], list(active), ordered=ch.list_semantics,
                          dbms=self.dbms).status
        except Exception:  # noqa: BLE001  (a DBMS that cannot load the instance: not evidence either way)
            st = 'validation_error'
        self.validation[st] += 1
        if st in ('refuted', 'violates'):
            raise WitnessRefuted(st, w.instance, active)
        return w

    def checker(self, n):
        if n not in self.by_bound:
            self.by_bound[n] = FlipChecker(*self.args, bound=n, **self.kw)
        return self.by_bound[n]

    @property
    def calls(self):
        return self.adm.stats.calls + sum(c.stats.calls for c in self.by_bound.values())


def _hitting_set(pool, weights, kills, blocked, sigma, realizable):
    """Minimum-weight subset of pool hitting every kill set, containing no blocked set."""
    x = {c: Bool(f'x_{i}', ctx=Z3_CONTEXT) for i, c in enumerate(pool)}
    opt = Optimize(ctx=Z3_CONTEXT)
    one = lambda f: f[0] if len(f) == 1 else ZOr(*f)  # noqa: E731
    for k in kills:
        opt.add(one([x[c] for c in k]))
    for b in blocked:
        opt.add(one([ZNot(x[c]) for c in b]))
    if realizable:
        for c in pool:
            if isinstance(c, A.Inclusion) and not any(
                    A.is_uniqueness_on(u, c.ref_table, c.ref_columns) for u in sigma):
                us = [x[u] for u in pool if A.is_uniqueness_on(u, c.ref_table, c.ref_columns)]
                opt.add(ZImplies(x[c], one(us)) if us else ZNot(x[c]))
    if pool:
        zero = IntVal('0', ctx=Z3_CONTEXT)
        terms = [vq_constants.If(x[c], IntVal(str(weights.get(c, 1)), ctx=Z3_CONTEXT), zero) for c in pool]
        opt.minimize(vq_constants.Sum(*terms) if len(terms) > 1 else terms[0])
    res = opt.check()
    if res == unknown:  # not evidence that no hitting set exists
        raise TimeoutError('hitting-set optimizer returned unknown')
    if res != sat:
        return None
    m = opt.model()
    return [c for c in pool if is_true(m.eval(x[c], model_completion=True))]


def _kill_set(witness, pool, delta, sigma):
    kd = frozenset(c for c in pool if not c.holds(witness.instance))
    if kd & set(delta) or any(not s.holds(witness.instance) for s in sigma):
        raise EncodingMismatch(f'witness {witness.pretty()} violates an enforced atom: '
                               f'{[str(c) for c in kd & set(delta)]}')
    return kd


ABLATIONS = ('no_kill_sets', 'no_doubling', 'no_admissibility', 'greedy_hs', 'no_incremental')


def _greedy_hitting_set(pool, weights, kills, blocked):
    """Ablation 'greedy_hs': repeatedly add the atom hitting most unhit kill sets per unit
    weight, avoiding blocked sets; not minimum in general."""
    chosen, unhit = [], list(kills)
    while unhit:
        best = None
        for c in pool:
            if c in chosen or any(b <= set(chosen) | {c} for b in blocked):
                continue
            gain = sum(c in k for k in unhit) / weights.get(c, 1)
            if gain > 0 and (best is None or gain > best[0]):
                best = (gain, c)
        if best is None:
            return None
        chosen.append(best[1])
        unhit = [k for k in unhit if best[1] not in k]
    if any(b <= set(chosen) for b in blocked):
        return None
    return chosen


def strengthen(schema, sql1, sql2, sigma, pool, weights=None, n0=1, n_max=3, M=3,
               realizable=False, timeout_ms=None, oracles=None, ablate=()) -> StrengthenResult:
    """Algorithm 2: a minimum-weight admissible sufficient set at bound n_max.

    ``ablate`` (experiment E3) switches off design choices: no_kill_sets (a witness only
    excludes the candidate and its subsets, i.e. the kill set is pool - Delta),
    no_doubling (start at n_max), no_admissibility (no admissibility check),
    greedy_hs (greedy instead of minimum-weight hitting sets), no_incremental (a fresh
    checker for every call)."""
    ablate = set(ablate)
    assert ablate <= set(ABLATIONS), ablate
    sigma, pool, weights = list(sigma), list(pool), dict(weights or {})
    orc = oracles or _Oracles(schema, sql1, sql2, sigma, pool, M, timeout_ms)
    fresh_calls = [0]

    def check(n, active):
        if 'no_incremental' not in ablate:
            return orc.checker(n).separating(active)
        ch = FlipChecker(*orc.args, bound=n, **orc.kw)
        w = ch.separating(active)
        fresh_calls[0] += ch.stats.calls
        return w

    calls = lambda: orc.calls + fresh_calls[0]  # noqa: E731
    if check(n_max, sigma) is None:
        return StrengthenResult('already_eq', [], n_max, 0, 0, 0, calls())
    kills, blocked, seen = [], [], []
    n, it = (n_max if 'no_doubling' in ablate else n0), 0
    while True:
        it += 1
        if 'greedy_hs' in ablate:
            delta = _greedy_hitting_set(pool, weights, kills, blocked)
        else:
            delta = _hitting_set(pool, weights, kills, blocked, sigma, realizable)
        if delta is None:
            return StrengthenResult('Infeasible', [], n, it, len(kills), len(blocked), calls(), seen)
        if 'no_admissibility' not in ablate and orc.adm.admissible(sigma + delta) is None:
            blocked.append(frozenset(delta))
            continue
        w = orc.validated(n, check(n, sigma + delta), sigma + delta)
        if w is not None:
            seen.append(w)
            kd = _kill_set(w, pool, delta, sigma)
            if not kd:  # D satisfies Sigma and the whole pool
                return StrengthenResult('Infeasible', [], n, it, len(kills), len(blocked), calls(), seen)
            if 'no_kill_sets' in ablate:
                kd = frozenset(c for c in pool if c not in delta)
                if not kd:
                    return StrengthenResult('Infeasible', [], n, it, len(kills), len(blocked), calls(), seen)
            kills.append(kd)
        elif n >= n_max:
            return StrengthenResult('Bounded', delta, n, it, len(kills), len(blocked), calls(), seen)
        else:
            n = min(2 * n, n_max)


def enumerate_strengthenings(schema, sql1, sql2, sigma, pool, weights=None, N=3, M=3,
                             realizable=False, timeout_ms=None, limit=None, oracles=None, max_weight=None):
    """Algorithm 3 of the supplement (EnumStrengthen): all subset-minimal admissible
    sufficient sets at bound N, in non-decreasing weight order (only those of weight at
    most ``max_weight``, if given). Answers and inadmissible sets are kept in separate
    families (``found``, ``blocked``). Returns (answers, info)."""
    sigma, pool, weights = list(sigma), list(pool), dict(weights or {})
    orc = oracles or _Oracles(schema, sql1, sql2, sigma, pool, M, timeout_ms)
    ch = orc.checker(N)
    kills, blocked, found = [], [], []
    stop = 'complete'
    while limit is None or len(found) < limit:
        delta = _hitting_set(pool, weights, kills, blocked + found, sigma, realizable)
        if delta is None:
            break
        if max_weight is not None and sum(weights.get(c, 1) for c in delta) > max_weight:
            stop = 'max_weight'
            break
        if orc.adm.admissible(sigma + delta) is None:
            blocked.append(frozenset(delta))
            continue
        w = orc.validated(N, ch.separating(sigma + delta), sigma + delta)
        if w is None:
            found.append(frozenset(delta))
            continue
        kd = _kill_set(w, pool, delta, sigma)
        if not kd:
            stop = 'pool_insufficient'
            break
        kills.append(kd)
    else:
        stop = 'limit'
    return found, {'stop': stop, 'kill_sets': len(kills), 'blocked': len(blocked), 'calls': orc.calls,
                   'validation': dict(orc.validation)}


def sufficiency_oracle(schema, sql1, sql2, sigma, N, timeout_ms=None):
    """sufficient(atoms): Sigma + atoms makes the queries equivalent at bound N. A fresh
    checker per call, since weakened atoms are not in any pool. A solver timeout counts as
    not sufficient, so a threshold only moves as far as sufficiency is proved."""
    def sufficient(atoms):
        active = list(sigma) + list(atoms)
        try:
            return FlipChecker(schema, sql1, sql2, active, bound=N, timeout_ms=timeout_ms).separating(active) is None
        except TimeoutError:
            return False
    return sufficient


def refine(schema, sql1, sql2, sigma, delta, candidates, N=2, timeout_ms=None, imp_bound=3):
    """Strength-aware tie-break and constant weakening for a minimum-weight answer.

    ``candidates`` are the sufficient admissible answers of the same weight as ``delta``
    (e.g. from enumerate_strengthenings with max_weight). Picks one that no other is
    strictly weaker than (strength.weakest, preferring ``delta``), then moves its CHECK
    thresholds as far as sufficiency at bound N allows (strength.weaken_constants);
    weakening keeps admissibility, since a weaker set admits every instance the stronger
    one does. Returns (answer, info)."""
    from .strength import ImplicationChecker, thresholds, weakest, weaken_constants
    sigma, delta = list(sigma), list(delta)
    cands = [list(c) for c in candidates]
    k = next((i for i, c in enumerate(cands) if set(c) == set(delta)), None)
    if k is None:
        cands.append(delta)
        k = len(cands) - 1
    info = {'n_candidates': len(cands), 'imp_calls': 0}
    if len(cands) > 1:
        used = sorted({a for c in cands for a in c}, key=str)
        imp = ImplicationChecker(schema, sigma + used, bound=imp_bound, timeout_ms=timeout_ms)
        k, _ = weakest(imp, sigma, cands, prefer=k)
        info['imp_calls'] = imp.calls
    chosen = cands[k]
    info['tie_break_changed'] = set(chosen) != set(delta)
    moves = []
    if thresholds(chosen):
        chosen, moves = weaken_constants(sufficiency_oracle(schema, sql1, sql2, sigma, N, timeout_ms), chosen)
    info['moves'] = [[str(a), str(b), d] for a, b, d in moves]
    return chosen, info


def all_minimal_sufficient_bruteforce(schema, sql1, sql2, sigma, pool, N=3, M=3, admissible=True):
    """Test oracle: subset-minimal sufficient (and, optionally, result-admissible) sets."""
    import itertools
    orc = _Oracles(schema, sql1, sql2, sigma, pool, M)
    ch = orc.checker(N)
    out = []
    for k in range(len(pool) + 1):
        for d in itertools.combinations(pool, k):
            if any(f <= set(d) for f in out):
                continue
            if ch.separating(list(sigma) + list(d)) is None and \
                    (not admissible or orc.adm.admissible(list(sigma) + list(d)) is not None):
                out.append(frozenset(d))
    return out


def strengthen_cex(schema, sql1, sql2, sigma, propose, weights=None, N=2, M=2, timeout_ms=None,
                   max_iterations=200):
    """Algorithm 2 with a counterexample-driven pool (pool P2 of experiment E4): the pool
    starts empty and every separating instance D adds ``propose(D)``, atoms D violates.
    Kill sets are recomputed over the grown pool. Returns (StrengthenResult, pool size)."""
    sigma, weights = list(sigma), dict(weights or {})
    pool, seen, blocked, calls = [], [], [], 0
    for it in range(1, max_iterations + 1):
        kills = [frozenset(c for c in pool if not c.holds(d)) for d in seen]
        if any(not k for k in kills):
            return StrengthenResult('Infeasible', [], N, it, len(kills), len(blocked), calls), len(pool)
        delta = _hitting_set(pool, weights, kills, blocked, sigma, False)
        if delta is None:
            return StrengthenResult('Infeasible', [], N, it, len(kills), len(blocked), calls), len(pool)
        active = sigma + delta
        if delta:
            adm = FlipChecker(schema, sql1, sql2, active, bound=M, timeout_ms=timeout_ms)
            ok = adm.admissible(active)
            calls += adm.stats.calls
            if ok is None:
                blocked.append(frozenset(delta))
                continue
        ch = FlipChecker(schema, sql1, sql2, active, bound=N, timeout_ms=timeout_ms)
        w = ch.separating(active)
        calls += ch.stats.calls
        if w is None:
            return StrengthenResult('Bounded', delta, N, it, len(kills), len(blocked), calls), len(pool)
        if any(not c.holds(w.instance) for c in active):
            raise EncodingMismatch(f'witness {w.pretty()} violates an enforced atom')
        seen.append(w.instance)
        pool += [c for c in propose(w.instance) if c not in pool and c not in sigma]
    return StrengthenResult('limit', [], N, max_iterations, len(seen), len(blocked), calls), len(pool)
