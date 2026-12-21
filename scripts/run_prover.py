# SPDX-License-Identifier: MIT
"""Unbounded confirmation with QED (experiment E5), with a calibration set.

Targets (bounded "equivalent" answers to confirm):
  eq0       pairs equivalent without constraints        -> QED on (Q1, Q2, {})
  eq_sigma  pairs equivalent only under Sigma (relaxed)  -> QED on (Q1, Q2, Sigma)
  eq_str    strengthened pairs (Algorithm 2's answer)    -> QED on (Q1, Q2, Sigma + Delta)
Calibration (non-equivalent with a DBMS-confirmed witness; QED must prove none):
  neg_sigma neq_under_sigma pairs                        -> QED on (Q1, Q2, Sigma)
  neg_mcs   every minimal relaxation M                   -> QED on (Q1, Q2, Sigma - M)

Usage: python scripts/run_prover.py BENCH RELAX.jsonl OUT.jsonl [--strengthen S.jsonl]
           [--bound 2] [--workers 48] [--timeout 120] [--only 1,2] [--kinds eq0,neg_mcs]
           [--dialect mysql|calcite] [--workdir DIR (must not hold old .json files)] [--shard K/N]
      (--only also takes @FILE)
"""
import argparse
import collections
import json
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import prover  # noqa: E402
from flipsql.candidates import template_pool  # noqa: E402
from flipsql.convert import convert, restrict  # noqa: E402


def cases_for(pair, row, srow, kinds):
    sql1, sql2 = pair['pair']
    conv = convert(pair.get('constraint'))
    schema, sigma, _ = restrict(pair['schema'], conv.atoms, sql1, sql2)
    by_str = {str(a): a for a in sigma}
    out = []
    st = row['status']
    if st == 'eq_without_constraints':
        out.append(('eq0', 0, []))
    elif st == 'relaxed':
        out.append(('eq_sigma', 0, sigma))
        for k, m in enumerate(row['mcs']):
            if m['validation'] == 'confirmed':
                out.append(('neg_mcs', k, [a for a in sigma if str(a) not in set(m['removed'])]))
    elif st == 'neq_under_sigma' and row.get('validation') == 'confirmed':
        out.append(('neg_sigma', 0, sigma))
    if srow is not None and srow.get('status') == 'strengthened':
        pool = {str(a): a for a in template_pool(schema, sql1, sql2, sigma)}
        delta = [pool.get(s) or by_str.get(s) for s in srow['alg2']['add']]
        if all(d is not None for d in delta):
            out.append(('eq_str', 0, sigma + [d for d in delta if d not in sigma]))
    return schema, [c for c in out if c[0] in kinds]


def prove_one(args):
    path, timeout = args
    t0 = time.time()
    return path, prover.prove(path, timeout=timeout), round(time.time() - t0, 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--strengthen', default=None)
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--workers', type=int, default=48)
    ap.add_argument('--timeout', type=int, default=120)
    ap.add_argument('--only', default=None)
    ap.add_argument('--kinds', default='eq0,eq_sigma,eq_str,neg_sigma,neg_mcs')
    ap.add_argument('--workdir', default=None)
    ap.add_argument('--dialect', default='mysql', choices=['mysql', 'calcite'])
    ap.add_argument('--keys', action='store_true', help='pass UNIQUE keys to QED (unsound, see prover.py)')
    ap.add_argument('--shard', default=None, metavar='K/N', help='run only the K-th of N interleaved parts of the pairs')
    args = ap.parse_args()
    from flipsql import runner

    kinds = set(args.kinds.split(','))
    only = runner.parse_only(args.only)
    only = None if only is None else set(only)
    pairs = [json.loads(line) for line in open(args.bench)]
    srows = {}
    if args.strengthen:
        srows = {r['line']: r for r in map(json.loads, open(args.strengthen)) if r.get('bound', args.bound) == args.bound}
    rows = [r for r in map(json.loads, open(args.relax))
            if r['bound'] == args.bound and (only is None or r['line'] in only)]
    rows = runner.shard(rows, args.shard)
    work = args.workdir or os.path.splitext(args.out)[0] + '_work'
    os.makedirs(work, exist_ok=True)

    meta, files = {}, []
    for r in rows:
        try:
            schema, cases = cases_for(pairs[r['line']], r, srows.get(r['line']), kinds)
        except Exception as e:  # noqa: BLE001
            meta[f"err_{r['line']}"] = dict(line=r['line'], kind='?', result=f'build error: {type(e).__name__}')
            continue
        for kind, k, atoms in cases:
            name = f"{kind}_{r['line']}_{k}"
            rec = dict(line=r['line'], kind=kind, k=k, file=r.get('file'), status=r['status'],
                       n_atoms=len(atoms), verieql=r.get('verieql'))
            try:
                tr = prover.translate(schema, atoms, *pairs[r['line']]['pair'], dialect=args.dialect, keys=args.keys)
            except prover.Unsupported as e:
                meta[name] = {**rec, 'result': f'unsupported: {e}'}
                continue
            path = os.path.join(work, name + '.sql')
            with open(path, 'w') as f:
                f.write(tr.text)
            meta[name] = {**rec, 'dropped': tr.dropped}
            files.append(path)
    print(f'{len(rows)} pairs, {len(meta)} cases, {len(files)} to parse', flush=True)

    t0 = time.time()
    chunks = [files[i::args.workers] for i in range(args.workers)]
    with mp.get_context('fork').Pool(args.workers) as pool:
        pool.map(prover.parse_files, [c for c in chunks if c])
    print(f'parsed in {time.time() - t0:.0f}s', flush=True)
    todo = []
    for path in files:
        name = os.path.basename(path)[:-4]
        j = path[:-4] + '.json'
        if os.path.exists(j):
            todo.append((j, args.timeout))
        else:
            meta[name]['result'] = 'parse_error'
    with mp.get_context('fork').Pool(args.workers) as pool:
        for j, res, secs in pool.imap_unordered(prove_one, todo):
            name = os.path.basename(j)[:-5]
            meta[name].update(result=res, prove_s=secs)
    with open(args.out, 'w') as f:
        for rec in meta.values():
            f.write(json.dumps(rec) + '\n')
    tally = collections.Counter((m['kind'], m['result'].split(':')[0]) for m in meta.values())
    for k, v in sorted(tally.items()):
        print(f'  {k[0]:10s} {k[1]:14s} {v:6d}')
    print(f'finished in {time.time() - t0:.0f}s')


if __name__ == '__main__':
    main()
