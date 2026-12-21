# SPDX-License-Identifier: MIT
"""E9: which rewrites does each declared constraint protect?

A relaxed pair (equivalent under Sigma, not without it) is a rewrite that relies on the
schema. Dropping one declared constraint c (ALTER TABLE ... DROP CONSTRAINT, with CASCADE
for a key that foreign keys reference) removes the atoms that only c contributes. The
rewrite breaks iff some minimal relaxation lies inside those atoms; it counts only when
that relaxation's witness was confirmed on the DBMS (the witness satisfies every
remaining constraint and separates the queries). A relaxation whose witness the DBMS
rejects because the query became illegal (MySQL 1055: a key no longer determines a
GROUP BY column) is reported separately.

Usage: python scripts/summarize_e9.py BENCH RELAX [--bound 2] [--top 15]
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from flipsql.convert import convert  # noqa: E402


def ddl(c):
    """A short DDL-like name for a VeriEQL constraint dict."""
    op, args = next(iter(c.items()))
    col = lambda a: a['value'].replace('__', '.')  # noqa: E731
    if op == 'primary':
        cols = [col(a) for a in args]
        return 'PRIMARY KEY ' + cols[0].split('.')[0] + '(' + ', '.join(x.split('.')[1] for x in cols) + ')'
    if op == 'foreign':
        return f'FOREIGN KEY {col(args[0])} -> {col(args[1])}'
    if op == 'not_null':
        return f'{col(args)} NOT NULL'
    return f'CHECK {op}{json.dumps(args)[:60]}'


def kind(c):
    return {'primary': 'primary key', 'foreign': 'foreign key', 'not_null': 'not null'}.get(next(iter(c)), 'check')


def drops(constraints):
    """For each declared constraint, the atom names that dropping it (with CASCADE) removes."""
    atoms = [{str(a) for a in convert([c]).atoms} for c in constraints]
    out = []
    for i, c in enumerate(constraints):
        group = {i}
        if 'primary' in c:  # CASCADE: foreign keys that reference these columns
            cols = {a['value'] for a in c['primary']}
            group |= {j for j, d in enumerate(constraints) if 'foreign' in d and d['foreign'][1]['value'] in cols}
        others = set().union(*(atoms[j] for j in range(len(constraints)) if j not in group))
        out.append(set().union(*(atoms[j] for j in group)) - others)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--top', type=int, default=15)
    args = ap.parse_args()
    pairs = [json.loads(line) for line in open(args.bench)]
    recs = [r for r in map(json.loads, open(args.relax))
            if int(r['bound']) == args.bound and r['status'] == 'relaxed']
    single, illegal, joint, unconfirmed = set(), set(), set(), set()
    protects = collections.defaultdict(set)  # (source, ddl) -> lines it protects
    by_kind = collections.defaultdict(set)
    n_protecting = collections.Counter()
    for r in recs:
        pair = pairs[int(r['line'])]
        cons = pair.get('constraint') or []
        source = os.path.basename(pair.get('file') or '') or 'schema'
        mcs = r.get('mcs', [])
        good = [set(e['removed']) for e in mcs if e.get('validation') == 'confirmed']
        bad = [set(e['removed']) for e in mcs if e.get('validation') == 'invalid_after_relaxation']
        if not good and not bad:
            unconfirmed.add(r['line'])
            continue
        hit = False
        for c, removed in zip(cons, drops(cons)):
            if any(m <= removed for m in good):
                protects[(source, ddl(c))].add(r['line'])
                by_kind[kind(c)].add(r['line'])
                n_protecting[r['line']] += 1
                hit = True
            elif any(m <= removed for m in bad):
                illegal.add(r['line'])
        if hit:
            single.add(r['line'])
        elif r['line'] not in illegal:
            joint.add(r['line'])
    n = len(recs)
    pct = lambda k: f'{k} ({100 * k / max(n, 1):.1f}%)'  # noqa: E731
    print(f'# {args.relax}: {n} relaxed pairs at bound {args.bound}')
    print(f'  broken by dropping one declared constraint (confirmed witness): {pct(len(single))}')
    print(f'  only made illegal by one drop (MySQL 1055), not broken:         {pct(len(illegal - single))}')
    print(f'  broken only by dropping two or more constraints together:       {pct(len(joint))}')
    print(f'  no confirmed or illegal relaxation witness:                     {pct(len(unconfirmed))}')
    print(f'  declared constraints whose drop breaks a pair, per pair: '
          f'{dict(sorted(collections.Counter(n_protecting.values()).items()))}')
    print('  pairs broken by dropping a constraint of each kind:')
    for k, v in sorted(by_kind.items(), key=lambda kv: -len(kv[1])):
        print(f'    {k:12s} {len(v)}')
    print(f'  top constraints by rewrites protected (source, constraint, pairs, example lines):')
    for (src, name), lines in sorted(protects.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:args.top]:
        ex = ','.join(map(str, sorted(map(int, lines))[:5]))
        print(f'    {len(lines):5d}  {src:20s} {name:50s} {ex}')


if __name__ == '__main__':
    main()
