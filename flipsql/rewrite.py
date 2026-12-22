# SPDX-License-Identifier: MIT
"""Sound rewrites of [NOT] EXISTS into IN / NOT IN on VeriEQL's parsed AST.

Upstream VeriEQL rejects EXISTS and SpotIt's fork encodes correlated EXISTS incorrectly
(research log, finding F5). For the fragment below the rewrite is exact under SQL
three-valued logic, in every context (both sides are two-valued):

  EXISTS (SELECT .. FROM F WHERE i = o AND p)          (i inner column, o outer column,
    ==  o IS NOT NULL AND o IN (SELECT i FROM F         p mentions only F)
                                WHERE p AND i IS NOT NULL)
  NOT EXISTS (...)
    ==  o IS NULL OR o NOT IN (SELECT i FROM F WHERE p AND i IS NOT NULL)

  EXISTS (SELECT .. FROM F WHERE p)     (uncorrelated)  ==  1 IN (SELECT 1 FROM F WHERE p)

Why: the IN-subquery has no NULLs, so for a non-null o the IN test is TRUE or FALSE and
is TRUE exactly when some row of F satisfies p and i = o; for a NULL o, EXISTS is FALSE
because i = NULL is never TRUE. Subqueries outside this fragment (GROUP BY, HAVING,
LIMIT, several correlation predicates, correlation other than equality, unresolvable
column references) are left unchanged, so VeriEQL reports them as unsupported.
"""
from __future__ import annotations

import copy
import re


class _Bail(Exception):
    pass


def _from_aliases(frm):
    """Names visible from a FROM clause: {alias: base table or None (subquery)}."""
    out = {}
    items = frm if isinstance(frm, list) else [frm]
    for it in items:
        if isinstance(it, str):
            out[it] = it
        elif isinstance(it, dict) and 'value' in it:
            if isinstance(it['value'], str):
                out[it.get('name', it['value']) if isinstance(it.get('name', ''), str) else it['value']] = it['value']
            else:
                name = it.get('name')
                if not isinstance(name, str):
                    raise _Bail('derived table without simple alias')
                out[name] = None
        elif isinstance(it, dict):
            keys = [k for k in it if 'join' in k]
            if len(keys) != 1:
                raise _Bail(f'from item {list(it)}')
            out.update(_from_aliases(it[keys[0]]))
        else:
            raise _Bail('from item')
    return out


def _columns(node):
    """Column references (plain strings) in an expression."""
    if isinstance(node, str):
        return [] if node == '*' else [node]
    if isinstance(node, list):
        return [c for x in node for c in _columns(x)]
    if isinstance(node, dict):
        if 'literal' in node or 'select' in node:
            return []  # literal; nested subqueries are not allowed in p (checked below)
        return [c for v in node.values() for c in _columns(v)]
    return []


def _has_subquery(node):
    if isinstance(node, dict):
        return 'select' in node or any(_has_subquery(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_subquery(x) for x in node)
    return False


def _is_inner(col, aliases, schema):
    if '__' in col:
        prefix = col.split('__', 1)[0]
        return prefix in aliases
    owners = [t for a, t in aliases.items() if t is not None and col in schema.get(t, {})]
    if any(t is None for t in aliases.values()):
        raise _Bail('unqualified column next to a derived table')
    return bool(owners)


def _rewrite_exists(sub, negated, schema):
    if not isinstance(sub, dict) or 'select' not in sub or 'from' not in sub:
        raise _Bail('not a simple select')
    if set(sub) - {'select', 'from', 'where'}:
        raise _Bail(f'clauses {set(sub) - {"select", "from", "where"}}')
    # the select list must not change the row count: an aggregate without GROUP BY
    # returns exactly one row, so EXISTS (SELECT COUNT(*) ...) is always TRUE
    items = sub['select'] if isinstance(sub['select'], list) else [sub['select']]
    for item in items:
        v = item.get('value') if isinstance(item, dict) and set(item) <= {'value', 'name'} else item
        if not (v == '*' or isinstance(v, (str, int, float)) or v is None
                or (isinstance(v, dict) and set(v) == {'literal'})):
            raise _Bail(f'select item {item}')
    aliases = _from_aliases(sub['from'])
    where = sub.get('where')
    conj = where['and'] if isinstance(where, dict) and 'and' in where else ([where] if where else [])
    outer, inner = [], []
    for c in conj:
        cols = _columns(c)
        (outer if any(not _is_inner(x, aliases, schema) for x in cols) else inner).append(c)
    if any(_has_subquery(c) for c in conj):
        raise _Bail('nested subquery in EXISTS predicate')

    def block(select_value, extra):
        conds = inner + extra
        out = {'select': {'value': select_value}, 'from': copy.deepcopy(sub['from'])}
        if conds:
            out['where'] = conds[0] if len(conds) == 1 else {'and': conds}
        return out

    if not outer:  # uncorrelated
        q = block(1, [])
        return {'nin': [1, q]} if negated else {'in': [1, q]}
    if len(outer) != 1 or not isinstance(outer[0], dict) or set(outer[0]) != {'eq'}:
        raise _Bail('correlation is not a single equality')
    a, b = outer[0]['eq']
    if not (isinstance(a, str) and isinstance(b, str)):
        raise _Bail('correlation operands')
    ia, ib = _is_inner(a, aliases, schema), _is_inner(b, aliases, schema)
    if ia == ib:
        raise _Bail('correlation must relate an inner and an outer column')
    i, o = (a, b) if ia else (b, a)
    q = block(i, [{'exists': i}])
    if negated:
        return {'or': [{'missing': o}, {'nin': [o, q]}]}
    return {'and': [{'exists': o}, {'in': [o, q]}]}


def rewrite_exists(ast, schema):
    """Return (new_ast, n_rewritten, n_left). schema: {TABLE: {COL: type}} (upper case)."""
    counts = {'done': 0, 'left': 0}

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        if set(node) == {'not'} and isinstance(node['not'], dict) and set(node['not']) == {'exists'} \
                and isinstance(node['not']['exists'], dict):
            try:
                new = _rewrite_exists(node['not']['exists'], True, schema)
                counts['done'] += 1
                return walk(new)
            except _Bail:
                counts['left'] += 1
        if set(node) == {'exists'} and isinstance(node['exists'], dict):
            try:
                new = _rewrite_exists(node['exists'], False, schema)
                counts['done'] += 1
                return walk(new)
            except _Bail:
                counts['left'] += 1
        return {k: walk(v) for k, v in node.items()}

    new = walk(copy.deepcopy(ast))
    return new, counts['done'], counts['left']


_AGGREGATES = {'count', 'sum', 'avg', 'min', 'max'}


def _has_aggregate(node):
    """An aggregate call in node, not counting nested subqueries."""
    if isinstance(node, list):
        return any(_has_aggregate(x) for x in node)
    if not isinstance(node, dict) or 'select' in node:
        return False
    return bool(set(node) & _AGGREGATES) or any(_has_aggregate(v) for v in node.values())


def drop_single_row_order(ast):
    """Remove ORDER BY and LIMIT n (n >= 1) from a block that aggregates without GROUP BY.
    Such a block has at most one row, so both are no-ops in SQL; VeriEQL instead applies
    LIMIT to the input rows before aggregating (bug X8: it made SELECT COUNT(*) FROM R
    ORDER BY R.X LIMIT 1 count one row). With OFFSET the block is left unchanged and
    rejected by reject_misencoded. Returns (new_ast, n_rewritten)."""
    count = [0]

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        if 'select' in node and 'groupby' not in node and 'offset' not in node and \
                _has_aggregate(node['select']) and ('orderby' in node or 'limit' in node) and \
                (not isinstance(node.get('limit', 1), int) or node.get('limit', 1) >= 1):
            if isinstance(node.get('limit', 1), int):
                node.pop('orderby', None)
                node.pop('limit', None)
                count[0] += 1
        return node

    new = walk(copy.deepcopy(ast))
    return new, count[0]


def order_by_aliases(ast):
    """Replace an aggregate ORDER BY key by the alias of the identical SELECT item (naming
    the item if it has no alias). VeriEQL orders by an aggregate expression wrongly when
    groups differ in size (bug X10: SELECT ID, COUNT(*) ... GROUP BY ID ORDER BY COUNT(*)
    DESC LIMIT 1 had a refuted witness at N = 3), but orders correctly by the alias. An
    aggregate key without an identical SELECT item raises _Bail. Returns (new_ast, n)."""
    count = [0]

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        if 'select' in node and 'orderby' in node:
            items = node['select'] if isinstance(node['select'], list) else [node['select']]
            keys = node['orderby'] if isinstance(node['orderby'], list) else [node['orderby']]
            for key in keys:
                if not (isinstance(key, dict) and _has_aggregate(key.get('value'))):
                    continue
                match = [it for it in items if isinstance(it, dict) and it.get('value') == key['value']]
                if not match:
                    raise _Bail('aggregate in ORDER BY that is not selected')
                if not isinstance(match[0].get('name'), str):
                    match[0]['name'] = f'ORDER_KEY_{count[0]}'
                key['value'] = match[0]['name']
                count[0] += 1
        return node

    new = walk(copy.deepcopy(ast))
    return new, count[0]


def order_by_expressions(ast):
    """Replace an ORDER BY key that names a computed SELECT item, by its alias or by its
    position, with the item's expression, in a block without GROUP BY or aggregates (with
    DISTINCT only when the block has LIMIT, OFFSET or FETCH). VeriEQL orders such a block by
    the wrong value (bug X11: SELECT ABS(X) AS S FROM P ORDER BY S was encoded as
    non-equivalent to ... ORDER BY ABS(X), with a refuted witness at N = 3; likewise SELECT
    DISTINCT ... ORDER BY S LIMIT 1), but orders correctly by the expression itself; under
    GROUP BY, and under DISTINCT without a limit, the alias is ordered correctly.
    Returns (new_ast, n)."""
    count = [0]

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        sel = 'select' if 'select' in node else 'select_distinct' if 'select_distinct' in node else None
        limited = any(k in node for k in ('limit', 'offset', 'fetch'))
        if sel and 'orderby' in node and 'groupby' not in node and not _has_aggregate(node[sel]) \
                and (sel == 'select' or limited):
            items = node[sel] if isinstance(node[sel], list) else [node[sel]]
            keys = node['orderby'] if isinstance(node['orderby'], list) else [node['orderby']]
            for key in keys:
                if not isinstance(key, dict) or 'value' not in key:
                    continue
                v = key['value']
                if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= len(items):
                    item = items[v - 1]
                elif isinstance(v, str):
                    item = next((it for it in items if isinstance(it, dict) and it.get('name') == v), None)
                else:
                    item = None
                if isinstance(item, dict) and isinstance(item.get('value'), dict) \
                        and 'literal' not in item['value']:
                    key['value'] = copy.deepcopy(item['value'])
                    count[0] += 1
        return node

    new = walk(copy.deepcopy(ast))
    return new, count[0]


def _plain_columns(node):
    """Column references in an expression outside aggregates and subqueries."""
    if isinstance(node, str):
        return [] if node == '*' else [node]
    if isinstance(node, list):
        return [c for x in node for c in _plain_columns(x)]
    if isinstance(node, dict):
        if set(node) & (_AGGREGATES | {'literal', 'select', 'date'}):
            return []
        return [c for v in node.values() for c in _plain_columns(v)]
    return []


def _items(v):
    """The expressions of a SELECT or ORDER BY list."""
    out = []
    for it in (v if isinstance(v, list) else [v]):
        out.append(it['value'] if isinstance(it, dict) and 'value' in it else it)
    return out


def bare_columns(ast, atoms=(), schema=None):
    """A column of an aggregating block (GROUP BY, HAVING or an aggregate in SELECT) that
    is used outside an aggregate, is not grouped, and is not determined by a key
    (UNIQUE with NOT NULL on its columns, or UNIQUE NULLS NOT DISTINCT) whose columns are
    all grouped. SQLite accepts such a column and takes its value from an arbitrary row
    of the group (from the MIN/MAX row if there is one), so the query is not
    deterministic in the sense of the note; MySQL and PostgreSQL reject it.
    Returns a reason or None."""
    from .atoms import NotNull, Unique
    nn = {(a.table, a.column) for a in atoms if isinstance(a, NotNull)}

    def schema_of(table):
        return (schema or {}).get(str(table).upper())
    keys = {}
    for a in atoms:
        if isinstance(a, Unique) and (not a.nulls_distinct or all((a.table, c) in nn for c in a.columns)):
            keys.setdefault(a.table, []).append(set(a.columns))

    def block(node):
        group = _plain_columns(_items(node['groupby'])) if 'groupby' in node else []
        if not (group or 'having' in node or _has_aggregate(node['select'])):
            return None
        try:
            aliases = _from_aliases(node.get('from', []))
        except _Bail:
            return None
        names = {it['name'] for it in (node['select'] if isinstance(node['select'], list) else [node['select']])
                 if isinstance(it, dict) and isinstance(it.get('name'), str)}

        def resolve(c):
            """(alias, column) of a reference; unqualified columns (VeriEQL leaves them so
            inside derived tables) belong to the only FROM item, or to the one whose base
            table has the column; None if unresolvable."""
            if '__' in c:
                return tuple(c.split('__', 1))
            owners = [a for a, t in aliases.items() if t is None or c in (schema_of(t) or ())]
            return (owners[0], c) if len(owners) == 1 else None

        grouped = {resolve(g) for g in group}
        used = _plain_columns(_items(node['select'])) + _plain_columns(node.get('having', []))
        if 'orderby' in node:
            used += [c for c in _plain_columns(_items(node['orderby'])) if c not in names]
        for c in used:
            if c in group:
                continue
            ref = resolve(c)
            if ref is None or ref in grouped:
                continue
            alias, col = ref
            cols = {g[1] for g in grouped if g and g[0] == alias}
            table = aliases.get(alias)
            if table is None or not any(k <= cols for k in keys.get(str(table).upper(), [])):
                return f'bare column {alias}.{col}'
        return None

    def walk(node):
        if isinstance(node, list):
            return next((r for r in map(walk, node) if r), None)
        if not isinstance(node, dict):
            return None
        if 'select' in node:
            r = block(node)
            if r:
                return r
        return next((r for r in map(walk, node.values()) if r), None)

    return walk(ast)


# a null-safe comparison operator, with its right operand if that is NULL or (NULL)
_NULLSAFE = re.compile(r'(?:<=>|IS\s+(?P<not>NOT\s+)?DISTINCT\s+FROM\b)'
                       r'(?P<null>\s*(?:NULL\b|\(\s*NULL\s*\)))?', re.I)


def nullsafe_eq(sql):
    """MySQL's null-safe equality a <=> b, spelled IS NOT DISTINCT FROM for the parser:
    mo_sql_parsing maps both <=> and IS DISTINCT FROM to the same node, which VeriEQL
    encodes as IS DISTINCT FROM, i.e. the negation of <=> (finding F13). The two
    operators have the same precedence. A NULL operand needs its own rule, because the
    parser reads x IS NOT DISTINCT FROM NULL as x IS NOT NULL (and x IS DISTINCT FROM NULL
    as x IS NULL): with NULL on the right the comparison is spelled IS [NOT] NULL, and with
    NULL on the left it raises _Bail. String literals and quoted names are skipped."""
    out, i, quote = [], 0, None
    while i < len(sql):
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in '\'"`':
            quote = ch
            out.append(ch)
        elif _NULLSAFE.match(sql, i) and (ch == '<' or i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] in '_$')):
            m = _NULLSAFE.match(sql, i)
            if re.search(r'(?<![\w$])NULL[\s)]*$', ''.join(out), re.I):
                raise _Bail('null-safe comparison with NULL as its left operand')
            equal = ch == '<' or m.group('not') is not None
            if m.group('null'):
                out.append(' IS NULL ' if equal else ' IS NOT NULL ')
            else:
                out.append(' IS NOT DISTINCT FROM ' if equal else ' IS DISTINCT FROM ')
            i = m.end()
            continue
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


_BOOLEAN_OPS = {'eq', 'neq', 'lt', 'gt', 'lte', 'gte', 'and', 'or', 'not', 'in', 'nin', 'exists',
                'missing', 'like', 'not_like', 'between', 'not_between', 'eq!', 'ne!'}


def _bare(col):
    return col.split('.')[-1].split('__')[-1]


def _shadowing_alias(block, columns):
    """An unqualified ORDER BY name that is both a select-list alias and a column of a
    different expression. MySQL resolves it to the alias in ORDER BY and to the column in
    GROUP BY (checked on MySQL 8.0); VeriEQL always picks the column, so only ORDER BY
    differs."""
    items = block['select'] if isinstance(block['select'], list) else [block['select']]
    aliases = {it['name']: it['value'] for it in items
               if isinstance(it, dict) and isinstance(it.get('name'), str) and 'value' in it}
    for clause in ('orderby',):
        keys = block.get(clause) or []
        for k in keys if isinstance(keys, list) else [keys]:
            name = k.get('value') if isinstance(k, dict) else k
            if isinstance(name, str) and name in aliases and name in columns \
                    and not (isinstance(aliases[name], str) and _bare(aliases[name]) == name):
                return f'{clause.upper()} name {name} is both an alias and a column'
    return None


_ORDER_OPS = ('lt', 'lte', 'gt', 'gte', 'between', 'not_between')
_CMP_OPS = _ORDER_OPS + ('eq', 'neq', 'in', 'nin')
_DATETIME = re.compile(r'\d{4}-\d{2}-\d{2}[ T]\d')


def _column_type(col, schema):
    """'TEXT', 'NUMBER', 'DATE' or None for a resolved column reference ALIAS__COL."""
    if not isinstance(col, str) or '__' not in col:
        return None
    name = col.split('__')[-1]
    kinds = set()
    for cols in schema.values():
        if name in cols:
            t = str(cols[name]).upper()
            kinds.add('TEXT' if t.startswith(('VARCHAR', 'TEXT', 'CHAR', 'ENUM')) else
                      'DATE' if t.startswith(('DATE', 'TIME')) else 'NUMBER')
    return kinds.pop() if len(kinds) == 1 else None


def _is_number(a):
    return isinstance(a, (int, float)) and not isinstance(a, bool)


def _literal_mismatch(ast, schema):
    """Comparisons VeriEQL encodes differently from SQL. Strings are uninterpreted
    integers whose order is not the lexicographic one, so an order comparison with a
    string literal is misencoded. VeriEQL's parser turns a numeric-looking string
    literal into a number, which a text column then never equals in the encoding
    (it proved S IN ('5', '7') equivalent to S = '7'), so any comparison between a text
    column and a number is misencoded. A datetime literal loses its time of day (a DATE
    is a day number)."""
    for k, v in ast.items():
        if k in ('date', 'literal') and isinstance(v, str) and _DATETIME.match(v):
            return 'datetime literal with a time of day'
    for op in _CMP_OPS:
        if op not in ast or not isinstance(ast[op], list):
            continue
        args = list(ast[op])
        if op in ('in', 'nin') and len(args) == 2:
            values = args[1].get('literal') if isinstance(args[1], dict) else args[1]
            if isinstance(values, list):
                args = [args[0]] + values
        if op in _ORDER_OPS and any(isinstance(a, dict) and isinstance(a.get('literal'), str) for a in args):
            return 'order comparison with a string literal'
        if any(_column_type(a, schema) == 'TEXT' for a in args) and any(_is_number(a) for a in args):
            return 'comparison between text and a number'
    return None


def reject_misencoded(ast, schema=None):
    """Constructs VeriEQL accepts but encodes differently from the DBMS; a reason or None.
    COALESCE with a Boolean argument: VeriEQL converts mixed Boolean/integer arguments
    with an expression that ignores the argument values. A name in ORDER BY
    that is both an alias and a column: see _shadowing_alias (finding F13). Comparisons
    with literals that VeriEQL types differently from SQL: see _literal_mismatch.
    (A grouped query with LIMIT, bug X6, is fixed in _patches, item 2.)"""
    columns = {c for cols in (schema or {}).values() for c in cols}
    if isinstance(ast, list):
        return next((r for r in (reject_misencoded(x, schema) for x in ast) if r), None)
    if not isinstance(ast, dict):
        return None
    if 'coalesce' in ast:
        args = ast['coalesce'] if isinstance(ast['coalesce'], list) else [ast['coalesce']]
        if any(isinstance(a, bool) or (isinstance(a, dict) and set(a) & _BOOLEAN_OPS) for a in args):
            return 'COALESCE over Boolean arguments'
    if 'select' in ast and columns:
        reason = _shadowing_alias(ast, columns)
        if reason:
            return reason
    if columns:
        reason = _literal_mismatch(ast, schema)
        if reason:
            return reason
    if 'select' in ast and 'groupby' not in ast and 'offset' in ast and _has_aggregate(ast['select']):
        return 'OFFSET on an aggregate without GROUP BY'
    return next((r for r in (reject_misencoded(v, schema) for v in ast.values()) if r), None)
