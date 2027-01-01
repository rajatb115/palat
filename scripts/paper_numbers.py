# SPDX-License-Identifier: MIT
"""Every RQ1/RQ2 number quoted in the paper, from one results directory.

Usage: python scripts/paper_numbers.py RESULTS_DIR [N3_RELAX.jsonl]
RESULTS_DIR holds {b}_relax, {b}_strengthen, {b}_e2_relax and {b}_e2_strengthen .jsonl
(or .jsonl.gz) for b in leetcode, bird_declared, bird_spotit, e.g. results/. N3_RELAX is the LeetCode N=3 relaxation file (for the N=2 vs N=3
comparison). Prints 'key = value' lines.
"""
import collections
import gzip
import json
import os
import statistics as st
import sys

D = sys.argv[1]
N3 = sys.argv[2] if len(sys.argv) > 2 else None
TO = ('timeout', 'solver_timeout', 'build_timeout')


def read(p):
    """The records of a .jsonl file, or of its compressed version."""
    p = p if os.path.exists(p) else p + '.gz'
    with (gzip.open(p, 'rt') if p.endswith('.gz') else open(p)) as f:
        return [json.loads(line) for line in f if line.strip()]


def load(name):
    p = os.path.join(D, name)
    return read(p) if os.path.exists(p) or os.path.exists(p + '.gz') else []


def out(k, v):
    print(f'{k} = {v}')


def pct(a, b):
    return f'{100 * a / b:.1f}%' if b else 'n/a'


def relax_numbers(b, recs, bound):
    rs = [r for r in recs if r['bound'] == bound]
    c = collections.Counter(r['status'] for r in rs)
    p = f'{b}.relax.N{bound}'
    for k in ('eq_without_constraints', 'relaxed', 'neq_under_sigma', 'unsupported_query', 'unsupported_constraint',
              'nondeterministic', 'timeout', 'crash'):
        out(f'{p}.{k}', c[k])
    rel = [r for r in rs if r['status'] == 'relaxed']
    mcs = [m for r in rel for m in r['mcs']]
    out(f'{p}.eq_under_sigma', c['relaxed'] + c['eq_without_constraints'])
    out(f'{p}.relaxed_share_of_eq_sigma', pct(c['relaxed'], c['relaxed'] + c['eq_without_constraints']))
    out(f'{p}.mcs_total', len(mcs))
    if not mcs:
        return
    out(f'{p}.mcs_size1', pct(sum(len(m['removed']) == 1 for m in mcs), len(mcs)))
    out(f'{p}.mcs_per_pair_median_max', (st.median(len(r['mcs']) for r in rel), max(len(r['mcs']) for r in rel)))
    out(f'{p}.mcs_incomplete', sum(not r.get('mcs_complete', True) for r in rel))
    mins = [min(len(m['removed']) for m in r['mcs']) for r in rel]
    out(f'{p}.minimum_size_dist', dict(sorted(collections.Counter(mins).items())))
    out(f'{p}.relaxed_with_minimum_size1', pct(mins.count(1), len(mins)))
    kinds = collections.Counter(k for m in mcs for k in set(m['kinds']))
    out(f'{p}.mcs_containing_NN_UQ_IND_CHK', '/'.join(str(kinds[k]) for k in ('NN', 'UQ', 'IND', 'CHK')))
    out(f'{p}.mcs_CHK_share', pct(kinds['CHK'], len(mcs)))
    out(f'{p}.mcs_CHK_with_UQ', sum('CHK' in m['kinds'] and 'UQ' in m['kinds'] for m in mcs))
    val = collections.Counter(m.get('validation') for m in mcs)
    out(f'{p}.witness_validation', dict(val.most_common()))
    out(f'{p}.witness_invalid_after_relaxation_share', pct(val['invalid_after_relaxation'], len(mcs)))
    out(f'{p}.witness_nondeterministic_share', pct(val['nondeterministic'], len(mcs)))
    nv = collections.Counter(r.get('validation') for r in rs if r['status'] == 'neq_under_sigma')
    out(f'{p}.neq_validation', dict(nv.most_common()))
    out(f'{p}.neq_nondeterministic_share', pct(nv['nondeterministic'], c['neq_under_sigma']))
    times = [r['total_s'] for r in rs if r.get('total_s') is not None and r['status'] in ('relaxed', 'neq_under_sigma', 'eq_without_constraints')]
    out(f'{p}.time_median_p90_max', (round(st.median(times), 2), round(sorted(times)[int(0.9 * len(times))], 2), round(max(times), 1)))


def strengthen_numbers(b, recs):
    p = f'{b}.rq1str'
    c = collections.Counter(r['status'] for r in recs)
    out(f'{p}.pairs', len(recs))
    out(f'{p}.status', dict(c.most_common()))
    out(f'{p}.strengthened_share', pct(c['strengthened'], len(recs)))
    ok = [r for r in recs if r['status'] == 'strengthened']
    if not ok:
        return
    a2 = collections.Counter(len(r['alg2']['add']) for r in ok)
    out(f'{p}.alg2_size_dist', dict(sorted(a2.items())))
    out(f'{p}.alg2_size1_share', pct(a2[1], len(ok)))
    cheap = collections.Counter('+'.join(sorted(set(r['answers'][0]['kinds']))) for r in ok)
    out(f'{p}.cheapest_NN_only', cheap['NN'])
    out(f'{p}.cheapest_IND_NN', cheap['IND+NN'])
    out(f'{p}.cheapest_UQ=', cheap['UQ='])
    out(f'{p}.cheapest_with_CHK_alone_or_NN', cheap['CHK'] + cheap['CHK+NN'])
    out(f'{p}.pool_size_median', st.median(r['n_pool'] for r in recs if 'n_pool' in r))
    out(f'{p}.blocked_total', sum(r.get('blocked', 0) for r in recs if r['status'] in ('strengthened', 'no_admissible_answer', 'pool_insufficient')))
    out(f'{p}.blocked_in_no_admissible', sum(r.get('blocked', 0) for r in recs if r['status'] == 'no_admissible_answer'))
    out(f'{p}.multi_answer_pairs', sum(len(r['answers']) >= 2 for r in ok))


def e2_relax_numbers(b, recs):
    p = f'{b}.e2relax'
    out(f'{p}.pairs', len(recs))
    M = ['alg1', 'maxsmt', 'mcs_enum', 'b1_exhaustive']
    for m in M:
        rs = [r[m] for r in recs if isinstance(r.get(m), dict)]
        f = [x for x in rs if x.get('status') == 'found']
        if not rs:
            continue
        calls = [x['calls'] for x in f if x.get('calls') is not None]
        secs = sorted(x['secs'] for x in f if x.get('secs') is not None)
        out(f'{p}.{m}.solved', len(f))
        out(f'{p}.{m}.timeouts', sum(x.get('status') in TO for x in rs))
        if calls:
            out(f'{p}.{m}.calls_median', st.median(calls))
        if secs:
            out(f'{p}.{m}.secs_median_p90', (round(st.median(secs), 2), round(secs[int(0.9 * len(secs))], 2)))
    both = [r for r in recs if all((r.get(m) or {}).get('status') == 'found' for m in ('alg1', 'maxsmt', 'b1_exhaustive'))]
    if both:
        eq = sum(len(r['alg1']['answer']) == len(r['maxsmt']['answer']) for r in both)
        out(f'{p}.alg1_minimum_on_all3_solved', f'{eq} of {len(both)} ({pct(eq, len(both))})')


def e2_str_numbers(b, recs):
    p = f'{b}.e2str'
    out(f'{p}.pairs', len(recs))
    M = ['alg2', 'alg2_fixed', 'b1_exhaustive', 'b2_greedy', 'b5_add_all']
    st_ = lambda r, m: (r.get(m) or {}).get('status')
    for m in M:
        f = [r[m] for r in recs if st_(r, m) == 'found']
        out(f'{p}.{m}.found', len(f))
        out(f'{p}.{m}.timeouts', sum(st_(r, m) in TO for r in recs))
        out(f'{p}.{m}.inadmissible_all', sum(st_(r, m) == 'inadmissible' for r in recs))
        calls = [x['calls'] for x in f if x.get('calls') is not None]
        secs = sorted(x['secs'] for x in f if x.get('secs') is not None)
        if calls:
            out(f'{p}.{m}.calls_median', st.median(calls))
        if secs:
            out(f'{p}.{m}.secs_median_p90', (round(st.median(secs), 2), round(secs[int(0.9 * len(secs))], 1)))
    opt = [r for r in recs if st_(r, 'alg2') == 'found' or st_(r, 'b1_exhaustive') == 'found']
    out(f'{p}.optimum_pairs', len(opt))
    both = [r for r in recs if st_(r, 'alg2') == 'found' and st_(r, 'b1_exhaustive') == 'found']
    out(f'{p}.alg2_b1_both_found', len(both))
    out(f'{p}.alg2_b1_size_differ', sum(len(r['alg2']['answer']) != len(r['b1_exhaustive']['answer']) for r in both))
    def optsize(r):
        return len((r['alg2'] if st_(r, 'alg2') == 'found' else r['b1_exhaustive'])['answer'])
    for m in ('b2_greedy', 'b5_add_all'):
        f = [r for r in opt if st_(r, m) == 'found']
        out(f'{p}.{m}.on_optimum.found', len(f))
        out(f'{p}.{m}.on_optimum.optimal', sum(len(r[m]['answer']) == optsize(r) for r in f))
        out(f'{p}.{m}.on_optimum.larger', sum(len(r[m]['answer']) > optsize(r) for r in f))
        out(f'{p}.{m}.on_optimum.inadmissible', sum(st_(r, m) == 'inadmissible' for r in opt))
        out(f'{p}.{m}.on_optimum.inadmissible_share', pct(sum(st_(r, m) == 'inadmissible' for r in opt), len(opt)))
        out(f'{p}.{m}.found_outside_optimum', sum(st_(r, m) == 'found' for r in recs) - len(f))
        if f:
            out(f'{p}.{m}.on_optimum.size_median', st.median(len(r[m]['answer']) for r in f))
    b1t = [r for r in recs if st_(r, 'b1_exhaustive') in TO]
    a2t = [r for r in recs if st_(r, 'alg2') in TO]
    out(f'{p}.b1_timeouts_alg2_found', f"{sum(st_(r, 'alg2') == 'found' for r in b1t)} of {len(b1t)}")
    out(f'{p}.alg2_timeouts_b1_found', f"{sum(st_(r, 'b1_exhaustive') == 'found' for r in a2t)} of {len(a2t)}")
    excess = [len(r['b5_add_all']['answer']) - optsize(r) for r in opt if st_(r, 'b5_add_all') == 'found']
    out(f'{p}.b5_excess_atoms_median_on_optimum', st.median(excess) if excess else 'n/a')
    ratio = collections.defaultdict(list)
    for r in both:
        n = r.get('n_pool') or len(r.get('pool', []))
        k = '<=8' if n <= 8 else '9-15' if n <= 15 else '16-25' if n <= 25 else '>25'
        if r['alg2'].get('calls') and r['b1_exhaustive'].get('calls'):
            ratio[k].append(r['b1_exhaustive']['calls'] / r['alg2']['calls'])
    for k, v in ratio.items():
        v = sorted(v)
        out(f'{p}.b1_alg2_call_ratio.{k}', f'median {st.median(v):.1f} p90 {v[int(0.9 * len(v))]:.1f} n {len(v)}')


def main():
    for b in ('leetcode', 'bird_declared', 'bird_spotit'):
        rel = load(f'{b}_relax.jsonl')
        for bound in sorted({r['bound'] for r in rel}):
            relax_numbers(b, rel, bound)
        strengthen_numbers(b, load(f'{b}_strengthen.jsonl'))
        e2_relax_numbers(b, load(f'{b}_e2_relax.jsonl'))
        e2_str_numbers(b, load(f'{b}_e2_strengthen.jsonl'))
    if N3:
        n2 = {r['line']: r['status'] for r in load('leetcode_relax.jsonl') if r['bound'] == 2}
        n3 = {r['line']: r['status'] for r in read(N3) if r.get('bound', 3) == 3}
        out('leetcode.n3.eq0_at_N2_relaxed_at_N3', sum(n2.get(l) == 'eq_without_constraints' and s == 'relaxed' for l, s in n3.items()))
        eqs = [l for l, s in n2.items() if s in ('relaxed', 'eq_without_constraints')]
        out('leetcode.n3.eq_sigma_N2_neq_at_N3', f"{sum(n3.get(l) == 'neq_under_sigma' for l in eqs)} of {len(eqs)}")
        out('leetcode.n3.eq_sigma_N2_timeout_at_N3', sum(n3.get(l) == 'timeout' for l in eqs))


if __name__ == '__main__':
    main()
