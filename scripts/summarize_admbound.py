# SPDX-License-Identifier: MIT
"""The admissibility bound (supplement, Part IV): does a larger M change a strengthening answer?

Reads the strengthening run at M = 2 (results/noretry/ if there is one, else results/) and the reruns in
results/admbound/:
  {b}_noadm_M3, {b}_noadm_M4   the pairs without an admissible answer, at M = 3 and M = 4
  {b}_noadm_poolcheck          the same pairs: does Sigma with the whole pool suffice?
  {b}_sblocked_M3              the strengthened pairs with a blocked set, at M = 3

Usage: python scripts/summarize_admbound.py [RESULTS_DIR]
"""
import collections
import gzip
import json
import os
import sys


def load(d, name):
    with gzip.open(os.path.join(d, name + '.jsonl.gz'), 'rt') as f:
        return {r['line']: r for r in map(json.loads, f)}


def answers(r):
    return {frozenset(a['add']) for a in r.get('answers', [])}


def cost(r):
    a = r.get('alg2') or {}
    return len(a['add']) if a.get('status') in ('Bounded', 'found') else None


def main(d):
    for b in ('leetcode', 'bird_declared', 'bird_spotit'):
        base = load(d, f'noretry/{b}_strengthen' if os.path.exists(os.path.join(d, 'noretry')) else f'{b}_strengthen')
        noadm = {i for i, r in base.items() if r['status'] == 'no_admissible_answer'}
        print(f'# {b}: {len(noadm)} pairs without an admissible answer at M = 2')
        for m in (3, 4):
            rs = load(d, f'admbound/{b}_noadm_M{m}')
            assert set(rs) == noadm
            print(f'  M = {m}: {dict(collections.Counter(r["status"] for r in rs.values()).most_common())}')
        pc = load(d, f'admbound/{b}_noadm_poolcheck')
        print(f'  whole pool: {dict(collections.Counter(r["whole_pool"] for r in pc.values()).most_common())}')
        rs = load(d, f'admbound/{b}_sblocked_M3')
        assert set(rs) == {i for i, r in base.items() if r['status'] == 'strengthened' and r.get('blocked')}
        ok = {i: r for i, r in rs.items() if r['status'] == 'strengthened'}
        both = [i for i, r in ok.items() if r['stop'] == base[i]['stop'] == 'complete']
        print(f'  strengthened pairs with a blocked set: {len(rs)}; solved at M = 3: {len(ok)}; '
              f'cost of Algorithm 2 changed: '
              f'{sum(None not in (cost(r), cost(base[i])) and cost(r) != cost(base[i]) for i, r in ok.items())}; '
              f'enumeration complete in both: {len(both)}, answer sets changed: '
              f'{sum(answers(ok[i]) != answers(base[i]) for i in both)}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'results')
