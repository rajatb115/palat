# SPDX-License-Identifier: MIT
"""Recompute the result tables that are typed into the paper and the supplement, cell by cell.

The supplement's Part IV tables are generated (make_results_tex.py). The tables of the paper
and the remaining tables of the supplement are LaTeX source; this script recomputes every cell
of them, and the numbers in their captions, from the result files.

Usage: python scripts/result_tables.py RESULTS_DIR PAPER_DIR [--write]
PAPER_DIR holds sections/*.tex and supplement/*.tex. Without --write, prints every cell that
differs and exits with status 1 if there is one; with --write, puts the recomputed values into
the .tex files. Table "protects" needs VERIEQL_DIR (Calcite's benchmark file).
"""
import argparse
import collections
import contextlib
import gzip
import io
import json
import os
import re
import statistics
import sys

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')]
R = None
_cache = {}
TIMEOUTS = ('timeout', 'solver_timeout', 'build_timeout')


def load(name):
    if name not in _cache:
        with gzip.open(os.path.join(R, name + '.jsonl.gz'), 'rt') as f:
            _cache[name] = [json.loads(line) for line in f if line.strip()]
    return _cache[name]


def base(name):
    """The run that RQ3--RQ8 start from: results/noretry/ if there is one, else the only run."""
    return load('noretry/' + name if os.path.exists(os.path.join(R, 'noretry', name + '.jsonl.gz')) else name)


def at(rows, bound):
    return [r for r in rows if int(r.get('bound', bound)) == bound]


def n(x):
    return f'{x:,}'.replace(',', '{,}')


def pct(a, b):
    if not b:
        return '--'
    return '100\\%' if a == b else f'{100 * a / b:.1f}\\%'


def med(xs):
    m = statistics.median(xs)
    return n(int(m)) if float(m).is_integer() else str(m)


def p90(xs):
    return sorted(xs)[int(0.9 * len(xs))]


def st(r, m):
    return (r.get(m) or {}).get('status')


def mcs(rows):
    return [m for r in rows if r['status'] == 'relaxed' for m in r['mcs']]


def count(rows, status):
    return sum(r['status'] == status for r in rows)


# ---------------------------------------------------------------- the paper
def relax_table():
    cols = [at(load('leetcode_relax'), 1), at(load('leetcode_relax'), 2), at(load('leetcode_relax_n3'), 3),
            at(load('calcite_relax'), 2)]
    rows = [(label, [n(count(c, s)) for c in cols]) for label, s in (
        ('Equivalent without constraints', 'eq_without_constraints'), ('Relaxed (equivalent only under $\\Sigma$)', 'relaxed'),
        ('Not equivalent under $\\Sigma$', 'neq_under_sigma'), ('Unsupported query', 'unsupported_query'),
        ('Unsupported constraint', 'unsupported_constraint'))]
    rows.append(('Nondeterministic / timeout', [f"{n(count(c, 'nondeterministic'))} / {n(count(c, 'timeout'))}" for c in cols]))
    ms = [mcs(c) for c in cols]
    has = lambda m, *ks: bool({a.split('(')[0] for a in m['removed']} & set(ks))  # noqa: E731
    rows += [('Minimal relaxations (all enumerated)', [n(len(m)) for m in ms]),
             ('\\quad of size 1', [pct(sum(len(x['removed']) == 1 for x in m), len(m)) for m in ms])]
    rows += [(f'\\quad containing $\\{k[0]}$', [n(sum(has(x, *k) for x in m)) for m in ms])
             for k in (('NN',), ('UQ', 'UQ='), ('IND',), ('CHK',))]
    assert all(r.get('mcs_complete', True) for c in cols for r in c), 'an enumeration hit its limit'
    return 'evaluation', 'Relaxed (equivalent only under', rows


def e2_relax_table():
    rs, rows = load('leetcode_e2_relax'), []
    for label, m in (('Alg.~1 (one)', 'alg1'), ('MaxSMT (min.)', 'maxsmt'), ('MCS enum.\\ (all)', 'mcs_enum'), ('B1 (all)', 'b1_exhaustive')):
        ok = [r[m] for r in rs if st(r, m) == 'found']
        secs = [x['secs'] for x in ok]
        rows.append((label, [n(len(ok)), med([x['calls'] for x in ok]), f'{statistics.median(secs):.2f}', f'{p90(secs):.2f}']))
    return 'evaluation', 'MCS enum.\\ (all)', rows


def optimum(rs):
    """{line: size of a minimum answer} on the pairs that Algorithm 2 or B1 solves."""
    return {r['line']: next(r[m]['size'] for m in ('alg2', 'b1_exhaustive') if st(r, m) == 'found')
            for r in rs if 'found' in (st(r, 'alg2'), st(r, 'b1_exhaustive'))}


def e2_strengthen_table():
    rs, rows = load('leetcode_e2_strengthen'), []
    opt = optimum(rs)
    for label, m in (('Algorithm 2', 'alg2'), ('B1 exhaustive', 'b1_exhaustive'), ('B2 greedy deletion', 'b2_greedy'), ('B5 add all', 'b5_add_all')):
        ok = [r[m] for r in rs if st(r, m) == 'found']
        on = [r for r in rs if r['line'] in opt and st(r, m) == 'found']
        inadmissible = sum(r['line'] in opt and st(r, m) == 'inadmissible' for r in rs)
        best = sum(r[m]['size'] == opt[r['line']] for r in on)
        if m in ('alg2', 'b1_exhaustive'):
            assert best == len(on), 'Algorithm 2 and B1 differ in size'
            quality = 'optimal'
        elif m == 'b2_greedy':
            quality = f'optimal {n(best)}, larger {n(len(on) - best)}, inadmissible {n(inadmissible)}'
        else:
            quality = (('never optimal' if not best else f'optimal {n(best)}')
                       + f" (median {med([r[m]['size'] for r in on])} vs {med([opt[r['line']] for r in on])} atoms); inadmissible {n(inadmissible)}")
        secs = [x['secs'] for x in ok]
        rows.append((label, [n(len(ok)), n(sum(st(r, m) in TIMEOUTS for r in rs)), med([x['calls'] for x in ok]),
                             f'{statistics.median(secs):.2f}, {p90(secs):.1f}', quality]))
    return 'evaluation', 'B5 add all &', rows


def qed_table():
    rows = []
    for name, b in (('LeetCode', 'leetcode'), ('Calcite', 'calcite'), ('BIRD, declared keys', 'bird_declared'), ('BIRD, SpotIt+ constraints', 'bird_spotit')):
        bad = {r['line'] for r in at(load(f'{b}_relax'), 2) if r['status'] == 'unsupported_query'} if b == 'calcite' else ()
        rs = [r for r in load(f'{b}_prover') if r['line'] not in bad]
        for label, kinds in (('without constraints', ('eq0',)), ('relaxed', ('eq_sigma',)), ('strengthened', ('eq_str',)),
                             ('calibration', ('neg_sigma', 'neg_mcs'))):
            xs = [r['result'].split(':')[0] for r in rs if r['kind'] in kinds]
            if not xs or (b == 'calcite' and label == 'strengthened'):
                continue
            proved, checked = xs.count('proved'), xs.count('proved') + xs.count('not_proved')
            cal = label == 'calibration'
            rows.append(((name, label), [n(len(xs)), n(checked), f'\\textbf{{{proved}}}' if cal else n(proved), '--' if cal else pct(proved, checked)]))
    return 'evaluation', 'Kind & Cases & Checked', rows


def protects_table():
    if not os.environ.get('VERIEQL_DIR'):
        return None
    import summarize_e9
    import tempfile
    with tempfile.NamedTemporaryFile('w', suffix='.jsonl') as f:
        f.writelines(json.dumps(r) + '\n' for r in base('calcite_relax'))
        f.flush()
        out, argv = io.StringIO(), sys.argv
        sys.argv = ['e9', os.path.join(os.environ['VERIEQL_DIR'], 'benchmarks', 'calcite', 'calcite2.jsonlines'), f.name]
        with contextlib.redirect_stdout(out):
            summarize_e9.main()
        sys.argv = argv
    text = out.getvalue()
    top = {m.group(2).strip(): m.group(1) for m in re.finditer(r'^ +(\d+)  schema +(.+?) {2,}[\d,]+$', text, re.M)}
    rows = [(f'\\sql{{{c}}}', [k]) for c, k in top.items()]
    rows.append(('only two drops together', [re.search(r'two or more constraints together: +(\d+)', text).group(1)]))
    none = re.search(r'no confirmed or illegal relaxation witness: +(\d+)', text).group(1)
    if none != '0':
        rows.append(('no confirmed witness', [none]))
    return 'evaluation', 'only two drops together', rows


# ---------------------------------------------------------------- the supplement
BENCH = ('leetcode', 'bird_declared', 'bird_spotit')


def nondeterminism_table():
    files = ('calcite_relax', 'leetcode_relax', 'bird_declared_relax', 'bird_spotit_relax', 'tpch_calcite_relax')
    cols = [at(load(f), 2) for f in files]
    err = lambda c, s: sum(r['status'] == 'nondeterministic' and s in (r.get('error') or '') for r in c)  # noqa: E731
    analysed = ('eq_without_constraints', 'relaxed', 'neq_under_sigma')
    lite = [f.startswith('bird') for f in files]

    def limited(f, c):
        rs = [r for r in c if r['status'] in analysed]
        if f in ('calcite_relax', 'tpch_calcite_relax'):  # FETCH, which older records' order_limit misses
            path = os.path.join(R, '..', 'data', 'tpch', 'tpch_calcite.jsonlines') if f.startswith('tpch') else \
                os.path.join(os.environ.get('VERIEQL_DIR', ''), 'benchmarks', 'calcite', 'calcite2.jsonlines')
            if not os.path.exists(path):
                return None
            pairs = [json.loads(line)['pair'] for line in open(path)]
            return n(sum(any(re.search(r'\b(LIMIT|FETCH|OFFSET)\b', q.upper()) for q in pairs[r['line']]) for r in rs))
        return n(sum(bool(r.get('order_limit')) for r in rs))
    return 'part3_setup', 'SQLite bare column', [
        ('\\quad \\sql{LIMIT}/\\sql{FETCH}/\\sql{OFFSET} without \\sql{ORDER BY}', [n(err(c, 'LIMIT without')) for c in cols]),
        ('\\quad \\sql{ANY\\_VALUE}', [n(err(c, 'ANY_VALUE')) for c in cols]),
        ('\\quad SQLite bare column', [n(err(c, 'bare column')) if x else '--' for c, x in zip(cols, lite)]),
        ('\\quad \\sql{ORDER BY \\dots\\ LIMIT} in a query', [limited(f, c) for f, c in zip(files, cols)]),
        ('\\quad non-equivalence witnesses', [n(sum(r['status'] == 'neq_under_sigma' and r.get('validation') == 'nondeterministic' for r in c)) for c in cols]),
        ('\\quad relaxation witnesses', [n(sum(m.get('validation') == 'nondeterministic' for m in mcs(c))) for c in cols])]


def admbound_table():
    rows = collections.defaultdict(list)
    for b in BENCH:
        s = {r['line']: r for r in base(f'{b}_strengthen')}
        noadm = {i for i, r in s.items() if r['status'] == 'no_admissible_answer'}
        rows['Pairs without an admissible answer at $M=2$'].append(n(len(noadm)))
        for m in (3, 4):
            rs = load(f'admbound/{b}_noadm_M{m}')
            assert {r['line'] for r in rs} == noadm
            rows[f'\\quad at $M={m}$: answer found / still none / pool insufficient / timeout'].append(
                ' / '.join(n(count(rs, x)) for x in ('strengthened', 'no_admissible_answer', 'pool_insufficient', 'timeout')))
        rows['\\quad whole pool not sufficient (pool check)'].append(n(sum(r['whole_pool'] == 'insufficient' for r in load(f'admbound/{b}_noadm_poolcheck'))))
        blocked = {i for i, r in s.items() if r['status'] == 'strengthened' and r.get('blocked')}
        rs = {r['line']: r for r in load(f'admbound/{b}_sblocked_M3')}
        assert set(rs) == blocked
        rows['Strengthened pairs with a blocked set at $M=2$'].append(n(len(blocked)))
        ok = [i for i, r in rs.items() if r['status'] == 'strengthened']
        rows['\\quad solved at $M=3$'].append(n(len(ok)))
        rows["\\quad Algorithm~2's cost changed"].append(n(sum(
            rs[i]['alg2']['status'] == s[i]['alg2']['status'] == 'Bounded' and len(rs[i]['alg2']['add']) != len(s[i]['alg2']['add']) for i in ok)))
        both = [i for i in ok if rs[i]['stop'] == s[i]['stop'] == 'complete']
        answers = lambda r: {frozenset(a['add']) for a in r['answers']}  # noqa: E731
        rows['\\quad complete in both runs; answer sets changed'].append(f'{n(len(both))}; {n(sum(answers(rs[i]) != answers(s[i]) for i in both))}')
    return 'part4_extra', 'Strengthened pairs with a blocked set', list(rows.items())


def vacuous_table():
    rows = collections.defaultdict(list)
    for b in BENCH:
        every, recs = load(f'{b}_strengthen'), load(f'checks/vacuous_{b}_M2')
        vacuous = [r for r in recs if r['vacuous']]
        good = [r for r in vacuous if any(a['reached'] for a in r['answers'])]
        bad = [r for r in vacuous if all(a['reached'] is False for a in r['answers'])]
        strong = count(every, 'strengthened')
        rows['Strengthened pairs'].append(n(strong))
        rows['\\quad both queries are aggregates without \\sql{GROUP BY}'].append(n(len(recs)))
        rows["\\quad\\quad Algorithm~\\ref{alg:strengthen}'s answer is vacuous"].append(f'{n(len(vacuous))} ({100 * len(vacuous) / strong:.1f}\\%)')
        rows['\\quad\\quad\\quad another listed answer is not'].append(n(len(good)))
        rows['\\quad\\quad\\quad\\quad and has the same size'].append(n(sum(min(len(a['add']) for a in r['answers'] if a['reached']) <= len(r['add']) for r in good)))
        rows['\\quad\\quad\\quad all listed answers are vacuous'].append(n(len(bad)))
        rows['\\quad\\quad\\quad\\quad and the list is complete'].append(n(sum(r['stop'] == 'complete' for r in bad)))
        rows['Strengthened, share of the non-equivalent pairs'].append(f'{100 * strong / len(every):.1f}\\%')
        rows['\\quad without the pairs whose listed answers are all vacuous'].append(f'{100 * (strong - len(bad)) / len(every):.1f}\\%')
    return 'part4_extra', 'both queries are aggregates without', list(rows.items())


def strict_table():
    rows = collections.defaultdict(list)
    for b in BENCH:
        old, new = ({r['line']: r for r in load(x)} for x in (f'{b}_strengthen', f'checks/strict_{b}'))
        was = [r['line'] for r in load(f'checks/vacuous_{b}_M2') if r['vacuous']]
        strong = lambda rs: count(list(rs), 'strengthened')  # noqa: E731
        rows['Non-equivalent pairs of two aggregates without \\sql{GROUP BY}'].append(n(len(new)))
        rows['\\quad strengthened with Definition~\\ref{def:adm}'].append(n(strong(old[i] for i in new)))
        rows['\\quad strengthened with the stricter test'].append(n(strong(new.values())))
        rows['Pairs whose answer was vacuous'].append(n(len(was)))
        rows['\\quad now strengthened with another answer'].append(n(strong(new[i] for i in was)))
        rows['\\quad\\quad of the same size'].append(n(sum(new[i]['status'] == 'strengthened' and len(new[i]['alg2']['add']) == len(old[i]['alg2']['add']) for i in was)))
        rows['\\quad now no admissible answer in the pool'].append(n(count([new[i] for i in was], 'no_admissible_answer')))
        rows['\\quad now timeout'].append(n(count([new[i] for i in was], 'timeout')))
        rows['Strengthened with the stricter test, share of all non-equivalent pairs'].append(
            f"{100 * strong(new.get(i, r) for i, r in old.items()) / len(old):.1f}\\%")
    return 'part4_extra', 'strengthened with the stricter test', list(rows.items())


def llm_table():
    rows = collections.defaultdict(list)
    for b in ('leetcode', 'bird_declared'):
        for setting in ('nothink', 'think'):
            rs = [r for r in load(f'{b}_llm') if r['setting'] == setting]
            solved = [r for r in rs if r['b4']['solved']]
            rows['B4 strengthens (of 595 / 579)'].append(n(len(solved)))
            rows['\\quad minimization shrank the answer'].append(n(sum(len(r['rounds'][-1]['minimized']) < len(r['rounds'][-1]['atoms']) for r in solved)))
            rows['Answers per pair (median)'].append(med([len(r['rounds']) for r in rs]))
            toks = [sum(u['completion_tokens'] for u in r['usage'][:len(r['rounds'])] if u) for r in rs]  # the last call is P3's
            rows['B4 output tokens per pair, median (p90)'].append(f'{n(round(statistics.median(toks)))} ({n(p90(toks))})')
            secs = [r['total_s'] for r in rs]
            rows['Wall-clock per pair, median (p90)'].append(f'{n(round(statistics.median(secs)))}\\,s ({n(round(p90(secs)))}\\,s)')
    return 'part4_extra', 'B4 strengthens (of 595 / 579)', list(rows.items())


def largest_table():
    rows = []
    for name, fam, par, methods in (
            ('Set cover', 'setcover', dict(m=24, n=32), (('Algorithm 2', 'alg2'), ('\\quad greedy hitting set', 'alg2-greedy_hs'),
                                                         ('\\quad no kill sets', 'alg2-no_kill_sets'), ('B1 exhaustive', 'b1'), ('B2 greedy deletion', 'b2'))),
            ('Join chain, strengthen', 'chain_strengthen', dict(k=4, p=8), (('Algorithm 2', 'alg2'), ('\\quad no bound doubling', 'alg2-no_doubling'),
                                                                           ('\\quad no incremental solving', 'alg2-no_incremental'), ('\\quad no kill sets', 'alg2-no_kill_sets'),
                                                                           ('B1 exhaustive', 'b1'), ('B2 greedy deletion', 'b2'))),
            ('2CNF deletion', '2cnf', dict(v=16), (('MaxSMT', 'maxsmt'), ('Algorithm 1', 'alg1'), ('all minimal', 'enum'), ('B1 exhaustive', 'b1')))):
        for label, m in methods:
            rs = [r for r in load('e3') if r['family'] == fam and r['method'] == m and all(r['params'][k] == v for k, v in par.items())]
            ok = [r for r in rs if r['status'] in ('found', 'Bounded')]
            cells = [f'{len(ok)}/{len(rs)}', '--', '--']
            if ok:
                secs = statistics.median(r['secs'] for r in ok)
                ratio = statistics.mean(r['size'] / r['optimum'] for r in ok)
                shown = f'{secs:.2f}' if secs < 1 else f'{secs:.1f}' if secs < 100 else str(round(secs))
                cells[1:] = [med([r['calls'] for r in ok]),
                             shown if m == 'enum' else shown + (', opt.' if ratio == 1 else f', {ratio:.2f}$\\times$')]
            rows.append(((name, label), cells))
    return 'part4_extra', 'greedy hitting set', rows


def realizable_table():
    import realizable as Z
    rows = collections.defaultdict(list)
    for b in ('leetcode', 'calcite', 'bird_declared', 'bird_spotit'):
        rel = [r for r in at(load(f'{b}_relax'), 2) if r['status'] == 'relaxed']
        atom, real = mcs(rel), [c for r in rel for c in Z.realizable_relaxations(r)]
        kept_fk = sum(Z.closure(r['sigma'], m['removed']) != frozenset(m['removed']) for r in rel for m in r['mcs'])
        one = sum(len(c) == 1 or (len(Z.keys(c)) == 1 and all(Z.key(a) or Z.target(a) in Z.keys(c) for a in c)) for c in real)
        rows['Relaxed pairs'].append(n(len(rel)))
        rows['Minimal relaxations over atoms'].append(n(len(atom)))
        rows['\\quad of size 1'].append(pct(sum(len(m['removed']) == 1 for m in atom), len(atom)))
        rows['\\quad drop a key a kept foreign key needs'].append(pct(kept_fk, len(atom)))
        rows['Minimal realizable relaxations'].append(n(len(real)))
        rows['\\quad of size 1 '].append(pct(sum(len(c) == 1 for c in real), len(real)))
        rows['\\quad one atom, or one key with its foreign keys'].append(pct(one, len(real)))
        rows['Pairs whose minimum relaxation grows'].append(pct(sum(
            min(map(len, Z.realizable_relaxations(r))) > min(len(m['removed']) for m in r['mcs']) for r in rel), len(rel)))
        s = [r for r in load(f'{b}_strengthen') if r['status'] == 'strengthened']
        sigma = {r['line']: r['sigma'] for r in rel} | {r['line']: r['sigma'] for r in at(load(f'{b}_relax'), 2) if 'sigma' in r}
        need = {r['line'] for r in s if Z.lacks_key(sigma[r['line']], r['alg2']['add'])}
        rows['Strengthened pairs'].append(n(len(s)))
        rows['\\quad answer adds an inclusion without a key'].append(n(len(need)))
        path = os.path.join(R, f'{b}_realizable.jsonl.gz')
        out = load(f'{b}_realizable') if os.path.exists(path) else []
        assert {r['line'] for r in out} == need
        grow = collections.Counter(len(r['add']) - len(r['alg2']) for r in out if r['status'] == 'Bounded')
        rows['\\quad realizable answer of the same weight'].append(n(grow[0]) if need else '--')
        rows['\\quad one / two / three atoms more'].append(' / '.join(n(grow[k]) for k in (1, 2, 3)) if need else '--')
        assert not [k for k in grow if k not in (0, 1, 2, 3)]
    return 'part4_extra', 'Minimal realizable relaxations', [(k.rstrip(), v) for k, v in rows.items()]


def ties_table():
    rows = collections.defaultdict(list)
    for b in BENCH:
        rs = load(f'{b}_prover_ties')
        proved = sum(r['alg2_proved'] for r in rs)
        alts = [a['result'].split(':')[0] for r in rs for a in r['alts']]
        c = collections.Counter(alts)
        rows['Strengthened pairs'].append(n(len(rs)))
        rows["\\quad Algorithm~2's answer confirmed"].append(n(proved))
        rows['Not confirmed, with an equal-weight alternative'].append(n(sum(not r['alg2_proved'] and r['n_ties'] > 0 for r in rs)))
        rows['\\quad alternatives'].append(n(len(alts)))
        rows['\\quad skipped (an added atom withheld from QED)'].append(n(c['skipped']))
        other = len(alts) - sum(c[k] for k in ('skipped', 'unsupported', 'parse_error', 'proved', 'not_proved'))
        rows['\\quad unsupported / parse error / QED failure'].append(f"{n(c['unsupported'])} / {n(c['parse_error'])} / {n(other)}")
        rows['\\quad checked by QED / proved'].append(f"{n(c['proved'] + c['not_proved'])} / {n(c['proved'])}")
        rows['Pairs confirmed after the tie-break'].append(n(sum(r['label'] == 'Confirmed' for r in rs)))
        rows['\\quad capped at 20 answers, all of minimum weight'].append(n(sum(bool(r['capped']) for r in rs)))
    return 'part4_extra', 'Pairs confirmed after the tie-break', list(rows.items())


TABLES = [relax_table, e2_relax_table, e2_strengthen_table, qed_table, protects_table, nondeterminism_table, admbound_table, vacuous_table, strict_table,
          llm_table, largest_table, realizable_table, ties_table]


def phrases():
    """Numbers in captions and next to tables: (file, text before, value, text after)."""
    rs, opt = load('leetcode_e2_strengthen'), optimum(load('leetcode_e2_strengthen'))
    beyond = [n(sum(st(r, m) == 'found' and r['line'] not in opt for r in rs)) for m in ('b2_greedy', 'b5_add_all')]
    return [('evaluation', '\\caption{Relaxation on the ', n(len(load('leetcode_e2_relax'))), ' relaxed LeetCode pairs'),
            ('evaluation', '\\caption{Strengthening on the ', n(len(rs)), ' LeetCode pairs that are not'),
            ('evaluation', 'an answer (p90: 90th percentile). Quality: on the ', n(len(opt)), ' pairs with a known optimum'),
            ('part4_extra', 'On LeetCode, the optimum is known for ', n(len(opt)), ' pairs, i.e.,'),
            ('part4_extra', 'B2 and B5 also find answers on ', f'{beyond[0]} and {beyond[1]}', ' LeetCode pairs on which')]


# ---------------------------------------------------------------- compare with, or write to, the .tex files
def squeeze(s):
    return re.sub(r'\s+', ' ', s).strip()


def update(text, marker, rows, report):
    """Compare the rows with the tabular that contains ``marker``; returns the text with the
    recomputed cells."""
    envs = [m for m in re.finditer(r'\\begin\{(tabular|longtable)\}.*?\\end\{\1\}', text, re.S) if marker in m.group(0)]
    if len(envs) != 1:
        report(f'{len(envs)} tables contain "{marker}"', '', '')
        return text
    env = envs[0]
    lines, group, used, out = re.split(r'(\\\\(?:\[[^\]]*\])?)', env.group(0)), '', set(), []
    want = [(k if isinstance(k, tuple) else (None, k), cells) for k, cells in rows]
    for part in lines:
        if ('\\toprule' in part and '\\midrule' not in part) or '\\cmidrule' in part:  # the header
            out.append(part)
            continue
        head = re.match(r'(?s)((?:.*\\(?:midrule|toprule|endhead)\b\s*)|\s*)(.*)$', part)
        cells = [squeeze(c) for c in re.split(r'(?<!\\)&', head.group(2))]
        if len(cells) > 1:
            group = cells[0] or group
        for k, ((g, label), new) in enumerate(want):
            if k in used or len(cells) < 2:
                continue
            old = cells[2:] if g is not None else cells[1:]
            if (g is None and cells[0] == label) or (g is not None and cells[1] == label and (group == g or g in GROUPS.get(group, ()))):
                used.add(k)
                if old[:len(new)] != new:
                    for i, v in enumerate(new):
                        if v is not None and (i >= len(old) or old[i] != v):
                            report(f'{(g + ", ") if g else ""}{label} [{i + 1}]', old[i] if i < len(old) else '(none)', v)
                    new = [old[i] if v is None else v for i, v in enumerate(new)]  # None: cannot be recomputed here
                    keep = cells[:2] if g is not None else cells[:1]
                    part = head.group(1) + ' & '.join(keep + new + old[len(new):])
                break
        else:
            if len(cells) > 2 and re.search(r'\d', ''.join(cells[1:])) and 'multicolumn' not in part:
                report(f'row without a source: {cells[:2]}', part.strip()[:60], '')
        out.append(part)
    for k, ((g, label), new) in enumerate(want):
        if k not in used:
            report(f'row missing in the text: {(g or "")} {label}', '', ' & '.join(new))
    return text[:env.start()] + ''.join(out) + text[env.end():]


# parts of a group's name that is split over several rows (tab:e3-largest, tab:qed)
GROUPS = {'32 sets, 24 elements': ('Set cover',), '$k=4$, $p=8$ (optimum 12)': ('Join chain, strengthen',), '16 variables': ('2CNF deletion',),
          'BIRD,': ('BIRD, declared keys', 'BIRD, SpotIt+ constraints'), 'declared keys': ('BIRD, declared keys',),
          'SpotIt+': ('BIRD, SpotIt+ constraints',), 'constraints': ('BIRD, SpotIt+ constraints',)}


def main(results, paper, write=False):
    global R
    R = os.path.abspath(results)
    where = {f: os.path.join(paper, 'sections' if f == 'evaluation' else 'supplement', f + '.tex') for f in ('evaluation', 'part3_setup', 'part4_extra')}
    text = {f: open(p).read() for f, p in where.items()}
    diffs, cells = [], 0
    for table in TABLES:
        res = table()
        if res is None:
            print(f'{table.__name__}: skipped (VERIEQL_DIR is not set)')
            continue
        f, marker, rows = res
        cells += sum(len(c) for _, c in rows)
        text[f] = update(text[f], marker, rows, lambda what, old, new, t=table: diffs.append((t.__name__, what, old, new)))
    for f, before, value, after in phrases():
        pattern = r'\s+'.join(map(re.escape, before.split())) + r'\s*(.*?)\s+' + r'\s+'.join(map(re.escape, after.split()))
        m = re.search(pattern, text[f], re.S)
        cells += 1
        if not m or squeeze(m.group(1)) != value:
            diffs.append(('caption', before.strip(), m.group(1) if m else '(not found)', value))
            if m:
                text[f] = text[f][:m.start(1)] + value + text[f][m.end(1):]
    print(f'{len(TABLES)} hand-written tables, {cells} values; {len(diffs)} differ')
    for d in diffs:
        print(f'  {d[0]}: {d[1]}: text {d[2]!r}, data {d[3]!r}')
    if write:
        for f, p in where.items():
            open(p, 'w').write(text[f])
        print('written')
    return diffs


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('results')
    ap.add_argument('paper')
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args()
    sys.exit(bool(main(a.results, a.paper, a.write)) and not a.write)
