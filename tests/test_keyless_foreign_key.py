# SPDX-License-Identifier: MIT
"""A declared foreign key without a key on its target is exempt from realizability."""
import itertools
import pytest
from flipsql import atoms as A
from flipsql.checker import FlipChecker
from flipsql.relax import (all_minimal_relaxations_bruteforce, enumerate_minimal_relaxations, minimal_relax,
                           minimum_relax)

SCHEMA = {'EMP': {'EID': 'INT', 'DID': 'INT'}, 'DEPT': {'ID': 'INT', 'BOSS': 'INT'}}
Q1 = 'SELECT EMP.EID FROM EMP JOIN DEPT ON EMP.DID = DEPT.ID'
Q2 = 'SELECT EID FROM EMP'
IND, UQ, NN = A.Inclusion('EMP', ('DID',), 'DEPT', ('ID',)), A.Unique('DEPT', ('ID',)), A.NotNull('EMP', 'DID')
OTHER = A.Inclusion('DEPT', ('BOSS',), 'EMP', ('EID',))  # no key on EMP.EID


@pytest.mark.parametrize('sigma', [[IND, UQ, NN], [IND, UQ, NN, OTHER]])
def test_keyless_foreign_key(sigma):
    ch = FlipChecker(SCHEMA, Q1, Q2, sigma, bound=2)
    brute = set(all_minimal_relaxations_bruteforce(ch, sigma, realizable=True))
    assert {m for m, _ in enumerate_minimal_relaxations(ch, sigma, realizable=True)} == brute
    assert len(minimum_relax(ch, sigma, realizable=True).removed) == min(map(len, brute))
    for order in itertools.permutations(sigma):
        assert frozenset(minimal_relax(ch, sigma, order=order, realizable=True).removed) in brute
    assert not any(OTHER in m for m in brute)  # it plays no role, so it stays as declared
