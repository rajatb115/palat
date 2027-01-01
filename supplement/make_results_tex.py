"""Generate part4_results.tex (the complete result tables of the supplement) from the
artifact's result files.

Usage: python make_results_tex.py RESULTS_DIR [OUT.tex]
RESULTS_DIR holds the *.jsonl.gz files of the artifact (results/).
"""
import collections
import gzip
import json
import os
import re
import statistics
import sys

R = os.path.abspath(sys.argv[1])
OUT = sys.argv[2] if len(sys.argv) > 2 else 'part4_results.tex'


def load(name):
    p = os.path.join(R, name + '.jsonl.gz')
    if not os.path.exists(p):
        return None
    with gzip.open(p, 'rt') as f:
        return [json.loads(line) for line in f if line.strip()]


def base(name):
    """The run that RQ3--RQ8 start from: results/noretry/ if there is one, else the only run."""
    return load('noretry/' + name) or load(name) or []


def n(x):
    return f'{x:,}'.replace(',', '{,}') if isinstance(x, int) else str(x)


def pct(a, b):
    return f'{100 * a / b:.1f}\\%' if b else '--'


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def fmt(x, d=2):
    if x is None:
        return '--'
    if isinstance(x, float) and not x.is_integer():
        return f'{x:.{d}f}'
    return n(int(x))


def tt(s):
    return '\\texttt{' + str(s).replace('_', '\\_').replace('&', '\\&').replace('%', '\\%').replace('#', '\\#') + '}'


out = []
w = out.append

# ---------------------------------------------------------------- relaxation
w('\\section{Relaxation (RQ1)}\\label{sec:res-relax}\n')
w('The table gives the status of every pair under its declared constraints $\\Sigma$, per benchmark and bound. '
  '``Relaxed\'\' means equivalent under $\\Sigma$ but not without it. Witness validation is '
  'counted per witness (non-equivalence witnesses of \\textsf{neq} pairs; one witness per '
  'minimal relaxation of relaxed pairs).\n')
cols = [('Calcite', 'calcite_relax', b) for b in (1, 2, 3)] + \
       [('LeetCode', 'leetcode_relax', b) for b in (1, 2)] + [('LeetCode', 'leetcode_relax_n3', 3)] + \
       [('BIRD decl.', 'bird_declared_relax', 2), ('BIRD SpotIt+', 'bird_spotit_relax', 2),
        ('TPC-H', 'tpch_calcite_relax', 2)]
data = {}
for label, f, b in cols:
    rs = load(f)
    if rs is None:
        continue
    data[(label, b)] = [r for r in rs if int(r.get('bound', b)) == b]
statuses = ['eq_without_constraints', 'relaxed', 'neq_under_sigma', 'unsupported_query', 'unsupported_constraint',
            'nondeterministic', 'timeout', 'crash']
names = {'eq_without_constraints': 'equivalent without constraints', 'relaxed': 'relaxed',
         'neq_under_sigma': 'not equivalent under $\\Sigma$', 'unsupported_query': 'unsupported query',
         'unsupported_constraint': 'unsupported constraint', 'nondeterministic': 'nondeterministic',
         'timeout': 'timeout', 'crash': 'crash'}
keys = list(data)
w('\\begin{center}\\scriptsize\\setlength{\\tabcolsep}{3pt}')
w('\\begin{tabular}{@{}l' + 'r' * len(keys) + '@{}}\\toprule')
w(' & ' + ' & '.join(f'{l}' for l, _ in keys) + '\\\\')
w(' & ' + ' & '.join(f'$N{{=}}{b}$' for _, b in keys) + '\\\\\\midrule')
for s in statuses:
    w(names[s] + ' & ' + ' & '.join(n(sum(r['status'] == s for r in data[k])) for k in keys) + '\\\\')
w('\\midrule total & ' + ' & '.join(n(len(data[k])) for k in keys) + '\\\\')
rows = []
for k in keys:
    mcs = [m for r in data[k] if r['status'] == 'relaxed' for m in r.get('mcs', [])]
    rel = [r for r in data[k] if r['status'] == 'relaxed']
    kinds = collections.Counter(k for m in mcs for k in set(m.get('kinds') or [a.split('(')[0] for a in m['removed']]))
    v = collections.Counter(m.get('validation') for m in mcs)
    nv = collections.Counter(r.get('validation') for r in data[k] if r['status'] == 'neq_under_sigma')
    rows.append(dict(mcs=len(mcs), size1=sum(len(m['removed']) == 1 for m in mcs),
                     per=med([len(r.get('mcs', [])) for r in rel]), kinds=kinds, v=v, nv=nv))
w('\\midrule minimal relaxations & ' + ' & '.join(n(x['mcs']) for x in rows) + '\\\\')
w('\\quad of size 1 & ' + ' & '.join(pct(x['size1'], x['mcs']) for x in rows) + '\\\\')
w('\\quad per relaxed pair (median) & ' + ' & '.join(fmt(x['per']) for x in rows) + '\\\\')
for kd in ('NN', 'UQ', 'UQ=', 'IND', 'CHK'):
    w(f'\\quad containing ${ {"NN": chr(92) + "NN", "UQ": chr(92) + "UQ", "UQ=": chr(92) + "UQ_=", "IND": chr(92) + "IND", "CHK": chr(92) + "CHK"}[kd] }$ & ' + ' & '.join(n(x['kinds'].get(kd, 0)) for x in rows) + '\\\\')
w('\\midrule \\textsf{neq} witnesses confirmed & ' + ' & '.join(n(x['nv'].get('confirmed', 0)) for x in rows) + '\\\\')
for st in ('inconclusive', 'nondeterministic', 'refuted'):
    w(f'\\quad {st} & ' + ' & '.join(n(x['nv'].get(st, 0)) for x in rows) + '\\\\')
w('relaxation witnesses confirmed & ' + ' & '.join(n(x['v'].get('confirmed', 0)) for x in rows) + '\\\\')
for st in ('invalid_after_relaxation', 'inconclusive', 'nondeterministic', 'refuted'):
    w(f'\\quad {st.replace("_", " ")} & ' + ' & '.join(n(x['v'].get(st, 0)) for x in rows) + '\\\\')
w('\\bottomrule\\end{tabular}\\end{center}\n')

# unsupported reasons
def reason(error):
    r = raw_reason(error)
    return 'window function' if r in ('OVER', 'function or operator OVER') else r


def raw_reason(error):
    """The reason without the query's number, the exception type and names from the query."""
    e = re.sub(r'\s+', ' ', re.sub(r'^encode( query \d)?: ', '', error)).strip()
    kind, _, text = e.partition(': ')
    if kind == 'parse' or 'ParserSyntaxError' in e:
        return 'the parser rejects the query'
    if kind == 'CorrelatedQueryError':
        return 'correlated subquery'
    if kind in ('UnknownColumnError', 'UnknownDatabaseError', 'AmbiguousColumnError', 'SyntaxError'):
        return 'name resolution: ' + kind
    if kind == 'verifier':
        return 'verifier: ' + text.split(':')[0]
    if kind == 'NotImplementedError':  # the message is the parsed expression, {'function': arguments}
        f = re.match(r"\{'(\w+)'", text)
        casts = ('real', 'float', 'double', 'decimal', 'numeric', 'int', 'integer', 'bigint', 'char', 'varchar', 'text', 'signed', 'unsigned')
        return 'not implemented' if not f else ('CAST to ' if f.group(1) in casts else 'function or operator ') + f.group(1).upper()
    if kind.endswith('Error'):
        text = re.sub(r'^Not supported feature: ', '', text)
        return (re.sub(r"'[^']*'|\{.*|\[.*", '...', text).strip(' .') or kind)[:90]
    return e[:90]


w('\\paragraph{Why pairs are unsupported.} The lists give the most frequent reasons per benchmark and the number of pairs (at the '
  'largest bound run for all pairs).\n')
for label, f, b in [('Calcite', 'calcite_relax', 2), ('LeetCode', 'leetcode_relax', 2),
                    ('BIRD (both constraint sets)', 'bird_declared_relax', 2), ('TPC-H', 'tpch_calcite_relax', 2)]:
    rs = [r for r in (load(f) or []) if int(r.get('bound', b)) == b and r['status'] == 'unsupported_query']
    c = collections.Counter(reason(str(r.get('error', ''))) for r in rs)
    w(f'\\noindent\\textbf{{{label}}} ({n(len(rs))} pairs):')
    w('\\begin{itemize}\\itemsep0pt\\scriptsize')
    for k, v in c.most_common(8):
        w(f'\\item {n(v)}: {tt(k)}')
    w('\\end{itemize}')

# ---------------------------------------------------------------- strengthening
w('\\section{Strengthening (RQ1)}\\label{sec:res-strengthen}\n')
w('The table covers the pairs that are not equivalent under $\\Sigma$ at $N=2$, with the template pool $P_1$ and $M=2$.\n')
w('\\begin{center}\\small\\begin{tabular}{@{}lrrrr@{}}\\toprule')
S = [('Calcite', 'calcite_strengthen'), ('LeetCode', 'leetcode_strengthen'), ('BIRD decl.', 'bird_declared_strengthen'),
     ('BIRD SpotIt+', 'bird_spotit_strengthen')]
SD = {lab: load(f) for lab, f in S}
w(' & ' + ' & '.join(l for l, _ in S) + '\\\\\\midrule')
for st, lab in (('strengthened', 'strengthened'), ('pool_insufficient', 'pool insufficient'),
                ('no_admissible_answer', 'no admissible answer'), ('timeout', 'timeout'),
                ('witness_refuted', 'loop witness refuted on the DBMS')):
    w(lab + ' & ' + ' & '.join(n(sum(r['status'] == st for r in SD[l])) for l, _ in S) + '\\\\')
w('\\midrule pool size (median) & ' + ' & '.join(fmt(med([r.get('n_pool') for r in SD[l] if r.get('n_pool') is not None])) for l, _ in S) + '\\\\')
for k in (1, 2, 3):
    w(f'Alg.~2 answer of size {k} & ' + ' & '.join(n(sum(r['status'] == 'strengthened' and len(r['alg2']['add']) == k for r in SD[l])) for l, _ in S) + '\\\\')
w('Alg.~2 answer of size $\\ge4$ & ' + ' & '.join(n(sum(r['status'] == 'strengthened' and len(r['alg2']['add']) >= 4 for r in SD[l])) for l, _ in S) + '\\\\')
w('answers enumerated (median) & ' + ' & '.join(fmt(med([len(r.get('answers', [])) for r in SD[l] if r['status'] == 'strengthened'])) for l, _ in S) + '\\\\')
w('enumeration hit the limit (20) & ' + ' & '.join(n(sum(r['status'] == 'strengthened' and r.get('stop') == 'limit' for r in SD[l])) for l, _ in S) + '\\\\')
w('inadmissible sets blocked (total) & ' + ' & '.join(n(sum(r.get('blocked') or 0 for r in SD[l])) for l, _ in S) + '\\\\')


def loopval(rs, st):
    return sum((r.get('validation') or {}).get(st, 0) + ((r.get('alg2') or {}).get('validation') or {}).get(st, 0) for r in rs)


w('\\midrule loop witnesses run on the DBMS & ' + ' & '.join(
    n(sum(loopval(SD[l], k) for k in ('confirmed', 'nondeterministic', 'inconclusive', 'validation_error', 'refuted', 'violates')))
    for l, _ in S) + '\\\\')
for k, lab in (('confirmed', 'confirmed'), ('nondeterministic', 'nondeterministic (tie-dependent)'),
               ('inconclusive', 'inconclusive (a query fails on the DBMS)'), ('refuted', 'refuted'), ('violates', 'violates a constraint'),
               ('validation_error', 'validation error')):
    if k in ('refuted', 'violates', 'validation_error') and not any(loopval(SD[l], k) for l, _ in S):
        continue
    w(f'\\quad {lab} & ' + ' & '.join(n(loopval(SD[l], k)) for l, _ in S) + '\\\\')
w('\\bottomrule\\end{tabular}\\end{center}\n')
w('\\noindent Pairs that reached the time limit or stopped with a refuted witness have no record of their loop witnesses, so the last rows do not count them.\n')
w('\\noindent The six most frequent kinds of Algorithm~2\'s answers per benchmark are:')
w('\\begin{itemize}\\itemsep0pt\\small')
for l, _ in S:
    c = collections.Counter('+'.join(sorted(set(a.split('(')[0] for a in r['alg2']['add']))) for r in SD[l]
                            if r['status'] == 'strengthened')
    if not c:  # Calcite: no pair is strengthened
        continue
    w(f'\\item {l}: ' + ', '.join(f'{tt(k)} {n(v)}' for k, v in c.most_common(6)))
w('\\end{itemize}')

# ---------------------------------------------------------------- E2
w('\\section{Comparison with baselines (RQ2, E2)}\\label{sec:res-e2}\n')
for mode, methods, title in [('relax', ['alg1', 'maxsmt', 'mcs_enum', 'b1_exhaustive'], 'Relaxation (relaxed pairs)'),
                             ('strengthen', ['alg2', 'alg2_fixed', 'b1_exhaustive', 'b2_greedy', 'b5_add_all'],
                              'Strengthening (pairs not equivalent under $\\Sigma$)')]:
    w(f'\\paragraph{{{title}.}} For each method, the table gives the number of pairs with an answer, the timeouts (including solver '
      'timeouts), and the median number of solver calls and seconds over the pairs with an answer.\n')
    w('\\begin{center}\\scriptsize\\begin{tabular}{@{}ll' + 'r' * 4 + '@{}}\\toprule')
    w('Benchmark & Method & Found & Timeouts & Calls & Seconds\\\\\\midrule')
    for lab, b in [('Calcite', 'calcite'), ('LeetCode', 'leetcode'), ('BIRD decl.', 'bird_declared'), ('BIRD SpotIt+', 'bird_spotit')]:
        rs = load(f'{b}_e2_{mode}') or []
        for i, m in enumerate(methods):
            xs = [r[m] for r in rs if isinstance(r.get(m), dict)]
            ok = [x for x in xs if x.get('status') == 'found']
            to = sum(x.get('status') in ('timeout', 'solver_timeout', 'build_timeout') for x in xs)
            w(f'{lab + f" ({n(len(rs))})" if i == 0 else ""} & {tt(m)} & {n(len(ok))} & {n(to)} & '
              f'{fmt(med([x.get("calls") for x in ok]))} & {fmt(med([x.get("secs") for x in ok]))}\\\\')
        w('\\midrule' if b != 'bird_spotit' else '')
    w('\\bottomrule\\end{tabular}\\end{center}\n')
    if mode == 'relax':  # is Algorithm 1's minimal relaxation also minimum?
        both = {b: [r for r in load(f'{b}_e2_relax') if r['alg1'].get('status') == r['maxsmt'].get('status') == 'found'] for b in ('leetcode', 'bird_declared', 'bird_spotit')}
        gap = {b: [len(r['alg1']['answer']) - len(r['maxsmt']['answer']) for r in rs] for b, rs in both.items()}
        assert all(set(x) == {0, 1} for x in gap.values())
        w('\\noindent Algorithm~1 and MaxSMT both finish on ' + ' / '.join(n(len(x)) for x in gap.values()) + " pairs (LeetCode / BIRD, declared keys / BIRD, SpotIt+). Algorithm~1's answer is "
          'a minimum one for ' + ' / '.join(f'{100 * x.count(0) / len(x):.1f}\\%' for x in gap.values()) + ' of them and one atom larger for the others.\n')

# ---------------------------------------------------------------- E3
w('\\section{Scalability and ablations (RQ2, E3)}\\label{sec:res-e3}\n')
w('The table lists every instance of the synthetic families, per parameter setting and method. It gives the solved runs, the '
  'median seconds and solver calls over these runs, and the mean ratio of the answer size to the '
  'independently computed optimum. \\texttt{enum} stops after 500 minimal relaxations ('
  + ('reached at ' + ', '.join(f'$v={v}$ by {k} of 3 instances' for v, k in sorted(collections.Counter(
      r['params']['v'] for r in load('e3') or [] if r['method'] == 'enum' and r.get('n_mcs') == 500 and 'v' in r['params']).items())))
  + '), and \\texttt{b1} stops at the first, minimum relaxation. '
  'These runs use the plain solver and no DBMS check.\n')
E3 = load('e3') or []
g = collections.defaultdict(list)
for r in E3:
    prm = {k: v for k, v in r['params'].items() if k != 'seed'}
    g[(r['family'], json.dumps(prm, sort_keys=True), r['method'])].append(r)
w('\\begin{longtable}{@{}llrrrr@{}}\\toprule Family & Parameters / method & Solved & Seconds & Calls & Size/opt\\\\\\midrule\\endhead')
last = None
for (fam, prm, m), rs in sorted(g.items(), key=lambda kv: (kv[0][0], [v for v in json.loads(kv[0][1]).values() if not isinstance(v, str)], kv[0][2])):
    p = json.loads(prm)
    p.pop('seed', None)
    key = (fam, json.dumps(p, sort_keys=True))
    ok = [r for r in rs if r.get('status') in ('found', 'Bounded')]
    ratio = [r['size'] / r['optimum'] for r in ok if r.get('optimum')]
    label = (fam.replace('_', ' ') + ' ' + ', '.join(f'{k}={v}' for k, v in p.items())) if key != last else ''
    w(f'{label} & {tt(m)} & {len(ok)}/{len(rs)} & {fmt(med([r.get("secs") for r in ok]))} & '
      f'{fmt(med([r.get("calls") for r in ok]))} & {fmt(statistics.mean(ratio)) if ratio else "--"}\\\\')
    last = key
w('\\bottomrule\\end{longtable}\n')

# ---------------------------------------------------------------- QED and bounds
w('\\section{Strength of the guarantees (RQ3)}\\label{sec:res-guarantees}\n')
stale = {r['line'] for r in load('calcite_relax') if int(r['bound']) == 2 and r['status'] == 'unsupported_query'} & \
    {r['line'] for b in ('calcite_prover', 'calcite_bounds') for r in load(b) or []}
left_out = '' if not stale else ' Calcite pair ' + ', '.join(map(str, sorted(stale))) + ' is left out: RQ1 rejects it as unsupported.'
w('\\paragraph{Unbounded confirmation with QED.} The table distinguishes these kinds of cases: \\textsf{eq0} (equivalent without '
  'constraints), \\textsf{eq\\_sigma} (relaxed pairs under $\\Sigma$), \\textsf{eq\\_str} '
  '(Algorithm~2\'s answer added), and the calibration kinds \\textsf{neg\\_sigma} and '
  '\\textsf{neg\\_mcs} (known non-equivalent cases, which must never be proved).' + left_out + ' ``Other\'\' is a QED crash or timeout.\n')
w('\\begin{center}\\scriptsize\\begin{tabular}{@{}llrrrrrr@{}}\\toprule Benchmark & Kind & Cases & Proved & Not proved & Parse error & Unsupported & Other\\\\\\midrule')
for lab, b in [('Calcite', 'calcite_prover'), ('LeetCode', 'leetcode_prover'), ('BIRD decl.', 'bird_declared_prover'),
               ('BIRD SpotIt+', 'bird_spotit_prover')]:
    rs = [r for r in (load(b) or []) if not (b == 'calcite_prover' and r.get('line') in stale)]
    for i, kd in enumerate(('eq0', 'eq_sigma', 'eq_str', 'neg_sigma', 'neg_mcs')):
        xs = [r for r in rs if r.get('kind') == kd]
        res = collections.Counter(str(r.get('result', '')).split(':')[0] for r in xs)
        main = sum(res.get(k, 0) for k in ('proved', 'not_proved', 'parse_error', 'unsupported'))
        kt = '\\textsf{' + kd.replace('_', '\\_') + '}'
        w(f'{lab if i == 0 else ""} & {kt} & {n(len(xs))} & {n(res.get("proved", 0))} & '
          f'{n(res.get("not_proved", 0))} & {n(res.get("parse_error", 0))} & {n(res.get("unsupported", 0))} & '
          f'{n(len(xs) - main)}\\\\')
    w('\\midrule' if b != 'bird_spotit_prover' else '')
w('\\bottomrule\\end{tabular}\\end{center}\n')
for lab, bs in (('LeetCode', ('leetcode',)), ('BIRD', ('bird_declared', 'bird_spotit'))):
    cal = [r for b in bs for r in load(f'{b}_prover') if r['kind'] in ('neg_sigma', 'neg_mcs')]
    wit = sum(int(r['bound']) == 2 and r['status'] == 'neq_under_sigma' and r.get('validation') == 'confirmed' for b in bs for r in base(f'{b}_relax')) + \
        sum(m.get('validation') == 'confirmed' for b in bs for r in base(f'{b}_relax') if int(r['bound']) == 2 for m in r.get('mcs', []))
    w(f'\\noindent The {n(len(cal))} {lab} calibration cases are the {n(wit)} confirmed witnesses of RQ5 at $N=2$'
      + ('.' if len(cal) == wit else f' and {n(len(cal) - wit)} whose witness a later revalidation no longer confirms.')
      + f' QED proves {n(sum(r["result"] == "proved" for r in cal)) if any(r["result"] == "proved" for r in cal) else "none"} of them.\n')
w('\\paragraph{Bound sensitivity.} We rechecked bounded ``equivalent\'\' answers at the bounds $N=3$ and $N=4$ '
  '(two checks per answer).' + left_out + ' An answer counts as refuted only if the DBMS confirms the witness.\n')
w('\\begin{center}\\small\\begin{tabular}{@{}lrrrr@{}}\\toprule Benchmark & Answer$\\times$bound checks & Refuted (confirmed) & Timeout & Other neq\\\\\\midrule')
for lab, b in [('Calcite (all)', 'calcite_bounds'), ('LeetCode (sample of 300)', 'leetcode_bounds_sample'),
               ('BIRD decl. (sample)', 'bird_declared_bounds_sample'), ('BIRD SpotIt+ (sample)', 'bird_spotit_bounds_sample')]:
    rs = [r for r in (load(b) or []) if not (b == 'calcite_bounds' and r['line'] in stale)]
    ref = sum(r.get('result') == 'neq' and r.get('validation') == 'confirmed' for r in rs)
    oth = sum(r.get('result') == 'neq' and r.get('validation') != 'confirmed' for r in rs)
    w(f'{lab} & {n(len(rs))} & {n(ref)} & {n(sum(r.get("result") == "timeout" for r in rs))} & {n(oth)}\\\\')
w('\\bottomrule\\end{tabular}\\end{center}\n')
_two = {b: sorted({r['line'] for r in (load(f'{b}_bounds_sample') or []) if r.get('result') == 'neq'}) for b in ('bird_declared', 'bird_spotit')}
assert _two['bird_declared'] == _two['bird_spotit'] == [445, 2113], _two  # the text below is about these two pairs
w(r'''\noindent The ``other'' separating instances for BIRD belong to two answers, the pairs at lines 445 and 2113, which are in the samples of both
settings (both are equivalent at $N=2$ without constraints). On these instances the result depends on how a tie in \sql{ORDER BY} is broken, so they do not refute the answers. Both answers are nevertheless wrong: on
databases without ties that we built by hand, SQLite confirms that the queries differ.
\begin{itemize}\itemsep0pt\small
\item Line 445 (\sql{MAILSTREET} against \sql{STREET}, seventh row of a join) needs three rows per table: \sql{SATSCORES} with the same \sql{CDS} and three different \sql{AVGSCRMATH}, and three equal rows of \sql{SCHOOLS} for this \sql{CDS} whose \sql{MAILSTREET} and \sql{STREET} differ.
\item Line 2113 (the element with the smallest \sql{COUNT(DISTINCT MOLECULE\_ID)} against the smallest \sql{COUNT(*)}) differs with four rows per table: \sql{MOLECULE} with $m_1,m_1,m_2,m_3$, all labeled \sql{'+'}, and \sql{ATOM} with two atoms \sql{c} of $m_1$, one atom \sql{h} of $m_2$ and one of $m_3$.
\end{itemize}
''')
# RQ3 and RQ8 start from base(): results/noretry/ if there is such a run
n2 = {r['line']: r for r in base('leetcode_relax') if int(r['bound']) == 2}
n3 = {r['line']: r for r in (load('leetcode_relax_n3') or [])}
eq2 = [i for i in n3 if n2[i]['status'] in ('eq_without_constraints', 'relaxed')]
fl = [i for i in eq2 if n3[i]['status'] == 'neq_under_sigma']
w(f'\\noindent In the full LeetCode run at $N=3$, of the {n(len(eq2))} pairs equivalent under $\\Sigma$ at $N=2$, '
  f'{n(len(fl))} are not equivalent at $N=3$ ({n(sum(n3[i].get("validation") == "confirmed" for i in fl))} with a confirmed '
  f'witness), {n(sum(n3[i]["status"] == "timeout" for i in eq2))} time out, and '
  f'{n(sum(n2[i]["status"] == "eq_without_constraints" and n3[i]["status"] == "relaxed" for i in n3))} pairs move from '
  'equivalent without constraints to relaxed.\n')
_min = lambda r: {frozenset(m['removed']) for m in r['mcs']}  # noqa: E731
_rel2 = [i for i in n3 if n2[i]['status'] == 'relaxed']
_both = [i for i in _rel2 if n3[i]['status'] == 'relaxed']
_all2 = [(i, x) for i in _both for x in _min(n2[i])]
_gone = [(i, x) for i, x in _all2 if x not in _min(n3[i])]
assert all(any(y < x for y in _min(n3[i])) for i, x in _gone)  # a relaxation at N=2 is one at N=3
_same = sum(min(map(len, _min(n2[i]))) == min(map(len, _min(n3[i]))) for i in _both)
w(f'\\paragraph{{Stability of the minimal relaxations.}} Of the {n(len(_rel2))} pairs relaxed at $N=2$, {n(len(_both))} are also relaxed at $N=3$, '
  f'{n(sum(n3[i]["status"] == "timeout" for i in _rel2))} time out there, and {n(sum(n3[i]["status"] == "neq_under_sigma" for i in _rel2))} are not equivalent under $\\Sigma$ any more. '
  f'For the {n(len(_both))} pairs, {n(len(_all2) - len(_gone))} of the {n(len(_all2))} minimal relaxations at $N=2$ ({100 * (len(_all2) - len(_gone)) / len(_all2):.1f}\\%) are still minimal at $N=3$; '
  f'for the other {n(len(_gone))}, a proper subset is enough with three rows. The minimum size is the same for {n(_same)} pairs ({100 * _same / len(_both):.1f}\\%). '
  'A relaxation found at $N=2$ breaks the equivalence at every larger bound, because its witness stays a witness. A developer can therefore rely on the statement that '
  'dropping these constraints breaks the rewrite. The statement that dropping fewer of them is safe holds only up to the bound.\n')
_prob = collections.Counter(n2[i]['file'].split('/')[-1].removesuffix('.csv') for i in fl)
_rest = [i for i in fl if n2[i]['file'].split('/')[-1] != _prob.most_common(1)[0][0] + '.csv']
_sql = lambda i: ' '.join(n2[i]['pair']).upper()  # noqa: E731
_agg = lambda i: re.search(r'\bGROUP\s+BY\b', _sql(i)) and re.search(r'\b(COUNT|SUM|AVG|MAX|MIN)\s*\(', _sql(i))  # noqa: E731
assert len(_prob) == 5 and all(map(_agg, _rest)), (_prob, len(_rest))
w(f'\\paragraph{{Which queries fail at $N=3$.}} The {n(len(fl))} failures come from five problems: '
  + ', '.join(f'{v} from problem {k}' for k, v in _prob.most_common()) + f'. The {len(_rest)} failures outside the first problem all use \\sql{{GROUP BY}} with an aggregate, '
  f'{sum("HAVING" in _sql(i) for i in _rest)} of them with \\sql{{HAVING}}: a condition on a group, such as a count, can need more than two rows to differ.\n')

# ---------------------------------------------------------------- relabels
w('\\section{Re-labeling (RQ4)}\\label{sec:res-relabel}\n')
# from the bounds in VeriEQL's own output (experiments/2025_10_31/leetcode.out), which is not part of the artifact
w("\\noindent Of the 13{,}932 labels ``equivalent'' that we check, VeriEQL's run established all but six for at least two rows per table. The six\n"
  'hold only for one row per table; four of them are among the labels that change at $N=2$.\n')
for b, lab in [('leetcode_relabels_n2', '$N=2$'), ('leetcode_relabels_n3', '$N=3$ (labels that change only at $N=3$)')]:
    rs = load(b) or []
    c = collections.Counter(r['cause'] for r in rs)
    w(f'\\paragraph{{Causes at {lab}.}} {n(len(rs))} labels change. On the DBMS, ' +
      ' and '.join(f'{n(v)} witnesses are {k}' for k, v in collections.Counter(r.get("validation") for r in rs).most_common()) + '. The causes are:')
    w('\\begin{itemize}\\itemsep0pt\\small')
    for k, v in c.most_common():
        w(f'\\item {n(v)}: {re.sub(r" [(]F[0-9]+[)]$", "", k).replace("&", "and").replace("than N in", "than $N$ in").replace("(Neq with", "(not equivalent with")}')
    w('\\end{itemize}')
eqv = [r for r in base('leetcode_relax') if int(r['bound']) == 2 and r.get('verieql') == 'EQU'
       and r['status'] in ('eq_without_constraints', 'relaxed', 'neq_under_sigma')]
per, chg = collections.Counter(r['file'] for r in eqv), collections.Counter(r['file'] for r in eqv if r['status'] == 'neq_under_sigma')
assert sum(chg.values()) == len(load('leetcode_relabels_n2'))
top = chg.most_common(5)
w(f'\\noindent Of the {n(len(per))} problems with a pair that we can check and that VeriEQL labels equivalent, {n(len(chg))} have a label that '
  f'changes at $N=2$. Five problems contribute {round(100 * sum(v for _, v in top) / sum(chg.values()))}\\% of the changes; in the '
  f'first of them, {n(top[0][1])} of {n(per[top[0][0]])} labels change.\n')

# ---------------------------------------------------------------- E6 and repair
w('\\section{Cost versus strength and the repair step (RQ7)}\\label{sec:res-e6}\n')
w('\\begin{center}\\scriptsize\\begin{tabular}{@{}lrrrr@{}}\\toprule')
E = [('Calcite', 'calcite'), ('LeetCode', 'leetcode'), ('BIRD decl.', 'bird_declared'), ('BIRD SpotIt+', 'bird_spotit')]
e6 = {l: [r for r in (load(f'{b}_e6') or []) if r.get('status') == 'ok'] for l, b in E}
rf = {l: [r for r in (load(f'{b}_refine') or []) if r.get('status') == 'ok'] for l, b in E}
w(' & ' + ' & '.join(l for l, _ in E) + '\\\\\\midrule')
multi = {l: [r for r in e6[l] if r['n_answers'] > 1] for l, _ in E}
def row(name, f):
    w(name + ' & ' + ' & '.join(f(l) for l, _ in E) + '\\\\')
row('strengthened pairs analyzed', lambda l: n(len(e6[l])))
row('with $\\ge2$ answers', lambda l: n(len(multi[l])))
row('\\quad exact comparison (no $\\IND$)', lambda l: pct(sum(r['exact'] for r in multi[l]), len(multi[l])))
row('\\quad incomparable answers', lambda l: pct(sum(r['incomparable'] > 0 for r in multi[l]), len(multi[l])))
row('\\quad Pareto front $\\ge2$ classes', lambda l: pct(sum(r['pareto_classes'] >= 2 for r in multi[l]), len(multi[l])))
row('\\quad heavier answer strictly weaker than some min.-weight one', lambda l: pct(sum(r['conflict'] for r in multi[l]), len(multi[l])))
row('\\quad \\dots than every min.-weight one', lambda l: pct(sum(r['conflict_all'] for r in multi[l]), len(multi[l])))
row('\\quad Alg.~2 needlessly strong', lambda l: pct(sum(bool(r.get('alg2_needlessly_strong')) for r in multi[l]), len(multi[l])))
w('\\midrule')
row('repair: several min.-weight answers', lambda l: pct(sum(r['n_candidates'] > 1 for r in rf[l]), len(rf[l])))
row('\\quad tie-break replaced the answer', lambda l: pct(sum(r['tie_break_changed'] for r in rf[l]), len(rf[l])))
row('\\quad threshold moved afterwards', lambda l: f"{n(sum(any(m[2] != 0 for m in r['moves']) for r in rf[l]))}/"
                                                    f"{n(sum(bool(r['moves']) for r in rf[l]))}")
row('\\quad seconds per pair (median)', lambda l: fmt(med([r['secs'] for r in rf[l]]), 3))
w('\\bottomrule\\end{tabular}\\end{center}\n')
unk = {l: sum(r.get('alg2_needlessly_strong') is None for r in multi[l]) for l, _ in E}
w('\\noindent ``Needlessly strong\'\' means that another enumerated answer of the same weight is strictly weaker. For '
  + ', '.join(f'{n(k)} {l}' for l, k in unk.items() if k)
  + ' pairs, Algorithm~2\'s answer is not among the enumerated ones; they do not count as needlessly strong.\n')
gone = {l: [r for r in load(f'{b}_e6') or [] if r.get('status') != 'ok'] for l, b in E}
slow = {l: sum(r['status'] == 'timeout' or 'TimeoutError' in str(r.get('error')) for r in rs) for l, rs in gone.items()}
if any(gone.values()):
    w('\\noindent The upper part leaves out ' + ', '.join(f'{len(rs)} {l} pair{"s" * (len(rs) > 1)}' for l, rs in gone.items() if rs)
      + ' whose comparison reached the time limit'
      + (f' or failed ({sum(map(len, gone.values())) - sum(slow.values())})' if sum(slow.values()) < sum(map(len, gone.values())) else '') + '.\n')
w('\\noindent The most frequent replacements by the tie-break over all benchmarks are:')
c = collections.Counter((tuple(sorted(set(r['alg2']) - set(r['refined']))), tuple(sorted(set(r['refined']) - set(r['alg2']))))
                        for l, _ in E for r in rf[l] if r['tie_break_changed'])
w('\\begin{itemize}\\itemsep0pt\\scriptsize')
for (a, b), v in c.most_common(8):
    w(f'\\item {n(v)}$\\times$ ' + tt(', '.join(a)) + ' $\\to$ ' + tt(', '.join(b)))
w('\\end{itemize}')

# ---------------------------------------------------------------- E4
w('\\section{Candidate pools (RQ8, E4)}\\label{sec:res-pools}\n')
w('The pool $P_2$ starts empty. Each separating instance proposes the atoms it violates: $\\NN$ for its '
  '\\sql{NULL}s, $\\UQ$ and $\\UQ_=$ for its duplicates, \\sql{CHECK} comparisons ($\\neq$, $>$, $<$) '
  'with its integer values, and the inclusions it violates. Algorithm~2 is then run again on the grown '
  'pool, for up to 200 rounds.\n')
pools = []
for lab, b, s in [('LeetCode', 'leetcode_e4', 'leetcode_strengthen'), ('BIRD decl.', 'bird_declared_e4', 'bird_declared_strengthen')]:
    rs = load(b) or []
    p1 = {r['line']: r for r in base(s)}
    by = collections.defaultdict(dict)
    for r in rs:
        by[r['line']][r['pool']] = r
    found = lambda r: r is not None and r.get('alg2', {}).get('status') == 'Bounded'  # noqa: E731
    lines = sorted(by)
    f1 = {i for i in lines if found(p1.get(i))}
    f4 = {i for i in lines if found(by[i].get('P4'))}
    f2 = {i for i in lines if found(by[i].get('P2'))}
    smaller = sum(1 for i in f1 & f4 if len(by[i]['P4']['alg2']['add']) < len(p1[i]['alg2']['add']))
    larger = sum(1 for i in f1 & f4 if len(by[i]['P4']['alg2']['add']) > len(p1[i]['alg2']['add']))
    pools.append([n(len(lines)), n(len(f1)), n(len(f4)), n(len(f2)), n(len(f4 - f1)), n(len(f1 - f4)), n(len(f2 - f1)),
                  pct(len(f1 & f4) - smaller - larger, len(f1 & f4)), n(smaller),
                  f'{fmt(med([p1[i].get("n_pool") for i in lines if i in p1]))} / {fmt(med([by[i]["P4"].get("n_pool") for i in lines if "P4" in by[i]]))} / '
                  f'{med([by[i]["P2"].get("n_pool") for i in lines if "P2" in by[i]]):g}',
                  n(sum(by[i].get("P2", {}).get("alg2", {}).get("status") == "limit" for i in lines))])
w('\\begin{center}\\small\n\\begin{tabular}{@{}lrr@{}}\n\\toprule\n & LeetCode & BIRD, declared\\\\\n\\midrule')
for lab, row_ in zip(('Sampled pairs', 'Strengthened with $P_1$', 'Strengthened with $P_4$', 'Strengthened with $P_2$', 'With $P_4$ but not with $P_1$', 'With $P_1$ but not with $P_4$',
                      'With $P_2$ but not with $P_1$', 'Same minimum size with $P_1$ and $P_4$ (pairs that both strengthen)', 'Smaller answer with $P_4$',
                      'Candidates, median: $P_1$ / $P_4$ / $P_2$', 'Pairs on which $P_2$ reaches the limit of 200 rounds'), zip(*pools)):
    w(f'{lab} & ' + ' & '.join(row_) + '\\\\')
w('\\bottomrule\n\\end{tabular}\n\\end{center}\n')

# ---------------------------------------------------------------- TPC-H
w('\\section{TPC-H pilot (RQ6)}\\label{sec:res-tpch}\n')
w('Each of Calcite\'s 119 \\sql{CoreRules} rules was applied alone to the 22 TPC-H queries '
  '(DuckDB\'s text with the default substitution parameters; in Q11 the alias \\sql{value} is renamed '
  '\\sql{val}), once to the converted plan and once to a plan with join conditions pushed into the '
  'joins and adjacent projections and filters merged. Both sides of a pair are unparsed by Calcite '
  '(PostgreSQL dialect), so they differ only by the rewrite. The schema declares the 8 primary keys, '
  'the 9 single-column foreign keys of the TPC-H specification (the composite key from '
  '\\sql{LINEITEM} to \\sql{PARTSUPP} is not expressible in the constraint format) and \\sql{NOT NULL} '
  'on all 61 columns; \\sql{DECIMAL} is encoded as \\sql{REAL} and \\sql{CHAR} as \\sql{VARCHAR}. '
  'The table gives the number of pairs on which each rule fired, by status.\n')
rs = load('tpch_calcite_relax') or []
pairs = {}
pb = os.path.join(os.path.dirname(R), 'data', 'tpch', 'tpch_calcite.jsonlines')
if os.path.exists(pb):
    pairs = {i: json.loads(l) for i, l in enumerate(open(pb))}
c = collections.defaultdict(collections.Counter)
for r in rs:
    rule = (r.get('file') or pairs.get(r['line'], {}).get('file', '?/?/?')).split('/')[2]
    c[rule][r['status']] += 1
w('\\begin{longtable}{@{}lrrrrrr@{}}\\toprule Rule & Pairs & Eq0 & Relaxed & Neq & Unsupp. & Timeout\\\\\\midrule\\endhead')
for rule, cc in sorted(c.items(), key=lambda kv: -sum(kv[1].values())):
    w(f'{{\\footnotesize {tt(rule)}}} & {sum(cc.values())} & {cc["eq_without_constraints"]} & {cc["relaxed"]} & '
      f'{cc["neq_under_sigma"] + cc["nondeterministic"]} & {cc["unsupported_query"]} & {cc["timeout"]}\\\\')
tot = collections.Counter(r['status'] for r in rs)
w(f'\\midrule total & {len(rs)} & {tot["eq_without_constraints"]} & {tot["relaxed"]} & '
  f'{tot["neq_under_sigma"] + tot["nondeterministic"]} & {tot["unsupported_query"]} & {tot["timeout"]}\\\\')
w('\\bottomrule\\end{longtable}\n')
rel = [r for r in rs if r['status'] == 'relaxed']
want = {'q06': {'NN(LINEITEM.L_EXTENDEDPRICE)'}, 'q11': {'NN(PARTSUPP.PS_SUPPLYCOST)', 'NN(PARTSUPP.PS_AVAILQTY)'},
        'q15': {'NN(LINEITEM.L_EXTENDEDPRICE)', 'NN(LINEITEM.L_DISCOUNT)'}, 'q19': {'NN(LINEITEM.L_EXTENDEDPRICE)', 'NN(LINEITEM.L_DISCOUNT)'}}
count = collections.Counter(r['file'].split('/')[0] for r in rel)
if count != {'q06': 1, 'q11': 2, 'q15': 2, 'q19': 2} or any(r['file'].split('/')[2] != 'AGGREGATE_REDUCE_FUNCTIONS' for r in rel) \
        or any({frozenset(m['removed']) for m in r['mcs']} != {frozenset({a}) for a in want[r['file'].split('/')[0]]} for r in rel) \
        or any(m['validation'] != 'confirmed' for r in rel for m in r['mcs']) \
        or {(r['file'], r.get('validation')) for r in rs if r['status'] == 'neq_under_sigma' and r.get('validation') != 'nondeterministic'} != {('q01/raw/AGGREGATE_REDUCE_FUNCTIONS', 'confirmed')} \
        or any(r['file'][:3] != 'q11' for r in rs if r['status'] == 'neq_under_sigma' and r.get('validation') == 'nondeterministic') \
        or any(not r['file'].startswith('q05') for r in rs if r['status'] == 'timeout'):
    sys.exit('TPC-H: the results changed; rewrite the paragraph about the relaxed pairs')
limit = sum(r['status'] == 'unsupported_query' and 'ORDER BY with LIMIT' in str(r.get('error')) for r in rs)
w('The seven relaxed pairs are \\sql{AGGREGATE\\_REDUCE\\_FUNCTIONS} on Q6 (raw plan) and on Q11, Q15 and Q19 (raw and '
  'normalized plans). The rule rewrites \\sql{SUM(e)} as \\sql{COALESCE(SUM(e), 0)} (Q11 and Q15, grouped) or '
  '\\sql{CASE WHEN COUNT(*) = 0 THEN NULL ELSE COALESCE(SUM(e), 0) END} (Q6 and Q19), which returns 0 instead of '
  '\\sql{NULL} when every $e$ of a non-empty input is \\sql{NULL}. It is therefore correct only while both columns '
  'multiplied in $e$ are non-null. Each pair of Q15 and Q19 has the two minimal relaxations '
  '$\\{\\NN(\\sql{L\\_EXTENDEDPRICE})\\}$ and $\\{\\NN(\\sql{L\\_DISCOUNT})\\}$, and each pair of Q11 has '
  '$\\{\\NN(\\sql{PS\\_SUPPLYCOST})\\}$ and $\\{\\NN(\\sql{PS\\_AVAILQTY})\\}$. Q6 has only '
  '$\\{\\NN(\\sql{L\\_EXTENDEDPRICE})\\}$, because its filter on \\sql{L\\_DISCOUNT} already removes the \\sql{NULL}s of '
  'that column. PostgreSQL confirms every witness. One pair is not equivalent under any subset of the constraints: on Q1, the same rule also replaces '
  '\\sql{AVG(e)} by \\sql{CAST(SUM(e)/COUNT(*) AS DECIMAL(15,2))}. Calcite gives \\sql{AVG} this type, but PostgreSQL returns more digits, '
  'and it confirms the difference. The other three ``not equivalent\'\' pairs are nondeterministic (ties under '
  f'\\sql{{ORDER BY}} in Q11), all timeouts are pairs of Q5, and {limit} of the unsupported pairs use '
  '\\sql{ORDER BY} with \\sql{LIMIT}, which \\tool{} refuses on PostgreSQL. The pilot thus shows that the method '
  'applies to analytical queries, and that the encoder limits it: it supports '
  f'{len(rs) - tot["unsupported_query"]} of the {len(rs)} pairs.\n')

# ---------------------------------------------------------------- LLM
w('\\section{LLM baselines and LLM pool (RQ2, RQ8)}\\label{sec:res-llm}\n')
llm = {l: load(f'{b}_llm') for l, b in [('Calcite', 'calcite'), ('LeetCode', 'leetcode'), ('BIRD decl.', 'bird_declared')]}
if any(v for v in llm.values()):
    w('\\begin{center}\\scriptsize\\setlength{\\tabcolsep}{3pt}\\begin{tabular}{@{}llrrrrrrrrr@{}}\\toprule Benchmark & Think. & Pairs & '
      'Alg.~2 & B3 corr. & no JSON & B4 solved & B4 on Alg.~2 & B4 = opt. & $P_3$ & $P_1\\cup P_3$ (beyond $P_1$)\\\\\\midrule')
    for lab, rs in llm.items():
        for st in ('nothink', 'think'):
            xs = [r for r in (rs or []) if r.get('setting') == st and 'b3' in r]
            if not xs:
                continue
            ok = [r for r in xs if r['b3'].get('sufficient') and r['b3'].get('admissible')]
            alg2 = [r for r in xs if r.get('opt_size') is not None]
            opt = [r for r in alg2 if r['b4']['solved']]
            nojson = sum(bool(r['b3'].get('parse_error')) for r in xs)
            st_ = lambda r, k: r.get('p3', {}).get(k, {}).get('status') == 'Bounded'  # noqa: E731
            beyond = sum(1 for r in xs if r.get('opt_size') is None and st_(r, 'p1+p3'))
            w(f'{lab} & {"on" if st == "think" else "off"} & {n(len(xs))} & {n(len(alg2))} & {pct(len(ok), len(xs))} & '
              f'{pct(nojson, len(xs))} & {pct(sum(r["b4"]["solved"] for r in xs), len(xs))} & '
              f'{pct(len(opt), len(alg2))} & {pct(sum(r["b4"]["size"] == r["opt_size"] for r in opt), len(opt))} & '
              f'{n(sum(st_(r, "p3") for r in xs))} & {n(sum(st_(r, "p1+p3") for r in xs))} ({n(beyond)})\\\\')
    w('\\bottomrule\\end{tabular}\\end{center}\n')
    bad = [r for rs in llm.values() for r in rs or [] if any(isinstance(x, dict) and x.get('status') == 'encoding_mismatch' for x in r.get('p3', {}).values())]
    mismatch = f'{len(bad)} records hit an encoding mismatch in the $P_3$ check and count as not strengthened. ' if bad else ''
    w('The model is Qwen3.5-35B-A3B (snapshot \\texttt{59d61f3c}, bf16), served by vLLM~0.25.1 on one GPU. We ran it with thinking off '
      '(greedy decoding, at most 2{,}048 output tokens) and on (temperature 0.6, top-$p$ 0.95, top-$k$ 20, at most '
      '16{,}384 tokens), with seed 0. The samples are the 600-pair LeetCode and BIRD samples of Section~\\ref{sec:res-pools} '
      f'and the {len({r["line"] for r in llm["Calcite"] or []})} non-equivalent Calcite pairs.\n\n'
      'The columns of the table have the following meaning. ``Alg.~2\'\' counts the pairs that Algorithm~\\ref{alg:strengthen} strengthens '
      'with $P_1$. ``B3 corr.\'\' is the share of pairs for which the first answer, unverified, is sufficient and result-admissible. ``no JSON\'\' is '
      'the share of answers without a usable JSON object; with thinking, every such answer stopped at the token limit. '
      '``B4 solved\'\' and ``B4 on Alg.~2\'\' are the shares of all pairs and of the Alg.~2 pairs that B4 solves (with a verified answer, minimized by deletion, after at most '
      'three answers with counterexample feedback), and ``B4 = opt.\'\' is the share of the latter whose answer has the size of '
      'Algorithm~\\ref{alg:strengthen}\'s. $P_3$ is the model\'s pool of up to 20 constraints, and ``beyond $P_1$\'\' counts the '
      'pairs that $P_1$ cannot strengthen. ' + mismatch + 'The result files are \\fpath{results/*\\_llm.jsonl.gz}, and the summaries are '
      '\\fpath{results/summaries/*\\_llm.txt}.\n')
else:
    sys.exit('no LLM results')
w('\\paragraph{Prompts.} The system message is ``You are an expert in SQL semantics and database integrity '
  'constraints. Answer with a single JSON object and nothing else.\'\' The user messages (from '
  '\\fpath{flipsql/llm.py}) are:\n')
sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), *up) for up in (('..',), ('..', '..'))]
from flipsql import llm as L  # noqa: E402
w('\\begin{Verbatim}[fontsize=\\scriptsize,frame=single,label=Strengthening (B3/B4)]\n' + L.STRENGTHEN.replace('{kinds}', L.KINDS) + '\n\\end{Verbatim}')
w('\\begin{Verbatim}[fontsize=\\scriptsize,frame=single,label=Pool (P3)]\n' + L.POOL.replace('{kinds}', L.KINDS) + '\n\\end{Verbatim}')

open(OUT, 'w').write('% generated by make_results_tex.py; do not edit\n' + '\n'.join(out) + '\n')
print('wrote', OUT)
