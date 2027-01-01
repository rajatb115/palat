# SPDX-License-Identifier: MIT
"""FLIP_STRICT_ADM=1: constraints that let no row reach two aggregates without GROUP BY are not admissible."""
import pytest

import flipsql.checker as checker
from flipsql.aggregate_input import input_query
from flipsql.candidates import template_pool
from flipsql.strengthen import strengthen

SCHEMA = {'T': {'A': 'INT', 'B': 'INT'}}


def added(monkeypatch, strict, q1, q2):
    monkeypatch.setattr(checker, 'STRICT_ADMISSIBILITY', strict)
    r = strengthen(SCHEMA, q1, q2, [], template_pool(SCHEMA, q1, q2, []), n_max=2, M=2, timeout_ms=60000)
    return r.status, sorted(map(str, r.delta))


def test_only_the_useful_answer_is_left(monkeypatch):
    q = 'SELECT COUNT(A) FROM T WHERE B > 5', 'SELECT COUNT(*) FROM T WHERE B > 5'
    assert added(monkeypatch, True, *q) == ('Bounded', ['NN(T.A)'])
    status, answer = added(monkeypatch, False, *q)
    assert status == 'Bounded' and len(answer) == 1


def test_other_queries_are_not_affected(monkeypatch):
    q = 'SELECT A FROM T', 'SELECT DISTINCT A FROM T'
    assert added(monkeypatch, True, *q) == added(monkeypatch, False, *q)


@pytest.mark.parametrize('sql, expected', [
    ('SELECT COUNT(A) FROM T WHERE B > 5', 'SELECT 1 AS C FROM T WHERE B > 5'),
    ('SELECT A, COUNT(*) FROM T GROUP BY A', None),
    ('SELECT A FROM T WHERE B = (SELECT MAX(B) FROM T)', None)])
def test_input_query(sql, expected):
    got = input_query(sql)
    assert (got and ' '.join(got.split())) == expected
