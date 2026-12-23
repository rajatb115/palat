# Reproductions of the defects found in other tools

One folder per defect with `output.txt` (the proof transcript, captured on 2026-10-18; X10 on 2026-12-22, X5 on 2026-12-23) and
the inputs. Every reproduction runs the **unmodified upstream tool** (PALAT's fixes and
guards are not loaded) and then shows what PostgreSQL 17.3, MySQL 8.0.33 or SQLite 3.53.4
actually return. Configuration: `VERIEQL_DIR` (VeriEQL at commit 493cbb8), `SPOTIT_DIR`
(atremante26/VeriEQL at fb1bdaa), `QED_PARSER_JAR` / `QED_PROVER`, `SQLSOLVER_JAR` /
`SQLSOLVER_LIB`, `PG_DSN`, `MYSQL_SOCKET`.

| ID | Tool | Defect | Effect | Folder |
|---|---|---|---|---|
| X1 | QED | an unrelated key makes a non-equivalent pair provable | wrong "proved" | `qed/X1_unrelated_key` |
| X2a | QED | nullable `UNIQUE` treated as a key (`DISTINCT` removed) | wrong "proved" | `qed/X2a_nullable_unique` |
| X2b | QED | `COUNT(col)` counts NULLs | wrong "proved" | `qed/X2b_count_column` |
| X3a | SQLSolver | two-valued logic: NULL-dependent pairs proved EQ | wrong EQ | `sqlsolver/X3a_two_valued_logic` |
| X3b | SQLSolver | `CHECK` ignored (column level), crash (table level) | missed EQ, crash | `sqlsolver/X3b_check_ignored` |
| X4a | VeriEQL | `a <=> b` encoded as its negation | spurious NEQ | `verieql/X4a_null_safe_equal` |
| X4b | VeriEQL | `IS NOT DISTINCT FROM NULL` read as `IS NOT NULL` | wrong EQU | `verieql/X4b_is_not_distinct_from_null` |
| X4c | VeriEQL | row-value `NOT IN` two-valued with NULLs | wrong EQU | `verieql/X4c_row_value_not_in_null` |
| X4d | VeriEQL | `COALESCE` over Booleans ignores the argument | wrong EQU | `verieql/X4d_coalesce_boolean` |
| X4e | VeriEQL | `ORDER BY` alias that is also a column resolved to the column | spurious NEQ | `verieql/X4e_order_by_alias_shadows_column` |
| X5 | SpotIt+'s VeriEQL fork | `[NOT] EXISTS (SELECT 1 ...)` gives spurious counterexamples | spurious NEQ | `spotit_fork/X5_not_exists_constant_select` |
| X6 | VeriEQL | grouped query with `LIMIT` returns the empty-aggregate row | spurious NEQ (also wrong EQU) | `verieql/X6_grouped_limit_empty_aggregate_row` |
| X7 | VeriEQL | `EXCEPT` as `DISTINCT(L EXCEPT ALL R)` | spurious NEQ (both directions) | `verieql/X7_except_distinct` |
| X8 | VeriEQL | ungrouped aggregate applies `ORDER BY`/`LIMIT` to its input | spurious NEQ | `verieql/X8_ungrouped_aggregate_order_limit` |
| X9a | VeriEQL | string order not lexicographic; verdict depends on `PYTHONHASHSEED` | spurious NEQ (both directions) | `verieql/X9a_string_order` |
| X9b | VeriEQL | numeric-looking string literal parsed as a number | wrong EQU | `verieql/X9b_numeric_string_literal` |
| X9c | VeriEQL | datetime literal truncated to its date | wrong EQU | `verieql/X9c_datetime_literal_truncated` |
| X10 | VeriEQL | `ORDER BY COUNT(*)` misorders groups of different sizes | spurious NEQ | `verieql/X10_order_by_aggregate_expression` |
| X11 | VeriEQL | `ORDER BY` alias/position of a computed item orders by another value | spurious NEQ (both directions) | `verieql/X11_order_by_alias_of_expression` |


Some cases fall under a limit the tools state themselves. VeriEQL's paper says that `LIMIT`
is not supported (X6, X8) and that strings and dates can be treated as integers (X9a, X9c);
its syntax does not list `<=>`, `IS NOT DISTINCT FROM` and `COALESCE` (X4a, X4b, X4d).
SQLSolver's README says that it may answer NEQ for equivalent pairs (X3b, column level).
They are included because the tools accept these queries and return a verdict. The VeriEQL
cases also reproduce on its stable release (tag `v1.0`, commit 3b99928).

Not included: VeriEQL's constraint semantics (F2) and exact-size bound (F4), which are
design choices rather than bugs, and the unconfirmed observation about `HAVING` without
`GROUP BY` on an empty table, which no benchmark result exercises.

## Re-running

```
# VeriEQL cases (needs z3 and VeriEQL's requirements; DBMS access via PG_DSN / MYSQL_SOCKET)
python _harness/run_verieql_case.py all          # X9a: PYTHONHASHSEED=1
python _harness/run_spotit_case.py               # X5 (SPOTIT_DIR selects the fork)
qed/repro.sh qed/X1_unrelated_key/*.sql          # QED (QED_PARSER_JAR, QED_PROVER)
sqlsolver/repro.sh sqlsolver/X3a_two_valued_logic # SQLSolver (SQLSOLVER_JAR, SQLSOLVER_LIB)
python _harness/run_qed_sqlsolver_evidence.py    # DBMS results for the QED/SQLSolver pairs
```
