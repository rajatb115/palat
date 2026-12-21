# SPDX-License-Identifier: MIT
"""Summary of experiment E5: unbounded confirmation with QED and bound sensitivity.

Usage: python scripts/summarize_e5.py PROVER.jsonl [BOUNDS.jsonl]
"""
import collections
import json
import sys

TARGETS = ('eq0', 'eq_sigma', 'eq_str')
CALIB = ('neg_sigma', 'neg_mcs')


def outcome(res):
    res = res.split(':')[0]
    return res if res in ('proved', 'not_proved', 'parse_error', 'unsupported') else 'other'


def prover_table(rows):
    by = collections.defaultdict(collections.Counter)
    for r in rows:
        by[r['kind']][outcome(r['result'])] += 1
    cols = ('proved', 'not_proved', 'parse_error', 'unsupported', 'other')
    print(f"{'kind':10s} {'total':>6s} " + ' '.join(f'{c:>11s}' for c in cols) + '  proved/checked  proved/total')
    for kind in TARGETS + CALIB:
        c = by.get(kind)
        if not c:
            continue
        tot = sum(c.values())
        checked = c['proved'] + c['not_proved']
        print(f'{kind:10s} {tot:6d} ' + ' '.join(f'{c[x]:11d}' for x in cols)
              + f'  {100 * c["proved"] / max(checked, 1):13.1f}% {100 * c["proved"] / tot:12.1f}%')
    bad = sum(by[k]['proved'] for k in CALIB)
    print(f'calibration: {bad} known non-equivalent cases proved (must be 0)')

    unsup = collections.Counter(r['result'].split(':', 1)[1].strip().split(' (')[0]
                                for r in rows if r['kind'] in TARGETS and r['result'].startswith('unsupported'))
    print('unsupported reasons (targets):')
    for k, v in unsup.most_common(8):
        print(f'  {v:6d}  {k}')
    drops = collections.Counter((a.split('(')[0], why.split(' (')[0]) for r in rows if r['kind'] in TARGETS
                                for a, why in r.get('dropped', []))
    print('constraints dropped before QED (targets; dropping only weakens the assumptions, so proofs stay sound):')
    for (kind, why), v in drops.most_common():
        print(f'  {v:6d}  {kind:5s} {why}')
    for kind in ('eq_sigma', 'eq_str'):
        rs = [r for r in rows if r['kind'] == kind and r['result'] in ('proved', 'not_proved')]
        nd = [r for r in rs if r.get('dropped')]
        print(f'  {kind}: {len(nd)}/{len(rs)} checked cases lost a constraint; proved among those '
              f'{sum(r["result"] == "proved" for r in nd)}, among the rest {sum(r["result"] == "proved" for r in rs if not r.get("dropped"))}'
              f'/{len(rs) - len(nd)}')
    return {(r['line'], r['kind'], r.get('k', 0)): r for r in rows}


def bounds_table(rows, qed):
    by = collections.defaultdict(collections.Counter)
    for r in rows:
        res = r['result'].split(':')[0]
        if res == 'neq':
            res = 'neq_' + str(r.get('validation'))
        by[(r['kind'], r['bound'])][res] += 1
    print(f"{'kind':10s} {'N':>2s}  results")
    for k in sorted(by):
        print(f'{k[0]:10s} {k[1]:2d}  {dict(by[k])}')
    per = collections.defaultdict(set)
    other = collections.defaultdict(set)  # separating instances the DBMS did not confirm
    first = {}
    for r in rows:
        key = (r['line'], r['kind'], r['k'])
        per[key].add(r['result'].split(':')[0])
        if r['result'] == 'neq' and r.get('validation') == 'confirmed':
            first[key] = min(first.get(key, 99), r['bound'])
        elif r['result'] == 'neq':
            other[key].add(r.get('validation'))
    n = len(per)
    ref = sorted(first)
    only_other = {k: v for k, v in other.items() if k not in first}
    print(f'not refuted, but a larger bound gave an unconfirmed separating instance: {len(only_other)} '
          f'{dict(collections.Counter(x for v in only_other.values() for x in v))}')
    print(f'targets {n}; refuted at a larger bound (DBMS-confirmed witness) {len(ref)} ({100 * len(ref) / max(n, 1):.1f}%); '
          f'first refuting bound {dict(collections.Counter(first.values()))}; '
          f'unrefuted with a timeout {sum("timeout" in v and "neq" not in v for v in per.values())}')
    clash = [k for k in ref if qed.get(k, {}).get('result') == 'proved']
    print(f'refuted targets that QED proved (must be 0): {len(clash)}')
    for k in ref:
        print(f'  line {k[0]:6d} {k[1]:9s} first N={first[k]}  QED: {qed.get(k, {}).get("result", "-")[:40]}')


def main():
    rows = [json.loads(line) for line in open(sys.argv[1])]
    print(f'== QED ({sys.argv[1]})')
    qed = prover_table(rows)
    if len(sys.argv) > 2:
        print(f'\n== bound recheck ({sys.argv[2]})')
        bounds_table([json.loads(line) for line in open(sys.argv[2])], qed)


if __name__ == '__main__':
    main()
