# SPDX-License-Identifier: MIT
"""Targeted re-runs of experiments downstream of relaxation after revalidation (D29).

A line is re-run when its relaxation record changed (status, witness validations,
minimal relaxations) or its encoding is affected by the fixes X6-X8
(revalidate_relax.affected), and it is a target of the experiment in the new
relaxation file. Records of lines that are no longer targets are dropped.

  python scripts/targeted.py plan  KIND BENCH OLD_RELAX NEW_RELAX [--bound 2]   -> line list
  python scripts/targeted.py merge KIND OLD_OUT RERUN_OUT NEW_RELAX OUT [--bound 2]

KIND: strengthen | e2_strengthen | e2_relax | prover
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

TARGETS = {
    'strengthen': {'neq_under_sigma'},
    'e2_strengthen': {'neq_under_sigma'},
    'e2_relax': {'relaxed'},
    'prover': {'neq_under_sigma', 'relaxed', 'eq_without_constraints'},
}


def _records(path, bound):
    return {r['line']: r for r in map(json.loads, open(path)) if r.get('bound', bound) == bound}


def _signature(r):
    mcs = sorted((tuple(e['removed']), e.get('validation')) for e in r.get('mcs', []))
    return (r.get('status'), r.get('validation'), tuple(r.get('sigma', [])), tuple(mcs))


def targets(kind, relax, bound):
    return {i for i, r in _records(relax, bound).items() if r.get('status') in TARGETS[kind]}


def plan(kind, bench, old_relax, new_relax, bound):
    from revalidate_relax import affected
    pairs = [json.loads(line) for line in open(bench)]
    old, new = _records(old_relax, bound), _records(new_relax, bound)
    changed = {i for i in new if i not in old or _signature(old[i]) != _signature(new[i])}
    changed |= {i for i in new if affected(pairs[i])}
    return sorted(changed & targets(kind, new_relax, bound))


def merge(kind, old_out, rerun_out, new_relax, out, bound):
    keep = targets(kind, new_relax, bound)
    rerun = [json.loads(line) for line in open(rerun_out)]
    redone = {r['line'] for r in rerun}
    kept = [r for r in map(json.loads, open(old_out)) if r['line'] in keep and r['line'] not in redone]
    for r in rerun:
        r['rerun'] = True
    recs = sorted(kept + rerun, key=lambda r: (r['line'], r.get('kind', ''), r.get('k', 0), r.get('bound', 0)))
    with open(out, 'w') as f:
        for r in recs:
            f.write(json.dumps(r, default=str) + '\n')
    missing = keep - {r['line'] for r in recs}
    print(f'{out}: {len(kept)} kept, {len(rerun)} re-run, {len(missing)} targets without a record')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('action', choices=['plan', 'merge'])
    ap.add_argument('kind', choices=sorted(TARGETS))
    ap.add_argument('files', nargs='+')
    ap.add_argument('--bound', type=int, default=2)
    args = ap.parse_args()
    if args.action == 'plan':
        print(','.join(map(str, plan(args.kind, *args.files, args.bound))))
    else:
        merge(args.kind, *args.files, args.bound)


if __name__ == '__main__':
    main()
