# SPDX-License-Identifier: MIT
"""E6: cost versus strength among the strengthening answers.

For every strengthened pair, compare the enumerated minimal answers (Algorithm 3, up to
its limit) by bounded implication modulo Sigma (flipsql.strength), compute the Pareto
set for (weight, strength), and weaken the CHECK thresholds of Algorithm 2's answer and
of the Pareto answers as far as sufficiency at the strengthening bound allows.
Weights are 1 per atom, as in the strengthening runs.

Usage:
  python scripts/run_e6.py BENCH STRENGTHEN OUT [--imp-bound 3] [--workers 12] [--timeout 900] [--only ..]
      [--shard K/N] [--resume]
  python scripts/run_e6.py --summarize OUT
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from flipsql import atoms as A  # noqa: E402


def run_one(pair, rec, imp_bound, timeout_ms):
    from flipsql import FlipChecker
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.strength import ImplicationChecker, compare, pareto, thresholds, weaken_constants

    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    names = {str(a): a for a in list(sigma) + template_pool(schema, sql1, sql2, sigma)}
    try:
        answers = [[names[n] for n in ans['add']] for ans in rec['answers']]
        alg2 = [names[n] for n in rec['alg2']['add']]
    except KeyError as e:
        return {'status': 'name_mismatch', 'error': str(e)}
    out = {'status': 'ok', 'n_answers': len(answers), 'stop': rec.get('stop')}
    weights = [len(a) for a in answers]
    used = {a for ans in answers for a in ans} | set(alg2)
    out['exact'] = not any(isinstance(a, A.Inclusion) for a in used | set(sigma))
    if len(answers) > 1:
        imp = ImplicationChecker(schema, list(sigma) + sorted(used, key=str), bound=imp_bound,
                                 timeout_ms=timeout_ms)
        weaker = compare(imp, sigma, answers)
        par = pareto(weights, weaker)
        w0 = min(weights)
        k = next((i for i, a in enumerate(answers) if set(a) == set(alg2)), None)
        strictly = lambda j, i: weaker[j][i] is True and weaker[i][j] is False  # noqa: E731
        out.update(
            weights=weights, pareto=par, pareto_weights=[weights[i] for i in par],
            heavier_pareto=any(weights[i] > w0 for i in par),
            # a heavier answer strictly weaker than some / every minimum-weight answer
            conflict=any(weights[j] > w0 and strictly(j, i) for j in range(len(answers))
                         for i in range(len(answers)) if weights[i] == w0),
            conflict_all=any(weights[j] > w0 and all(strictly(j, i) for i in range(len(answers))
                                                      if weights[i] == w0) for j in range(len(answers))),
            alg2_index=k,
            alg2_needlessly_strong=None if k is None else any(
                weights[j] <= weights[k] and strictly(j, k) for j in range(len(answers))),
            incomparable=sum(weaker[i][j] is False and weaker[j][i] is False
                             for i in range(len(answers)) for j in range(i)),
            unknown=sum(weaker[i][j] is None for i in range(len(answers)) for j in range(len(answers))),
            imp_calls=imp.calls,
        )
        # equivalence classes on the Pareto front
        classes = []
        for i in par:
            if not any(weaker[i][j] is True and weaker[j][i] is True for j in classes):
                classes.append(i)
        out['pareto_classes'] = len(classes)
    # constant weakening
    full = list(sigma)

    def sufficient(atoms):
        ch = FlipChecker(schema, sql1, sql2, full + list(atoms), bound=rec['bound'] if 'bound' in rec else 2,
                         timeout_ms=timeout_ms)
        return ch.separating(full + list(atoms)) is None

    targets = [('alg2', alg2)] + [(f'pareto{i}', answers[i]) for i in out.get('pareto', [])[:5]
                                  if set(answers[i]) != set(alg2)]
    weak = []
    for name, ans in targets:
        if not thresholds(ans):
            continue
        _, moves = weaken_constants(sufficient, ans)
        weak.append({'answer': name, 'moves': [[str(a), str(b), d] for a, b, d in moves]})
    out['weakening'] = weak
    return out


def summarize(path):
    recs = [r for r in map(json.loads, open(path))]
    st = collections.Counter(r['status'] for r in recs)
    ok = [r for r in recs if r['status'] == 'ok']
    multi = [r for r in ok if r['n_answers'] > 1]
    pct = lambda k, n: f'{k} ({100 * k / max(n, 1):.1f}%)'  # noqa: E731
    print(f'# {path}: {len(recs)} strengthened pairs; status {dict(st)}')
    print(f'  pairs with at least two answers: {len(multi)}; exact comparison (no inclusion atoms): '
          f'{pct(sum(r["exact"] for r in multi), len(multi))}')
    print(f'  a heavier answer is Pareto-optimal (strictly weaker or incomparable): '
          f'{pct(sum(r["heavier_pareto"] for r in multi), len(multi))}')
    print(f'  a heavier answer is strictly weaker than a minimum-weight answer: '
          f'{pct(sum(r["conflict"] for r in multi), len(multi))}; than every one: '
          f'{pct(sum(r["conflict_all"] for r in multi), len(multi))}')
    na = [r for r in multi if r.get('alg2_needlessly_strong') is not None]
    print(f'  Algorithm 2 answer strictly stronger than an answer of no greater weight: '
          f'{pct(sum(r["alg2_needlessly_strong"] for r in na), len(na))} (of {len(na)} with it enumerated)')
    print(f'  Pareto classes per pair: {dict(sorted(collections.Counter(r["pareto_classes"] for r in multi).items()))}')
    print(f'  Pareto answers per pair: {dict(sorted(collections.Counter(len(r["pareto"]) for r in multi).items()))}')
    print(f'  pairs with incomparable answers: {pct(sum(r["incomparable"] > 0 for r in multi), len(multi))}; '
          f'comparisons that timed out: {sum(r["unknown"] for r in multi)}')
    print(f'  enumeration hit the answer limit: {sum(r.get("stop") != "complete" for r in multi)}')
    alg2 = [w for r in ok for w in r['weakening'] if w['answer'] == 'alg2']
    moves = [m for w in alg2 for m in w['moves']]
    moved = [m for m in moves if m[2] != 0]
    print(f'  constant weakening, Algorithm 2 answers with a threshold: {len(alg2)}; thresholds {len(moves)}, '
          f'moved {pct(len(moved), len(moves))}; answers with a move '
          f'{pct(sum(any(m[2] != 0 for m in w["moves"]) for w in alg2), len(alg2))}')
    dist = collections.Counter('unbounded' if m[2] is None else ('1' if m[2] == 1 else '2-9' if m[2] < 10 else '>=10')
                               for m in moved)
    print(f'    distance moved: {dict(dist)}')
    for m in moved[:8]:
        print(f'    e.g. {m[0]} -> {m[1]}')


def main():
    from flipsql import runner
    if len(sys.argv) > 2 and sys.argv[1] == '--summarize':
        summarize(sys.argv[2])
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('strengthen')
    ap.add_argument('out')
    ap.add_argument('--imp-bound', type=int, default=3)
    runner.add_arguments(ap, workers=12, timeout=900)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    pairs = [json.loads(line) for line in open(args.bench)]
    recs = {r['line']: r for r in map(json.loads, open(args.strengthen)) if r['status'] == 'strengthened'}
    lines = sorted(recs)
    only = runner.parse_only(args.only)
    if only is not None:
        lines = [i for i in only if i in recs]

    def decorate(i, res):
        res['line'] = i

    runner.run(lines, lambda i: run_one(pairs[i], recs[i], args.imp_bound, 60_000), args.out,
               workers=args.workers, timeout=args.timeout, key=lambda i: i, record_key=lambda r: r['line'],
               decorate=decorate, on_timeout=lambda i, r: {'status': 'timeout'},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
