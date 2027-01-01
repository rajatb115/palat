# SPDX-License-Identifier: MIT
"""Relaxation on a VeriEQL benchmark file (experiment E1 / E9 groundwork).

For every pair and bound N:
  1. convert VeriEQL constraints to atoms (SQL semantics), restrict to relevant tables;
  2. label the pair under Sigma at bound N with our checker (re-labeling, SQL semantics);
  3. if equivalent under Sigma: enumerate all minimal relaxations (with witnesses) and
     compute a minimum relaxation; validate every witness on PostgreSQL or MySQL.

Usage:
  python scripts/run_relax_benchmark.py BENCH.jsonlines OUT.jsonl \
      [--bounds 1 2 3] [--workers 48] [--timeout 600] [--limit-mcs 64] \
      [--verieql-out RESULTS.out] [--only 1,2,3 | --only @LINES.txt] [--shard K/N] [--resume]
      [--fresh-retry S]   (see FlipChecker.fresh_retry_ms)
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def verieql_label(rec):
    if rec is None:
        return None
    states = rec.get('states') or []
    if 'NEQ' in states:
        return 'NEQ'
    if rec.get('err'):
        return 'ERR'
    if 'EQU' in states:
        return 'EQU'
    return 'OTHER'


def kind(atom):
    from flipsql import atoms as A
    if isinstance(atom, A.Unique):
        return 'UQ' if atom.nulls_distinct else 'UQ='
    return {A.NotNull: 'NN', A.Inclusion: 'IND', A.Check: 'CHK'}[type(atom)]


def nondeterminism(sql1, sql2):
    """Syntactic determinism filter (Assumption 1 of the paper). Returns a reason or None.
    ORDER BY ... LIMIT can still be nondeterministic with ties; that is flagged separately."""
    import re
    for q in (sql1, sql2):
        u = q.upper()
        if 'ANY_VALUE' in u:
            return 'ANY_VALUE'
        if re.search(r'\b(LIMIT|FETCH|OFFSET)\b', u) and 'ORDER BY' not in u:
            return 'LIMIT without ORDER BY'
    return None


def witness_check(schema, sql1, sql2, sigma, ordered, dbms):
    """check(instance, kept, where) -> validation status of a witness; stores the DBMS
    error of an inconclusive witness in where['validation_error']. A relaxation that
    makes a query invalid (MySQL 1055: ONLY_FULL_GROUP_BY needs the dropped key) is
    reported as invalid_after_relaxation (Section 5 of the paper)."""
    from flipsql.validate import static_errors, validate
    full_ok = []

    def check(instance, kept, where):
        try:
            v = validate(schema, instance, sql1, sql2, kept, ordered=ordered, dbms=dbms)
        except Exception as e:  # noqa: BLE001
            return f'validation_error: {type(e).__name__}: {str(e)[:120]}'
        if v.status != 'inconclusive':
            return v.status
        where['validation_error'] = v.error[:200]
        if len(kept) < len(sigma) and v.error.startswith('ERROR 1055'):
            if not full_ok:
                full_ok.append(all(e is None for e in static_errors(schema, (sql1, sql2), sigma, dbms)))
            if full_ok[0]:
                return 'invalid_after_relaxation'
        return 'inconclusive'
    return check


def run_one(pair, *args, **kwargs):
    """relax_pair, with a second attempt for a refuted witness: exact rounding if the queries use
    ROUND, then decimal values that a floating-point number holds exactly. The second attempt
    searches fewer databases, so it may only replace witnesses, not change the answer."""
    from flipsql import runner

    def refuted(r):
        return any(x.get('validation') == 'refuted' for x in [r, *r.get('mcs', [])])

    def answer(r):
        return r['status'], sorted(e['removed'] for e in r.get('mcs', []))
    out = runner.exact_round_if(refuted, lambda: relax_pair(pair, *args, **kwargs), pair['pair'])
    if refuted(out):
        os.environ['FLIP_DYADIC'] = '1'
        try:
            again = relax_pair(pair, *args, **kwargs)
        finally:
            del os.environ['FLIP_DYADIC']
        if answer(again) == answer(out) and not refuted(again):
            return {**again, 'dyadic': True}
    return out


def relax_pair(pair, bound, limit_mcs, timeout_ms, dbms='postgres', retry_ms=None):
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql.convert import convert, restrict
    from flipsql.relax import enumerate_minimal_relaxations, minimum_relax

    t0 = time.time()
    sql1, sql2 = pair['pair']
    out = {'bound': bound}
    reason = nondeterminism(sql1, sql2)
    if reason:
        out['status'] = 'nondeterministic'
        out['error'] = reason
        return out
    import re
    out['order_limit'] = any(re.search(r'\b(LIMIT|FETCH|OFFSET)\b', q.upper()) for q in (sql1, sql2))
    conv = convert(pair.get('constraint'))
    out['n_unsupported'] = len(conv.unsupported)
    if conv.unsupported:
        out['status'] = 'unsupported_constraint'
        out['unsupported'] = [str(c) for c in conv.unsupported]
        return out
    schema, sigma, tables = restrict(pair['schema'], conv.atoms, sql1, sql2)
    out['tables'] = sorted(tables)
    out['n_sigma'] = len(sigma)
    out['sigma'] = [str(a) for a in sigma]
    try:
        ch = FlipChecker(schema, sql1, sql2, sigma, bound=bound, timeout_ms=timeout_ms, fresh_retry_ms=retry_ms)
    except UnsupportedPair as e:
        out['status'] = 'unsupported_query'
        out['error'] = str(e)[:300]
        return out
    out['build_s'] = round(ch.stats.build_time, 3)
    if dbms == 'sqlite' and ch.bare_column:
        out['status'] = 'nondeterministic'
        out['error'] = ch.bare_column
        return out

    check = witness_check(ch.schema, sql1, sql2, sigma, ch.list_semantics, dbms)

    w = ch.separating(sigma)
    if w is not None:
        out['status'] = 'neq_under_sigma'
        out['witness'] = w.instance
        out['validation'] = check(w.instance, sigma, out)
    elif ch.separating([]) is None:
        out['status'] = 'eq_without_constraints'
    else:
        found = enumerate_minimal_relaxations(ch, sigma, limit=limit_mcs)
        out['status'] = 'relaxed'
        out['mcs_complete'] = len(found) < limit_mcs
        out['mcs'] = []
        for mcs, witness in found:
            kept = [c for c in sigma if c not in mcs]
            entry = {'removed': sorted(str(c) for c in mcs), 'kinds': sorted(kind(c) for c in mcs),
                     'witness': witness.instance}
            entry['validation'] = check(witness.instance, kept, entry)
            out['mcs'].append(entry)
        if out['mcs_complete']:
            # a minimum relaxation is a smallest minimal one; no MaxSMT call (Z3's optimizer can take
            # minutes on pairs whose enumeration takes a second)
            best = min(out['mcs'], key=lambda e: (len(e['removed']), e['removed']))
            out['minimum'] = best['removed']
            out['minimum_validation'] = best['validation']
        else:
            best = minimum_relax(ch, sigma)
            out['minimum'] = sorted(str(c) for c in best.removed)
            out['minimum_validation'] = check(best.witness.instance, best.kept, {}) if best.witness else None
    out['calls'] = ch.stats.calls
    out['solve_s'] = round(ch.stats.solve_time, 3)
    out['total_s'] = round(time.time() - t0, 3)
    if retry_ms:
        out.update(fresh_retries=ch.stats.fresh_retries, fresh_hits=ch.stats.fresh_hits)
    return out


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('out')
    ap.add_argument('--bounds', type=int, nargs='+', default=[1, 2, 3])
    ap.add_argument('--limit-mcs', type=int, default=64)
    ap.add_argument('--verieql-out', default=None)
    ap.add_argument('--dbms', default='postgres', choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--fresh-retry', type=int, default=None, metavar='S')
    runner.add_arguments(ap, workers=48, timeout=600)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))

    pairs = [json.loads(line) for line in open(args.bench)]
    labels = {}
    if args.verieql_out:
        for i, line in enumerate(open(args.verieql_out)):
            labels[i] = verieql_label(json.loads(line))
    only = runner.parse_only(args.only)
    lines = range(len(pairs)) if only is None else only
    tasks = [(i, b) for b in args.bounds for i in lines]

    def decorate(task, res):
        i = task[0]
        res.setdefault('bound', task[1])
        res.update({'line': i, 'index': pairs[i].get('index'), 'file': pairs[i].get('file'),
                    'verieql': labels.get(i), 'pair': pairs[i]['pair']})

    runner.run(tasks, lambda t: run_one(pairs[t[0]], t[1], args.limit_mcs, args.timeout * 1000, args.dbms,
                                     args.fresh_retry * 1000 if args.fresh_retry else None),
               args.out, workers=args.workers, timeout=args.timeout, key=tuple,
               record_key=lambda r: (r['line'], r['bound']), decorate=decorate,
               on_timeout=lambda t, r: {'bound': t[1], 'status': 'timeout'},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
