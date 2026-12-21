# SPDX-License-Identifier: MIT
"""Bring a relaxation result file up to date with the current encoder and validation.

Fixes X6-X8 change the encoding only of pairs with EXCEPT, GROUP BY together with
LIMIT/OFFSET/FETCH, or an aggregate together with ORDER BY/LIMIT ("affected"); those
pairs are listed for a full re-run (run_relax_benchmark.py --only) and kept, marked
revalidated=pending_rerun, until --merge replaces them. For every other
record the solver results stand, and this script
  * re-applies the query guards (rewrite.reject_misencoded) -> unsupported_query;
  * for SQLite, the bare-column check -> nondeterministic;
  * re-validates every stored witness with the current validation (tie-breaks for
    top-level ORDER BY, row-order permutations).
minimum_validation is dropped: the minimum's witness is not stored (and nothing reads it).

Usage:
  python scripts/revalidate_relax.py BENCH RELAX OUT --dbms D [--workers 16] [--affected AFFECTED.txt]
      [--rerun LINES.txt] [--shard K/N]
  python scripts/revalidate_relax.py --merge OUT RERUN      (replace records by (line, bound))
"""
import argparse
import collections
import json
import multiprocessing as mp
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

AGG = re.compile(r'\b(COUNT|SUM|AVG|MIN|MAX)\s*\(', re.I)


def _order_by_computed_alias(q):
    """X11: an ORDER BY key naming a computed SELECT item by alias or position."""
    try:
        import mo_sql_parsing
        from flipsql.rewrite import order_by_expressions
        return order_by_expressions(mo_sql_parsing.parse(q))[1] > 0
    except Exception:  # noqa: BLE001  (unparsable here: decide conservatively)
        return bool(re.search(r'\bORDER\s+BY\b', q.upper()))


def affected(pair, fixes=('X6', 'X7', 'X8', 'X9', 'X10', 'X11')):
    """Pairs whose encoding the fixes can change. ``fixes`` restricts the check to some of
    them (e.g. ('X11',) for results made after X6-X10)."""
    if 'X11' in fixes and any(_order_by_computed_alias(q) for q in pair['pair']):
        return True
    if not set(fixes) & {'X6', 'X7', 'X8', 'X9', 'X10'}:
        return False
    for q in pair['pair']:
        u = q.upper()
        if re.search(r'\bEXCEPT\b', u):
            return True
        limited = re.search(r'\b(LIMIT|OFFSET|FETCH)\b', u)
        if limited and re.search(r'\bGROUP\s+BY\b', u):
            return True
        if AGG.search(u) and (limited or re.search(r'\bORDER\s+BY\b', u)):
            return True
    return False


def bare_only(args):
    """Re-apply only the SQLite bare-column check (used after that check was widened)."""
    rec, pair, dbms = args
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql.convert import convert, restrict
    rec = dict(rec)
    if rec.get('status') not in ('neq_under_sigma', 'relaxed', 'eq_without_constraints', 'timeout'):
        return rec
    sql1, sql2 = pair['pair']
    conv = convert(pair.get('constraint'))
    schema, sigma, _ = restrict(pair['schema'], conv.atoms, sql1, sql2)
    try:
        ch = FlipChecker(schema, sql1, sql2, sigma, bound=1)
    except UnsupportedPair:
        return rec
    if ch.bare_column:
        for k in ('witness', 'validation', 'mcs', 'minimum', 'minimum_validation', 'mcs_complete',
                  'validation_error'):
            rec.pop(k, None)
        rec['status'] = 'nondeterministic'
        rec['error'] = ch.bare_column
        rec['revalidated'] = 'bare_column'
    return rec


def revalidate(args):
    rec, pair, dbms = args
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql.convert import convert, restrict
    from run_relax_benchmark import witness_check

    rec = dict(rec)
    if rec.get('status') in ('unsupported_constraint', 'nondeterministic') and 'sigma' not in rec:
        return rec
    sql1, sql2 = pair['pair']
    conv = convert(pair.get('constraint'))
    schema, sigma, _ = restrict(pair['schema'], conv.atoms, sql1, sql2)
    try:
        ch = FlipChecker(schema, sql1, sql2, sigma, bound=1)
    except UnsupportedPair as e:
        if rec.get('status') != 'unsupported_query':
            for k in ('witness', 'validation', 'mcs', 'minimum', 'minimum_validation', 'mcs_complete',
                      'validation_error'):
                rec.pop(k, None)
            rec['status'] = 'unsupported_query'
            rec['error'] = str(e)[:300]
            rec['revalidated'] = 'guard'
        return rec
    if rec.get('status') == 'unsupported_query':
        return rec  # failed later in the original run (e.g. verifier); unchanged
    if dbms == 'sqlite' and ch.bare_column:
        for k in ('witness', 'validation', 'mcs', 'minimum', 'minimum_validation', 'mcs_complete',
                  'validation_error'):
            rec.pop(k, None)
        rec['status'] = 'nondeterministic'
        rec['error'] = ch.bare_column
        rec['revalidated'] = 'bare_column'
        return rec
    check = witness_check(ch.schema, sql1, sql2, sigma, ch.list_semantics, dbms)
    by_name = {str(a): a for a in sigma}
    if rec.get('status') == 'neq_under_sigma' and rec.get('witness') is not None:
        rec.pop('validation_error', None)
        rec['validation'] = check(rec['witness'], sigma, rec)
        rec['revalidated'] = 'witness'
    elif rec.get('status') == 'relaxed':
        for entry in rec.get('mcs', []):
            removed = set(entry['removed'])
            kept = [by_name[n] for n in by_name if n not in removed]
            entry.pop('validation_error', None)
            entry['validation'] = check(entry['witness'], kept, entry)
        rec.pop('minimum_validation', None)
        rec['revalidated'] = 'witness'
    return rec


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--merge':
        out, rerun = sys.argv[2], sys.argv[3]
        recs = {(r['line'], r['bound']): r for r in map(json.loads, open(out))}
        n = 0
        for r in map(json.loads, open(rerun)):
            r['revalidated'] = 'rerun'
            old = recs.get((r['line'], r['bound']))
            if r.get('verieql') is None and old is not None:
                r['verieql'] = old.get('verieql')  # re-runs are made without --verieql-out
            recs[(r['line'], r['bound'])] = r
            n += 1
        with open(out, 'w') as f:
            for k in sorted(recs):
                f.write(json.dumps(recs[k], default=str) + '\n')
        left = sum(r.get('revalidated') == 'pending_rerun' for r in recs.values())
        print(f'merged {n} re-run records into {out} ({len(recs)} records, {left} still pending a re-run)')
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--affected', default=None, help='write the line numbers to re-run here')
    ap.add_argument('--bare-only', action='store_true', help='only re-apply the bare-column check, to every record')
    ap.add_argument('--rerun', default=None,
                    help='file with the comma-separated lines to re-run, instead of every affected line '
                         '(for results made partly with the fixed encoding)')
    ap.add_argument('--shard', default=None, metavar='K/N', help='only the K-th of N interleaved parts of RELAX')
    args = ap.parse_args()
    from flipsql import runner
    rerun = set(runner.parse_only('@' + args.rerun)) if args.rerun else None
    pairs = [json.loads(line) for line in open(args.bench)]
    recs = runner.shard((json.loads(line) for line in open(args.relax)), args.shard)
    todo, pending, lines = [], [], set()
    for r in recs:
        if not args.bare_only and (r['line'] in rerun if rerun is not None else affected(pairs[r['line']])):
            lines.add(r['line'])
            pending.append(dict(r, revalidated='pending_rerun'))  # replaced by --merge
        else:
            todo.append((r, pairs[r['line']], args.dbms))
    changes = collections.Counter()
    with mp.get_context('fork').Pool(args.workers) as pool, open(args.out, 'w') as f:
        fn = bare_only if args.bare_only else revalidate
        for r in pending:
            f.write(json.dumps(r, default=str) + '\n')
        for old, new in zip((t[0] for t in todo), pool.imap(fn, todo, chunksize=8)):
            f.write(json.dumps(new, default=str) + '\n')
            changes[(old.get('status'), new.get('status'))] += old.get('status') != new.get('status')
            if old.get('validation') != new.get('validation') and new.get('status') == 'neq_under_sigma':
                changes[('neq validation', old.get('validation'), new.get('validation'))] += 1
            for a, b in zip(old.get('mcs', []), new.get('mcs', [])):
                if a.get('validation') != b.get('validation'):
                    changes[('mcs validation', a.get('validation'), b.get('validation'))] += 1
    if args.affected:
        with open(args.affected, 'w') as f:
            f.write(','.join(map(str, sorted(lines))))
    print(f'{len(todo)} records revalidated, {len(lines)} affected lines to re-run')
    for k, v in sorted(changes.items(), key=str):
        if v:
            print(f'  {k}: {v}')


if __name__ == '__main__':
    main()
