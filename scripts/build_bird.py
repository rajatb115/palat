# SPDX-License-Identifier: MIT
"""Build the BIRD benchmark in VeriEQL's jsonlines format.

Pairs: for every BIRD dev question, the gold query versus each distinct prediction of the
10 text-to-SQL systems in SpotIt's predictions/ (SpotIt, ICLR'26). Queries are normalized
exactly as SpotIt's run_llm.py does (cut at a tab, collapse whitespace, upper case, quoted
identifiers -> SpotIt's schema names), so the schemas of BIRD_schemas/table_to_columns.json
apply. Predictions identical to the gold query after normalization are dropped; duplicates
across systems are merged (field 'systems').

Two constraint sets, same pairs:
  bird_declared.jsonlines  BIRD's declared keys (BIRD_schemas/table_constraints.json)
  bird_spotit.jsonlines    SpotIt+'s LLM-validated constraints (all_constraints_LLM.json),
                           without 'dependency' entries (functional / ordering
                           dependencies, not expressible as DDL); their number is kept in
                           'n_dependencies_dropped'. String values of 'in' lists are upper-cased
                           like the queries.

Reads two repositories next to this one: ../external/spotit-verieql and ../external/spotit-plus
(see README, "Data").

Usage: python scripts/build_bird.py OUTDIR
"""
import glob
import json
import os
import sys

SPOTIT = os.path.join(os.path.dirname(__file__), '..', '..', 'external', 'spotit-verieql')
SPOTIT_PLUS = os.path.join(os.path.dirname(__file__), '..', '..', 'external', 'spotit-plus')


def clean_up(sql):
    """SpotIt's normalization (run_llm.py: clean_up, preceded by its own preprocessing)."""
    import re

    def ident(m):
        c = m.group(1).upper().replace(' ', '_')
        c = re.sub(r'(\d+)-(\d+)', r'\1_\2', c)
        c = re.sub(r'([A-Z]+)-(\d+)', r'\1\2', c)
        c = c.replace('-', '_')
        c = re.sub(r'[^A-Z0-9_]', '', c)
        c = re.sub(r'_+', '_', c)
        return c.strip('_')

    sql = ' '.join(sql.split('\t')[0].split()).upper()
    sql = re.sub(r'`([^`]+)`', ident, sql)
    return re.sub(r'"([^"]+)"', ident, sql)


def _upper_in(c):
    """String values of an 'in' constraint in upper case, like the normalized queries."""
    if next(iter(c)) == 'in':
        col, vals = c['in']
        return {'in': [col, [v.upper() if isinstance(v, str) else v for v in vals]]}
    return c


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    dev = json.load(open(os.path.join(SPOTIT, 'BIRD_schemas', 'dev.json')))
    schemas = json.load(open(os.path.join(SPOTIT, 'BIRD_schemas', 'table_to_columns.json')))
    declared = json.load(open(os.path.join(SPOTIT, 'BIRD_schemas', 'table_constraints.json')))
    mined = json.load(open(os.path.join(SPOTIT_PLUS, 'constraint_extraction', 'constraint_results', 'LLM',
                                        'all_constraints_LLM.json')))
    preds = {os.path.basename(f)[:-len('_sql.json')]: json.load(open(f))
             for f in sorted(glob.glob(os.path.join(SPOTIT, 'predictions', '*_sql.json')))}

    pairs, same_as_gold, total = [], 0, 0
    for q in dev:
        qid, db = q['question_id'], q['db_id']
        gold = clean_up(q['SQL'])
        by_sql = {}
        for system, p in preds.items():
            total += 1
            sql = clean_up(p[str(qid)])
            if sql == gold:
                same_as_gold += 1
                continue
            by_sql.setdefault(sql, []).append(system)
        for sql, systems in by_sql.items():
            pairs.append(dict(question_id=int(qid), db_id=db, difficulty=q.get('difficulty'), systems=systems,
                              schema=schemas[db], pair=[gold, sql]))

    for name, cons in (('declared', declared), ('spotit', mined)):
        path = os.path.join(out, f'bird_{name}.jsonlines')
        with open(path, 'w') as f:
            for i, p in enumerate(pairs):
                cs = cons[p['db_id']][0]
                keep = [_upper_in(c) for c in cs if next(iter(c)) != 'dependency']
                rec = dict(file=f"bird/{p['db_id']}/q{p['question_id']}", index=i, **p, constraint=keep,
                           n_dependencies_dropped=len(cs) - len(keep))
                f.write(json.dumps(rec) + '\n')
        print(f'{path}: {len(pairs)} pairs')
    print(f'{total} predictions, {same_as_gold} identical to gold after normalization, '
          f'{len(pairs)} distinct non-identical pairs over {len(dev)} questions')


if __name__ == '__main__':
    main()
