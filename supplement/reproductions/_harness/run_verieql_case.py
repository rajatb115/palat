# SPDX-License-Identifier: MIT
"""Run one VeriEQL case against upstream VeriEQL and the DBMS; print a proof transcript.

Usage: python run_verieql_case.py X11 [X4a ...]   (or `all`)
"""
import os
import sys

from harness import run_on, same, split_counterexample, verieql, version
from verieql_cases import CASES


def run(cid):
    c = CASES[cid]
    print(f'=== {cid}: {c["title"]}')
    print(f'Q1: {c["q1"]}\nQ2: {c["q2"]}')
    if c.get('constraints'):
        print(f'constraints (VeriEQL format): {c["constraints"]}')
    r = verieql(c['schema'], c['q1'], c['q2'], c['bound'], c.get('constraints', ()), c['dialect'])
    print(f'upstream VeriEQL (bound {c["bound"]}, dialect {c["dialect"]}): {r["verdict"]}')
    ok = False
    if c['kind'] == 'spurious_neq':
        if r['verdict'] != 'NEQ' or not r['counterexample']:
            print('NOT REPRODUCED: expected NEQ with a counterexample')
            return False
        setup = split_counterexample(r['counterexample'])
        print('VeriEQL counterexample:\n  ' + ';\n  '.join(setup) + ';')
        ok = True
        for d in c['dbms']:
            a, b = run_on(d, setup, [c['q1'], c['q2']])
            eq = same(a, b, c['ordered'])
            print(f'{version(d)}: Q1 -> {a}; Q2 -> {b}; {"identical" if eq else "DIFFERENT"}')
            ok = ok and eq
        print('=> counterexample is spurious (both queries return the same result)' if ok
              else '=> counterexample NOT spurious on some DBMS')
    else:
        if r['verdict'] != 'EQU':
            print('NOT REPRODUCED: expected EQU')
            return False
        dbs = c['db'] if isinstance(c['db'], dict) else {d: c['db'] for d in c['dbms']}
        ok = True
        for d in c['dbms']:
            print(f'database ({d}):\n  ' + ';\n  '.join(dbs[d]) + ';')
            a, b = run_on(d, dbs[d], [c['q1'], c['q2']])
            eq = same(a, b, c['ordered'])
            print(f'{version(d)}: Q1 -> {a}; Q2 -> {b}; {"identical" if eq else "DIFFERENT"}')
            ok = ok and not eq
        print('=> VeriEQL\'s EQU is wrong (the database separates the queries)' if ok
              else '=> NOT shown: the database does not separate the queries on some DBMS')
    print(f'why: {c["why"]}')
    return ok


if __name__ == '__main__':
    ids = list(CASES) if sys.argv[1:] == ['all'] else sys.argv[1:]
    if 'PYTHONHASHSEED' not in os.environ and any(CASES[c].get('seed') for c in ids):  # X9d depends on Python's hash
        os.execve(sys.executable, [sys.executable, *sys.argv], dict(os.environ, PYTHONHASHSEED='1'))
    res = {cid: run(cid) for cid in ids}
    print('\nsummary:', res)
