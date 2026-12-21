# SPDX-License-Identifier: MIT
"""Merge the review-response reruns (fresh-solver retry, minimum without MaxSMT) into final result files.

Inputs: results/reval/ (the runs without the retry) and results/review_e2/ (the reruns).
Outputs: results/final/{b}_{relax,strengthen,e2_relax,e2_strengthen}.jsonl and results/final/merge_report.txt.

Rules (a rerun record always replaces the original one, whatever its outcome):
  * RQ1 relaxation: records of results/review_e2/{b}_relax_rq1_N*_v3*.jsonl (every pair that timed out or took > 10 s;
    the VeriEQL label of the original record is kept).
  * The RQ1 strengthening set and the RQ2 strengthening set are the pairs that are neq_under_sigma at N=2 in the merged
    relaxation file; the RQ2 relaxation set is the pairs relaxed at N=2. Pairs that left a set are dropped; pairs that
    joined one come from the follow-up runs ({b}_*_followup.jsonl).
  * RQ1 strengthening: follow-up > rerun of the timeouts (_strengthen_rq1_v2) > rerun of the slow solved pairs
    (_strengthen_rq1_slow_v2) > original. An original no_admissible_answer pair whose whole pool is not sufficient
    (results/review_M/{b}_noadm_poolcheck.jsonl) is relabelled pool_insufficient, as the rerun script now does itself.
  * RQ2: follow-up > rerun of the slow pairs (_e2_*_v2) > original.
"""
import collections
import glob
import json
import os

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'results')
OUT = os.path.join(R, 'final')
BENCH = ['leetcode', 'bird_declared', 'bird_spotit', 'calcite']


def load(path):
    return [json.loads(line) for line in open(path) if line.strip()] if os.path.exists(path) else []


def by_line(paths):
    recs = {}
    for p in paths:
        for r in load(p):
            recs[r['line']] = r
    return recs


def write(name, recs):
    with open(os.path.join(OUT, name), 'w') as f:
        for r in recs:
            f.write(json.dumps(r) + '\n')


def main():
    os.makedirs(OUT, exist_ok=True)
    report = []
    for b in BENCH:
        rv, e2 = os.path.join(R, 'reval'), os.path.join(R, 'review_e2')
        # RQ1 relaxation
        old_relax = load(os.path.join(rv, f'{b}_relax.jsonl'))
        new = {}
        for p in sorted(glob.glob(os.path.join(e2, f'{b}_relax_rq1_N*_v3*.jsonl'))):
            for r in load(p):
                new[(r['line'], r['bound'])] = r
        relax, changes = [], collections.Counter()
        for r in old_relax:
            n = new.get((r['line'], r['bound']))
            if n is not None:
                n['verieql'] = r.get('verieql')
                if n['status'] != r['status']:
                    changes[(r['bound'], r['status'], n['status'])] += 1
                r = n
            relax.append(r)
        write(f'{b}_relax.jsonl', relax)
        st2 = {r['line']: r['status'] for r in relax if r['bound'] == 2}
        neq = {l for l, s in st2.items() if s == 'neq_under_sigma'}
        rel = {l for l, s in st2.items() if s == 'relaxed'}
        report.append(f'{b}: relaxation records replaced {len(new)}; status changes {dict(changes)}')

        # RQ1 strengthening
        old = by_line([os.path.join(rv, f'{b}_strengthen.jsonl')])
        if old:
            pool = {r['line']: r['whole_pool'] for r in load(os.path.join(R, 'review_M', f'{b}_noadm_poolcheck.jsonl'))}
            rerun = by_line([os.path.join(e2, f'{b}_strengthen_rq1_slow_v2.jsonl'),
                             os.path.join(e2, f'{b}_strengthen_rq1_v2.jsonl'),
                             os.path.join(e2, f'{b}_strengthen_followup.jsonl')])
            out, relabel, missing = [], 0, []
            for l in sorted(neq):
                r = rerun.get(l) or old.get(l)
                if r is None:
                    missing.append(l)
                    continue
                if l not in rerun and r['status'] == 'no_admissible_answer' and pool.get(l) == 'insufficient':
                    r = dict(r, status='pool_insufficient', relabel='whole pool not sufficient (review_M pool check)')
                    relabel += 1
                out.append(r)
            write(f'{b}_strengthen.jsonl', out)
            report.append(f'  strengthen: {len(out)} pairs (was {len(old)}), from reruns {sum(l in rerun for l in neq)}, '
                          f'dropped {len(set(old) - neq)}, relabelled {relabel}, MISSING {missing}')

        # RQ2
        for mode, want in (('relax', rel), ('strengthen', neq)):
            old = by_line([os.path.join(rv, f'{b}_e2_{mode}.jsonl')])
            if not old:
                continue
            rerun = by_line([os.path.join(e2, f'{b}_e2_{mode}_v2.jsonl'), os.path.join(e2, f'{b}_e2_{mode}_followup.jsonl')])
            out, missing = [], []
            for l in sorted(want):
                r = rerun.get(l) or old.get(l)
                if r is None:
                    missing.append(l)
                else:
                    out.append(r)
            write(f'{b}_e2_{mode}.jsonl', out)
            report.append(f'  e2_{mode}: {len(out)} pairs (was {len(old)}), from reruns {sum(l in rerun for l in want)}, '
                          f'dropped {len(set(old) - want)}, MISSING {missing}')
    open(os.path.join(OUT, 'merge_report.txt'), 'w').write('\n'.join(report) + '\n')
    print('\n'.join(report))


if __name__ == '__main__':
    main()
