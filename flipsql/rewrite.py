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
from fractions import Fraction


class _Bail(Exception):
    pass


def _select_key(node):
    """'select' or 'select_distinct' for a query block, None for any other node."""
    return next((k for k in ('select', 'select_distinct') if k in node), None) if isinstance(node, dict) else None


def _select_items(node):
    """The items of a block's SELECT [DISTINCT] list ([] for any other node)."""
    k = _select_key(node)
    return [] if k is None else node[k] if isinstance(node[k], list) else [node[k]]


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
        if 'literal' in node or _select_key(node):
            return []  # literal; nested subqueries are not allowed in p (checked below)
        return [c for v in node.values() for c in _columns(v)]
    return []


def _has_subquery(node):
    if isinstance(node, dict):
        return bool(_select_key(node)) or any(_has_subquery(v) for v in node.values())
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
    if not isinstance(node, dict) or _select_key(node):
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
        if _select_key(node) and 'groupby' not in node and 'offset' not in node and \
                _has_aggregate(_select_items(node)) and ('orderby' in node or 'limit' in node) and \
                (not isinstance(node.get('limit', 1), int) or node.get('limit', 1) >= 1):
            if isinstance(node.get('limit', 1), int):
                node.pop('orderby', None)
                node.pop('limit', None)
                count[0] += 1
        return node

    new = walk(copy.deepcopy(ast))
    return new, count[0]


def limit_with_offset(ast):
    """LIMIT a, b (MySQL, SQLite) becomes LIMIT b OFFSET a, and OFFSET a without LIMIT gets a limit that
    no bounded table reaches. VeriEQL skips the offset of both forms twice (bug X23): after ORDER BY
    and again at the end of the block, so ORDER BY X LIMIT 1, 1 never returned a row. It encodes
    LIMIT b OFFSET a correctly. Returns (new_ast, n)."""
    count = [0]

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        lim = node.get('limit')
        if isinstance(lim, list) and len(lim) == 2 and all(isinstance(x, int) for x in lim) and 'offset' not in node:
            node['limit'] = lim[1]
            if lim[0]:
                node['offset'] = lim[0]
            count[0] += 1
        elif isinstance(node.get('offset'), int) and not {'limit', 'fetch'} & set(node):
            node['limit'] = NO_LIMIT
            count[0] += 1
        return node

    new = walk(copy.deepcopy(ast))
    return new, count[0]


NO_LIMIT = 10 ** 6


def limit_after_distinct(ast):
    """SELECT DISTINCT items ... ORDER BY keys LIMIT k  becomes  SELECT columns FROM (SELECT DISTINCT
    items ...) AS D ORDER BY keys LIMIT k. VeriEQL takes the first k rows and removes duplicates
    from those (bug X22), while SQL removes duplicates first. With LIMIT 1 both give the same row, if
    the keys are SELECT items, so the block stays as it is.
    Raises _Bail for SELECT DISTINCT * and for a key that is not a SELECT item (PostgreSQL and MySQL
    reject such a key; SQLite takes its value from an arbitrary duplicate). Returns (new_ast, n)."""
    count = [0]

    def as_list(v):
        return v if isinstance(v, list) else [v]

    def same(a, b):
        return a == b or isinstance(a, str) and isinstance(b, str) and _bare(a) == _bare(b) and (_bare(a) == a) != (_bare(b) == b)

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        limits = {k: node[k] for k in ('limit', 'offset', 'fetch') if k in node}
        if 'select_distinct' not in node or not limits:
            return node
        one = limits == {'limit': 1}
        items = [it if isinstance(it, dict) else {'value': it} for it in as_list(node['select_distinct'])]
        if any('value' not in it or it['value'] == '*' or isinstance(it['value'], dict) and 'all_columns' in it['value'] for it in items):
            if one:
                return node
            raise _Bail('SELECT DISTINCT * with LIMIT')
        count[0] += not one
        names = [f'DISTINCT_{count[0]}_{i}' for i in range(1, len(items) + 1)]
        keys = []
        for key in as_list(node.get('orderby', [])):
            v = key.get('value') if isinstance(key, dict) else key
            if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= len(items):
                hit = v - 1
            else:
                hit = next((i for i, it in enumerate(items) if it.get('name') is not None and it['name'] == v), None)
                if hit is None:
                    hit = next((i for i, it in enumerate(items) if same(it['value'], v)), None)
            if hit is None:
                raise _Bail('ORDER BY a value that SELECT DISTINCT does not return, with LIMIT')
            keys.append({**(key if isinstance(key, dict) else {}), 'value': names[hit]})
        if one:
            return node
        inner = {k: v for k, v in node.items() if k not in ('orderby', 'limit', 'offset', 'fetch')}
        inner['select_distinct'] = [{**it, 'name': n} for it, n in zip(items, names)]
        outer = {'select': [{'value': n, 'name': it.get('name') or (_bare(it['value']) if isinstance(it['value'], str) else n)}
                            for it, n in zip(items, names)],
                 'from': {'value': inner, 'name': f'DISTINCT_{count[0]}'}}
        if keys:
            outer['orderby'] = keys
        return {**outer, **limits}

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
        if _select_key(node) and 'orderby' in node:
            items = _select_items(node)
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
        if set(node) & (_AGGREGATES | {'literal', 'select', 'select_distinct', 'date'}):
            return []
        return [c for v in node.values() for c in _plain_columns(v)]
    return []


def _items(v):
    """The expressions of a SELECT or ORDER BY list."""
    out = []
    for it in (v if isinstance(v, list) else [v]):
        out.append(it['value'] if isinstance(it, dict) and 'value' in it else it)
    return out


def _group_expressions(node, schema):
    """The grouped expressions; GROUP BY 2 and GROUP BY an alias stand for the SELECT item."""
    columns = {c for cols in (schema or {}).values() for c in cols}
    items = _select_items(node)
    named = {it['name']: it['value'] for it in items if isinstance(it, dict) and isinstance(it.get('name'), str) and 'value' in it}
    out = []
    for g in _items(node['groupby']):
        if isinstance(g, int) and not isinstance(g, bool) and 1 <= g <= len(items):
            g = _items(items)[g - 1]
        elif isinstance(g, str) and g in named and g not in columns:
            g = named[g]
        out.append(g)
    return out


def _unqualified(node):
    """A comparable form of an expression, without table qualifiers."""
    if isinstance(node, str):
        return _bare(node)
    if isinstance(node, dict):
        return tuple(sorted((k, _unqualified(v)) for k, v in node.items()))
    return tuple(map(_unqualified, node)) if isinstance(node, list) else node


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
        exprs = _group_expressions(node, schema) if 'groupby' in node else []
        group = [g for g in exprs if isinstance(g, str)]
        if not (exprs or 'having' in node or _has_aggregate(_select_items(node))):
            return None
        try:
            aliases = _from_aliases(node.get('from', []))
        except _Bail:
            return None
        names = {it['name'] for it in _select_items(node)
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
        keys_of_group = {_unqualified(g) for g in exprs}

        def loose(n):
            """Columns outside aggregates and outside the grouped expressions."""
            if _unqualified(n) in keys_of_group:
                return []
            if isinstance(n, dict) and not set(n) & (_AGGREGATES | {'literal', 'select', 'select_distinct', 'date'}):
                return [c for v in n.values() for c in loose(v)]
            return [c for x in n for c in loose(x)] if isinstance(n, list) else _plain_columns(n)
        used = loose(_items(_select_items(node))) + [c for c in loose(node.get('having', [])) if c not in names]
        if 'orderby' in node:
            used += [c for c in loose(_items(node['orderby'])) if c not in names]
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
        if _select_key(node):
            r = block(node)
            if r:
                return r
        return next((r for r in map(walk, node.values()) if r), None)

    return walk(ast)


# a null-safe comparison operator, with its right operand if that is NULL or (NULL)
# (the last alternative is SQLite's x IS [NOT] <value>, which the parser reads as = and <>)
_NULLSAFE = re.compile(r'(?:<=>|IS\s+(?P<not>NOT\s+)?DISTINCT\s+FROM\b'
                       r'|(?P<is>IS\s+)(?P<isnot>NOT\s+)?(?=[\'"\d]|-\s*\d))'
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
            equal = m.group('isnot') is None if m.group('is') else ch == '<' or m.group('not') is not None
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
    items = _select_items(block)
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


def _column_types(col, schema):
    """The types ('TEXT', 'NUMBER', 'DATE') that the column a reference names can have:
    several if tables of the schema use the name with different types."""
    if not isinstance(col, str):
        return set()
    name = _bare(col)
    kinds = set()
    for cols in schema.values():
        if name in cols:
            t = str(cols[name]).upper()
            kinds.add('TEXT' if t.startswith(('VARCHAR', 'TEXT', 'CHAR', 'ENUM')) else
                      'DATE' if t.startswith(('DATE', 'TIME')) else 'NUMBER')
    return kinds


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
        text = any('TEXT' in _column_types(a, schema) for a in args)
        if text and any(_is_number(a) for a in args):
            return 'comparison between text and a number'
        if text and any(isinstance(a, dict) and 'date' in a for a in args):
            return 'comparison between text and a date'
    return None


# ---------------------------------------------------------------- dialect guards (X14)
_COMPARE = ('eq', 'neq', 'lt', 'lte', 'gt', 'gte')
_ARITH = ('add', 'sub', 'mul', 'div', 'mod')
_FRACTIONAL = {'div', 'avg', 'stddev', 'stddev_pop', 'stddev_samp', 'variance', 'var_pop', 'var_samp', 'pow', 'power', 'sqrt'}


def _nodes(ast):
    """All dict nodes of an AST."""
    if isinstance(ast, dict):
        yield ast
        for v in ast.values():
            yield from _nodes(v)
    elif isinstance(ast, list):
        for v in ast:
            yield from _nodes(v)


def _branches(node):
    """The value branches of an IF or CASE node, or None."""
    if not isinstance(node, dict):
        return None
    if 'if' in node and isinstance(node['if'], list):
        return node['if'][1:]
    if 'case' in node:
        cases = node['case'] if isinstance(node['case'], list) else [node['case']]
        return [c['then'] if isinstance(c, dict) and 'when' in c and 'then' in c else c for c in cases]
    return None


def _date_names(ast, schema):
    """Column names and aliases that hold a DATE."""
    kinds = {}
    for cols in schema.values():
        for c, t in cols.items():
            kinds.setdefault(c, set()).add(str(t).upper().startswith('DATE'))
    names = {c for c, k in kinds.items() if k == {True}}
    aliases = [(it['name'], it['value']) for n in _nodes(ast)
               for it in _select_items(n)
               if isinstance(it, dict) and isinstance(it.get('name'), str) and 'value' in it]
    changed = True
    while changed:
        changed = False
        for name, value in aliases:
            if name not in names and name not in kinds and _is_date(value, names):
                names.add(name)
                changed = True
    return names


def _is_date(node, names):
    if isinstance(node, str):
        return _bare(node) in names
    if not isinstance(node, dict):
        return False
    if any(k in node for k in ('date', 'date_add', 'date_sub', 'adddate', 'subdate', 'str_to_date', 'interval')):
        return 'interval' not in node
    for k in ('min', 'max', 'value', 'any_value', 'distinct'):
        if k in node:
            return _is_date(node[k], names)
    branches = _branches(node)
    if branches is None and ('ifnull' in node or 'coalesce' in node):
        branches = node.get('ifnull') or node.get('coalesce')
    return bool(branches) and isinstance(branches, list) and any(_is_date(b, names) for b in branches)


def _multi_row(sub):
    """Can a scalar subquery return several rows (a runtime error in SQL)? Judged
    syntactically; keys are ignored, because the pair is also checked without them."""
    if not isinstance(sub, dict) or not (set(sub) & {'select', 'select_distinct'}):
        return False
    if sub.get('limit') == 1 or 'from' not in sub:
        return False
    items = _items(sub.get('select', sub.get('select_distinct')))
    return 'groupby' in sub or not all(_has_aggregate(it) for it in items)


def _text_literal(a):
    return isinstance(a, dict) and isinstance(a.get('literal'), str)


def fractional(node):
    """May the expression have a non-integer value?"""
    return any(set(n) & _FRACTIONAL for n in _nodes(node)) or _has_float(node)


def rounding_args(node, dbms=None):
    """(expression, digits, largest value) of ROUND(e, k) or CAST(e AS DECIMAL(p, s)), else None. The digits
    are None for a DECIMAL that keeps all of them (PostgreSQL's DECIMAL without precision); the largest value
    matters for MySQL, which returns it for a larger number (PostgreSQL raises an error)."""
    if 'round' in node:
        args = node['round'] if isinstance(node['round'], list) else [node['round']]
        return args[0], args[1] if len(args) > 1 else 0, None
    args = node.get('cast')
    if not (isinstance(args, list) and len(args) == 2 and isinstance(args[1], dict) and set(args[1]) & {'decimal', 'numeric'}):
        return None
    size = next(iter(args[1].values()))
    size = [size] if isinstance(size, int) else list(size or ())
    if not size and dbms == 'postgres':
        return args[0], None, None
    precision, digits = (size + [10, 0][len(size):]) if size else (10, 0)
    # (10^19 is beyond MySQL's integers)
    limited = dbms == 'mysql' and precision - digits < 19
    return args[0], digits, Fraction(10 ** precision - 1, 10 ** digits) if limited else None


def _keeps_its_value(node, digits, schema):
    """ROUND(node, digits) = node for sure: NULL, a constant with few digits, or an integer column."""
    if node is None or (isinstance(node, dict) and set(node) == {'null'}):
        return True
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        return (Fraction(repr(node)) * 10 ** digits).denominator == 1
    if isinstance(node, dict) and len(node) == 1 and set(node) & {'min', 'max', 'sum'}:
        return _keeps_its_value(next(iter(node.values())), digits, schema)
    if isinstance(node, dict) and len(node) == 1 and 'count' in node:
        return True
    if not isinstance(node, str):
        return False
    types = [str(ty).upper() for cols in schema.values() for c, ty in cols.items() if c == _bare(node)]
    return bool(types) and all(t.startswith('INT') for t in types)


def round_outside(ast, schema):
    """IFNULL(ROUND(e, k), 0) = ROUND(IFNULL(e, 0), k), and likewise for COALESCE, IF and CASE, if rounding
    changes no other branch. A column of a derived table can hide one of the schema with the same name; such
    names count as integers only if they are integers in the derived table, too."""
    own = [ast]  # the outermost blocks: their aliases name columns of the result
    for b in own:
        if isinstance(b, dict) and isinstance(b.get('union_all'), list):
            own += b['union_all']
    outer = {id(it) for b in own if isinstance(b, dict) for it in _select_items(b)}
    inner = [it for n in _nodes(ast) for it in _select_items(n) if isinstance(it, dict) and 'name' in it and id(it) not in outer]
    hidden = {str(it['name']).upper() for it in inner if not _keeps_its_value(it.get('value'), 0, schema)}
    schema = {t: {c: ty for c, ty in cols.items() if c.upper() not in hidden} for t, cols in schema.items()}

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        if isinstance(node.get('case'), dict):
            node['case'] = [node['case']]
        op = next((k for k in ('ifnull', 'coalesce', 'if', 'case') if isinstance(node.get(k), list)), None)
        if op is None or len(node) != 1:
            return node
        args = node[op]
        places = [(a, 'then') if op == 'case' and isinstance(a, dict) and 'then' in a else (args, i)
                  for i, a in enumerate(args) if not (op == 'if' and i == 0)]
        values = [box[key] for box, key in places]
        rounds = [v for v in values if isinstance(v, dict) and 'round' in v]
        digits = {rounding_args(v)[1] if type(rounding_args(v)[1]) is int else -1 for v in rounds}
        if len(digits) != 1 or min(digits) < 0 or not all(v in rounds or _keeps_its_value(v, min(digits), schema) for v in values):
            return node
        for box, key in places:
            if box[key] in rounds:
                box[key] = rounding_args(box[key])[0]
        return {'round': [node, min(digits)]}
    return walk(ast)


def rounded_distinct(ast):
    """SELECT DISTINCT with a rounded column: equal rows before rounding are equal after it, but different
    rows can become equal, too."""
    items = ast.get('select_distinct') if isinstance(ast, dict) else None
    return any(isinstance(it, dict) and isinstance(it.get('value'), dict) and rounding_args(it['value']) is not None
               for it in (items if isinstance(items, list) else [items]))


def rounding_inside(ast):
    """Does the query use a rounded value itself? True unless every ROUND is a column of the result that
    nothing else in the query refers to; then the rows can be compared before rounding (for SELECT
    DISTINCT see rounded_distinct)."""
    rounds = sum(rounding_args(n) is not None for n in _nodes(ast))
    free, blocks = 0, [ast]
    while blocks and rounds:
        b = blocks.pop()
        if not isinstance(b, dict):
            continue
        if set(b) == {'union_all'}:
            blocks += b['union_all']
        items = b.get('select', b.get('select_distinct') if b is ast else None)
        items = items if isinstance(items, list) else [items]
        used = [v for k in ('orderby', 'groupby', 'having') for m in _nodes(b.get(k)) for x in m.values()
                for v in (x if isinstance(x, list) else [x])]
        for i, it in enumerate(items, start=1):
            if isinstance(it, dict) and isinstance(it.get('value'), dict) and rounding_args(it['value']) and i not in used \
                    and str(it.get('name')).upper() not in {v.upper() for v in used if isinstance(v, str)}:
                free += 1
    return rounds > free


def limited_cast(ast, dbms):
    """MySQL: a CAST to a DECIMAL that can be too small for the value."""
    return any((rounding_args(n, dbms) or (None,) * 3)[2] is not None for n in _nodes(ast))


_SET_OPERATORS = re.compile(r"'(?:[^']|'')*'|\"[^\"]*\"|`[^`]*`|[()]|\b(UNION|EXCEPT|MINUS|INTERSECT)\b", re.I)


def intersect_after_union(sql):
    """MySQL and PostgreSQL: INTERSECT binds tighter than UNION and EXCEPT. The parser reads A UNION B
    INTERSECT C from left to right, and its tree does not show whether there were parentheses."""
    seen = [False]
    for m in _SET_OPERATORS.finditer(sql):
        token = m.group(0).upper()
        if token == '(':
            seen.append(False)
        elif token == ')':
            seen = seen[:-1] or [False]
        elif token == 'INTERSECT' and seen[-1]:
            return True
        elif m.group(1) and token != 'INTERSECT':
            seen[-1] = True
    return False


def clashing_texts(texts, dbms=None):
    """Two constants that VeriEQL (which upper-cases them) or MySQL's collation takes for one, though they
    are spelled differently; elsewhere they are different, and MySQL prints them as they are spelled."""
    from .textorder import text_key
    seen = {}
    for t in sorted(set(texts)):
        for key in (('upper', t.upper()),) + ((('collation', text_key(t, 'mysql')),) if dbms in (None, 'mysql') else ()):
            if seen.setdefault(key, t) != t:
                return seen[key], t
    return None


def _has_float(node):
    if isinstance(node, float):
        return not node.is_integer()
    if isinstance(node, dict):
        return any(_has_float(v) for v in node.values())
    return isinstance(node, list) and any(_has_float(v) for v in node)


def is_decimal(ty):
    return str(ty).upper().startswith(('FLOAT', 'REAL', 'DOUBLE', 'DECIMAL', 'NUMERIC'))


def numeric_columns(asts, schema):
    """{(table, column)} of the non-integer numeric columns the queries mention."""
    text = set()
    for a in asts:
        for n in _nodes([a]):
            for v in n.values():
                text |= {_bare(x) for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)}
    star = '*' in text or any(set(n) & {'all_columns'} for a in asts for n in _nodes(a))
    return {(t, c) for t, cols in schema.items() for c, ty in cols.items()
            if is_decimal(ty) and (star or c in text)}


def _using_optional_side(node):
    """An outer join with USING (K) whose query names K of the optional side: the DBMS gives
    NULL for a row without a match, VeriEQL the value of the other side."""
    frm = node.get('from')
    if not isinstance(frm, list):
        return False
    seen, optional = [], set()
    for it in frm:
        key = next((k for k in it if k.endswith('join')), None) if isinstance(it, dict) else None
        table = it[key] if key else it
        name = (table.get('name') or table.get('value')) if isinstance(table, dict) else table
        if key and 'using' in it and key.split()[0] in ('left', 'right', 'full'):
            columns = it['using'] if isinstance(it['using'], list) else [it['using']]
            sides = ([name] if key.split()[0] != 'right' else []) + (seen if key.split()[0] != 'left' else [])
            optional |= {f'{t}__{c}' for t in sides for c in columns}
        if isinstance(name, str):
            seen.append(name)
    rest = {k: v for k, v in node.items() if k != 'from'}
    return bool(optional) and any(x in optional for n in _nodes([rest]) for v in n.values()
                                  for x in (v if isinstance(v, list) else [v]) if isinstance(x, str))


def _is_decimal_value(node, schema):
    """Is the value certainly a non-integer type, so that a division by or of it is exact?"""
    if isinstance(node, bool) or node is None:
        return False
    if isinstance(node, float):
        return True
    if isinstance(node, str):
        types = [str(cols[_bare(node)]) for cols in schema.values() if _bare(node) in cols]
        return bool(types) and all(is_decimal(t) for t in types)
    if not isinstance(node, dict):
        return False
    if 'avg' in node:
        return True
    if 'cast' in node:
        return isinstance(node['cast'], list) and isinstance(node['cast'][1], dict) and \
            bool(set(node['cast'][1]) & {'real', 'float', 'double', 'decimal', 'numeric', 'double_precision'})
    if any(k in node for k in ('add', 'sub', 'mul', 'div')):
        args = next(node[k] for k in ('add', 'sub', 'mul', 'div') if k in node)
        return isinstance(args, list) and any(_is_decimal_value(a, schema) for a in args)
    for k in ('sum', 'min', 'max', 'value', 'round', 'neg'):
        if k in node:
            a = node[k]
            return _is_decimal_value(a[0] if isinstance(a, list) else a, schema)
    b = _branches(node)
    return bool(b) and any(_is_decimal_value(x, schema) for x in b)


def _alias_tables(ast):
    """{alias: base tables it stands for somewhere in the query} (None: a derived table)."""
    out = {}
    for n in _nodes(ast):
        if 'from' in n:
            try:
                for a, t in _from_aliases(n['from']).items():
                    out.setdefault(a, set()).add(t)
            except _Bail:
                pass
    return out


def _kinds(node, schema, tables):
    """Types of a column, or of the only column of a subquery; several if its table is unclear."""
    if isinstance(node, str):
        prefix, _, name = node.rpartition('__')
        owners = tables.get(prefix, {None})
        if prefix and None not in owners:
            return set().union(*(_column_types(name, {t: schema.get(str(t).upper(), {})}) for t in owners))
        return _column_types(node, schema)
    items = _items(_select_items(node))
    return _kinds(items[0], schema, tables) if len(items) == 1 and isinstance(items[0], str) and items[0] != '*' else set()


def _text_against_number(node, schema, tables):
    """A text column compared with a number column. The encoding gives texts integer codes, so
    a text may equal a number by accident; a DBMS converts one of the two or raises an error."""
    for op in _COMPARE + ('in', 'nin'):
        args = node.get(op)
        if isinstance(args, list) and len(args) == 2:
            a, b = (_kinds(x, schema, tables) for x in args)
            if a and b and {'TEXT', 'NUMBER'} <= a | b:
                return True
    using = node.get('using')
    for c in using if isinstance(using, list) else [using] if isinstance(using, str) else []:
        if _column_types(_bare(c), schema) == {'TEXT', 'NUMBER'}:
            return True
    return False


def _numeric_aliases(ast, schema):
    """Aliases that hold numbers (a CASE over a number, AVG(X), ...), so that a comparison with a
    string means a conversion in the DBMS."""
    columns = {c for cols in schema.values() for c in cols}
    names, changed = set(), True
    aliases = [(it['name'], it['value']) for n in _nodes(ast) for it in _select_items(n)
               if isinstance(it, dict) and isinstance(it.get('name'), str) and 'value' in it]

    def numeric(v):
        if isinstance(v, str):
            return _bare(v) in names or _column_types(v, schema) == {'NUMBER'}
        if _is_number(v):
            return True
        if not isinstance(v, dict):
            return False
        if set(v) & {'count', 'sum', 'avg', 'add', 'sub', 'mul', 'div', 'mod', 'abs', 'round'}:
            return not _is_date(v, _date_names(ast, schema)) and not any('interval' in m for m in _nodes(v))
        for k in ('min', 'max', 'value', 'distinct'):
            if k in v:
                return numeric(v[k])
        b = _branches(v) or v.get('ifnull') or v.get('coalesce')
        return isinstance(b, list) and any(map(numeric, b)) and not any(map(_text_literal, b))
    while changed:
        new = {a for a, v in aliases if a not in names and a not in columns and numeric(v)}
        names, changed = names | new, bool(new)
    return names


def reject_dialect(ast, schema, dbms=None):
    """Constructs whose value VeriEQL computes differently from the DBMSs; random testing
    (scripts/random_check.py) found pairs that were "equivalent" only because of them."""
    dates = _date_names(ast, schema)
    rounded = {it['name'] for n in _nodes(ast)
               for it in _select_items(n)
               if isinstance(it, dict) and isinstance(it.get('name'), str)
               and any('round' in m for m in _nodes(it.get('value')))}
    rounded -= {c for cols in schema.values() for c in cols}
    numbers = _numeric_aliases(ast, schema)
    tables = _alias_tables(ast)
    for n in _nodes(ast):
        for op in ('add', 'sub'):
            args = n.get(op)
            if isinstance(args, list) and any(_is_date(a, dates) for a in args) and \
                    not any(isinstance(a, dict) and 'interval' in a for a in args):
                return 'arithmetic on a DATE without INTERVAL (dialect-dependent)'
        if _text_against_number(n, schema, tables):
            return 'comparison between a text column and a number column'
        if 'str_to_date' in n and isinstance(n['str_to_date'], list) and any(
                _text_literal(a) and re.search('%[MDW]', a['literal']) for a in n['str_to_date']):
            return 'STR_TO_DATE with a non-numeric format'
        if 'cast' in n and isinstance(n['cast'], list) and len(n['cast']) == 2 and isinstance(n['cast'][1], dict) \
                and set(n['cast'][1]) & {'int', 'integer', 'bigint', 'smallint', 'signed', 'unsigned'} \
                and fractional(n['cast'][0]):
            return 'CAST of a non-integer to an integer'
        for op in _COMPARE + _ARITH:
            args = n.get(op)
            if not isinstance(args, list):
                continue
            if any(_multi_row(a) for a in args):
                return 'scalar subquery that may return several rows'
            if op in _ORDER_OPS and any(isinstance(a, dict) and set(a) & set(_ORDER_OPS) for a in args):
                return 'chained comparison'
            if op in _COMPARE and any(_text_literal(a) for a in args) and \
                    any('NUMBER' in _column_types(a, schema) or (isinstance(a, str) and _bare(a) in numbers) for a in args):
                return 'comparison between a number and a string'
        if isinstance(n.get('div'), list) and dbms in ('postgres', 'sqlite') and \
                not any(_is_decimal_value(a, schema) for a in n['div']):
            return 'division of integers (truncated by PostgreSQL and SQLite)'
        if isinstance(n.get('mod'), list) and any(fractional(a) or _is_decimal_value(a, schema) for a in n['mod']):
            return 'MOD of a non-integer'
        if isinstance(n.get('name'), dict) and any(str(k).upper() == 'SETS' for k in n['name']):
            return 'GROUPING SETS'  # read as GROUP BY all the columns
        if 'intersect_all' in n:
            return 'INTERSECT ALL'
        if any(type(v) is int and abs(v) >= 2 ** 31 + (v < 0) for x in n.values() for v in (x if isinstance(x, list) else [x])):
            return 'integer beyond 32 bits'  # VeriEQL's range of a column
        if dbms == 'sqlite' and isinstance(n.get('cast'), list) and len(n['cast']) == 2 and isinstance(n['cast'][1], dict) \
                and not set(n['cast'][1]) & {'int', 'integer', 'bigint', 'smallint', 'real', 'float', 'double', 'double_precision'}:
            return 'CAST to a type that SQLite does not have'
        if dbms == 'sqlite' and isinstance(n.get('date'), str) and re.match(r'\d', n['date']) and not re.match(r'\d{4}-\d\d-\d\d', n['date']):
            return 'date that is not written as YYYY-MM-DD'  # SQLite compares the texts
        if dbms == 'postgres' and 'orderby' in n and set(n) & {'limit', 'offset', 'fetch'}:
            return 'ORDER BY with LIMIT on PostgreSQL (NULL is its largest value)'
        if set(n) & {'bool_and', 'bool_or'}:
            return 'BOOL_AND or BOOL_OR'
        for k in ('sum', 'avg', 'min', 'max'):
            a = n.get(k)
            if isinstance(a, dict) and ('null' in a or (isinstance(a.get('cast'), list) and a['cast'][0] == {'null': None})):
                return 'aggregate over a constant NULL'
            if k in ('sum', 'avg') and 'TEXT' in _column_types(a, schema):
                return 'SUM or AVG of a text column'
        if 'filter' in n and any(m.get('distinct') for m in _nodes({k: v for k, v in n.items() if k != 'filter'})):
            return 'DISTINCT aggregate with FILTER'
        if 'having' in n and 'groupby' not in n:
            return 'HAVING without GROUP BY'
        for k in ('date',):
            if isinstance(n.get(k), str) and _bare(n[k]) not in dates and _column_types(n[k], schema):
                return 'DATE() of a column that is not a DATE'
        if 'offset' in n and 'orderby' not in n:
            return 'OFFSET without ORDER BY in the same query block'
        if _using_optional_side(n):
            return 'outer join with USING whose column is read from the optional side'
        if set(n) & {'select', 'select_distinct'}:
            if any(_multi_row(it) for it in _items(n.get('select', n.get('select_distinct')))):
                return 'scalar subquery that may return several rows'
        conds = [n[k] for k in ('on', 'where', 'having', 'when', 'not') if k in n]
        conds += [a for k in ('and', 'or') if isinstance(n.get(k), list) for a in n[k]]
        for m in _nodes(conds):
            b = _branches(m) or ()
            if any(_text_literal(x) for x in b) and any('NUMBER' in _column_types(x, schema) for x in b):
                return 'CASE that mixes numbers and strings'
        b = _branches(n) or ()  # the DBMS returns such a value as a string, '0' rather than 0
        if any(map(_text_literal, b)) and any(
                _is_number(x) or isinstance(x, bool) or 'NUMBER' in _column_types(x, schema) for x in b):
            return 'CASE that mixes numbers and strings'
        inexact = conds + [n[k] for k in ('count', 'sum', 'avg', 'min', 'max') if k in n]
        if any('round' in m for m in _nodes(inexact)) or any(
                _bare(v) in rounded for m in _nodes(inexact + [{'value': c} for c in inexact])
                for x in m.values() for v in (x if isinstance(x, list) else [x]) if isinstance(v, str)):
            return 'ROUND inside a condition or an aggregate'
        for c in conds:  # a date is true in MySQL, and a string is cast to a number
            if _is_date(c, dates) or _column_types(c, schema) & {'TEXT', 'DATE'}:
                return 'DATE or text column as a condition'
            if any(isinstance(b, str) or (_is_number(b) and b not in (0, 1)) for b in _branches(c) or ()):
                return 'IF or CASE with column values as a condition'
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
    if _select_key(ast) and columns:
        reason = _shadowing_alias(ast, columns)
        if reason:
            return reason
    if columns:
        reason = _literal_mismatch(ast, schema)
        if reason:
            return reason
    if _select_key(ast) and 'groupby' not in ast and 'offset' in ast and _has_aggregate(_select_items(ast)):
        return 'OFFSET on an aggregate without GROUP BY'
    return next((r for r in (reject_misencoded(v, schema) for v in ast.values()) if r), None)
