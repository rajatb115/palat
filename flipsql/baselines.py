# SPDX-License-Identifier: MIT
"""Baselines for experiment E2 of the research plan (efficiency and optimality).

Strengthening (compare with Algorithm 2, flipsql.strengthen.strengthen):
  B1  exhaustive: if Sigma + pool is sufficient, candidate subsets of the pool in order of
      size (WeTune-style); the first sufficient and result-admissible one is a minimum
      answer. Supersets of an inadmissible set are skipped (admissibility is
      anti-monotone); both refinements only help B1.
  B2  greedy deletion: start from Sigma + pool, drop one candidate at a time while the
      pair stays equivalent; subset-minimal but not necessarily minimum, and admissibility
      can only be checked at the end.
  B5  add all (SpotIt+-style): Sigma + the whole pool, no minimization.
Relaxation (compare with Algorithm 1, the MCS enumeration and the MaxSMT minimum in
flipsql.relax):
  B1  exhaustive: subsets of Sigma to remove, in order of size; the first that separates
      is a minimum relaxation, and continuing gives all minimal relaxations.

Every function takes fresh oracles/checkers so that no method profits from another's
solver state, and a deadline (time.time() value). Results are dicts with
status, answer (list of atoms), calls, secs.
"""
from __future__ import annotations

import itertools
import time


class Deadline(Exception):
    pass


def _check_deadline(deadline):
    if deadline is not None and time.time() > deadline:
        raise Deadline()


def _result(status, answer, calls, t0, **kw):
    return dict(status=status, answer=list(answer), calls=calls, secs=round(time.time() - t0, 3), **kw)


def _run(fn, calls, t0):
    """Run a method body, mapping deadlines and solver timeouts to a status."""
    try:
        return fn()
    except Deadline:
        return _result('timeout', [], calls(), t0)
    except TimeoutError:
        return _result('solver_timeout', [], calls(), t0)


# ----------------------------------------------------------------- strengthening
def b1_exhaustive_strengthen(orc, sigma, pool, N, deadline=None, max_size=None):
    """B1: smallest sufficient, result-admissible subset of the pool (unit weights)."""
    sigma, pool = list(sigma), list(pool)
    t0, ch = time.time(), orc.checker(N)
    start = orc.calls

    def body():
        if ch.separating(sigma + pool) is not None:  # one call rules out hopeless pools
            return _result('pool_insufficient', [], orc.calls - start, t0, subsets=0)
        blocked, tested = [], 0
        for k in range(0, (max_size if max_size is not None else len(pool)) + 1):
            for d in itertools.combinations(pool, k):
                if any(b <= set(d) for b in blocked):
                    continue
                _check_deadline(deadline)
                tested += 1
                if ch.separating(sigma + list(d)) is not None:
                    continue
                if orc.adm.admissible(sigma + list(d)) is None:
                    blocked.append(frozenset(d))
                    continue
                return _result('found', d, orc.calls - start, t0, subsets=tested)
        return _result('infeasible', [], orc.calls - start, t0, subsets=tested)
    return _run(body, lambda: orc.calls - start, t0)


def b2_greedy_strengthen(orc, sigma, pool, N, deadline=None):
    """B2: deletion-based minimization of Sigma + pool."""
    sigma, pool = list(sigma), list(pool)
    t0, ch = time.time(), orc.checker(N)
    start = orc.calls

    def body():
        if ch.separating(sigma + pool) is not None:
            return _result('pool_insufficient', [], orc.calls - start, t0)
        cur = list(pool)
        for c in pool:
            _check_deadline(deadline)
            trial = [x for x in cur if x is not c]
            if ch.separating(sigma + trial) is None:
                cur = trial
        if orc.adm.admissible(sigma + cur) is None:
            return _result('inadmissible', cur, orc.calls - start, t0)
        return _result('found', cur, orc.calls - start, t0)
    return _run(body, lambda: orc.calls - start, t0)


def b5_add_all_strengthen(orc, sigma, pool, N, deadline=None):
    """B5: add the whole pool."""
    sigma, pool = list(sigma), list(pool)
    t0, ch = time.time(), orc.checker(N)
    start = orc.calls

    def body():
        if ch.separating(sigma + pool) is not None:
            return _result('pool_insufficient', [], orc.calls - start, t0)
        if orc.adm.admissible(sigma + pool) is None:
            return _result('inadmissible', pool, orc.calls - start, t0)
        return _result('found', pool, orc.calls - start, t0)
    return _run(body, lambda: orc.calls - start, t0)


# ----------------------------------------------------------------- relaxation
def b1_exhaustive_relax(checker, sigma, deadline=None, all_minimal=True):
    """B1: subsets of Sigma to remove, by size. Returns the first (minimum) relaxation
    and, with all_minimal, every minimal relaxation (skipping supersets of found ones)."""
    sigma = list(sigma)
    t0, start = time.time(), checker.stats.calls

    def body():
        found, tested, first = [], 0, None
        for k in range(1, len(sigma) + 1):
            for removed in itertools.combinations(sigma, k):
                if any(f <= set(removed) for f in found):
                    continue
                _check_deadline(deadline)
                tested += 1
                if checker.separating([c for c in sigma if c not in removed]) is not None:
                    found.append(frozenset(removed))
                    if first is None:
                        first = (list(removed), checker.stats.calls - start, round(time.time() - t0, 3))
                        if not all_minimal:
                            return _result('found', removed, first[1], t0, subsets=tested)
        if first is None:
            return _result('infeasible', [], checker.stats.calls - start, t0, subsets=tested)
        return _result('found', first[0], checker.stats.calls - start, t0, subsets=tested,
                       first_calls=first[1], first_secs=first[2], all=[sorted(map(str, f)) for f in found])
    return _run(body, lambda: checker.stats.calls - start, t0)
