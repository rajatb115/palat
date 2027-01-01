# SPDX-License-Identifier: MIT
"""k* statistics for the strengthening pairs (admissibility bound M; supplement, Part IV).

k* is the largest number of occurrences of one relation in the FROM clause of one
SELECT block (Lemma adm-small). Reported per pair as the max over both queries.
Each parenthesised subquery is its own block; a table name followed by '.' is a column
reference, not an occurrence. Also reports the simpler upper bound: occurrences of one
relation anywhere in a query.

Usage: python scripts/kstar_stats.py BENCH.jsonlines STRENGTHEN.jsonl [STATUS ...]
"""
import collections
import gzip
import json
import re
import sys

CLAUSE_END = re.compile(r'\b(WHERE|GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|UNION|INTERSECT|EXCEPT|WINDOW)\b', re.I)


def blocks(sql):
    """Yield the text of every block, with nested parentheses replaced by a placeholder."""
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    stack, buf = [], ['']
    for ch in sql:
        if ch == '(':
            stack.append(len(buf))
            buf.append('')
        elif ch == ')' and stack:
            inner = buf.pop()
            stack.pop()
            yield inner
            buf[-1] += ' __SUB__ '
        else:
            buf[-1] += ch
    yield from buf


def from_counts(block, tables):
    best = 0
    for part in re.split(r'\bFROM\b', block, flags=re.I)[1:]:
        m = CLAUSE_END.search(part)
        seg = part[:m.start()] if m else part
        c, prev_table, prev = collections.Counter(), False, ''
        for t in re.findall(r'(?<![\w.])[A-Za-z_]\w*\b(?!\s*\.)|,', seg):  # not ATOM in ATOM1.X or T.ATOM
            t = t.upper()
            # an alias (after AS, or right after a table) is not an occurrence
            is_occ = t in tables and prev != 'AS' and not prev_table
            c[t] += is_occ
            prev_table, prev = is_occ, t
        best = max(best, max(c.values(), default=0))
    return best


def anywhere(sql, tables):
    toks = re.findall(r'(?<![\w.])[A-Za-z_]\w*\b(?!\s*\.)', re.sub(r"'(?:[^']|'')*'", "''", sql))
    c = collections.Counter(t.upper() for t in toks if t.upper() in tables)
    return max(c.values(), default=0)


def main():
    bench, res, *statuses = sys.argv[1:]
    pairs = [json.loads(line) for line in open(bench)]
    with (gzip.open(res, 'rt') if res.endswith('.gz') else open(res)) as f:
        recs = [json.loads(line) for line in f]
    if statuses:
        recs = [r for r in recs if r['status'] in statuses]
    k, up = collections.Counter(), collections.Counter()
    for r in recs:
        p = pairs[r['line']]
        tables = {t.upper() for t in p['schema']}
        k[max(from_counts(b, tables) for q in p['pair'] for b in blocks(q))] += 1
        up[max(anywhere(q, tables) for q in p['pair'])] += 1
    n = len(recs)
    print(f'{res} {statuses or "all"}: {n} pairs')
    print('  k* per block   :', dict(sorted(k.items())), f'k*>2: {sum(v for x, v in k.items() if x > 2)}')
    print('  per query (ub) :', dict(sorted(up.items())), f'>2: {sum(v for x, v in up.items() if x > 2)}')


if __name__ == '__main__':
    main()
