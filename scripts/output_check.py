# SPDX-License-Identifier: MIT
"""Does the encoding compute the same result rows as the DBMS?

For a supported pair and a random database D with at most N rows per table, fix the symbolic
tables to D, let the solver evaluate the formulas, and compare the rows of *each* query with the
rows that the DBMS returns. This is stricter than conformance_check.py, which compares one bit
per database (do the two queries differ?): two wrong results can still differ, and a wrong
result can still equal the other one. Rows are compared as bags; numbers with a relative
tolerance of 1e-4 (MySQL's AVG and / keep four digits); an output column under ROUND is rounded
first, because the encoding keeps the exact value. The solver is also asked whether the formulas
allow another result on D ("open"): a value that the encoding leaves unconstrained can match the
DBMS by luck (bugs X18 and X21).

Usage: python scripts/output_check.py BENCH LINES|all OUT.jsonl --dbms D [--count 40] [--seed 0]
    [--sample K] [--bound 2] [--workers 24] [--timeout 300] [--shard K/N] [--resume]
"""
import argparse
import collections
import json
import os
import random
import re
import sys
import time
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
from conformance_check import Fixer  # noqa: E402
from random_check import Session, domains, extreme_generate, generate, read, table_order  # noqa: E402
from run_relax_benchmark import nondeterminism  # noqa: E402


def number(term):
    """A Z3 numeral or truth value as a Fraction."""
    s = str(term)
    if s in ('True', 'False'):
        return Fraction(s == 'True')
    return Fraction(term.numerator_as_long(), term.denominator_as_long()) if hasattr(term, 'numerator_as_long') \
        else Fraction(term.as_long())


def rounded(x, digits):
    scale = Fraction(10) ** digits
    y = abs(x) * scale + Fraction(1, 2)
    return (y.numerator // y.denominator) / scale * (1 if x >= 0 else -1)


def formula_rows(ch, model):
    from flipsql._patches import round_digits
    from formulas.expressions.uniter_functions.round import FRound
    out = []
    for tuples in ch._result_tuples:
        rows = []
        for t in tuples:
            if str(model.eval(ch.env.DELETED_FUNCTION(t.SORT), model_completion=True)) == 'True':
                continue
            row = []
            for a in t.attributes:
                if str(model.eval(a.NULL(t.SORT), model_completion=True)) == 'True':
                    row.append(None)
                    continue
                x = number(model.eval(a.VALUE(t.SORT), model_completion=True))
                f = getattr(a, 'uninterpreted_func', None)
                if isinstance(f, FRound):
                    x = rounded(x, int(round_digits(f)))
                row.append(x)
            rows.append(tuple(row))
        out.append(rows)
    return out


def other_result(ch, model):
    """Some result tuple is present, NULL or valued differently than in the model."""
    from flipsql._verieql import And, Not, Or
    out = []
    for tuples in ch._result_tuples:
        for t in tuples:
            gone = ch.env.DELETED_FUNCTION(t.SORT)
            if str(model.eval(gone, model_completion=True)) == 'True':
                out.append(Not(gone))
                continue
            out.append(gone)
            for a in t.attributes:
                null, value = a.NULL(t.SORT), a.VALUE(t.SORT)
                if str(model.eval(null, model_completion=True)) == 'True':
                    out.append(Not(null))
                else:
                    out += [null, Not(value == model.eval(value, model_completion=True))]
    return Or(*out) if out else And()


def codes(v, fixer, model):
    """The numbers that may stand for a value returned by the DBMS (None for NULL)."""
    from flipsql._verieql import vq_utils
    from constants import SPACE_STRING
    from formulas.expressions.symbol import FSymbol
    if v is None:
        return None
    if not isinstance(v, str):
        return [Fraction(v)]
    out = []
    if re.fullmatch(r'\d{4}-\d\d-\d\d( 00:00:00)?', v):
        out.append(Fraction(vq_utils.strptime_to_int(v[:10])))
    terms = [fixer.strings.get(v), next((c for s, c in fixer.strings.items() if s.upper() == v.upper()), None)
             if fixer.dbms == 'mysql' else None, fixer.env._get_variable(FSymbol(v.upper() or SPACE_STRING))]
    out += [number(model.eval(t, model_completion=True)) for t in terms if t is not None]
    try:
        out.append(Fraction(v))
    except ValueError:
        pass
    return out


def same_number(x, c):
    """Whole numbers (also dates and texts, which are numbers here) must be equal. Otherwise the DBMS has
    rounded the value: MySQL gives quotients and averages four decimals."""
    if x.denominator == 1 and c.denominator == 1:
        return x == c
    return abs(x - c) <= Fraction(1, 10000) + abs(c) / 10 ** 12


def same_rows(want, got):
    """Bags of rows: ``want`` with lists of codes, ``got`` with numbers."""
    left = list(got)
    for row in want:
        k = next((i for i, r in enumerate(left) if len(r) == len(row) and all(
            (x is None) == (cs is None) and (cs is None or any(same_number(x, c) for c in cs))
            for x, cs in zip(r, row))), None)
        if k is None:
            return False
        left.pop(k)
    return not left


def check_pair(task):
    from z3 import Solver, sat, unsat
    from flipsql import FlipChecker, UnsupportedPair
    from flipsql._verieql import Z3_CONTEXT
    from flipsql.convert import convert, restrict
    from flipsql.validate import validate
    pair, opt = task['pair'], task['opt']
    os.environ['FLIP_DBMS'] = opt['dbms']
    t0, sqls = time.time(), pair['pair']
    reason = nondeterminism(*sqls)
    if reason:
        return {'status': 'nondeterministic', 'error': reason}
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *sqls)
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    try:
        ch = FlipChecker(schema, *sqls, [], bound=opt['bound'], timeout_ms=20000)
    except UnsupportedPair as e:
        return {'status': 'unsupported', 'error': str(e)[:200]}
    if opt['dbms'] == 'sqlite' and ch.bare_column:
        return {'status': 'nondeterministic', 'error': ch.bare_column}
    fixer = Fixer(ch, opt['dbms'], random.Random(f"{opt['seed']}/slots/{task['line']}"))
    premise = Solver(ctx=Z3_CONTEXT)
    premise.set('timeout', 10000)
    premise.add(*ch._premise)
    active = []
    ses = Session(opt['dbms'], schema, active, sqls, False)
    if ses.static_error() and sigma:  # MySQL accepts some queries only with their keys
        ses.close()
        active = sigma
        ses = Session(opt['dbms'], schema, active, sqls, False)
    err = ses.static_error()
    if err:
        ses.close()
        return {'status': 'inconclusive', 'error': err[:200]}
    rng = random.Random(f"{opt['seed']}/out/{task['line']}")
    dom, order = domains(schema, sqls, active), table_order(schema, active)
    make = extreme_generate(generate) if opt.get('extreme') else generate
    n, bad, full = collections.Counter(), [], [0, 0]
    try:
        for _ in range(opt['count']):
            inst = make(rng, schema, active, dom, order, opt['bound'])
            if inst is None:
                continue
            try:
                results = ses.outcomes(inst)
            except Exception:  # noqa: BLE001  (the DBMS rejects the instance)
                n['rejected'] += 1
                continue
            if any(isinstance(o, str) for o in results):
                n['runtime error'] += 1
                continue
            facts = fixer.facts(inst)
            premise.push()
            premise.add(*facts)
            r = premise.check()
            model = premise.model() if r == sat else None
            premise.pop()
            if r not in (sat, unsat):
                n['unknown'] += 1
                continue
            if r == unsat:
                n['excluded'] += 1
                if len(bad) < 3:
                    bad.append({'kind': 'excluded', 'instance': inst})
                continue
            rows = formula_rows(ch, model)
            premise.push()
            premise.add(*facts)
            premise.add(other_result(ch, model))
            r = premise.check()
            if r == sat and any(collections.Counter(a) != collections.Counter(b) for a, b in zip(rows, formula_rows(ch, premise.model()))):
                n['open'] += 1
                if len(bad) < 3:
                    bad.append({'kind': 'open', 'instance': inst, 'formula': [[None if x is None else str(x) for x in row] for q in rows for row in q][:6]})
            premise.pop()
            for k, (o, got) in enumerate(zip(results, rows)):
                want = [tuple(codes(v, fixer, model) for v in row) for row, times in o for _ in range(times)]
                full[k] += bool(want)
                if same_rows(want, got):
                    n['equal'] += 1
                    continue
                v = validate(schema, inst, *sqls, active, ordered=False, dbms=opt['dbms'])
                if v.status == 'nondeterministic' or (v.outcome1, v.outcome2)[k] != o:  # ties, or a session effect of MySQL
                    n['nondeterministic'] += 1
                    continue
                n['wrong rows'] += 1
                if len(bad) < 3:
                    bad.append({'kind': 'wrong rows', 'query': k + 1, 'instance': inst, 'dbms': repr(o)[:300],
                                'formula': [[None if x is None else str(x) for x in row] for row in got][:6]})
    finally:
        ses.close()
    status = next((k for k in ('excluded', 'wrong rows', 'open') if n[k]), 'agrees')
    return {'status': status, 'counts': dict(n), 'bad': bad, 'nonempty': full, 'total_s': round(time.time() - t0, 3)}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('lines', help="'all', or as --only")
    ap.add_argument('out')
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--count', type=int, default=40)
    ap.add_argument('--sample', type=int, default=None)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--extreme', action='store_true', help='half of the databases with extreme values')
    ap.add_argument('--bound', type=int, default=2)
    runner.add_arguments(ap, workers=24, timeout=300, only=False)
    a = ap.parse_args()
    pairs = [json.loads(line) for line in open(a.bench)]
    lines = list(range(len(pairs))) if a.lines == 'all' else runner.parse_only(a.lines)
    if a.sample is not None and len(lines) > a.sample:
        lines = sorted(random.Random(a.seed).sample(lines, a.sample))
    opt = {k: getattr(a, k) for k in ('dbms', 'count', 'seed', 'bound', 'extreme')}

    def decorate(task, rec):
        rec.update(line=task['line'], file=task['pair'].get('file'))
    runner.run([{'line': k, 'pair': pairs[k], 'opt': opt} for k in lines], check_pair, a.out, workers=a.workers,
               timeout=a.timeout, key=lambda t: t['line'], record_key=lambda r: r['line'], decorate=decorate,
               shard_spec=a.shard, resume=a.resume, progress=500)
    rs, total = read(a.out), collections.Counter()
    for r in rs:
        total.update(r.get('counts', {}))
    print(dict(collections.Counter(r['status'] for r in rs).most_common()), dict(total))
    done = [r for r in rs if 'nonempty' in r]
    print(f"{len(done)} pairs compared; a query without rows on every database: {sum(0 in r['nonempty'] for r in done)}")


if __name__ == '__main__':
    main()
