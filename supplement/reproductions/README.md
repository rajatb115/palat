# Reproductions of the defects found in other tools

One folder per defect with `output.txt` (the proof transcript, captured on 2026-10-18; X10 on 2026-12-22, X5 and X12--X19 on 2026-12-23, X20 and X21 on 2026-12-24, X9d, X22, X23 and C1-C6 on 2026-12-26) and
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
| X9d | VeriEQL | two text constants ordered by their hash values, which change from run to run (same cause as X9a) | wrong EQU (both directions) | `verieql/X9d_order_of_text_constants` |
| X10 | VeriEQL | `ORDER BY COUNT(*)` misorders groups of different sizes | spurious NEQ | `verieql/X10_order_by_aggregate_expression` |
| X11 | VeriEQL | `ORDER BY` alias/position of a computed item orders by another value | spurious NEQ (both directions) | `verieql/X11_order_by_alias_of_expression` |
| X12 | VeriEQL | constant select item with an outer join: contradictory formula; with an aggregate: empty inputs excluded | wrong EQU | `verieql/X12_constant_column_outer_join` |
| X13 | VeriEQL | same-named columns on both sides of a join share one symbol | wrong EQU | `verieql/X13_same_name_join_columns` |
| X14 | VeriEQL | computed columns cannot hold a non-integer value (`AVG`, `/`) | wrong EQU | `verieql/X14_non_integer_column` |
| X15 | VeriEQL | `x IS NOT TRUE` inverted for a number | wrong EQU | `verieql/X15_is_not_true_number` |
| X16 | VeriEQL | scalar subquery without a row excludes the instance instead of being NULL | wrong EQU | `verieql/X16_scalar_subquery_without_a_row` |
| X17 | VeriEQL | dates before 1970-01-01 excluded without a message (a limit of the value domain) | wrong EQU | `verieql/X17_dates_before_1970` |
| X18 | VeriEQL | `GROUP BY` the alias of an expression groups by an unconstrained value | spurious NEQ | `verieql/X18_group_by_alias_of_expression` |
| X19 | VeriEQL | `MOD` of a negative number is positive; `MOD(x, 0)` is not NULL | wrong EQU | `verieql/X19_mod_of_negative` |
| X20 | VeriEQL | a constant select item hides the column of the same name inside `HAVING` | wrong EQU | `verieql/X20_constant_hides_column_in_having` |
| X21 | VeriEQL | `GROUP BY` a `CASE` or `IFNULL` reads a constant branch as a column position | spurious NEQ | `verieql/X21_group_by_case_constant` |
| X22 | VeriEQL | `SELECT DISTINCT ... LIMIT k` takes k rows before it removes duplicates | wrong EQU | `verieql/X22_distinct_limit_order` |
| X23 | VeriEQL | `LIMIT offset, count` skips the offset twice | wrong EQU | `verieql/X23_limit_offset_count` |
| C1 | VeriEQL (corner case) | `NULLIF(a, b)` can be NULL although `b` is NULL | spurious NEQ | `verieql/C1_nullif_null_argument` |
| C2 | VeriEQL (corner case) | `INTERSECT` does not bind tighter than `UNION` | wrong EQU | `verieql/C2_intersect_precedence` |
| C3 | VeriEQL (corner case) | text constants that differ only in letter case are one value | wrong EQU | `verieql/C3_letter_case_of_text_constants` |
| C4 | VeriEQL (corner case) | text constants that the collation treats as equal are different values | wrong EQU | `verieql/C4_accents_of_text_constants` |
| C5 | VeriEQL (corner case) | `ROUND` below another operation is ignored | wrong EQU | `verieql/C5_round_inside_query` |
| C6 | VeriEQL (corner case) | `CAST(x AS DECIMAL(p, s))` ignores the limit that `p` sets | wrong EQU | `verieql/C6_cast_to_small_decimal` |


Some cases fall under a limit the tools state themselves. VeriEQL's paper says that `LIMIT`
is not supported (X6, X8, X22, X23) and that strings and dates can be treated as integers (X9a, X9c, X9d);
its syntax does not list `<=>`, `IS NOT DISTINCT FROM`, `COALESCE`, `IS NOT TRUE` and scalar
subqueries (X4a, X4b, X4d, X15, X16). It has only integers and Booleans (X14, X17), but does not say
that dates start in 1970. X12, X13, X18, X19, X20 and X21 use only constructs that it lists.
SQLSolver's README says that it may answer NEQ for equivalent pairs (X3b, column level).
All these cases are included because the tools accept the queries and return a verdict. The VeriEQL
cases also reproduce on its stable release (tag `v1.0`, commit 3b99928).
VeriEQL's development branch is work in progress and is not evaluated here; it has fixes for X6 and X11.

The paper counts 23 encoding defects in VeriEQL and SpotIt+'s fork: X4a to X23 without X17 (a limit of the
value domain), with X9a-X9d counted as one. C1-C6 come from hand-written corner cases
(`scripts/edge_cases.py`) and are not among the 23.

Not included: how VeriEQL's constraints treat NULL and its bound of exactly N rows per table (Section 5 of the
paper), which are conventions rather than bugs, and the unconfirmed observation about `HAVING` without
`GROUP BY` on an empty table, which no benchmark result exercises.

## Re-running

```
# VeriEQL cases (needs z3 and VeriEQL's requirements; DBMS access via
# FLIP_PG_DSN / FLIP_MYSQL_SOCKET, or PG_DSN / MYSQL_SOCKET)
python _harness/run_verieql_case.py all          # X9a, X9d: PYTHONHASHSEED=1
python _harness/run_spotit_case.py               # X5 (SPOTIT_DIR selects the fork)
qed/repro.sh qed/X1_unrelated_key/*.sql          # QED (QED_PARSER_JAR, QED_PROVER)
sqlsolver/repro.sh sqlsolver/X3a_two_valued_logic # SQLSolver (SQLSOLVER_JAR, SQLSOLVER_LIB)
python _harness/run_qed_sqlsolver_evidence.py    # DBMS results for the QED/SQLSolver pairs
```
