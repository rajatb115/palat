# SPDX-License-Identifier: MIT
"""Merge the downstream reruns after the DBMS-validated strengthening run (R54).

RQ1, RQ3 (eq_str), RQ7 (refine, E6) and the prefer-Confirmed tie-break use the validated
strengthening run results/validated/{b}_strengthen.jsonl (run_strengthen_benchmark.py
--dbms ...). The stored downstream records (STORED_DIR, the committed versions before R54)
were computed from the answers of the plain-solver run, results/noretry/{b}_strengthen.jsonl.
A stored record is kept only for a pair the validated run strengthens with the same answer
as the plain-solver run (Algorithm 2's answer for QED and the bound recheck; Algorithm 2's
answer and the set of enumerated answers for refine and E6). Every other strengthened pair
was rerun on the validated answers, in two rounds:

  QED      {b}_prover_eqstr.jsonl, {b}_prover_eqstr2.jsonl   (run_prover.py --kinds eq_str)
  refine   {b}_refine_rerun.jsonl, {b}_refine_rerun2.jsonl
  E6       {b}_e6_rerun.jsonl, {b}_e6_rerun2.jsonl
  bounds   leetcode_bounds_rerun.jsonl                       (LeetCode sample; eq_str only)

Stored records of other kinds (eq0, eq_sigma, calibration) are kept unchanged.

Usage: python scripts/merge_validated.py STORED_DIR [RESULTS_DIR]   (default RESULTS_DIR: results)
Writes RESULTS_DIR/validated/{b}_{prover,refine,e6}.jsonl and leetcode_bounds_sample.jsonl.
"""
import gzip
import json
import os
import sys

BENCH = ['leetcode', 'bird_declared', 'bird_spotit']


def load(path):
    if not os.path.exists(path):
        return []
    op = gzip.open if path.endswith('.gz') else open
    with op(path, 'rt') as f:
        return [json.loads(line) for line in f if line.strip()]


def write(path, recs):
    with open(path, 'w') as f:
        for r in recs:
            f.write(json.dumps(r) + '\n')


def alg2(r):
    return sorted(r['alg2']['add'])


def answers(r):
    return sorted(tuple(sorted(a['add'])) for a in r['answers'])


def main():
    stored = sys.argv[1]
    R = sys.argv[2] if len(sys.argv) > 2 else 'results'
    V = os.path.join(R, 'validated')
    for b in BENCH:
        val = {r['line']: r for r in load(f'{V}/{b}_strengthen.jsonl')}
        plain = {r['line']: r for r in load(f'{R}/noretry/{b}_strengthen.jsonl.gz')}
        S = {i for i, r in val.items() if r['status'] == 'strengthened'}
        same = {i for i in S if i in plain and plain[i]['status'] == 'strengthened' and alg2(plain[i]) == alg2(val[i])}
        same_all = {i for i in same if answers(plain[i]) == answers(val[i])}

        old = load(f'{stored}/{b}_prover.jsonl.gz')
        rerun = [r for p in (f'{V}/{b}_prover_eqstr.jsonl', f'{V}/{b}_prover_eqstr2.jsonl') for r in load(p)
                 if r['line'] in S]
        redone = {r['line'] for r in rerun}
        keep = [r for r in old if r['kind'] != 'eq_str' or (r['line'] in same and r['line'] not in redone)]
        merged = keep + rerun
        have = {r['line'] for r in merged if r['kind'] == 'eq_str'}
        write(f'{V}/{b}_prover.jsonl', merged)
        print(f'{b} prover: eq_str for {len(have)} of {len(S)} strengthened pairs '
              f'({len(have & redone)} rerun, {len(have - redone)} stored); missing {sorted(S - have)[:10]}')
        for s in ('refine', 'e6'):
            old = load(f'{stored}/{b}_{s}.jsonl.gz')
            rerun = [r for p in (f'{V}/{b}_{s}_rerun.jsonl', f'{V}/{b}_{s}_rerun2.jsonl') for r in load(p)
                     if r['line'] in S]
            redone = {r['line'] for r in rerun}
            assert len(redone) == len(rerun)
            keep = [r for r in old if r['line'] in same_all and r['line'] not in redone]
            merged = sorted(keep + rerun, key=lambda r: r['line'])
            have = {r['line'] for r in merged}
            write(f'{V}/{b}_{s}.jsonl', merged)
            print(f'{b} {s}: {len(have)} of {len(S)} strengthened pairs ({len(redone)} rerun, {len(keep)} stored); '
                  f'missing {sorted(S - have)[:10]}')
    val = {r['line']: r for r in load(f'{V}/leetcode_strengthen.jsonl')}
    plain = {r['line']: r for r in load(f'{R}/noretry/leetcode_strengthen.jsonl.gz')}
    S = {i for i, r in val.items() if r['status'] == 'strengthened'}
    same = {i for i in S if i in plain and plain[i]['status'] == 'strengthened' and alg2(plain[i]) == alg2(val[i])}
    old = load(f'{stored}/leetcode_bounds_sample.jsonl.gz')
    rerun = [r for r in load(f'{V}/leetcode_bounds_rerun.jsonl') if r['kind'] == 'eq_str' and r['line'] in S]
    redone = {r['line'] for r in rerun}
    keep = [r for r in old if r['kind'] != 'eq_str' or (r['line'] in same and r['line'] not in redone)]
    write(f'{V}/leetcode_bounds_sample.jsonl', keep + rerun)
    print(f'leetcode bounds sample: {len(old)} stored, {len(old) - len(keep)} eq_str dropped, {len(rerun)} rerun')


if __name__ == '__main__':
    main()
