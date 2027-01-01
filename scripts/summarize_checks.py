# SPDX-License-Identifier: MIT
"""The checks of the final version (RQ5; supplement, Part III, "Final check"), from results/checks/:
  random_*       random_check.py      both queries of every pair on random databases
  rows_*         output_check.py      rows of the formula against the rows of the DBMS
  renamed_*      rename_check.py      answers before and after renaming all tables and columns
  constraints_*  constraint_check.py  constraints judged by the formula, by Python and by the DBMS

Usage: python scripts/summarize_checks.py [RESULTS_DIR]
"""
import collections
import glob
import gzip
import json
import os
import sys


def show(name, counts, end=''):
    """One benchmark: its numbers, a few per line."""
    items = [f'{k}: {v}' for k, v in counts.items()]
    for i in range(0, len(items), 3):
        print(f'  {name + ":" if i == 0 else "":15}', '; '.join(items[i:i + 3]) + (end if i + 3 >= len(items) else ''))


def load(d, prefix):
    """(benchmark, records) for every file of one check."""
    for path in sorted(glob.glob(os.path.join(d, 'checks', f'{prefix}_*.jsonl.gz'))):
        with gzip.open(path, 'rt') as f:
            yield os.path.basename(path)[len(prefix) + 1:-len('.jsonl.gz')], [json.loads(line) for line in f]


def random_databases(d):
    print('# random databases: pairs reported as equivalent at N = 2')
    total, seen = collections.Counter(), set()
    for bench, recs in load(d, 'random'):
        c = collections.Counter()
        for r in recs:
            if r['kind'] == 'neq':  # reported as not equivalent; the witness is the proof
                continue
            if bench.startswith('bird') and r['kind'] == 'eq0':  # the same answer with both constraint sets
                if r['line'] in seen:
                    continue
                seen.add(r['line'])
            c['answers'] += 1
            if r['status'] == 'inconclusive':
                c['rejected by the DBMS'] += 1
                continue
            c['tested'] += 1
            c['separated with at most 2 rows per table'] += r['status'] == 'differs_small'
            c['separated with 3 to 5 rows per table'] += r['status'] == 'differs_large'
            c['no table, so no random database'] += not any(r['tested'].get(k) for k in ('small', 'large'))
        total.update(c)
        show(bench, c)
    show('all', total)
    print(f"  separated by 3 to 5 rows: {100 * total['separated with 3 to 5 rows per table'] / total['tested']:.1f}%")


def rows(d):
    print('# rows of the formula against the DBMS')
    total = collections.Counter()
    for bench, recs in load(d, 'rows'):
        c = collections.Counter()
        for r in recs:
            if r['status'] in ('agrees', 'wrong rows'):
                c['pairs'] += 1
                c['pairs with a difference'] += r['status'] == 'wrong rows'
            c['equal'] += r.get('counts', {}).get('equal', 0)
            c['different'] += r.get('counts', {}).get('wrong rows', 0)
        total.update(c)
        show(bench, c, f" (lines {', '.join(str(r['line']) for r in recs if r['status'] == 'wrong rows')})" if c['different'] else '')
    show('all', total)


def renamed(d):
    print('# answers (status and minimal relaxations) after renaming all tables and columns')
    total = collections.Counter()
    for bench, recs in load(d, 'renamed'):
        by, c = collections.defaultdict(dict), collections.Counter({'same': 0, 'DIFFERENT': 0})
        for r in recs:
            by[r['line']][r['renamed']] = (r['status'], r.get('removed'))
        for old, new in ((x[False], x[True]) for x in by.values()):
            if {old[0], new[0]} & {'timeout', 'crash'}:
                c['time limit'] += 1
                continue
            c['same' if old == new else 'DIFFERENT'] += 1
            c['of these unsupported with both names'] += old == new and old[0].startswith('unsupported')
        total.update(c)
        show(bench, c)
    show('all', total)


def constraints(d):
    print('# constraints judged by the formula, by Python and by the DBMS')
    total = collections.Counter()
    for bench, recs in load(d, 'constraints'):
        c = collections.Counter(r['status'] for r in recs)
        total.update(c)
        show(bench, c)
    show('all', total)


if __name__ == '__main__':
    results = sys.argv[1] if len(sys.argv) > 1 else 'results'
    for check in (random_databases, rows, renamed, constraints):
        check(results)
