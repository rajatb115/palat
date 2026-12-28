# SPDX-License-Identifier: MIT
"""Do the answers depend on names? Every table and column of a pair gets a random new name, in the
schema, the constraints and both queries; status and minimal relaxations must not change. A rule
written for particular benchmark queries would fail this. (Names that are also SQL words, such as
DATE, stay as they are, because a renamed query would mean something else.)

Usage: python scripts/rename_check.py BENCH LINES|all OUT.jsonl --dbms D [--sample 400] [--seed 0]
    [--bound 2] [--workers 16] [--timeout 300] [--shard K/N] [--resume]
"""
import argparse
import collections
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
SQL_WORDS = set('''DATE TIME YEAR MONTH DAY HOUR MINUTE SECOND TIMESTAMP DATETIME RANK COUNT SUM AVG MIN MAX LEFT RIGHT ROUND MOD ABS
    VALUE VALUES NAME TYPE STATUS ORDER GROUP USER KEY INDEX TABLE COLUMN LEVEL POSITION FIRST LAST NEXT ROW ROWS NUMBER RESULT END START
    CASE WHEN THEN ELSE IF NULL TRUE FALSE AND OR NOT IN IS ON AS BY SET SETS ALL ANY FROM WHERE SELECT DISTINCT HAVING LIMIT OFFSET UNION
    INTERVAL FORMAT LENGTH REPLACE INSERT CHAR TEXT INT INTEGER REAL FLOAT DECIMAL NUMERIC BOOLEAN VARCHAR ENUM CURRENT_DATE LANGUAGE'''.split())


def words(constraint):
    """The strings of a constraint that name columns: 'TABLE__COLUMN'."""
    if isinstance(constraint, dict):
        for v in constraint.values():
            yield from words(v)
    elif isinstance(constraint, list):
        for v in constraint:
            yield from words(v)
    elif isinstance(constraint, str) and '__' in constraint:
        yield constraint


def rename(pair, rng):
    """(renamed pair, mapping old -> new)."""
    names = {t.upper() for t in pair['schema']} | {c.upper() for cols in pair['schema'].values() for c in cols}
    names |= {x.upper() for w in words(pair.get('constraint') or []) for x in w.split('__')}
    new, taken = {}, set()
    for x in sorted(names):
        if x in SQL_WORDS or not re.fullmatch(r'[A-Z_]\w*', x):
            new[x] = x
            continue
        while True:
            y = 'Q' + ''.join(rng.choice('BCDFGHJKLMNPQRSTVWXZ') for _ in range(7))
            if y not in taken:
                break
        taken.add(y)
        new[x] = y

    def word(m):
        return m.group(0) if m.group(0)[0] in '\'"' else new.get(m.group(0).upper(), m.group(0))

    def tree(c):
        if isinstance(c, dict):
            return {k: tree(v) for k, v in c.items()}
        if isinstance(c, list):
            return [tree(v) for v in c]
        return '__'.join(new[x.upper()] for x in c.split('__')) if isinstance(c, str) and '__' in c else c
    out = dict(pair)
    out['schema'] = {new[t.upper()]: {new[c.upper()]: ty for c, ty in cols.items()} for t, cols in pair['schema'].items()}
    out['constraint'] = tree(pair.get('constraint') or [])
    out['pair'] = [re.sub(r"'(?:[^']|'')*'|\"[^\"]*\"|[A-Za-z_]\w*", word, q) for q in pair['pair']]
    return out, new


def check(task):
    """The answer for the pair, or for the renamed pair, with the constraints as sets of words. Each runs in
    a process of its own: Z3 can be much slower on the second pair of a process."""
    from run_relax_benchmark import relax_pair
    pair, opt = task['pair'], task['opt']
    os.environ['FLIP_DBMS'] = opt['dbms']
    other, new = rename(pair, random.Random(f"{opt['seed']}/{task['line']}"))
    new = {} if task['renamed'] else new

    def words_of(atom):  # atoms are printed with sorted columns
        atom = re.sub(r'(?<!\')\b[A-Za-z_]\w*\b(?!\')', lambda x: new.get(x.group(0).upper(), x.group(0)), atom)
        return ''.join(sorted(atom))
    try:
        r = relax_pair(other if task['renamed'] else pair, opt['bound'], 64, 60000, opt['dbms'], 10000)
    except TimeoutError:
        return {'status': 'timeout'}
    return {'status': r['status'], 'removed': sorted(sorted(map(words_of, e['removed'])) for e in r.get('mcs', []))}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('lines')
    ap.add_argument('out')
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--sample', type=int, default=400)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--bound', type=int, default=2)
    runner.add_arguments(ap, workers=16, timeout=300, only=False)
    a = ap.parse_args()
    pairs = [json.loads(line) for line in open(a.bench)]
    lines = list(range(len(pairs))) if a.lines == 'all' else runner.parse_only(a.lines)
    if len(lines) > a.sample:
        lines = sorted(random.Random(a.seed).sample(lines, a.sample))
    opt = {k: getattr(a, k) for k in ('dbms', 'seed', 'bound')}
    runner.run([{'line': i, 'pair': pairs[i], 'opt': opt, 'renamed': k} for i in lines for k in (False, True)], check, a.out, workers=a.workers, timeout=a.timeout,
               key=lambda t: (t['line'], t['renamed']), record_key=lambda r: (r['line'], r['renamed']),
               decorate=lambda t, r: r.update(line=t['line'], renamed=t['renamed'], file=t['pair'].get('file')), shard_spec=a.shard, resume=a.resume, progress=100)
    by = collections.defaultdict(dict)
    for r in map(json.loads, open(a.out)):
        by[r['line']][r['renamed']] = r
    late = [i for i, d in by.items() if any(x['status'] in ('timeout', 'crash') for x in d.values())]
    differ = [i for i, d in by.items() if i not in late and (d[False]['status'], d[False]['removed']) != (d[True]['status'], d[True]['removed'])]
    print(f'{len(by)} pairs: {len(by) - len(late) - len(differ)} same, {len(differ)} DIFFERENT {differ[:20]}, {len(late)} without an answer in time {late[:20]};',
          dict(collections.Counter(d[False]['status'] for d in by.values())))


if __name__ == '__main__':
    main()
