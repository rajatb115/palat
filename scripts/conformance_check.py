# SPDX-License-Identifier: MIT
"""Does the encoding agree with the DBMS on concrete databases?

For a supported pair and a random database D with at most N rows per table, fix the symbolic
tables to D and ask the solver two questions: does the encoding have a model at all (if not,
it silently excludes D), and does it say that the queries differ on D? The second answer must
equal the DBMS's. (A query that MySQL accepts only with its keys declared is tested on
databases that satisfy the declared constraints.) Unlike witness validation (only "not equivalent" answers) and
random_check.py (only "equivalent" answers), this tests the encoding of every pair in both
directions. Databases need not satisfy the constraints; they are legal for the queries.

With --probe P, P more databases are run on the DBMS alone, and those whose results have a shape
(numbers of rows and of NULLs of both results, equal or not) that did not occur before are
checked as well (at most 12). Without this, a query that is nearly always empty is hardly
tested: bug X20 (a HAVING condition that random data rarely satisfies) was missed that way.

Usage: python scripts/conformance_check.py BENCH RELAX.jsonl[.gz] OUT.jsonl --dbms D [--count 30]
    [--sample K] [--seed 0] [--bound 2] [--workers 24] [--timeout 300] [--only ...] [--shard K/N] [--resume]
"""
import argparse
import collections
import json
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
from random_check import Session, domains, extreme_generate, generate, read, table_order  # noqa: E402
from run_relax_benchmark import nondeterminism  # noqa: E402


class Fixer:
    """Formulas that fix the symbolic base tables of a FlipChecker to an instance. With ``rng``, the rows
    go into random slots of the table (the solver may leave out any row, not only the last ones)."""

    def __init__(self, ch, dbms, rng=None):
        self.ch, self.env, self.dbms, self.strings, self.rng = ch, ch.env, dbms, {}, rng
        self.mentioned = set(re.findall(r'\w+', ' '.join(ch.sql).upper()))

    def assign(self, inst):
        """Numbers of the strings: the symbol of an equal literal, else a number at the string's
        place in the DBMS's order among all strings and literals. VeriEQL upper-cases literals; only
        MySQL compares without case, so elsewhere a string equals a literal only if spelled like it."""
        from constants import SPACE_STRING
        from formulas.expressions.symbol import FSymbol
        from z3 import IntVal
        from flipsql._verieql import Z3_CONTEXT
        from flipsql.textorder import text_key

        def same(s):
            return s.upper() if self.dbms == 'mysql' else s
        literals = {same(text): number for number, text in self.ch._texts.items()}
        values = {v for rows in inst.values() for r in rows for v in r.values() if isinstance(v, str)}
        self.strings, last, number = {}, None, 2 ** 31
        for s in sorted(values | set(self.ch._texts.values()), key=lambda s: (text_key(s, self.dbms), s)):
            if same(s) in literals:
                assert same(s) == last or literals[same(s)] >= number, f'the literal {s!r} is out of order'
                number = literals[same(s)]
                if s in values:
                    self.strings[s] = self.env._get_variable(FSymbol(s.upper() or SPACE_STRING))
            else:
                number += 7 * (same(s) != last)
                self.strings[s] = IntVal(str(number), ctx=Z3_CONTEXT)
            last = same(s)

    def facts(self, inst):
        from z3 import IntVal, RealVal
        from flipsql._verieql import Not, Z3_CONTEXT
        out = []
        self.assign(inst)
        for name, table in self.env.base_databases.items():
            rows = list(inst.get(name, []))
            rows += [None] * (len(table.tuples) - len(rows))
            if self.rng is not None:
                self.rng.shuffle(rows)
            for i, t in enumerate(table.tuples):
                gone = self.env.DELETED_FUNCTION(t.SORT)
                if rows[i] is None:
                    out.append(gone)
                    continue
                out.append(Not(gone))
                for attr in table.attributes:
                    v = rows[i][attr.name]
                    if isinstance(v, float) and not v.is_integer() and attr.VALUE(t.SORT).is_int() \
                            and attr.name not in self.mentioned:
                        continue  # a column the queries do not read keeps integer values, which changes nothing
                    if v is None:
                        out.append(attr.NULL(t.SORT))
                        continue
                    out.append(Not(attr.NULL(t.SORT)))
                    if isinstance(v, str):
                        v = self.strings[v]
                    elif isinstance(v, float) and not v.is_integer():
                        v = RealVal(repr(v), ctx=Z3_CONTEXT)
                    elif isinstance(v, float):  # as the encoder writes it: 1e+308 is not int(1e+308)
                        v = RealVal(repr(v), ctx=Z3_CONTEXT)
                    else:
                        v = IntVal(str(int(v)), ctx=Z3_CONTEXT)
                    out.append(attr.VALUE(t.SORT) == v)
        return out


def check_pair(task):
    from z3 import Solver, sat, unsat
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql._verieql import Z3_CONTEXT
    from flipsql.convert import convert, restrict
    from flipsql.validate import validate
    pair, opt = task['pair'], task['opt']
    os.environ['FLIP_DBMS'] = opt['dbms']
    t0 = time.time()
    reason = nondeterminism(*pair['pair'])
    if reason:
        return {'status': 'nondeterministic', 'error': reason}
    sqls = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *sqls)
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    try:
        ch = FlipChecker(schema, *sqls, [], bound=opt['bound'], timeout_ms=20000)
    except UnsupportedPair as e:
        return {'status': 'unsupported', 'error': str(e)[:200]}
    if opt['dbms'] == 'sqlite' and ch.bare_column:
        return {'status': 'nondeterministic', 'error': ch.bare_column}
    fixer = Fixer(ch, opt['dbms'], random.Random(f"{opt['seed']}/slots/{task['line']}"))
    premise, full = Solver(ctx=Z3_CONTEXT), Solver(ctx=Z3_CONTEXT)
    premise.set('timeout', 10000)
    full.set('timeout', 10000)
    premise.add(*ch._premise)
    full.add(*ch.hard)
    active = []
    ses = Session(opt['dbms'], schema, active, sqls, ch.list_semantics)
    err = ses.static_error()
    if err and sigma:
        ses.close()
        active = sigma
        ses = Session(opt['dbms'], schema, active, sqls, ch.list_semantics)
        err = ses.static_error()
    if err:
        ses.close()
        return {'status': 'inconclusive', 'error': err[:200]}
    rng = random.Random(f"{opt['seed']}/{task['line']}")
    dom, order = domains(schema, sqls, active), table_order(schema, active)
    make = extreme_generate(generate) if opt.get('extreme') else generate
    n, bad = collections.Counter(), []
    try:
        shapes, probed = set(), 0
        for k in range(opt['count'] + opt.get('probe', 0)):
            inst = make(rng, schema, active, dom, order, opt['bound'])
            if inst is None:
                continue
            try:
                o1, o2 = ses.outcomes(inst)
            except Exception:  # noqa: BLE001  (the DBMS rejects the instance)
                n['rejected'] += 1
                continue
            shape = (*map(_shape, (o1, o2)), o1 != o2)
            if k >= opt['count']:
                if shape in shapes or probed == 12:
                    continue
                probed += 1
                n['probed'] += 1
            shapes.add(shape)
            facts = fixer.facts(inst)
            p = _check(premise, facts)
            f = _check(full, facts)
            if p not in (sat, unsat) or f not in (sat, unsat):
                n['unknown'] += 1
                continue
            differ = o1 != o2
            n['differ' if differ else 'same'] += 1
            kind = 'excluded' if p == unsat else 'missed' if differ and f == unsat else 'spurious' if not differ and f == sat else None
            if kind is None:
                continue
            v = validate(schema, inst, *sqls, active, ordered=ch.list_semantics, dbms=opt['dbms'])
            if v.status == 'nondeterministic':
                n['nondeterministic'] += 1
                continue
            # validate() uses a fresh connection; MySQL 8.0.33 sometimes returns another (wrong) result
            # after many transactions in one session
            if kind != 'excluded' and v.status == ('refuted' if kind == 'missed' else 'confirmed'):
                n['session'] += 1
                continue
            if kind == 'spurious' and all(re.search(r'ROUND\(|AS DECIMAL', q.upper()) for q in sqls):
                n['rounding'] += 1  # ROUND(x, k) is encoded as x: exact for "equivalent", validated otherwise
                continue
            n[kind] += 1
            if len(bad) < 3:
                bad.append({'kind': kind, 'instance': inst, 'outcome1': repr(o1)[:300], 'outcome2': repr(o2)[:300]})
    finally:
        ses.close()
    kinds = [k for k in ('excluded', 'missed', 'spurious') if n[k]]
    return {'status': kinds[0] if kinds else 'agrees', 'kinds': kinds, 'counts': dict(n), 'bad': bad,
            'always_empty': [i for i in (1, 2) if all(x[i - 1][0] == 0 for x in shapes)], 'shapes': len(shapes),
            'total_s': round(time.time() - t0, 3)}


def _shape(outcome):
    """(rows, NULLs) of a query result."""
    text = repr(outcome)
    rows = sum(k for _, k in outcome) if outcome and all(isinstance(x, tuple) and len(x) == 2 and isinstance(x[1], int)
                                                         and isinstance(x[0], tuple) for x in outcome) else len(outcome)
    return rows, text.count('None')


def _check(solver, facts):
    solver.push()
    solver.add(*facts)
    r = solver.check()
    solver.pop()
    return r


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax', help="result file that names the supported pairs, or 'all'")
    ap.add_argument('out')
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--count', type=int, default=30)
    ap.add_argument('--probe', type=int, default=0)
    ap.add_argument('--sample', type=int, default=None)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--extreme', action='store_true', help='half of the databases with extreme values')
    ap.add_argument('--bound', type=int, default=2)
    runner.add_arguments(ap, workers=24, timeout=300)
    a = ap.parse_args()
    if getattr(a, 'bench', None):
        runner.set_dialect(a.bench, getattr(a, 'dbms', None))
    pairs = [json.loads(line) for line in open(a.bench)]
    lines = range(len(pairs)) if a.relax == 'all' else sorted(
        r['line'] for r in read(a.relax) if r.get('bound') == a.bound and r['status'] in
        ('eq_without_constraints', 'relaxed', 'neq_under_sigma', 'timeout'))
    only = runner.parse_only(a.only)
    if only is not None:
        lines = [k for k in lines if k in set(only)]
    if a.sample is not None and len(lines) > a.sample:
        lines = sorted(random.Random(a.seed).sample(list(lines), a.sample))
    opt = {k: getattr(a, k) for k in ('dbms', 'count', 'seed', 'bound', 'probe', 'extreme')}
    tasks = [{'line': k, 'pair': pairs[k], 'opt': opt} for k in lines]

    def decorate(task, rec):
        rec.update(line=task['line'], file=task['pair'].get('file'))
    runner.run(tasks, check_pair, a.out, workers=a.workers, timeout=a.timeout, key=lambda t: t['line'],
               record_key=lambda r: r['line'], decorate=decorate, shard_spec=a.shard, resume=a.resume, progress=500)
    rs = read(a.out)
    total = collections.Counter()
    for r in rs:
        total.update(r.get('counts', {}))
    print(dict(collections.Counter(r['status'] for r in rs).most_common()), dict(total))
    print('pairs with a query that was empty on every database:', sum(bool(r.get('always_empty')) for r in rs if r['status'] not in ('unsupported', 'nondeterministic', 'inconclusive')))


if __name__ == '__main__':
    main()
