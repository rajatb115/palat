# SPDX-License-Identifier: MIT
"""For pairs VeriEQL labels EQU but we find non-equivalent under Sigma (SQL semantics),
attribute the difference: rerun with VeriEQL's conventions one at a time.
  exact_size  -> every relation has exactly N rows (VeriEQL's bound, finding F4)
  verieql_ic  -> VeriEQL's own constraint encoding (finding F2)
Usage: python scripts/explain_relabels.py BENCH RELAX.jsonl BOUND [WORKERS [OUT.jsonl [TIMEOUT_S]]] [--shard K/N]
With OUT.jsonl existing, already explained pairs are skipped (resume)."""
import collections
import contextlib
import io
import json
import sys

sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
from flipsql import FlipChecker  # noqa: E402
from flipsql.convert import convert, restrict  # noqa: E402


def verieql_ic_label(pair, bound):
    from flipsql._verieql import Environment, DIALECT
    sql1, sql2 = pair['pair']
    with contextlib.redirect_stdout(io.StringIO()):
        with Environment(generate_code=False, timer=False, show_counterexample=False, dialect=DIALECT.ALL) as env:
            for name, cols in pair['schema'].items():
                env.create_database(attributes=cols, bound_size=bound, name=name)
            env.add_constraints(pair['constraint'])
            env.save_checkpoints()
            try:
                return 'Eq' if env.analyze(sql1, sql2) is True else 'Neq'
            except Exception as e:  # noqa: BLE001
                return f'err:{type(e).__name__}'


def explain(args):
    pair, row, bound = args
    sql1, sql2 = pair['pair']
    try:
        schema, sigma, _ = restrict(pair['schema'], convert(pair['constraint']).atoms, sql1, sql2)
        exact = FlipChecker(schema, sql1, sql2, sigma, bound=bound, exact_size=True).separating(sigma)
        vq = verieql_ic_label(pair, bound)
    except Exception as e:  # noqa: BLE001
        return row['line'], f'error ({type(e).__name__})', row
    if exact is None and vq == 'Eq':
        cause = 'needs fewer rows than N in some relation (F4)'
    elif exact is not None and vq == 'Eq':
        cause = 'constraint semantics (F2)'
    elif vq == 'Neq':
        cause = 'VeriEQL also Neq at this bound (its EQU came from other bounds/timeouts)'
    else:
        cause = f'other ({vq})'
    return row['line'], cause, row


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
            line, cause, r = explain(t)
            print(line, '|', cause, '|', json.dumps(r['witness'])[:160])
        return

    def record(t, cause):
        r = t[1]
        return {'line': r['line'], 'cause': cause, 'validation': r.get('validation'),
                'sigma': r.get('sigma'), 'witness': r.get('witness')}

    runner.run(tasks, lambda t: record(t, explain(t)[1]), out, workers=workers, timeout=timeout,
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
