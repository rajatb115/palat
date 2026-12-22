# SPDX-License-Identifier: MIT
"""Realizable relaxations as closures of the minimal relaxations (scripts/realizable.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
sys.path.insert(0, os.path.dirname(__file__))

import realizable as R  # noqa: E402
import test_worked_examples as W  # noqa: E402
from flipsql import FlipChecker  # noqa: E402
from flipsql.relax import enumerate_minimal_relaxations  # noqa: E402

SIGMA = [W.IND_ED, W.UQ_D, W.NN_ED]


def test_closures_match_the_realizable_enumeration():
    ch = FlipChecker(W.EMP, W.JOIN_Q1, W.JOIN_Q2, SIGMA, bound=2)
    atoms = {frozenset(map(str, m)) for m, _ in enumerate_minimal_relaxations(ch, SIGMA)}
    real = {frozenset(map(str, m)) for m, _ in enumerate_minimal_relaxations(ch, SIGMA, realizable=True)}
    rec = {'sigma': [str(a) for a in SIGMA], 'mcs': [{'removed': sorted(m)} for m in atoms]}
    assert len(atoms) == 3 and R.realizable_relaxations(rec) == real
    assert R.closure(rec['sigma'], ['UQ(DEPT.ID)']) == {'UQ(DEPT.ID)', 'IND(EMP.DID <= DEPT.ID)'}


def test_foreign_key_without_a_declared_key_stays():
    sigma = ['IND(R.A <= S.B)', 'NN(R.A)', 'UQ(R.A)']  # the target S.B has no key to lose
    assert R.closure(sigma, ['NN(R.A)']) == {'NN(R.A)'}


def test_added_inclusion_needs_a_key_on_its_target():
    assert R.lacks_key([], ['IND(R.A <= S.B)', 'NN(R.A)'])
    assert not R.lacks_key(['UQ=(S.B)'], ['IND(R.A <= S.B)'])
    assert not R.lacks_key([], ['IND(R.A <= S.B)', 'UQ(S.B)'])
    assert R.lacks_key(['UQ(S.B,C)'], ['IND(R.A <= S.B)'])  # a composite key is not a key on S.B
