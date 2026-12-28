# SPDX-License-Identifier: MIT
"""Cross-check PALAT's verdicts with SQLution (Ding et al., VLDB 2027), an independently
written bounded checker: another parser and planner (Calcite), another encoding
(U-expressions), the same solver family.

SQLution supports PRIMARY KEY, UNIQUE, NOT NULL and single-column FOREIGN KEY, but no CHECK
and no unsupported atoms, and it treats a nullable UNIQUE as a key; pairs whose constraints
need more are skipped. Its bound counts distinct rows, so its bound N covers ours.

Usage:
  python scripts/sqlution_check.py export BENCH RELAX.jsonl[.gz] IN.jsonl [--bound 2] [--kinds eq0 eq_sigma neq]
  (run tools/sqlution/Driver.java on IN.jsonl, see README)
  python scripts/sqlution_check.py report RELAX.jsonl[.gz] IN.jsonl RESULTS.tsv...
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
from random_check import read, table_order  # noqa: E402

KINDS = {'eq_without_constraints': 'eq0', 'relaxed': 'eq_sigma', 'neq_under_sigma': 'neq'}


def ddl(schema, atoms):
    """CREATE TABLE statements, or None if SQLution cannot express the atoms."""
    from flipsql import atoms as A
    if any(isinstance(a, A.Check) for a in atoms):
        return None
    not_null = {(a.table, a.column) for a in atoms if isinstance(a, A.NotNull)}
    out = []
    for t in table_order(schema, atoms):
        parts = []
        for c, ty in schema[t].items():
            ty = str(ty).upper()
            sql = 'DATE' if ty.startswith('DATE') else 'DECIMAL(20,4)' if ty in ('NUMERIC', 'FLOAT', 'REAL', 'DECIMAL', 'DOUBLE') \
                else 'VARCHAR(255)' if ty.startswith(('VARCHAR', 'TEXT', 'CHAR', 'ENUM')) else 'INTEGER'
            parts.append(f'{c} {sql}' + (' NOT NULL' if (t, c) in not_null else ''))
        primary = False
        for a in atoms:
            if isinstance(a, A.Unique) and a.table == t:
                if not a.nulls_distinct or any((t, c) not in not_null for c in a.columns):
                    return None
                parts.append(f"{'UNIQUE' if primary else 'PRIMARY KEY'} ({', '.join(a.columns)})")
                primary = True
        for a in atoms:
            if isinstance(a, A.Inclusion) and a.table == t:
                if len(a.columns) != 1:
                    return None
                parts.append(f'FOREIGN KEY ({a.columns[0]}) REFERENCES {a.ref_table} ({a.ref_columns[0]})')
        out.append(f"CREATE TABLE {t} ({', '.join(parts)});")
    return ' '.join(out)


def export(a):
    from flipsql.convert import convert, restrict
    pairs = [json.loads(line) for line in open(a.bench)]
    n = collections.Counter()
    with open(a.out, 'w') as f:
        for r in read(a.relax):
            kind = KINDS.get(r['status'])
            if r.get('bound') != a.bound or kind not in a.kinds:
                continue
            pair = pairs[r['line']]
            schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *pair['pair'])
            schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
            text = ddl(schema, [] if kind == 'eq0' else sigma)
            n[kind, 'exported' if text else 'constraints not expressible'] += 1
            if text:
                f.write(json.dumps({'id': f"{r['line']}/{kind}", 'sql0': pair['pair'][0], 'sql1': pair['pair'][1],
                                    'schema': text}) + '\n')
    print(dict(n))


def results(paths):
    out = {}
    for p in paths:
        for line in open(p):
            if line.startswith('RESULT\t'):
                _, key, bound, verdict, ms, note = (line.rstrip('\n') + '\t').split('\t')[:6]
                out[key] = (verdict, int(ms), note)
    return out


def report(a):
    res = results(a.results)
    table = collections.defaultdict(collections.Counter)
    for line in open(a.inp):
        key = json.loads(line)['id']
        table[key.split('/')[1]][res.get(key, ('missing',))[0]] += 1
    for kind, c in table.items():
        print(kind, sum(c.values()), dict(c.most_common()))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    e = sub.add_parser('export')
    e.add_argument('bench')
    e.add_argument('relax')
    e.add_argument('out')
    e.add_argument('--bound', type=int, default=2)
    e.add_argument('--kinds', nargs='+', default=['eq0', 'eq_sigma', 'neq'])
    r = sub.add_parser('report')
    r.add_argument('relax')
    r.add_argument('inp')
    r.add_argument('results', nargs='+')
    a = ap.parse_args()
    export(a) if a.cmd == 'export' else report(a)


if __name__ == '__main__':
    main()
