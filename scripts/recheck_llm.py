# SPDX-License-Identifier: MIT
"""Check stored answers of the LLM baselines (scripts/run_llm.py) again with the current encoding,
without a model.

Every stored answer is written back as the JSON that the model would have produced for it and goes
through run_llm.run_one unchanged (B3, B4 and P3). A stored constant is
spelled as run_llm spells it now (text in upper case unless the queries spell it otherwise, dates as day
numbers); such records are marked respelled. A constraint that cannot be read back is marked lost. The transcript of B4 stays valid as long as the checks end at the
same round or earlier; if the current encoding rejects an answer at which the stored transcript
stopped, the next answer of the model is unknown and the record is marked needs_llm.

Usage:
  python scripts/recheck_llm.py BENCH STRENGTHEN LLM_RECORDS OUT [--workers 16 --timeout 3600 --resume]
Pairs that are not in STRENGTHEN (no longer supported, or no longer inequivalent) are left out.
"""
import argparse
import collections
import gzip
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
NO_ANSWER = 'no usable answer'


def item(text):
    """The JSON proposal of a printed constraint."""
    kind, body = re.fullmatch(r'(NN|UQ|IND|CHK)\((.*)\)', text, re.S).groups()
    if kind == 'CHK':
        table, cond = body.split(': ', 1)
        # printed constants are not escaped: a quote between two letters and a backslash belong to the text
        cond = re.sub(r"(?<=\w)'(?=\w)", "''", cond).replace('\\', '\\\\')
        return {'type': 'check', 'table': table, 'condition': cond}

    def side(s):
        table, cols = s.split('.', 1)
        return table, [c.strip() for c in cols.strip('()').split(',')]
    if kind == 'IND':
        (t, cs), (rt, rcs) = map(side, body.split(' <= '))
        return {'type': 'foreign_key', 'table': t, 'columns': cs, 'ref_table': rt, 'ref_columns': rcs}
    t, cs = side(body)
    return {'type': 'not_null' if kind == 'NN' else 'unique', 'table': t, 'columns': cs}


def recheck(pair, rec, old, args):
    from flipsql import llm
    import run_llm
    state = {'round': 0, 'needs_llm': False, 'lost': [], 'respelled': []}
    parse, prompt = llm.parse, llm.prompt

    class Stored:
        def __init__(self, *a, **k):
            pass

        def chat(self, text, **k):
            if text.startswith('POOL\n'):
                p3 = old.get('p3') or {}
                atoms = None if 'parse_error' in p3 or 'pool' not in p3 else p3['pool']
            elif state['round'] < len(old['rounds']):
                atoms = old['rounds'][state['round']].get('atoms')
                state['round'] += 1
            else:
                state['needs_llm'], atoms = True, None
            state['want'] = atoms
            return {'content': NO_ANSWER if atoms is None else json.dumps({'constraints': [item(a) for a in atoms]}), 'finish': 'stored', 'usage': None}

    def checked_parse(text, schema, literals=None):
        if text == NO_ANSWER:
            raise llm.Bad(NO_ANSWER)
        try:
            atoms, problems = parse(text, schema, literals)
        except llm.Bad as e:
            state['lost'].append({'stored': state['want'], 'error': str(e)})
            raise
        got = [str(a) for a in atoms]
        if got != state['want'] or problems:
            state['lost' if problems or len(got) != len(state['want']) else 'respelled'].append({'stored': state['want'], 'parsed': got, 'problems': [p for _, p in problems]})
        return atoms, problems

    llm.Client, llm.parse = Stored, checked_parse
    llm.prompt = lambda kind, *a, **k: ('POOL\n' if kind == 'pool' else '') + prompt(kind, *a, **k)
    try:
        out = run_llm.run_one(pair, rec, old['setting'], args)
    finally:
        llm.parse, llm.prompt = parse, prompt
    for new, was in zip(out['rounds'], old['rounds']):
        new['problems'] = was.get('problems', [])
        new['n_proposed'] = was.get('n_proposed')
        if 'parse_error' in new:
            new['parse_error'] = was.get('parse_error')
    if out['rounds'] and 'parse_error' in out['rounds'][0]:
        out['b3']['parse_error'] = out['rounds'][0]['parse_error']
    if state['needs_llm']:
        out['rounds'].pop()
        out['b4'] = {'solved': None, 'rounds': len(out['rounds']), 'answer': None, 'size': None}
    out.update(needs_llm=state['needs_llm'], lost=state['lost'], respelled=state['respelled'], recheck_s=out.pop('total_s'), total_s=old.get('total_s'), usage=old['usage'])
    return out


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('strengthen')
    ap.add_argument('records')
    ap.add_argument('out')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--adm-bound', type=int, default=2)
    ap.add_argument('--rounds', type=int, default=3)
    ap.add_argument('--pool-size', type=int, default=20)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--solver-timeout', type=int, default=120)
    ap.add_argument('--fresh-retry', type=int, default=10)
    ap.add_argument('--sample', type=int, default=0, help='only every K-th record, for a test')
    runner.add_arguments(ap, workers=16, timeout=3600)
    args = ap.parse_args()
    args.url = args.model = None
    os.environ['FLIP_FRESH_RETRY'] = str(args.fresh_retry)
    runner.set_dialect(args.bench, getattr(args, 'dbms', None))
    pairs = [json.loads(line) for line in open(args.bench)]
    recs = {r['line']: r for r in map(json.loads, open(args.strengthen))}
    olds = list(map(json.loads, (gzip.open(args.records, 'rt') if args.records.endswith('.gz') else open(args.records))))
    only = runner.parse_only(args.only)
    tasks = [o for o in olds if o['line'] in recs and 'rounds' in o and (only is None or o['line'] in set(only))]
    tasks = tasks[::args.sample] if args.sample else tasks
    print(f'{len(olds)} stored records, {len(tasks)} checked again', flush=True)
    runner.run(tasks, lambda o: recheck(pairs[o['line']], recs[o['line']], o, args), args.out, workers=args.workers, timeout=args.timeout,
               key=lambda o: (o['line'], o['setting']), record_key=lambda r: (r['line'], r['setting']),
               decorate=lambda o, r: r.update(setting=o['setting'], line=o['line'], file=o['file'], model=o['model']),
               on_timeout=lambda o, r: {'status': 'timeout'}, shard_spec=args.shard, resume=args.resume, progress=100)
    rs = [json.loads(line) for line in open(args.out)]
    print(len(rs), 'records;', 'errors', sum('b3' not in r for r in rs), '; next model answer needed', sum(bool(r.get('needs_llm')) for r in rs),
          '; lost', sum(bool(r.get('lost')) for r in rs), '; respelled', sum(bool(r.get('respelled')) for r in rs))
    print(dict(collections.Counter(r.get('status') for r in rs)))


if __name__ == '__main__':
    main()
