# SPDX-License-Identifier: MIT
from flipsql import FlipChecker
from flipsql import atoms as A
from flipsql.strength import ImplicationChecker, compare, pareto, weaken_constants

S = {'T': {'X': 'INT', 'Y': 'INT'}}


def chk(op, k, col='X'):
    return A.Check('T', A.Cmp(op, A.Col(col), A.Const(k)))


def test_implications():
    gt7, ne6, ne7 = chk('gt', 7), chk('neq', 6), chk('neq', 7)
    uq_x, uq_xy, nn = A.Unique('T', ('X',)), A.Unique('T', ('X', 'Y')), A.NotNull('T', 'X')
    uqe = A.Unique('T', ('X',), nulls_distinct=False)
    imp = ImplicationChecker(S, [gt7, ne6, ne7, uq_x, uq_xy, nn, uqe], bound=3)
    assert imp.implies([gt7], [ne6, ne7])
    assert not imp.implies([ne6, ne7], [gt7])
    assert imp.implies([uq_x], [uq_xy])
    assert not imp.implies([uq_xy], [uq_x])
    assert imp.implies([uqe], [uq_x])
    assert not imp.implies([uq_x], [uqe])
    assert imp.implies([uq_x, nn], [uqe])


def test_note_example_pareto():
    # x > 5 vs x > 7: {CHK(x>7)} has minimum weight, {x<>6, x<>7} is strictly weaker
    gt7, ne6, ne7 = chk('gt', 7), chk('neq', 6), chk('neq', 7)
    answers = [[gt7], [ne6, ne7]]
    imp = ImplicationChecker(S, [gt7, ne6, ne7], bound=3)
    w = compare(imp, [], answers)
    assert w[1][0] is True and w[0][1] is False
    assert pareto([1, 2], w) == [0, 1]
    assert pareto([1, 1], w) == [1]


def test_constant_weakening():
    q1, q2 = 'SELECT X FROM T WHERE X > 5', 'SELECT X FROM T WHERE X > 7'

    def sufficient(atoms):
        return FlipChecker(S, q1, q2, atoms, bound=2).separating(atoms) is None

    # CHK(x < 3) is sufficient; it can be weakened up to x < 6 (x <= 5)
    new, moves = weaken_constants(sufficient, [chk('lt', 3)])
    assert new == [chk('lt', 6)] and moves[0][2] == 3


def test_refine_tie_break_and_weakening():
    from flipsql.strengthen import refine
    q1, q2 = 'SELECT X FROM T WHERE X > 5', 'SELECT X FROM T WHERE X > 7'
    lt3, lt6 = chk('lt', 3), chk('lt', 6)
    # two answers of weight 1: CHK(x < 6) is strictly weaker, so it replaces CHK(x < 3)
    ans, info = refine(S, q1, q2, [], [lt3], [[lt3], [lt6]], N=2)
    assert ans == [lt6] and info['tie_break_changed'] and info['moves'][0][2] == 0
    # alone, CHK(x < 3) is kept and weakened to the same answer
    ans, info = refine(S, q1, q2, [], [lt3], [[lt3]], N=2)
    assert ans == [lt6] and not info['tie_break_changed'] and info['moves'][0][2] == 3
