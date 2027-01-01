# SPDX-License-Identifier: MIT
"""Relaxation on the worked examples of the supplement (Part I): minimal relaxations, Algorithm 1 cost,
witness validation. Prints one row per (example, bound).

Usage: python scripts/run_worked_examples.py [bound ...]   (default: 1 2 3)
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tests'))

from flipsql import FlipChecker, minimal_relax  # noqa: E402
from flipsql.relax import all_minimal_relaxations_bruteforce  # noqa: E402
from flipsql.validate import validate_postgres  # noqa: E402
import test_worked_examples as W  # noqa: E402

EXAMPLES = [
    ('NOT IN vs anti-join', W.NOTIN_SCHEMA, W.NOTIN_Q1, W.NOTIN_Q2, [W.NN_RA, W.NN_SB], False),
    ('Join elimination (bag)', W.EMP, W.JOIN_Q1, W.JOIN_Q2, [W.IND_ED, W.UQ_D, W.NN_ED], False),
    ('Join elimination (bag, realizable)', W.EMP, W.JOIN_Q1, W.JOIN_Q2, [W.IND_ED, W.UQ_D, W.NN_ED], True),
    ('Join elimination (set)', W.EMP, 'SELECT DISTINCT E.NAME FROM EMP E JOIN DEPT D ON E.DID = D.ID',
     'SELECT DISTINCT E.NAME FROM EMP E', [W.IND_ED, W.NN_ED], False),
    ('DISTINCT removal', W.T, W.DIST_Q1, W.DIST_Q2, [W.UQ_TD, W.NN_TD], False),
    ('DISTINCT removal, UQ=', W.T, W.DIST_Q1, W.DIST_Q2, [W.UQEQ_TD], False),
    ('x>5 vs x>6, CHK(x<>6)', W.X, W.RANGE_Q1, W.RANGE_Q2, [W.chk('neq', 6)], False),
]


def fmt(sets):
    return ' | '.join('{' + ', '.join(sorted(map(str, s))) + '}' for s in sorted(sets, key=lambda s: sorted(map(str, s))))


def main(bounds):
    print('example\tN\tSigma sufficient\tminimal relaxations (brute force)\tAlg.1 removed\t'
          'Alg.1 calls\tbuild s\tsolve s\twitness\tvalidated')
    for name, schema, q1, q2, sigma, realizable in EXAMPLES:
        for n in bounds:
            ch = FlipChecker(schema, q1, q2, sigma, bound=n)
            suff = ch.separating(sigma) is None
            rel = all_minimal_relaxations_bruteforce(ch, sigma, realizable=realizable) if suff else []
            t0, c0 = time.time(), ch.stats.calls
            r = minimal_relax(ch, sigma, realizable=realizable)
            alg_time, alg_calls = time.time() - t0, ch.stats.calls - c0
            if r.status == 'relaxed':
                v = validate_postgres(ch.schema, r.witness.instance, q1, q2, r.kept, ordered=ch.list_semantics)
                wit, val = r.witness.pretty(), ('yes' if v.confirmed else 'NO: ' + v.summary())
                removed = fmt([r.removed])
            else:
                wit, val, removed = '-', '-', r.status
            print(f'{name}\t{n}\t{suff}\t{fmt(rel)}\t{removed}\t{alg_calls}\t'
                  f'{ch.stats.build_time:.2f}\t{alg_time:.2f}\t{wit}\t{val}')


if __name__ == '__main__':
    main([int(b) for b in sys.argv[1:]] or [1, 2, 3])
