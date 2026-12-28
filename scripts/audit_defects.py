# SPDX-License-Identifier: MIT
"""Audit of the VeriEQL defects that the paper claims: is each one a bug, and is it fixed here?

For every case of supplement/reproductions/_harness/verieql_cases.py:
  1 original   unmodified VeriEQL gives the wrong answer (each source tree in --verieql);
  2 proof      a concrete database shows on the DBMSs that this answer is wrong: for EQU the two
               queries return different rows on it; for NEQ they return the same rows on
               VeriEQL's own counterexample;
  3 ours       this checker gives the right answer for the pair, with a witness that the DBMS
               confirms if it is "not equivalent", or refuses the pair as unsupported;
  4 rows       the formulas of this checker compute the DBMS's result rows for both queries on the
               database of step 2 and on --count random databases.
Step 2 is a proof, not a test: one database settles it. Steps 3 and 4 are evidence for the fix.

Usage: python scripts/audit_defects.py OUT.md [--verieql DIR ...] [--count 100]
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]
HARNESS = next(p for p in (os.path.join(HERE, '..', *d, 'reproductions', '_harness') for d in (('paper_a', 'supplement'), ('supplement',)))
               if os.path.isdir(p))
sys.path.insert(0, HARNESS)


def original(cid, tree):
    """(wrong as claimed?, transcript) of the unmodified tool, in a process of its own."""
    env = dict(os.environ, VERIEQL_DIR=tree, PYTHONHASHSEED='1')
    for mine, theirs in (('FLIP_PG_DSN', 'PG_DSN'), ('FLIP_MYSQL_SOCKET', 'MYSQL_SOCKET')):
        if os.environ.get(mine):  # the harness has names of its own for the two servers
            env[theirs] = os.environ[mine]
    env.pop('FLIP_DBMS', None)
    run = subprocess.run([sys.executable, '-W', 'ignore', 'run_verieql_case.py', cid], cwd=HARNESS, env=env, capture_output=True,
                         text=True, timeout=600)
    if 'summary:' not in run.stdout:  # not the same as "not reproduced"
        sys.exit(f'{cid}: the reproduction itself failed:\n{run.stderr[-1500:]}')
    out = run.stdout
    return f"{{'{cid}': True}}" in out, out


def ours(case, dbms, count):
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql.convert import convert
    from flipsql.validate import validate
    from output_check import check_pair
    os.environ['FLIP_DBMS'] = dbms
    pair = [case['q1'], case['q2']]
    atoms = convert(case.get('constraints')).atoms
    want = 'not equivalent' if case['kind'] == 'wrong_equ' else 'equivalent'
    try:
        ch = FlipChecker(case['schema'], *pair, atoms, bound=case['bound'], timeout_ms=60000)
    except UnsupportedPair as e:
        return {'answer': 'refused', 'ok': not re.search(r'(Attribute|Type|Key|Index|Value|Name)Error|Z3Exception', str(e)),
                'note': str(e).split('Error: ')[-1][:80]}
    w = ch.separating(atoms)
    res = {'answer': 'equivalent' if w is None else 'not equivalent'}
    res['ok'] = res['answer'] == want
    if w is not None:
        v = validate(ch.schema, w.instance, *pair, atoms, ordered=ch.list_semantics, dbms=dbms)
        res['witness'] = v.status
        # VeriEQL's counterexample is wrong for the pair of X10 too, but its queries do differ when groups tie
        res['ok'] = v.status == 'confirmed' or (case['kind'] == 'spurious_neq' and v.status == 'nondeterministic')
        res['answer'] += '' if v.status == 'confirmed' else f' ({v.status})'
    r = check_pair({'pair': {'schema': case['schema'], 'pair': pair, 'constraint': case.get('constraints')}, 'line': 0,
                    'opt': {'dbms': dbms, 'count': count, 'seed': 11, 'bound': case['bound']}})
    n = r.get('counts', {})
    res['rows'] = f"{n.get('equal', 0)} equal, {n.get('wrong rows', 0) + n.get('excluded', 0)} wrong" if n else r['status']
    res['ok'] &= r['status'] == 'agrees' and n.get('equal', 0) > 0
    return res


def main():
    from verieql_cases import CASES
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--verieql', nargs='+', default=[os.environ.get('VERIEQL_DIR', os.path.join(HERE, '..', '..', 'external', 'verieql'))])
    ap.add_argument('--count', type=int, default=100)
    ap.add_argument('--only', nargs='+', default=None)
    a = ap.parse_args()
    names = []
    for d in a.verieql:
        head = subprocess.run(['git', '-C', d, 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(['git', '-C', d, 'status', '--porcelain', '--untracked-files=no'], capture_output=True, text=True).stdout.strip()
        if not head or dirty:
            sys.exit(f'{d}: not an unmodified git checkout')
        names.append(head)
    lines = ['| ID | Defect | Claimed wrong answer | ' + ' | '.join(f'original {x}' for x in names) + ' | our answer | rows against the DBMS |',
             '|---|---|---|' + '---|' * len(names) + '---|---|']
    problems, record = [], {}
    for cid, c in CASES.items():
        if a.only and cid not in a.only:
            continue
        proofs = [original(cid, d) for d in a.verieql]
        problems += [f'{cid}: not reproduced on {x}' for x, (ok, _) in zip(names, proofs) if not ok]
        o = {d: ours(c, d, a.count) for d in c['dbms']}
        problems += [f'{cid}: our checker on {d}: {r}' for d, r in o.items() if not r['ok']]
        answers = sorted({r['answer'] + (f" ({r['note']})" if 'note' in r else '') for r in o.values()})
        lines.append(f"| {cid} | {c['title']} | {'EQU' if c['kind'] == 'wrong_equ' else 'NEQ'} | "
                     + ' | '.join('wrong, proved on ' + ', '.join(c['dbms']) if ok else 'NOT REPRODUCED' for ok, _ in proofs)
                     + f" | {'; '.join(answers)} | " + '; '.join(f"{d}: {r['rows']}" for d, r in o.items() if 'rows' in r) + ' |')
        record[cid] = {'original': dict(zip(names, (p[1] for p in proofs))), 'ours': o}
        print(lines[-1], flush=True)
    with open(a.out, 'w') as f:
        f.write('\n'.join(lines) + '\n\n' + (f'{len(problems)} problems:\n' + '\n'.join('- ' + p for p in problems) if problems
                                               else f'{len(record)} cases, no problems.') + '\n')
    with open(os.path.splitext(a.out)[0] + '.json', 'w') as f:
        json.dump(record, f, indent=1, default=str)
    print(f'\n{len(record)} cases, {len(problems)} problems')
    for p in problems:
        print('  PROBLEM', p)
    sys.exit(bool(problems))


if __name__ == '__main__':
    main()
