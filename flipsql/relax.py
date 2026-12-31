# SPDX-License-Identifier: MIT
"""Relaxation (Eq -> Neq): Algorithm 1 of the rev3 note (MinimalRelax).

Grow a maximal set S of kept constraints such that H /\\ Enc(S) stays satisfiable;
nabla = Sigma \\ S is a minimal correction subset, i.e. a minimal relaxation at bound N
(note, Prop. "Bounded reduction"(a)), and the last model is the witness.

With ``realizable=True`` the variant of the note's Prop. on Algorithm 1, part (b), is used: uniqueness atoms are
processed before inclusion atoms, and an inclusion atom is skipped (dropped without a
solver call) when its target has a uniqueness atom in Sigma but none that has been kept.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import atoms as A
from .checker import FlipChecker, Witness


@dataclass
class RelaxResult:
    status: str  # 'relaxed' | 'already_neq' | 'infeasible'
    removed: list  # nabla
    kept: list
    witness: Witness | None
    calls: int

    def summary(self):
        if self.status != 'relaxed':
            return f'{self.status} ({self.calls} solver calls)'
        return (f"remove {{{', '.join(map(str, self.removed))}}}  "
                f"[{self.calls} solver calls]\n    witness: {self.witness.pretty()}")


def _lost_key(iota, sigma, kept):
    """Inclusion atom whose target has a uniqueness atom in sigma but none in kept. A foreign key that sigma declares
    without a key on its target is exempt (note, Remark "A declared foreign key without a key")."""
    on_target = [u for u in sigma if A.is_uniqueness_on(u, iota.ref_table, iota.ref_columns)]
    return bool(on_target) and not any(u in kept for u in on_target)


def minimal_relax(checker: FlipChecker, sigma, order=None, realizable=False) -> RelaxResult:
    sigma = list(sigma)
    order = list(order) if order is not None else list(sigma)
    if realizable:
        order.sort(key=lambda a: 0 if isinstance(a, A.Unique) else (2 if isinstance(a, A.Inclusion) else 1))
    start = checker.stats.calls

    def calls():
        return checker.stats.calls - start

    w = checker.separating(sigma)
    if w is not None:  # not equivalent even under all of Sigma
        return RelaxResult('already_neq', [], sigma, w, calls())
    if checker.separating([]) is None:  # H unsatisfiable: equivalent without constraints
        return RelaxResult('infeasible', [], sigma, None, calls())

    kept = []
    for c in order:
        if realizable and isinstance(c, A.Inclusion) and _lost_key(c, sigma, kept):
            continue
        if checker.separating(kept + [c]) is not None:
            kept.append(c)
    witness = checker.separating(kept)
    removed = [c for c in sigma if c not in kept]
    return RelaxResult('relaxed', removed, kept, witness, calls())


def realizability_clauses(checker: FlipChecker, sigma):
    """s_iota -> OR(s_u): a kept inclusion atom needs a kept uniqueness atom on its target."""
    from ._verieql import Implies, Or
    out = []
    for c in sigma:
        if isinstance(c, A.Inclusion):
            us = [checker.selector[u] for u in sigma if A.is_uniqueness_on(u, c.ref_table, c.ref_columns)]
            if us:  # a declared foreign key without a key on its target is exempt
                out.append(Implies(checker.selector[c], us[0] if len(us) == 1 else Or(*us)))
    return out


def enumerate_minimal_relaxations(checker: FlipChecker, sigma, realizable=False, limit=None):
    """All minimal relaxations (MCSes of Sigma w.r.t. H), with a witness for each.

    Loop: find a separating model whose kept set hits every MCS found so far (blocking
    clauses OR(s_c : c in M)), grow it to a maximal satisfiable kept set S, report
    M = Sigma \\ S. Each S is maximal, and an unreported MSS always satisfies the blocking
    clauses, so the enumeration is complete. Returns [(frozenset M, Witness)].
    """
    from ._verieql import Or
    sigma = list(sigma)
    extra = realizability_clauses(checker, sigma) if realizable else []
    found = []
    while limit is None or len(found) < limit:
        model = checker.solve([], extra)
        if model is None:
            break
        kept = [c for c in checker.satisfied_atoms(model) if c in sigma]
        if realizable:  # drop inclusion atoms whose target uniqueness is not kept
            kept = [c for c in kept if not isinstance(c, A.Inclusion) or not _lost_key(c, sigma, kept)]
        grown = True
        while grown:  # fixpoint, so that UQ added late can unlock an IND
            grown = False
            for c in sigma:
                if c in kept:
                    continue
                if realizable and isinstance(c, A.Inclusion) and _lost_key(c, sigma, kept):
                    continue  # otherwise the solver could satisfy it by enabling a UQ silently
                m = checker.solve(kept + [c], extra)
                if m is not None:
                    kept = kept + [c]
                    model = m
                    grown = True
        mcs = frozenset(c for c in sigma if c not in kept)
        if not mcs:  # H /\ Enc(Sigma) satisfiable: the pair is not equivalent under Sigma
            return [(mcs, checker.decode(model))]
        found.append((mcs, checker.decode(model)))  # model satisfies every kept atom
        extra = extra + [Or(*[checker.selector[c] for c in mcs])] if len(mcs) > 1 \
            else extra + [checker.selector[next(iter(mcs))]]
    return found


def minimum_relax(checker: FlipChecker, sigma, weights=None, realizable=False) -> RelaxResult:
    """Minimum(-weight) relaxation via partial MaxSMT (soft: keep each constraint).

    Equivalently a separating instance that violates the fewest constraints
    (note, Prop. "Relaxation as a fewest-violations counterexample")."""
    sigma = list(sigma)
    start = checker.stats.calls
    extra = realizability_clauses(checker, sigma) if realizable else []
    model, kept = checker.max_kept(sigma, weights, extra)
    calls = checker.stats.calls - start
    if model is None:
        return RelaxResult('infeasible', [], sigma, None, calls)
    removed = [c for c in sigma if c not in kept]
    if not removed:
        return RelaxResult('already_neq', [], sigma, checker.decode(model), calls)
    return RelaxResult('relaxed', removed, kept, checker.decode(model), calls)


def all_minimal_relaxations_bruteforce(checker: FlipChecker, sigma, realizable=False):
    """Every minimal relaxation, by checking all 2^|sigma| subsets.

    Exponential; meant as a test oracle and as the exhaustive baseline (B1) on small
    inputs. With ``realizable=True`` only realizable relaxations are considered.
    """
    import itertools
    sigma = list(sigma)

    def is_realizable(kept):
        return not any(_lost_key(c, sigma, kept) for c in kept if isinstance(c, A.Inclusion))

    relaxations = []
    for k in range(len(sigma) + 1):
        for removed in itertools.combinations(sigma, k):
            kept = [c for c in sigma if c not in removed]
            if realizable and not is_realizable(kept):
                continue
            if any(set(r) <= set(removed) for r in relaxations):
                continue  # a subset is already a relaxation, so this one is not minimal
            if checker.separating(kept) is not None:
                relaxations.append(removed)
    return [frozenset(r) for r in relaxations]
