# SPDX-License-Identifier: MIT
"""LLM baselines B3/B4 (experiment E2) and the LLM pool P3 (experiment E4).

For every selected pair that is not equivalent under Sigma, and every setting (thinking
off / on):
  B3  the model proposes additional constraints (flipsql.llm STRENGTHEN prompt); the
      answer is parsed into atoms and checked, unverified as given: sufficient at bound N,
      result-admissible at bound M, subset-minimal, size against Algorithm 2's optimum
      over the template pool;
  B4  the same proposal, verified and minimized: while it is not sufficient (up to
      --rounds answers in all), the separating instance is shown to the model, which
      revises; a sufficient admissible answer is minimized by deletion;
  P3  the model lists plausible constraints (POOL prompt); Algorithm 2 runs with that pool
      alone and with the template pool added.
The model is served by an OpenAI-compatible server (vLLM).

Usage:
  python scripts/run_llm.py BENCH STRENGTHEN OUT --url http://127.0.0.1:8011/v1 --model NAME
      [--settings nothink,think] [--only @LINES] [--bound 2 --adm-bound 2] [--rounds 3]
      [--workers 16 --timeout 3600 --shard K/N --resume]
  python scripts/run_llm.py --summarize OUT
"""
import argparse
import collections
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

SAMPLING = {  # Qwen's recommended settings for each mode; fixed seed
    'nothink': dict(thinking=False, temperature=0.0, top_p=1.0, top_k=-1, max_tokens=2048),
    'think': dict(thinking=True, temperature=0.6, top_p=0.95, top_k=20, max_tokens=16384),
}


def _instance_text(inst):
    return json.dumps({t: rows for t, rows in inst.items()}, default=str)


def run_one(pair, rec, setting, args):
    from flipsql import llm
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.checker import UnsupportedPair
    from flipsql.strengthen import EncodingMismatch, _Oracles, strengthen
    from errors import NotSupportedError  # VeriEQL's
    unsupported = (UnsupportedPair, NotSupportedError)

    t0 = time.time()
    sql1, sql2 = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, sql1, sql2)
    literals = llm.query_literals(sql1, sql2)
    client = llm.Client(args.url, args.model, timeout=args.timeout)
    samp = SAMPLING[setting]
    N, M, tms = args.bound, args.adm_bound, args.solver_timeout * 1000
    out = {'setting': setting, 'opt_size': len(rec['alg2']['add']) if rec.get('status') == 'strengthened' else None,
           'p1_status': rec.get('status'), 'usage': []}

    def ask(text):
        r = client.chat(text, seed=args.seed, **samp)
        out['usage'].append(r['usage'])
        return r

    def check(delta):
        """(sufficient, admissible, witness) for Sigma + delta."""
        orc = _Oracles(schema, sql1, sql2, sigma, delta, M, tms)
        w = orc.checker(N).separating(sigma + delta)
        adm = orc.adm.admissible(sigma + delta) is not None if delta else True
        return w is None, adm, w, orc

    def minimize(delta, orc):
        keep = list(delta)
        for a in list(delta):
            trial = [b for b in keep if b != a]
            if orc.checker(N).separating(sigma + trial) is None:
                keep = trial
        return keep

    # ---- B3 / B4 (wall-clock per phase: llm_s for the model, check_s for checking and minimizing)
    t_b = time.time()
    text = llm.prompt('strengthen', schema, sigma, sql1, sql2)
    rounds = []
    for k in range(args.rounds):
        t_r = time.time()
        r = ask(text)
        entry = {'finish': r['finish'], 'llm_s': round(time.time() - t_r, 2)}
        t_r = time.time()
        try:
            atoms, problems = llm.parse(r['content'], schema, literals)
        except llm.Bad as e:
            entry.update(parse_error=str(e), answer=r['content'][-1500:])
            rounds.append(entry)
            break
        new = [a for a in atoms if a not in sigma]
        entry.update(atoms=[str(a) for a in new], problems=[p for _, p in problems], n_proposed=len(atoms) + len(problems))
        try:
            suff, adm, w, orc = check(new)
        except TimeoutError:
            entry['check'] = 'timeout'
            rounds.append(entry)
            break
        except EncodingMismatch:
            entry['check'] = 'encoding_mismatch'
            rounds.append(entry)
            break
        except unsupported:
            entry['check'] = 'unsupported'
            rounds.append(entry)
            break
        entry.update(sufficient=suff, admissible=adm)
        if suff and adm:
            try:
                kept = minimize(new, orc)
            except TimeoutError:  # sufficient as proposed, not minimized
                kept, entry['minimize'] = new, 'timeout'
            entry.update(minimal=None if entry.get('minimize') else len(kept) == len(new), minimized=[str(a) for a in kept])
            entry['check_s'] = round(time.time() - t_r, 2)
            rounds.append(entry)
            break
        entry['check_s'] = round(time.time() - t_r, 2)
        rounds.append(entry)
        if w is None:  # sufficient but not admissible: no counterexample to show
            break
        text = (llm.prompt('strengthen', schema, sigma, sql1, sql2)
                + f'\n\nYour previous answer was {json.dumps({"constraints": entry["atoms"]})}. '
                f'It is not enough: this database satisfies the schema and your constraints, but the '
                f'queries return different results on it:\n{_instance_text(w.instance)}\nRevise your answer.')
    out['rounds'] = rounds
    out['b4_s'] = round(time.time() - t_b, 2)
    first = rounds[0] if rounds else {}
    out['b3_s'] = round(first.get('llm_s', 0) + first.get('check_s', 0), 2) if rounds else None
    out['b3'] = {k: first.get(k) for k in ('atoms', 'sufficient', 'admissible', 'minimal', 'parse_error')}
    final = rounds[-1] if rounds else {}
    out['b4'] = {'solved': bool(final.get('minimized') is not None), 'rounds': len(rounds),
                 'answer': final.get('minimized'), 'size': len(final['minimized']) if final.get('minimized') is not None else None}

    # ---- P3
    t_p = time.time()
    r = ask(llm.prompt('pool', schema, sigma, sql1, sql2, k=args.pool_size))
    try:
        p3, problems = llm.parse(r['content'], schema, literals)
        p3 = [a for a in p3 if a not in sigma]
        p1 = template_pool(schema, sql1, sql2, sigma)
        res = {'n_pool': len(p3), 'problems': len(problems), 'pool': [str(a) for a in p3]}
        for name, pool in (('p3', p3), ('p1+p3', p1 + [a for a in p3 if a not in p1])):
            try:
                s = strengthen(schema, sql1, sql2, sigma, pool, n0=1, n_max=N, M=M, timeout_ms=tms)
                res[name] = {'status': s.status, 'add': sorted(map(str, s.delta)), 'calls': s.calls,
                             'in_p1': all(a in p1 for a in s.delta)}
            except TimeoutError:
                res[name] = {'status': 'timeout'}
            except EncodingMismatch:
                res[name] = {'status': 'encoding_mismatch'}
            except unsupported:
                res[name] = {'status': 'unsupported'}
        out['p3'] = res
    except llm.Bad as e:
        out['p3'] = {'parse_error': str(e)}
    out['p3_s'] = round(time.time() - t_p, 2)
    out['total_s'] = round(time.time() - t0, 2)
    return out


def summarize(path):
    recs = [json.loads(line) for line in open(path)]
    pct = lambda k, n: f'{k} ({100 * k / max(n, 1):.1f}%)'  # noqa: E731
    by = collections.defaultdict(list)
    for r in recs:
        by[r.get('setting')].append(r)
    for setting, rs in sorted(by.items(), key=lambda kv: str(kv[0])):
        ok = [r for r in rs if 'b3' in r]
        print(f'# {path} [{setting}]: {len(rs)} pairs; errors {len(rs) - len(ok)}')
        b3 = [r['b3'] for r in ok]
        print(f'  B3 (unverified): no usable JSON {pct(sum(bool(b["parse_error"]) for b in b3), len(b3))}; '
              f'sufficient {pct(sum(bool(b["sufficient"]) for b in b3), len(b3))}; sufficient and admissible '
              f'{pct(sum(bool(b["sufficient"] and b["admissible"]) for b in b3), len(b3))}; '
              f'of those minimal {pct(sum(bool(b["minimal"]) for b in b3 if b["sufficient"] and b["admissible"]), sum(bool(b["sufficient"] and b["admissible"]) for b in b3))}')
        wrong = [b for b in b3 if b['atoms'] is not None and not (b['sufficient'] and b['admissible'])]
        print(f'  B3 answers that are wrong (insufficient or inadmissible): {pct(len(wrong), sum(b["atoms"] is not None for b in b3))}')
        with_opt = [r for r in ok if r['opt_size'] is not None]
        b4 = [r for r in with_opt if r['b4']['solved']]
        print(f'  B4 (verified, minimized, up to the round limit): solved {pct(sum(r["b4"]["solved"] for r in ok), len(ok))}; '
              f'on pairs Algorithm 2 strengthens: {pct(len(b4), len(with_opt))}, size equal to the optimum '
              f'{pct(sum(r["b4"]["size"] == r["opt_size"] for r in b4), len(b4))}, larger {pct(sum(r["b4"]["size"] > r["opt_size"] for r in b4), len(b4))}, '
              f'smaller {pct(sum(r["b4"]["size"] < r["opt_size"] for r in b4), len(b4))}')
        extra = [r for r in ok if r['opt_size'] is None and r['b4']['solved']]
        print(f'  B4 solves pairs the template pool cannot: {len(extra)}')
        p3 = [r['p3'] for r in ok if 'p3' in r and 'parse_error' not in r['p3']]
        for name in ('p3', 'p1+p3'):
            found = [x for x in p3 if x.get(name, {}).get('status') == 'Bounded']
            print(f'  {name} pool: strengthened {pct(len(found), len(p3))}; answers outside P1 '
                  f'{pct(sum(not x[name]["in_p1"] for x in found), len(found))}')
        only = [r for r in ok if r['opt_size'] is None and r.get('p3', {}).get('p1+p3', {}).get('status') == 'Bounded']
        print(f'  P1+P3 strengthens pairs P1 alone cannot: {len(only)}')
        toks = [u.get('completion_tokens', 0) for r in ok for u in r['usage'] if u]
        print(f'  completion tokens per call: median {sorted(toks)[len(toks) // 2] if toks else None}; calls {len(toks)}')


def main():
    from flipsql import runner
    if len(sys.argv) > 2 and sys.argv[1] == '--summarize':
        summarize(sys.argv[2])
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('strengthen')
    ap.add_argument('out')
    ap.add_argument('--url', default='http://127.0.0.1:8011/v1')
    ap.add_argument('--model', required=True)
    ap.add_argument('--settings', default='nothink,think')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--adm-bound', type=int, default=2)
    ap.add_argument('--rounds', type=int, default=3)
    ap.add_argument('--pool-size', type=int, default=20)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--solver-timeout', type=int, default=120)
    runner.add_arguments(ap, workers=16, timeout=3600)
    args = ap.parse_args()
    if getattr(args, 'bench', None):
        runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    pairs = [json.loads(line) for line in open(args.bench)]
    recs = {r['line']: r for r in map(json.loads, open(args.strengthen))}
    only = runner.parse_only(args.only)
    lines = sorted(recs) if only is None else [i for i in only if i in recs]
    tasks = [(i, s) for s in args.settings.split(',') for i in lines]

    def decorate(t, res):
        res.setdefault('setting', t[1])
        res.update(line=t[0], file=pairs[t[0]].get('file'), model=args.model)

    runner.run(tasks, lambda t: run_one(pairs[t[0]], recs[t[0]], t[1], args), args.out, workers=args.workers,
               timeout=args.timeout, key=tuple, record_key=lambda r: (r['line'], r['setting']), decorate=decorate,
               on_timeout=lambda t, r: {'setting': t[1], 'status': 'timeout'},
               shard_spec=args.shard, resume=args.resume)


if __name__ == '__main__':
    main()
