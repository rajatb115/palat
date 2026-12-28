# SPDX-License-Identifier: MIT
"""For pairs VeriEQL labels EQU but we find non-equivalent under Sigma (SQL semantics),
attribute the difference: rerun our checker with VeriEQL's conventions switched on one at a time.
  1. every relation has exactly N rows (VeriEQL's bound, finding F4). No difference left: cause F4.
  2. idem, and Sigma has the NOT NULLs that VeriEQL's constraint encoding implies (finding F2): a column
     of a CHECK, and a referencing column whose target is never NULL. No difference left: cause F2.
     Otherwise VeriEQL's label is wrong under its own reading of the constraints and of the bound, so the
     cause is its query encoding; the separating instance is executed on MySQL as proof.
Until 2026-12-26 step 2 ran VeriEQL with its constraint encoding and those of our corrections that
are applied to VeriEQL itself (_patches.py), but without those in FlipChecker and rewrite.py
(non-integer values, text order, DISTINCT with LIMIT), and so counted some encoding defects as F2.
Usage: python scripts/explain_relabels.py BENCH RELAX.jsonl BOUND [WORKERS [OUT.jsonl [TIMEOUT_S]]] [--shard K/N]
With OUT.jsonl existing, already explained pairs are skipped (resume)."""
import collections
import json
import sys

sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
from flipsql import FlipChecker  # noqa: E402
from flipsql import atoms as A  # noqa: E402
from flipsql.convert import convert, restrict  # noqa: E402
from flipsql.validate import validate  # noqa: E402

F4 = 'needs fewer rows than N in some relation (F4)'
F2 = 'constraint semantics (F2)'
DEFECT = 'query encoding defect (Neq with VeriEQL\'s constraints once the queries are encoded correctly)'


def verieql_sigma(sigma):
    """Sigma and the NOT NULLs implied by VeriEQL's constraint encoding; the flag tells whether a foreign
    key references a nullable column (VeriEQL then allows a NULL that also occurs in the target)."""
    never = {(a.table, a.column) for a in sigma if isinstance(a, A.NotNull)}
    extra, open_fk = [], False
    for a in sigma:
        if isinstance(a, A.Check):
            extra += [A.NotNull(a.table, c) for c in A.pred_columns(a.pred)]
        elif isinstance(a, A.Inclusion):
            if all((a.ref_table, c) in never for c in a.ref_columns):
                extra += [A.NotNull(a.table, c) for c in a.columns]
            else:
                open_fk = True
    return list(sigma) + [a for a in dict.fromkeys(extra) if a not in sigma], open_fk


def explain(args):
    pair, row, bound = args
    sql1, sql2 = pair['pair']
    info = {}
    try:
        schema, sigma, _ = restrict(pair['schema'], convert(pair['constraint']).atoms, sql1, sql2)
        exact = FlipChecker(schema, sql1, sql2, sigma, bound=bound, exact_size=True).separating(sigma)
        if exact is None:
            return row['line'], F4, row, info
        strong, info['open_fk'] = verieql_sigma(sigma)
        w = FlipChecker(schema, sql1, sql2, strong, bound=bound, exact_size=True).separating(strong)
        if w is None:
            return row['line'], F2, row, info
        w = w.instance
        v = validate(schema, w, sql1, sql2, strong, dbms='mysql')
        info.update(own_witness=w, own_validation=v.status)
        return row['line'], DEFECT, row, info
    except Exception as e:  # noqa: BLE001
        return row['line'], f'error ({type(e).__name__})', row, info


def main(bench, relax, bound, workers=1, out=None, timeout=1800, shard_spec=None):
    """With OUT, lines already in OUT are skipped and new results are appended (resume).
    Each pair runs in its own process and gets cause 'timeout' after TIMEOUT seconds."""
    import os
    from flipsql import runner
    pairs = [json.loads(line) for line in open(bench)]
    rows = [r for r in map(json.loads, open(relax))
            if r['bound'] == bound and r.get('verieql') == 'EQU' and r['status'] == 'neq_under_sigma']
    tasks = [(pairs[r['line']], r, bound) for r in rows]
    if not out:  # print the explanations instead
        for t in runner.shard(tasks, shard_spec):
            line, cause, r, _ = explain(t)
            print(line, '|', cause, '|', json.dumps(r['witness'])[:160])
        return

    def record(t, cause, info=None):
        r = t[1]
        return {'line': r['line'], 'cause': cause, 'validation': r.get('validation'),
                'sigma': r.get('sigma'), 'witness': r.get('witness'), **(info or {})}

    runner.run(tasks, lambda t: record(t, *explain(t)[1::2]), out, workers=workers, timeout=timeout,
               key=lambda t: t[1]['line'], record_key=lambda r: r['line'],
               on_timeout=lambda t, r: record(t, 'timeout'),
               on_crash=lambda t, r: record(t, 'error (crash)') if 'cause' not in r else r,
               shard_spec=shard_spec, resume=os.path.exists(out))
    print(dict(collections.Counter(json.loads(line)['cause'] for line in open(out))))


if __name__ == '__main__':
    shard = None
    if '--shard' in sys.argv:
        i = sys.argv.index('--shard')
        shard = sys.argv[i + 1]
        del sys.argv[i:i + 2]
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]), *(int(x) for x in sys.argv[4:5]), *sys.argv[5:6],
         *(int(x) for x in sys.argv[6:7]), shard_spec=shard)
