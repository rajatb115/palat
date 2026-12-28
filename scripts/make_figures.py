# SPDX-License-Identifier: MIT
"""Figure for RQ2: undecided pairs by pool size, a cactus plot of the E2 relaxation runs, and
scaling on the E3 families.

Usage: python make_figures.py RESULTS_DIR OUT_DIR
RESULTS_DIR holds the artifact's *.jsonl.gz files. Writes scaling.pdf (and scaling.png
for inspection).

Colors: the validated categorical palette (slots 1-7, light mode); one color per method
across all panels, plus a distinct line style and marker per method so that the figure
also reads in grayscale. Every series is labeled directly at its end, and a legend is
present; text uses ink colors, never series colors.
"""
import collections
import gzip
import json
import os
import statistics
import sys

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

R, OUT = sys.argv[1], sys.argv[2]
INK, INK2, GRID, SURFACE = '#0b0b0b', '#52514e', '#e4e3df', '#fcfcfb'
METHODS = {  # key: (label, color, linestyle, marker)
    'ours': ('Alg. 1/2', '#2a78d6', '-', 'o'),
    'b1': ('B1 exhaustive', '#eb6834', '--', 's'),
    'b2': ('B2 greedy', '#1baf7a', '-.', '^'),
    'b5': ('B5 add all', '#eda100', ':', 'D'),
    'maxsmt': ('MaxSMT', '#e87ba4', '-', 'v'),
    'enum': ('MCS enum.', '#008300', '--', 'P'),
    'nokill': ('Alg. 2, no kill sets', '#6250d6', ':', 'X'),
}

plt.rcParams.update({
    'font.family': 'serif', 'font.size': 7, 'axes.labelsize': 7, 'axes.titlesize': 7.5,
    'xtick.labelsize': 6.5, 'ytick.labelsize': 6.5, 'axes.edgecolor': INK2, 'axes.linewidth': 0.5,
    'xtick.color': INK2, 'ytick.color': INK2, 'axes.labelcolor': INK, 'text.color': INK,
    'figure.facecolor': SURFACE, 'axes.facecolor': SURFACE, 'savefig.facecolor': SURFACE,
    'pdf.fonttype': 42,
})


def load(name):
    with gzip.open(os.path.join(R, name + '.jsonl.gz'), 'rt') as f:
        return [json.loads(line) for line in f if line.strip()]


def style(ax):
    ax.grid(True, which='major', color=GRID, linewidth=0.5, linestyle='-')
    ax.set_axisbelow(True)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)


def end_labels(ax, ends, xpad, size=6):
    """Direct labels in a column right of the data, one per series, spaced evenly in
    log space with a thin leader line to the series end (labels never overlap)."""
    import math
    ends = sorted(ends, key=lambda e: e[1])
    lo, hi = (math.log10(v) for v in ax.get_ylim())
    gap = min((hi - lo) / 7.5, (hi - lo) / (len(ends) + 0.5))
    want = [math.log10(max(e[1], 1e-3)) for e in ends]
    placed = []
    for w in want:  # stack upwards from the lowest, at least one gap apart
        placed.append(max(w, lo + gap / 2, placed[-1] + gap if placed else lo + gap / 2))
    over = placed[-1] - (hi - gap / 2)
    if over > 0:  # push down from the top, keeping the gaps
        placed[-1] -= over
        for i in range(len(placed) - 2, -1, -1):
            placed[i] = min(placed[i], placed[i + 1] - gap)
    x_text = max(e[0] for e in ends) * xpad
    for (x, y, text), ly in zip(ends, placed):
        ax.annotate(text, (x, y), xytext=(x_text, 10 ** ly), fontsize=size, color=INK, va='center',
                    ha='left', annotation_clip=False,
                    arrowprops=dict(arrowstyle='-', color=INK2, linewidth=0.4, shrinkA=0, shrinkB=1.5))


def cactus(ax, rs, methods, title):
    ends = []
    for key, m in methods:
        secs = sorted(r[m]['secs'] for r in rs if isinstance(r.get(m), dict) and r[m].get('status') == 'found'
                      and r[m].get('secs') is not None)
        secs = [max(s, 1e-3) for s in secs]
        lab, col, ls, mk = METHODS[key]
        ax.plot(range(1, len(secs) + 1), secs, color=col, linestyle=ls, linewidth=1.5, label=lab,
                solid_capstyle='round')
        ax.plot([len(secs)], [secs[-1]], marker=mk, color=col, markersize=4, markeredgecolor=SURFACE,
                markeredgewidth=1)
        ends.append((len(secs), secs[-1], f'{lab} ({len(secs):,})'))
    ax.set_yscale('log')
    ax.set_xlabel('pairs solved')
    ax.set_ylabel('seconds per pair')
    ax.set_title(title, loc='left')
    style(ax)
    end_labels(ax, ends, 1.08, size=5.3)


def scaling(ax, rows, xkey, series, xlabel, title):
    ends = []
    for key, method in series:
        pts = collections.defaultdict(list)
        tried = collections.defaultdict(int)
        for r in rows:
            if r['method'] != method:
                continue
            tried[r['params'][xkey]] += 1
            if r.get('status') in ('found', 'Bounded'):
                pts[r['params'][xkey]].append(r['calls'])
        xs = sorted(x for x in pts if len(pts[x]) == tried[x])  # every seed solved
        ys = [statistics.median(pts[x]) for x in xs]
        if not xs:
            continue
        lab, col, ls, mk = METHODS[key]
        ax.plot(xs, ys, color=col, linestyle=ls, linewidth=1.5, marker=mk, markersize=4,
                markeredgecolor=SURFACE, markeredgewidth=0.8, label=lab)
        ends.append((xs[-1], ys[-1], lab))
    ax.set_yscale('log')
    ax.set_xlabel(xlabel)
    ax.set_ylabel('solver calls (median)')
    ax.set_title(title, loc='left')
    style(ax)
    end_labels(ax, ends, 1.12)


def undecided(ax, rs, title):
    """Share of the pairs that Algorithm 2 and B1 leave undecided, by the number of candidates."""
    groups = [('\u2264 8', 0, 8), ('9\u201315', 9, 15), ('16\u201325', 16, 25), ('> 25', 26, 10 ** 9)]
    decided = ('found', 'infeasible', 'pool_insufficient')
    top = 0
    for j, (key, m) in enumerate((('ours', 'alg2'), ('b1', 'b1_exhaustive'))):
        lab, col, _, _ = METHODS[key]
        for i, (_, lo, hi) in enumerate(groups):
            g = [r for r in rs if lo <= r['n_pool'] <= hi]
            share = 100 * sum((r.get(m) or {}).get('status') not in decided for r in g) / len(g)
            top = max(top, share)
            ax.bar(i + (j - 0.5) * 0.36, share, width=0.34, color=col, hatch='////' if j else None,
                   edgecolor=SURFACE, linewidth=0.4)
            if share >= 1:
                ax.text(i + (j - 0.5) * 0.36, share + 0.5, f'{share:.0f}%', ha='center', va='bottom', fontsize=5.8, color=INK)
            elif not j:  # both bars are close to zero: one label
                ax.text(i, 0.5, '< 1%' if share else '0', ha='center', va='bottom', fontsize=5.8, color=INK)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([g[0] for g in groups])
    print('pairs per group:', [sum(lo <= r['n_pool'] <= hi for r in rs) for _, lo, hi in groups])
    ax.set_ylim(0, top * 1.12)
    ax.set_xlabel('candidate constraints')
    ax.set_ylabel('pairs undecided (%)')
    ax.set_title(title, loc='left')
    style(ax)
    ax.grid(False, axis='x')


fig, axes = plt.subplots(1, 4, figsize=(7.0, 1.95), constrained_layout=True)
undecided(axes[0], [r for b in ('leetcode', 'bird_declared', 'bird_spotit') for r in load(f'{b}_e2_strengthen')],
          '(a) Strengthening, all')
cactus(axes[1], load('leetcode_e2_relax'),
       [('ours', 'alg1'), ('maxsmt', 'maxsmt'), ('enum', 'mcs_enum'), ('b1', 'b1_exhaustive')],
       '(b) Relaxation, LeetCode')
e3 = load('e3')
sc = [r for r in e3 if r['family'] == 'setcover' and r['params'].get('m') == 24]
scaling(axes[2], sc, 'n', [('ours', 'alg2'), ('b1', 'b1'), ('b2', 'b2'), ('nokill', 'alg2-no_kill_sets')],
        'candidate sets $n$ ($m=24$)', '(c) Strengthening, set cover')
cn = [r for r in e3 if r['family'] == '2cnf']
scaling(axes[3], cn, 'v', [('ours', 'alg1'), ('maxsmt', 'maxsmt'), ('enum', 'enum'), ('b1', 'b1')],
        'variables $v$', '(d) Relaxation, 2CNF')
for ax in axes:
    ax.margins(x=0.02)
for i, ax in enumerate(axes):
    if i:
        ax.set_xlim(right=ax.get_xlim()[1] * (2.0 if i < 2 else 1.75))
handles = {}
for ax in axes:
    for h, l in zip(*ax.get_legend_handles_labels()):
        handles.setdefault(l, h)
fig.legend(handles.values(), handles.keys(), loc='outside lower center', ncol=7, frameon=False, fontsize=6.5,
           handlelength=2.6)
os.makedirs(OUT, exist_ok=True)
fig.savefig(os.path.join(OUT, 'scaling.pdf'))
fig.savefig(os.path.join(OUT, 'scaling.png'), dpi=220)
print('wrote', os.path.join(OUT, 'scaling.pdf'))
