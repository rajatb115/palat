# SPDX-License-Identifier: MIT
"""Independent check of "equivalent" answers: run both queries on random legal databases.

Witness validation (flipsql/validate.py) can only refute "not equivalent" answers. This
script tests the other direction without the SMT encoding: for a pair that the checker
calls equivalent under a constraint set, it generates random instances that satisfy the
constraints (checked in Python, and declared in the DBMS), executes both queries on the
target DBMS and compares the outcomes. A difference on an instance with at most N rows per
table contradicts the encoding; on a larger instance it only shows that the bound N was
too small. Pairs known to be non-equivalent serve as a positive control: the share of them
that the same procedure separates measures its power.

Kinds: eq0 (equivalent without constraints; tested without constraints, or with Sigma if
the DBMS rejects a query without its keys), eq_sigma (relaxed pairs, under Sigma), eq_str
(strengthened pairs, under Sigma plus Algorithm 2's answer), neq (control, under Sigma).

Usage:
  python scripts/random_check.py BENCH RELAX.jsonl[.gz] OUT.jsonl --dbms D [--strengthen STR.jsonl[.gz]]
      [--kinds eq0 eq_sigma eq_str neq] [--sample K] [--seed S] [--bound 2] [--small 150] [--large 150]
      [--max-rows 5] [--workers 24] [--timeout 300] [--only ...] [--shard K/N] [--resume]
"""
import argparse
import collections
import gzip
import json
import os
import random
import re
import sys
import time
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

TOKEN = re.compile(r"'((?:[^']|'')*)'|\"([^\"]*)\"|(?<![\w.])(-?\d+(?:\.\d+)?)(?![\w.])|([A-Za-z_][\w$]*)|(\S)")
DATE = re.compile(r'\d{4}-\d{1,2}-\d{1,2}$')


def read(path):
    with (gzip.open if path.endswith('.gz') else open)(path, 'rt') as f:
        return [json.loads(line) for line in f if line.strip()]


# ---------------------------------------------------------------- value hints
def literals(sqls, columns):
    """Constants of the queries: per column (the nearest column name before the literal, or
    just after it) and overall."""
    per, everything = collections.defaultdict(set), set()
    for q in sqls:
        toks = []
        for m in TOKEN.finditer(q):
            s, d, n, ident, _ = m.groups()
            if s is not None or d is not None:
                toks.append(('lit', s if s is not None else d))
            elif n is not None:
                toks.append(('lit', float(n) if '.' in n else int(n)))
            elif ident is not None:
                toks.append(('id', ident.upper()))
            else:
                toks.append(('op', m.group()))
        for i, (kind, v) in enumerate(toks):
            if kind != 'lit':
                continue
            everything.add(v)
            back = next((t for k, t in reversed(toks[max(0, i - 14):i]) if k == 'id' and t in columns), None)
            fwd = next((t for k, t in toks[i + 1:i + 4] if k == 'id' and t in columns), None)
            for c in {back, fwd} - {None}:
                per[c].add(v)
    return per, everything


def atom_constants(atoms):
    from flipsql import atoms as A
    out = collections.defaultdict(set)

    def walk(p, table):
        if isinstance(p, A.Cmp):
            cols = [x.name for x in (p.left, p.right) if isinstance(x, A.Col)]
            for x in (p.left, p.right):
                if isinstance(x, A.Const):
                    for c in cols:
                        out[table, c].add(x.value)
        elif isinstance(p, A.BoolOp):
            for a in p.args:
                walk(a, table)
        elif isinstance(p, A.Neg):
            walk(p.arg, table)
        elif isinstance(p, A.InList):
            out[table, p.col.name].update(p.values)
        elif isinstance(p, A.Between):
            out[table, p.col.name].update((p.low, p.high))
    for a in atoms:
        if isinstance(a, A.Check):
            walk(a.pred, a.table)
    return out


def as_int(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() and abs(f) < 10 ** 12 else None
    except (TypeError, ValueError):
        return None


DATES = (-354284, 2932897)  # 1000-01-01 and 9999-12-31 as VeriEQL numbers them


def domains(schema, sqls, atoms):
    """(table, column) -> (hinted values, base values) in the checker's representation."""
    from flipsql._verieql import vq_utils
    from flipsql.validate import _base_type
    columns = {c for cols in schema.values() for c in cols}
    per, _ = literals(sqls, columns)
    fixed = atom_constants(atoms)
    dates = []
    for v in {v for vs in per.values() for v in vs if isinstance(v, str) and DATE.match(v)}:
        try:
            dates.append(vq_utils.strptime_to_int(v))
        except Exception:  # noqa: BLE001
            pass
    out = {}
    for t, cols in schema.items():
        for c, ty in cols.items():
            base, hints = _base_type(ty), set()
            raw = set(per.get(c, ())) | set(fixed.get((t, c), ()))
            if base == 'DATE':
                for v in raw:
                    if isinstance(v, str) and DATE.match(v):
                        try:
                            v = vq_utils.strptime_to_int(v)
                        except Exception:  # noqa: BLE001
                            continue
                    if isinstance(v, int):
                        hints |= {v - 1, v, v + 1}
                start = dates[0] if dates else vq_utils.strptime_to_int('2020-01-30')
                hints |= {x + d for x in dates for d in (0, 1)}
                values = [start, start + 1, start + 2, start + 31]
            elif base == 'BOOLEAN':
                values = [0, 1]
            elif base == 'TEXT':
                seen = {}
                for v in sorted(raw, key=str):
                    if isinstance(v, str) or (t, c) in fixed:
                        seen.setdefault(str(v).lower(), v if isinstance(v, str) else str(v))
                hints = set(seen.values())
                # MySQL's 'b' and 'B' are equal, but the constraints are checked with case
                same = {h.lower() for h in hints} if os.environ.get('FLIP_DBMS') == 'mysql' else set()
                values = [v for v in 'abcdefghijkl' if v not in same][:3]
            else:
                for v in raw:
                    k = as_int(v)
                    if k is not None:
                        hints |= {k - 1, k, k + 1}
                    elif isinstance(v, float) and base == 'NUMERIC':  # an integer column would round it
                        hints |= {v}
                values = [0, 1, 2, 3]
                if base == 'NUMERIC':
                    hints |= {k + 0.5 for k in list(hints) if isinstance(k, int)}
                    values = [0, 1, 0.5, 2]
            if base in ('DATE', 'INTEGER'):  # no value that the column cannot hold
                low, high = DATES if base == 'DATE' else (-2 ** 31, 2 ** 31 - 1)
                hints = {v for v in hints if low <= v <= high}
            out[t, c] = (sorted(hints, key=repr), values)
    return out


# ---------------------------------------------------------------- instances
def table_order(schema, atoms):
    from flipsql import atoms as A
    deps = {t: {a.ref_table for a in atoms if isinstance(a, A.Inclusion) and a.table == t and a.ref_table != t}
            for t in schema}
    order = []
    while len(order) < len(schema):
        ready = [t for t in schema if t not in order and deps[t] <= set(order)]
        order += ready or [next(t for t in schema if t not in order)]
    return order


def generate(rng, schema, atoms, dom, order, max_rows):
    """A random instance that satisfies ``atoms`` with at most max_rows rows per table."""
    from flipsql import atoms as A
    p_null = rng.choice((0.0, 0.1, 0.3))
    p_hint = rng.choice((0.3, 0.6, 0.9))
    width = rng.choice((1, 2, 3, 4))
    pools = {}
    for (t, c), (hints, base) in dom.items():
        pools[t, c] = (rng.sample(hints, min(len(hints), rng.choice((1, 2, 4)))) if hints else [], base[:width])
    by_table = collections.defaultdict(list)
    for a in atoms:
        by_table[a.table].append(a)
    inst = {t: [] for t in schema}
    for t in order:
        n = 0 if rng.random() < 0.08 else rng.randint(1, max_rows)
        not_null = {a.column for a in by_table[t] if isinstance(a, A.NotNull)}
        inds = [a for a in by_table[t] if isinstance(a, A.Inclusion)]
        for _ in range(n):
            for _ in range(25):
                row = {}
                if inst[t] and rng.random() < 0.35:  # near-duplicates exercise keys and DISTINCT
                    row = dict(rng.choice(inst[t]))
                    cols = rng.sample(list(schema[t]), rng.randint(0, len(schema[t])))
                else:
                    cols = list(schema[t])
                for c in cols:
                    hints, base = pools[t, c]
                    if c not in not_null and rng.random() < p_null:
                        row[c] = None
                    else:
                        row[c] = rng.choice(hints if hints and rng.random() < p_hint else base)
                for a in inds:
                    parents = inst[a.ref_table]
                    if parents and rng.random() < 0.9 and all(row[c] is not None for c in a.columns):
                        ref = rng.choice(parents)
                        row.update({c: ref[rc] for c, rc in zip(a.columns, a.ref_columns)})
                inst[t].append(row)
                if all(a.holds(inst) for a in by_table[t]):
                    break
                inst[t].pop()
    for _ in range(4 * max_rows * len(schema)):  # self references and cycles: drop rows
        bad = A.violated(atoms, inst)
        if not bad:
            return inst
        rows = inst[bad[0].table]
        rows.pop(rng.randrange(len(rows)))
    return None


EXTREME = {'INTEGER': [-2147483648, 2147483647, -1, 0, 1, 2], 'NUMERIC': [0, -0.5, 0.5, 1.5, 2.5, -1, 99999.25],
           'DATE': ['1000-01-01', '9999-12-31', '1969-12-31', '1970-01-01', '2000-02-29', '2019-12-31', '2020-02-29', '2020-03-01'],
           'TEXT': ['', ' ', 'a', 'A', 'a ', 'b', '0', '00', 'NULL', '%', '_', "O'B", 'ab', '-1'], 'BOOLEAN': [0, 1]}


def extreme(dom, schema):
    """The domains of ``domains`` with the ends of each type's range, empty and similar texts, negative
    numbers and halves; without values that the type cannot hold."""
    from flipsql._verieql import vq_utils
    from flipsql.validate import _base_type
    out = {}
    for (t, c), (hints, _) in dom.items():
        kind = _base_type(schema[t][c])
        values = EXTREME.get(kind, EXTREME['INTEGER'])
        low, high = (-2 ** 31, 2 ** 31 - 1)
        if kind == 'DATE':
            values = [vq_utils.strptime_to_int(v) for v in values]
            low, high = values[0], values[1]
        elif kind == 'TEXT' and os.environ.get('FLIP_DBMS') == 'mysql':
            values = [v for v in values if v != 'A']  # 'a' and 'A' are one value; which one MySQL prints is open
        hints = {v for v in hints if isinstance(v, str) or kind == 'NUMERIC' or low <= v <= high}
        out[t, c] = (sorted(set(values) | hints, key=repr), values[-4:])
    return out


def extreme_generate(plain):
    """``generate``, every other time with extreme values."""
    def generate(rng, schema, atoms, dom, order, max_rows):
        return plain(rng, schema, atoms, extreme(dom, schema) if rng.random() < 0.5 else dom, order, max_rows)
    return generate


# ---------------------------------------------------------------- execution
class Session:
    """One database per pair; every instance is inserted in a transaction and rolled back."""

    def __init__(self, dbms, schema, atoms, sqls, ordered):
        from flipsql import atoms as A
        from flipsql.validate import BACKENDS, _load
        self.db = BACKENDS[dbms]().__enter__()
        self.dbms, self.schema, self.ordered = dbms, schema, ordered
        if dbms == 'postgres':
            # a schema of its own: uncommitted tables of the same name block each other
            name = 'r_' + uuid.uuid4().hex[:16]
            self.db.cur.execute(f'CREATE SCHEMA {name}')
            self.db.cur.execute(f'SET LOCAL search_path TO {name}')
        # inclusions are checked in Python only, so that insertion order does not matter
        _load(self.db, schema, {}, [a for a in atoms if not isinstance(a, A.Inclusion)])
        if dbms == 'sqlite':
            self.db.conn.commit()
        self.sqls = [self.db.sql(q) for q in sqls]

    def close(self):
        self.db.__exit__(None, None, None)

    def static_error(self):
        for q in self.sqls:
            _, err, kind = self.db.try_execute(q)
            if err is not None and kind == 'static':
                return err
        return None

    def outcomes(self, inst):
        from flipsql.validate import _base_type, _outcome, _value
        db, out = self.db, []
        ident = getattr(db, 'ident', lambda n: n)
        adapt = getattr(db, 'adapt', lambda v, base: v)
        ph = getattr(db, 'param', '%s')
        if self.dbms == 'mysql':
            db.cur.execute('START TRANSACTION')
        elif self.dbms == 'postgres':
            db.cur.execute('SAVEPOINT inst')
        try:
            for t, rows in inst.items():
                if not rows:
                    continue
                cols = list(self.schema[t])
                bases = [_base_type(self.schema[t][c]) for c in cols]
                one = '(' + ', '.join([ph] * len(cols)) + ')'
                db.execute(f"INSERT INTO {ident(t)} ({', '.join(map(ident, cols))}) VALUES {', '.join([one] * len(rows))}",
                           [adapt(_value(r[c], b), b) for r in rows for c, b in zip(cols, bases)])
            for q in self.sqls:
                rows, err, kind = db.try_execute(q)
                out.append(_outcome(rows or [], self.ordered) if err is None else
                           (err if kind == 'static' else 'ERROR (runtime)'))
        finally:
            if self.dbms == 'mysql':
                db.cur.execute('ROLLBACK')
            elif self.dbms == 'postgres':
                db.cur.execute('ROLLBACK TO SAVEPOINT inst')
            else:
                db.conn.rollback()
        return out


def size(inst):
    return max((len(rows) for rows in inst.values()), default=0)


def check_pair(task):
    from flipsql import FlipChecker
    from flipsql.candidates import template_pool
    from flipsql.convert import convert, restrict
    from flipsql.validate import validate
    pair, kind, add, opt = task['pair'], task['kind'], task['add'], task['opt']
    t0 = time.time()
    sqls = pair['pair']
    schema, sigma, _ = restrict(pair['schema'], convert(pair.get('constraint')).atoms, *sqls)
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    ordered = FlipChecker(schema, *sqls, [], bound=1, timeout_ms=1000).list_semantics
    active, used = list(sigma), 'sigma'
    if kind == 'eq0':
        active, used = [], 'none'
    elif kind == 'eq_str':
        pool = {str(a): a for a in template_pool(schema, *sqls, sigma)}
        active, used = active + [pool[s] for s in add], 'sigma+answer'
    ses = Session(opt['dbms'], schema, active, sqls, ordered)
    err = ses.static_error()
    if err and kind == 'eq0' and sigma:
        ses.close()
        active, used = list(sigma), 'sigma'
        ses = Session(opt['dbms'], schema, active, sqls, ordered)
        err = ses.static_error()
    rec = {'constraints': used, 'ordered': ordered}
    if err:
        ses.close()
        return {**rec, 'status': 'inconclusive', 'error': err[:200]}
    rng = random.Random(f"{opt['seed']}/{task['line']}/{kind}")
    dom, order = domains(schema, sqls, active), table_order(schema, active)
    make = extreme_generate(generate) if opt.get('extreme') else generate
    tested = collections.Counter()
    found, seen = [], set()
    try:
        for tier, count, rows in (('small', opt['small'], opt['bound']), ('large', opt['large'], opt['max_rows'])):
            for _ in range(count):
                inst = make(rng, schema, active, dom, order, rows)
                if inst is None:
                    tested['ungenerated'] += 1
                    continue
                sig = json.dumps(inst, sort_keys=True, default=str)
                if sig in seen:
                    tested['duplicate'] += 1
                    continue
                seen.add(sig)
                where = 'small' if size(inst) <= opt['bound'] else 'large'
                try:
                    o1, o2 = ses.outcomes(inst)
                except Exception as e:  # noqa: BLE001  (the DBMS rejects the instance)
                    tested['rejected'] += 1
                    rec.setdefault('rejected', f'{type(e).__name__}: {e}'[:200])
                    continue
                tested[where] += 1
                tested[where + '_nonempty'] += bool(o1 or o2)
                if opt.get('extreme') and 'ERROR (runtime)' in (o1, o2):  # an overflow, which nobody models
                    tested['runtime error'] += 1
                    continue
                if o1 == o2 or any(isinstance(o, str) and o != 'ERROR (runtime)' for o in (o1, o2)):
                    continue
                v = validate(schema, inst, *sqls, active, ordered=ordered, dbms=opt['dbms'])
                tested[f'{where}_{v.status}'] += 1
                if v.confirmed:
                    found.append({'tier': where, 'instance': inst, 'outcome1': repr(v.outcome1)[:300],
                                  'outcome2': repr(v.outcome2)[:300]})
                    break
            if found:
                break
    finally:
        ses.close()
    status = ('differs_' + found[0]['tier']) if found else 'agrees'
    return {**rec, 'status': status, 'tested': dict(tested), 'difference': found[0] if found else None,
            'total_s': round(time.time() - t0, 3)}


def main():
    from flipsql import runner
    ap = argparse.ArgumentParser()
    ap.add_argument('bench')
    ap.add_argument('relax')
    ap.add_argument('out')
    ap.add_argument('--strengthen', default=None)
    ap.add_argument('--dbms', required=True, choices=['postgres', 'mysql', 'sqlite'])
    ap.add_argument('--kinds', nargs='+', default=['eq0', 'eq_sigma', 'eq_str', 'neq'])
    ap.add_argument('--sample', type=int, default=None, help='random pairs per kind')
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--extreme', action='store_true', help='half of the databases with extreme values')
    ap.add_argument('--bound', type=int, default=2)
    ap.add_argument('--small', type=int, default=150)
    ap.add_argument('--large', type=int, default=150)
    ap.add_argument('--max-rows', type=int, default=5)
    runner.add_arguments(ap, workers=24, timeout=300)
    a = ap.parse_args()
    if getattr(a, 'bench', None):
        runner.set_dialect(a.bench, getattr(a, 'dbms', None))
    pairs = [json.loads(line) for line in open(a.bench)]
    opt = {k: getattr(a, k) for k in ('dbms', 'seed', 'bound', 'small', 'large', 'max_rows', 'extreme')}
    kinds = {'eq_without_constraints': 'eq0', 'relaxed': 'eq_sigma', 'neq_under_sigma': 'neq'}
    groups = collections.defaultdict(list)
    for r in read(a.relax):
        if r.get('bound') == a.bound and r['status'] in kinds:
            groups[kinds[r['status']]].append((r['line'], []))
    if a.strengthen:
        for r in read(a.strengthen):
            add = (r.get('alg2') or {}).get('add')
            if r['status'] == 'strengthened' and add:
                groups['eq_str'].append((r['line'], add))
    only = runner.parse_only(a.only)
    tasks = []
    for k in a.kinds:
        items = sorted(groups[k])
        if only is not None:
            items = [x for x in items if x[0] in set(only)]
        if a.sample is not None and len(items) > a.sample:
            items = sorted(random.Random(f'{a.seed}/{k}').sample(items, a.sample))
        tasks += [{'line': line, 'kind': k, 'add': add, 'pair': pairs[line], 'opt': opt} for line, add in items]

    def decorate(task, rec):
        rec.update(line=task['line'], kind=task['kind'], file=task['pair'].get('file'))
    runner.run(tasks, check_pair, a.out, workers=a.workers, timeout=a.timeout, key=lambda t: (t['line'], t['kind']),
               record_key=lambda r: (r['line'], r['kind']), decorate=decorate, shard_spec=a.shard, resume=a.resume,
               progress=200)
    summarize(read(a.out))


def summarize(recs):
    for k in ('eq0', 'eq_sigma', 'eq_str', 'neq'):
        rs = [r for r in recs if r['kind'] == k]
        if not rs:
            continue
        c = collections.Counter(r['status'] for r in rs)
        n = sum(sum(r.get('tested', {}).get(t, 0) for t in ('small', 'large')) for r in rs)
        print(f'{k}: {len(rs)} pairs, {n} databases;', dict(c.most_common()))


if __name__ == '__main__':
    main()
