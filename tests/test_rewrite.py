# SPDX-License-Identifier: MIT


def test_order_by_expressions_x11():
    from flipsql import FlipChecker
    from flipsql.rewrite import order_by_expressions
    import mo_sql_parsing
    S = {'P': {'X': 'INT', 'Y': 'INT'}}
    ast = mo_sql_parsing.parse('SELECT ABS(X) AS S, Y FROM P ORDER BY S, 2')
    new, n = order_by_expressions(ast)
    assert n == 1 and new['orderby'][0]['value'] == {'abs': 'X'} and new['orderby'][1]['value'] == 2
    # untouched: DISTINCT, GROUP BY, aggregates, plain columns
    assert order_by_expressions(mo_sql_parsing.parse('SELECT DISTINCT ABS(X) AS S FROM P ORDER BY S LIMIT 1'))[1] == 1
    for q in ('SELECT DISTINCT ABS(X) AS S FROM P ORDER BY S', 'SELECT X + 1 AS S FROM P GROUP BY X ORDER BY S',
              'SELECT X AS S FROM P ORDER BY S'):
        assert order_by_expressions(mo_sql_parsing.parse(q))[1] == 0
    # bug X11: ordering by the alias of a computed item was encoded as ordering by another value
    q1, q2 = 'SELECT ABS(X) AS S FROM P ORDER BY S', 'SELECT ABS(X) AS S FROM P ORDER BY ABS(X)'
    assert FlipChecker(S, q1, q2, [], bound=3).separating([]) is None
