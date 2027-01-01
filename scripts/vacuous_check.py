# SPDX-License-Identifier: MIT
"""A limit of result-admissibility (Definition 2.3; supplement, Part IV, "Vacuous answers for aggregates").

An aggregate without GROUP BY returns a row even if its input is empty, so result-admissibility always holds for it. For every
strengthened pair in which both queries are such aggregates, this script replaces each aggregate by the rows it reads
(SELECT COUNT(A) FROM T WHERE B > 5 becomes SELECT 1 FROM T WHERE B > 5) and asks the solver whether some database with
at most BOUND rows per table satisfies Sigma and the answer and lets a row reach one of the two aggregates. If not,
the answer is vacuous. In this case, the other answers listed for the pair are tested as well.

The summary also covers the rerun of strengthening with a stricter test (results/checks/strict_*). It contains the non-equivalent
pairs whose two queries are such aggregates; FLIP_STRICT_ADM=1 switches the test on in scripts/run_strengthen_benchmark.py.

Usage: python scripts/vacuous_check.py BENCH.jsonlines STRENGTHEN.jsonl OUT.jsonl [--bound 2]
       python scripts/vacuous_check.py --summarize [RESULTS_DIR]
"""
import argparse
import collections
import glob
import gzip
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))


def check(task):
    from flipsql import FlipChecker
    from flipsql.aggregate_input import input_query
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    pair, rec, bound, timeout_ms = task['pair'], task['rec'], task['bound'], task['timeout_ms']
    t0 = time.time()
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *pair['pair'])
    pool = {str(a): a for a in template_pool(schema, *pair['pair'], sigma)}
    checker = FlipChecker(schema, *map(input_query, pair['pair']), list(sigma) + list(pool.values()), bound=bound,
                          timeout_ms=timeout_ms)

    def reached(add):
        try:
            return checker.admissible(list(sigma) + [pool[a] for a in add]) is not None
        except TimeoutError:
            return None
    first = reached(rec['alg2']['add'])
    yield {'vacuous': None if first is None else not first}
    if first is False:
        yield {'answers': [{'add': a['add'], 'reached': reached(a['add'])} for a in rec['answers']]}
    yield {'total_s': round(time.time() - t0, 3)}


def read(path):
    with (gzip.open(path, 'rt') if path.endswith('.gz') else open(path)) as f:
        return [json.loads(line) for line in f]


def summarize(results):
    for path in sorted(glob.glob(os.path.join(results, 'checks', 'vacuous_*.jsonl.gz'))):
        bench, bound = re.fullmatch(r'vacuous_(.*)_M(\d)\.jsonl\.gz', os.path.basename(path)).groups()
        every = read(os.path.join(results, f'{bench}_strengthen.jsonl.gz'))
        strong = sum(r['status'] == 'strengthened' for r in every)
        recs = read(path)
        vacuous = [r for r in recs if r.get('vacuous')]
        useful = [r for r in vacuous if any(a['reached'] for a in r.get('answers', []))]
        none = [r for r in vacuous if r.get('answers') and all(a['reached'] is False for a in r['answers'])]
        same = [r for r in useful if min(len(a['add']) for a in r['answers'] if a['reached']) <= len(r['add'])]
        kinds = collections.Counter('+'.join(sorted({a.split('(')[0] for a in r['add']})) for r in vacuous)
        print(f'# {bench}, at most {bound} rows per table')
        print(f'  non-equivalent pairs {len(every)}, strengthened {strong} ({100 * strong / len(every):.1f}%)')
        print(f'  both queries are aggregates without GROUP BY: {len(recs)}, undecided {sum(r.get("vacuous") is None for r in recs)}')
        print(f'  vacuous answer: {len(vacuous)} ({100 * len(vacuous) / strong:.1f}% of the strengthened pairs); kinds {dict(kinds.most_common())}')
        print(f'  another listed answer is not vacuous: {len(useful)}, of the same size: {len(same)}')
        print(f'  every listed answer is vacuous: {len(none)}, of these with a complete list: {sum(r["stop"] == "complete" for r in none)}; '
              f'undecided: {len(vacuous) - len(useful) - len(none)}')
        print(f'  strengthened without these {len(none)} pairs: {100 * (strong - len(none)) / len(every):.1f}%')
    for path in sorted(glob.glob(os.path.join(results, 'checks', 'strict_*.jsonl.gz'))):
        bench = re.fullmatch(r'strict_(.*)\.jsonl\.gz', os.path.basename(path)).group(1)
        old = {r['line']: r for r in read(os.path.join(results, f'{bench}_strengthen.jsonl.gz'))}
        new = {r['line']: r for r in read(path)}
        was = {r['line'] for r in read(os.path.join(results, 'checks', f'vacuous_{bench}_M2.jsonl.gz')) if r['vacuous']}
        merged = [new.get(i, r) for i, r in old.items()]
        strong = sum(r['status'] == 'strengthened' for r in merged)
        print(f'# {bench}, strengthening with the stricter test')
        print(f'  pairs of two aggregates without GROUP BY: {len(new)}, {dict(collections.Counter(r["status"] for r in new.values()))}')
        print(f'  of the {len(was)} pairs with a vacuous answer: {dict(collections.Counter(new[i]["status"] for i in was))}')
        print(f'  strengthened, all non-equivalent pairs: {strong} of {len(merged)} ({100 * strong / len(merged):.1f}%)')


def main():
    from flipsql import runner
    from flipsql.aggregate_input import input_query
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('strengthen')
    ap.add_argument('out')
    ap.add_argument('--bound', type=int, default=2)
    runner.add_arguments(ap, workers=20, timeout=1200, only=False)
    a = ap.parse_args()
    runner.set_dialect(a.bench)
    pairs = [json.loads(line) for line in open(a.bench)]
    tasks = [{'pair': pairs[r['line']], 'rec': r, 'bound': a.bound, 'timeout_ms': a.timeout * 1000 // 4} for r in read(a.strengthen)
             if r['status'] == 'strengthened' and r['alg2'].get('add') and all(map(input_query, pairs[r['line']]['pair']))]
    runner.run(tasks, check, a.out, workers=a.workers, timeout=a.timeout, key=lambda t: t['rec']['line'],
               record_key=lambda r: r['line'], shard_spec=a.shard, resume=a.resume,
               decorate=lambda t, r: r.update(line=t['rec']['line'], file=t['pair'].get('file'), add=t['rec']['alg2']['add'],
                                              stop=t['rec'].get('stop')))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--summarize']:
        summarize(sys.argv[2] if len(sys.argv) > 2 else 'results')
    else:
        main()
