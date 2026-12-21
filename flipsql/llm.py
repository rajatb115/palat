# SPDX-License-Identifier: MIT
"""LLM proposals of constraints (baselines B3/B4 of experiment E2, pool P3 of E4).

The model sees the schema as DDL with the declared constraints, the two queries, and the
fact that they are not equivalent under those constraints; it answers in JSON with
constraints of five kinds (not_null, unique, primary_key, foreign_key, check). ``parse``
turns an answer into atoms and records, for every proposal it cannot use, why (unknown
table or column, unsupported condition, malformed). ``Client`` talks to an
OpenAI-compatible server such as vLLM, bypassing any HTTP proxy for local addresses.
"""
from __future__ import annotations

import json
import re
import urllib.request

from . import atoms as A

SYSTEM = ('You are an expert in SQL semantics and database integrity constraints. '
          'Answer with a single JSON object and nothing else.')

KINDS = """Each constraint is a JSON object of one of these forms:
  {"type": "not_null", "table": T, "column": C}
  {"type": "unique", "table": T, "columns": [C, ...]}              (SQL UNIQUE: several NULLs allowed)
  {"type": "primary_key", "table": T, "columns": [C, ...]}         (UNIQUE and NOT NULL)
  {"type": "foreign_key", "table": T, "columns": [C], "ref_table": T2, "ref_columns": [C2]}
  {"type": "check", "table": T, "condition": "<SQL boolean expression over columns of T>"}
SQL semantics apply: a CHECK passes when its condition is UNKNOWN, a foreign key ignores rows
with a NULL in the referencing column, and results are bags (duplicates count)."""

STRENGTHEN = """Schema (with the constraints that already hold):
{ddl}

Query 1:
{q1}

Query 2:
{q2}

The two queries are NOT equivalent under this schema: some database satisfying all constraints
above gives different results. Propose a smallest set of ADDITIONAL constraints under which the
two queries return the same result on every database that satisfies all constraints. Do not
propose constraints that make a query's result empty on every such database.

{kinds}

Answer: {{"constraints": [...]}}"""

POOL = """Schema (with the constraints that already hold):
{ddl}

Query 1:
{q1}

Query 2:
{q2}

List up to {k} additional integrity constraints that a designer of this schema could plausibly
declare and that are relevant to these two queries (e.g. columns that are never NULL, keys,
references between tables, value ranges or categories). Include constraints even if you are
unsure whether they make the queries equivalent.

{kinds}

Answer: {{"constraints": [...]}}"""


def ddl(schema, sigma):
    """CREATE TABLE statements for the schema and one ALTER TABLE per declared atom."""
    out = []
    for t, cols in schema.items():
        out.append(f'CREATE TABLE {t} (' + ', '.join(f'{c} {ty}' for c, ty in cols.items()) + ');')
    out += [a.ddl() + ';' for a in sigma]
    return '\n'.join(out)


def prompt(kind, schema, sigma, sql1, sql2, k=20):
    template = STRENGTHEN if kind == 'strengthen' else POOL
    return template.format(ddl=ddl(schema, sigma), q1=sql1, q2=sql2, kinds=KINDS, k=k)


# ---------------------------------------------------------------- answers -> atoms
class Bad(Exception):
    pass


def _json(text):
    """The JSON object in a model answer (after any reasoning, inside a code fence or not)."""
    text = re.sub(r'(?s)<think>.*?</think>', '', text or '')
    m = re.search(r'```(?:json)?\s*(\{.*\})\s*```', text, re.S)
    body = m.group(1) if m else text[text.find('{'):text.rfind('}') + 1]
    try:
        obj = json.loads(body)
    except ValueError as e:
        raise Bad(f'no JSON object: {e}') from None
    if not isinstance(obj, dict) or not isinstance(obj.get('constraints'), list):
        raise Bad('no "constraints" list')
    return obj['constraints']


def _value(x):
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (int, float)):
        return x
    if isinstance(x, dict) and 'literal' in x and not isinstance(x['literal'], (list, dict)):
        return str(x['literal'])
    if isinstance(x, dict) and 'date' in x:
        d = x['date']
        d = d.get('literal') if isinstance(d, dict) else d
        from ._verieql import vq_utils
        return vq_utils.strptime_to_int(str(d))
    raise Bad(f'not a constant: {x}')


def _pred(tree, columns):
    """mo_sql_parsing condition tree -> atoms.Pred over the given column names."""
    def col(x):
        if isinstance(x, str) and x.upper() in columns:
            return A.Col(x.upper())
        if isinstance(x, str) and '.' in x and x.split('.')[-1].upper() in columns:
            return A.Col(x.split('.')[-1].upper())
        raise Bad(f'unknown column {x}')

    def term(x):
        return col(x) if isinstance(x, str) else A.Const(_value(x))  # bare strings are column names

    op, args = next(iter(tree.items()))
    if op in ('gt', 'gte', 'lt', 'lte', 'eq', 'neq'):
        left, right = term(args[0]), term(args[1])
        if not isinstance(left, A.Col) and not isinstance(right, A.Col):
            raise Bad('comparison of constants')
        return A.Cmp(op, left, right)
    if op in ('and', 'or'):
        return A.BoolOp(op, tuple(_pred(a, columns) for a in args))
    if op == 'not':
        return A.Neg(_pred(args, columns))
    if op in ('in', 'nin'):
        values = args[1] if isinstance(args[1], list) else [args[1]]
        if isinstance(args[1], dict) and 'literal' in args[1] and isinstance(args[1]['literal'], list):
            values = args[1]['literal']
        p = A.InList(col(args[0]), tuple(v if isinstance(v, str) else _value(v) for v in values))
        return p if op == 'in' else A.Neg(p)
    if op in ('between', 'not_between'):
        p = A.Between(col(args[0]), _value(args[1]), _value(args[2]))
        return p if op == 'between' else A.Neg(p)
    raise Bad(f'unsupported condition operator {op}')


def _kind(ty):
    t = str(ty).upper()
    if t.startswith(('INT', 'BIGINT', 'SMALLINT', 'REAL', 'FLOAT', 'DOUBLE', 'NUMERIC', 'DECIMAL', 'BOOL')):
        return 'number'
    if t.startswith(('DATE', 'TIME')):
        return 'date'
    return 'text'


def query_literals(*sqls):
    """Spelling of each string literal of the queries, keyed by its upper-case form.

    VeriEQL identifies 'foo' and 'FOO', and witnesses spell a string as the queries do
    (or upper-case when no query mentions it); text constants of proposed CHECKs are
    spelled the same way, so that the Python evaluator agrees with the encoding."""
    out = {}
    for q in sqls:
        for lit in re.findall(r"'((?:[^']|'')*)'", q):
            out.setdefault(lit.upper(), lit)
    return out


def _coerce(value, kind, literals=None):
    """A constant of a CHECK, converted to the column's type where that is unambiguous."""
    if kind == 'number':
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and re.fullmatch(r'-?\d+', value.strip()):
            return int(value)
        if isinstance(value, str) and re.fullmatch(r'-?\d*\.\d+', value.strip()):
            return float(value)
        raise Bad(f'type mismatch: {value!r} for a numeric column')
    if kind == 'date':
        if isinstance(value, int) and not isinstance(value, bool):
            return value  # already a day number (DATE literal)
        if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{1,2}-\d{1,2}', value.strip()):
            from ._verieql import vq_utils
            try:
                return vq_utils.strptime_to_int(value.strip())
            except Exception:  # noqa: BLE001  (e.g. year 0)
                raise Bad(f'invalid date {value!r}') from None
        raise Bad(f'type mismatch: {value!r} for a date column')
    if isinstance(value, str):
        try:
            value.encode('latin-1')  # z3 symbol names are latin-1
        except UnicodeEncodeError:
            raise Bad(f'unsupported characters in {value!r}') from None
        return value if literals is None else literals.get(value.upper(), value.upper())
    raise Bad(f'type mismatch: {value!r} for a text column')


def _typed(pred, kinds, literals=None):
    """Coerce every constant compared with a column to that column's type."""
    if isinstance(pred, A.Cmp):
        left, right = pred.left, pred.right
        if isinstance(left, A.Col) and isinstance(right, A.Const):
            right = A.Const(_coerce(right.value, kinds[left.name], literals))
        elif isinstance(right, A.Col) and isinstance(left, A.Const):
            left = A.Const(_coerce(left.value, kinds[right.name], literals))
        elif isinstance(left, A.Col) and isinstance(right, A.Col) and kinds[left.name] != kinds[right.name]:
            raise Bad('type mismatch between columns')
        return A.Cmp(pred.op, left, right)
    if isinstance(pred, A.BoolOp):
        return A.BoolOp(pred.op, tuple(_typed(a, kinds, literals) for a in pred.args))
    if isinstance(pred, A.Neg):
        return A.Neg(_typed(pred.arg, kinds, literals))
    if isinstance(pred, A.InList):
        return A.InList(pred.col, tuple(_coerce(v, kinds[pred.col.name], literals) for v in pred.values))
    if isinstance(pred, A.Between):
        k = kinds[pred.col.name]
        return A.Between(pred.col, _coerce(pred.low, k, literals), _coerce(pred.high, k, literals))
    return pred


def _pred_col(x, columns):
    c = str(x).upper().split('.')[-1]
    if c not in columns:
        raise Bad(f'unknown column {x}')
    return c


def parse(answer_text, schema, literals=None):
    """Atoms of a model answer. Returns (atoms, problems), where problems lists one
    (proposal, reason) per proposal that could not be used. ``literals`` (from
    ``query_literals``) fixes the spelling of text constants."""
    import mo_sql_parsing
    tables = {t.upper(): {c.upper() for c in cols} for t, cols in schema.items()}
    kinds = {t.upper(): {c.upper(): _kind(ty) for c, ty in cols.items()} for t, cols in schema.items()}
    atoms, problems = [], []
    for item in _json(answer_text):
        try:
            if not isinstance(item, dict):
                raise Bad('not an object')
            kind = str(item.get('type', '')).lower()
            t = str(item.get('table', '')).upper()
            if t not in tables:
                raise Bad(f'unknown table {t}')

            def cols(key, table=t):
                cs = item.get(key) or ([item['column']] if key == 'columns' and 'column' in item else [])
                cs = [str(c).upper().split('.')[-1] for c in (cs if isinstance(cs, list) else [cs])]
                if not cs or any(c not in tables[table] for c in cs):
                    raise Bad(f'unknown column in {cs}')
                return tuple(cs)

            if kind == 'not_null':
                new = [A.NotNull(t, cols('columns')[0])]
            elif kind == 'unique':
                new = [A.Unique(t, cols('columns'))]
            elif kind == 'primary_key':
                cs = cols('columns')
                new = [A.Unique(t, cs)] + [A.NotNull(t, c) for c in cs]
            elif kind == 'foreign_key':
                rt = str(item.get('ref_table', '')).upper()
                if rt not in tables:
                    raise Bad(f'unknown table {rt}')
                cs, rcs = cols('columns'), cols('ref_columns', rt)
                if len(cs) != len(rcs):
                    raise Bad('column counts differ')
                new = [A.Inclusion(t, cs, rt, rcs)]
            elif kind == 'check':
                cond = str(item.get('condition', ''))
                try:
                    tree = mo_sql_parsing.parse(f'SELECT * FROM {t} WHERE {cond}')['where']
                except Exception as e:  # noqa: BLE001
                    raise Bad(f'unparsable condition: {type(e).__name__}') from None
                if isinstance(tree, dict) and set(tree) == {'exists'}:  # CHECK (C IS NOT NULL)
                    new = [A.NotNull(t, _pred_col(tree['exists'], tables[t]))]
                else:
                    new = [A.Check(t, _typed(_pred(tree, tables[t]), kinds[t], literals))]
            else:
                raise Bad(f'unknown type {kind!r}')
            atoms += [a for a in new if a not in atoms]
        except (Bad, KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
            problems.append((item, str(e)[:200]))
    return atoms, problems


# ---------------------------------------------------------------- client
class Client:
    """Chat completions on an OpenAI-compatible server (vLLM)."""

    def __init__(self, base_url, model, timeout=600):
        self.url = base_url.rstrip('/') + '/chat/completions'
        self.model = model
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def chat(self, user, thinking=False, temperature=0.0, top_p=1.0, top_k=-1, max_tokens=2048, seed=0):
        body = {'model': self.model, 'messages': [{'role': 'system', 'content': SYSTEM},
                                                  {'role': 'user', 'content': user}],
                'temperature': temperature, 'top_p': top_p, 'top_k': top_k, 'max_tokens': max_tokens,
                'seed': seed, 'chat_template_kwargs': {'enable_thinking': thinking}}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
        with self.opener.open(req, timeout=self.timeout) as r:
            out = json.loads(r.read())
        msg = out['choices'][0]['message']
        return {'content': msg.get('content') or '', 'reasoning': msg.get('reasoning_content') or msg.get('reasoning'),
                'finish': out['choices'][0].get('finish_reason'), 'usage': out.get('usage')}
