# SPDX-License-Identifier: MIT
"""The rows that reach an aggregate without GROUP BY (stricter result-admissibility; supplement, Part IV, "Vacuous answers for aggregates")."""
import re

AGGREGATE = re.compile(r'\b(COUNT|SUM|AVG|MIN|MAX|TOTAL|GROUP_CONCAT)\s*\(', re.I)
KEYWORD = re.compile(r'(GROUP\s+BY|ORDER\s+BY|HAVING|LIMIT|UNION|INTERSECT|EXCEPT|SELECT|FROM)\b', re.I)


def keywords(sql):
    """(keyword, start, end) for the keywords outside parentheses, strings and quoted names."""
    found, depth, i = [], 0, 0
    while i < len(sql):
        ch = sql[i]
        if ch in '\'"`':
            j = sql.find(ch, i + 1)
            i = len(sql) if j < 0 else j + 1
        elif ch.isalpha() or ch == '_':
            m = KEYWORD.match(sql, i)
            if m and depth == 0:
                found.append((' '.join(m.group(1).upper().split()), i, m.end()))
            i = re.compile(r'\w+').match(sql, i).end() if not (m and depth == 0) else m.end()
        else:
            depth += (ch == '(') - (ch == ')')
            i += 1
    return found


def without_subqueries(text):
    while True:
        m = re.search(r'\(\s*SELECT\b', text, re.I)
        if not m:
            return text
        depth, j = 0, m.start()
        while j < len(text):
            depth += (text[j] == '(') - (text[j] == ')')
            j += 1
            if depth == 0:
                break
        text = text[:m.start()] + ' 0 ' + text[j:]


def input_query(sql):
    """The rows that the aggregate of ``sql`` reads, as a query; None if sql is no aggregate without GROUP BY."""
    sql = sql.strip().rstrip(';')
    found = keywords(sql)
    names = [k for k, _, _ in found]
    if names.count('SELECT') != 1 or {'GROUP BY', 'HAVING', 'UNION', 'INTERSECT', 'EXCEPT'} & set(names):
        return None
    select = found[names.index('SELECT')]
    froms = [k for k in found if k[0] == 'FROM' and k[1] > select[1]]
    if not froms:
        return None
    columns = without_subqueries(sql[select[2]:froms[0][1]])
    if re.search(r'\bOVER\s*\(', columns, re.I) or not AGGREGATE.search(columns):
        return None
    end = min([k[1] for k in found if k[0] in ('ORDER BY', 'LIMIT') and k[1] > froms[0][1]] or [len(sql)])
    return sql[:select[2]] + ' 1 AS C ' + sql[froms[0][1]:end]
