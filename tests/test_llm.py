# SPDX-License-Identifier: MIT
from flipsql import atoms as A
from flipsql import llm

S = {'T': {'X': 'INT', 'Y': 'VARCHAR', 'D': 'DATE'}, 'U': {'ID': 'INT'}}


def test_parse_answer():
    ans = '''<think>reasoning</think>```json
{"constraints": [{"type": "not_null", "table": "t", "column": "x"},
 {"type": "primary_key", "table": "U", "columns": ["ID"]},
 {"type": "foreign_key", "table": "T", "columns": ["X"], "ref_table": "U", "ref_columns": ["ID"]},
 {"type": "check", "table": "T", "condition": "X > 5 AND Y IN ('a', 'b')"},
 {"type": "check", "table": "T", "condition": "Y IS NOT NULL"},
 {"type": "check", "table": "T", "condition": "Z > 1"},
 {"type": "unique", "table": "V", "columns": ["A"]}]}
```'''
    atoms, problems = llm.parse(ans, S)
    assert atoms == [A.NotNull('T', 'X'), A.Unique('U', ('ID',)), A.NotNull('U', 'ID'),
                     A.Inclusion('T', ('X',), 'U', ('ID',)),
                     A.Check('T', A.BoolOp('and', (A.Cmp('gt', A.Col('X'), A.Const(5)),
                                                   A.InList(A.Col('Y'), ('a', 'b'))))),
                     A.NotNull('T', 'Y')]
    assert [r for _, r in problems] == ['unknown column Z', 'unknown table V']


def test_no_json():
    import pytest
    with pytest.raises(llm.Bad):
        llm.parse('I cannot answer.', S)


def test_check_constants_take_the_column_type():
    ans = '''{"constraints": [{"type": "check", "table": "T", "condition": "D >= '2020-01-01'"},
 {"type": "check", "table": "T", "condition": "X > '5'"},
 {"type": "check", "table": "T", "condition": "X > 'abc'"},
 {"type": "check", "table": "T", "condition": "Y IN ('a', 'b')"}]}'''
    atoms, problems = llm.parse(ans, S)
    assert [str(a) for a in atoms] == ['CHK(T: D >= 18263)', 'CHK(T: X > 5)', "CHK(T: Y IN ('a', 'b'))"]
    assert [r for _, r in problems] == ["type mismatch: 'abc' for a numeric column"]


def test_text_constants_are_spelled_as_in_the_queries():
    ans = '''{"constraints": [{"type": "check", "table": "T", "condition": "Y IN ('North America', 'asia')"},
 {"type": "check", "table": "T", "condition": "Y <> 'Řím'"},
 {"type": "check", "table": "T", "condition": "D > '0000-01-01'"},
 {"type": "check", "table": "T", "condition": true}]}'''
    lits = llm.query_literals("SELECT * FROM T WHERE Y = 'Asia'", "SELECT * FROM T")
    atoms, problems = llm.parse(ans, S, lits)
    assert [str(a) for a in atoms] == ["CHK(T: Y IN ('NORTH AMERICA', 'Asia'))"]
    assert [r for _, r in problems][:2] == ["unsupported characters in 'Řím'", "invalid date '0000-01-01'"]
    assert len(problems) == 3
