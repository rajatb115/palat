# SPDX-License-Identifier: MIT
"""Turn the Calcite TPC-H rewrite pairs into a VeriEQL-format benchmark (TPC-H pilot, E9).

Every column is NOT NULL, each table has its primary key, and the nine single-column
foreign keys of the TPC-H specification are declared (the composite key from LINEITEM to
PARTSUPP is not: the constraint format has single-column foreign keys only; dropping it
only weakens Sigma). DECIMAL is encoded as REAL and CHAR as VARCHAR.

Usage: python tools/tpch/make_bench.py SCHEMA.json PAIRS.jsonl OUT.jsonlines
"""
import json
import sys

TYPES = {'INT': 'INT', 'VARCHAR': 'VARCHAR', 'DECIMAL': 'REAL', 'DATE': 'DATE'}


def main(schema_path, pairs_path, out_path):
    spec = json.load(open(schema_path))
    schema = {t: {c['name']: TYPES[c['type']] for c in v['columns']} for t, v in spec.items()}
    cons = []
    for t, v in spec.items():
        cons.append({'primary': [{'value': f'{t}__{c}'} for c in v['primary_key']]})
    for t, v in spec.items():
        for fk in v['foreign_keys']:
            cons.append({'foreign': [{'value': f"{t}__{fk['column']}"}, {'value': f"{fk['table']}__{fk['ref']}"}]})
    for t, v in spec.items():
        cons += [{'not_null': {'value': f"{t}__{c['name']}"}} for c in v['columns']]
    with open(out_path, 'w') as f:
        for i, line in enumerate(open(pairs_path)):
            r = json.loads(line)
            f.write(json.dumps({'benchmark': 'TPCH-Calcite', 'index': i, 'file': f"{r['query']}/{r['base']}/{r['rule']}",
                                'schema': schema, 'constraint': cons,
                                'pair': [q.replace('TPCH.', '') for q in r['pair']]}) + '\n')
    print(f'{i + 1} pairs, {len(cons)} constraints')


if __name__ == '__main__':
    main(*sys.argv[1:4])
