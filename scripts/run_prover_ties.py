# SPDX-License-Identifier: MIT
"""Prefer-Confirmed tie-break for Algorithm 2 (post-processing, no new search).

For every strengthened pair whose Algorithm 2 answer QED did not prove, run QED on the
other enumerated answers of the same (minimum) weight. A proved one is a Confirmed
minimum-weight answer (Theorem 4.1(a): its weight equals the bounded optimum, a lower
bound on every sufficient admissible set).

An alternative is skipped without calling QED when one of its added atoms is withheld
from QED (keys, foreign keys): a proof without that atom would make a proper subset of
the alternative sufficient, contradicting its subset-minimality, so it cannot be proved.

Usage: python scripts/run_prover_ties.py BENCH.jsonlines STRENGTHEN.jsonl[.gz] PROVER.jsonl[.gz] OUT.jsonl
           [--workers 16] [--timeout 120] [--dialect mysql|calcite] [--workdir DIR]
"""
import argparse
import collections
import gzip
import json
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import prover  # noqa: E402
from flipsql.candidates import template_pool  # noqa: E402
from flipsql.convert import convert, restrict  # noqa: E402


def jsonl(path):
    op = gzip.open if path.endswith('.gz') else open
    with op(path, 'rt') as f:
        return [json.loads(line) for line in f]


def prove_one(args):
    path, timeout = args
    t0 = time.time()
    return path, prover.prove(path, timeout=timeout), round(time.time() - t0, 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('strengthen')
    ap.add_argument('prover_out')
    ap.add_argument('out')
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--timeout', type=int, default=120)
    ap.add_argument('--dialect', default='mysql', choices=['mysql', 'calcite'])
    ap.add_argument('--workdir', default=None)
    args = ap.parse_args()

    pairs = [json.loads(line) for line in open(args.bench)]
    srows = [r for r in jsonl(args.strengthen) if r.get('status') == 'strengthened']
    proved = {p['line'] for p in jsonl(args.prover_out) if p['kind'] == 'eq_str' and p.get('result') == 'proved'}
    work = args.workdir or os.path.splitext(args.out)[0] + '_work'
    os.makedirs(work, exist_ok=True)
    if any(f.endswith('.json') for f in os.listdir(work)):
        sys.exit(f'{work} holds old .json files')

    meta, files, pair_info = {}, [], {}
    for r in srows:
        line = r['line']
        answers = r.get('answers') or []
        alg2 = set(r['alg2']['add'])
        w = min(len(a['add']) for a in answers) if answers else len(alg2)
        alts = [a['add'] for a in answers if len(a['add']) == w and set(a['add']) != alg2]
        pair_info[line] = dict(line=line, file=r.get('file'), weight=w, alg2=sorted(alg2),
                               alg2_proved=line in proved, n_ties=len(alts),
                               capped=r.get('stop') != 'complete' and all(len(a['add']) == w for a in answers))
        if line in proved or not alts:
            continue
        sql1, sql2 = pairs[line]['pair']
        assert [sql1, sql2] == list(r['pair'])
        conv = convert(pairs[line].get('constraint'))
        schema, sigma, _ = restrict(pairs[line]['schema'], conv.atoms, sql1, sql2)
        by_str = {str(a): a for a in sigma}
        pool = {str(a): a for a in template_pool(schema, sql1, sql2, sigma)}
        for k, add in enumerate(alts):
            name = f'tie_{line}_{k}'
            rec = dict(line=line, k=k, add=add)
            delta = [pool.get(s) or by_str.get(s) for s in add]
            if any(d is None for d in delta):
                meta[name] = {**rec, 'result': 'build error: atom not in pool'}
                continue
            try:
                tr = prover.translate(schema, sigma + [d for d in delta if d not in sigma], sql1, sql2,
                                      dialect=args.dialect)
            except prover.Unsupported as e:
                meta[name] = {**rec, 'result': f'unsupported: {e}'}
                continue
            withheld = sorted({s for s, _ in tr.dropped} & set(add))
            if withheld:
                meta[name] = {**rec, 'result': 'skipped: added atom withheld from QED', 'withheld': withheld}
                continue
            path = os.path.join(work, name + '.sql')
            with open(path, 'w') as f:
                f.write(tr.text)
            meta[name] = {**rec, 'dropped': tr.dropped}
            files.append(path)
    print(f'{len(srows)} strengthened pairs, {len(meta)} tied alternatives, {len(files)} to prove', flush=True)

    t0 = time.time()
    chunks = [files[i::args.workers] for i in range(args.workers)]
    with mp.get_context('fork').Pool(args.workers) as p:
        p.map(prover.parse_files, [c for c in chunks if c])
    print(f'parsed in {time.time() - t0:.0f}s', flush=True)
    todo = []
    for path in files:
        name = os.path.basename(path)[:-4]
        j = path[:-4] + '.json'
        if os.path.exists(j):
            todo.append((j, args.timeout))
        else:
            meta[name]['result'] = 'parse_error'
    with mp.get_context('fork').Pool(args.workers) as p:
        for j, res, secs in p.imap_unordered(prove_one, todo):
            meta[os.path.basename(j)[:-5]].update(result=res, prove_s=secs)

    by_line = collections.defaultdict(list)
    for m in meta.values():
        by_line[m['line']].append(m)
    with open(args.out, 'w') as f:
        for line, info in pair_info.items():
            ms = sorted(by_line.get(line, []), key=lambda m: m['k'])
            win = next((m['add'] for m in ms if m.get('result') == 'proved'), None)
            label = 'Confirmed' if info['alg2_proved'] or win else 'Bounded'
            f.write(json.dumps({**info, 'label': label, 'confirmed_tie': win,
                                'changed': win is not None, 'alts': ms}) + '\n')
    tally = collections.Counter(m['result'].split(':')[0] for m in meta.values())
    for k, v in sorted(tally.items()):
        print(f'  {k:16s} {v:6d}')
    n = len(pair_info)
    a2 = sum(i['alg2_proved'] for i in pair_info.values())
    ch = sum(1 for line in pair_info if any(m.get('result') == 'proved' for m in by_line.get(line, [])))
    print(f'pairs {n}: Alg2 answer Confirmed {a2}; Bounded -> Confirmed by tie-break {ch}; '
          f'Confirmed after tie-break {a2 + ch}')
    print(f'finished in {time.time() - t0:.0f}s')


if __name__ == '__main__':
    main()
