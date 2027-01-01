# PALAT: What If the Constraints Were Different? Counterfactual Reasoning about Integrity Constraints for SQL Equivalence (VLDB 2027 submission)

PALAT (the Python package is `flipsql/`) decides, for two SQL queries over a schema with integrity constraints, which
constraints make them equivalent:

* **relaxation** — for a pair equivalent under its declared constraints Σ: all minimal sets
  of constraints whose removal breaks the equivalence, each with a *witness* database;
* **strengthening** — for a non-equivalent pair: minimum-weight sets of constraints, from a
  candidate pool, whose addition makes it equivalent, excluding degenerate (result-emptying)
  answers.

Constraints have SQL semantics (`NOT NULL`, `UNIQUE` with SQL's NULLs, `PRIMARY KEY`,
foreign keys with `MATCH SIMPLE`, `CHECK` passing on UNKNOWN). Equivalence is checked by a
bounded SMT encoding (relations of at most N rows, query encoding from
[VeriEQL](https://github.com/VeriEQL/VeriEQL)), and every witness is executed on a real DBMS
(PostgreSQL, MySQL or SQLite) before it is reported.

This repository contains the code, the inputs we built, the result files of all experiments
in the paper, and the supplemental material (`supplement/`, with `supplement/supplement.pdf`).

## Layout

| Path | Contents |
|---|---|
| `flipsql/` | the tool: constraint atoms (`atoms.py`), their encoding (`encoding.py`), the bounded checker with one selector literal per constraint (`checker.py`), relaxation (`relax.py`), strengthening (`strengthen.py`: Algorithm 2, the enumeration of all minimal strengthenings (Algorithm 3 of the supplement), the counterexample-driven pool, the strength-aware `refine`), cost versus strength (`strength.py`), candidate pools (`candidates.py`), baselines (`baselines.py`), DBMS validation (`validate.py`), corrections to VeriEQL's encoding (`_patches.py`, `rewrite.py`, `textorder.py`), QED translation (`prover.py`), LLM proposals (`llm.py`), multi-process runner (`runner.py`) |
| `scripts/` | experiment drivers (`run_*.py`), summaries (`summarize_*.py`, `summarize_all.sh`), sharded runs (`shards.py`), targeted re-runs after encoding fixes (`revalidate_relax.py`, `targeted.py`, `merge_*.py`), BIRD construction (`build_bird.py`), further checks of the encoding and the answers (`*_check.py`). Each script explains its usage in its first lines |
| `tests/` | 377 tests (worked examples, realizable flips, encoding fixes, algorithms, runner, LLM parsing, fresh-solver fallback) |
| `tools/` | `qed.sh` (QED wrapper), `tpch/` (Calcite rule harness for the TPC-H pilot) |
| `probes/` | probes of VeriEQL's constraint semantics |
| `data/tpch/` | TPC-H queries (from DuckDB) and the 261 Calcite rule-fired pairs |
| `results/` | final result files (`*.jsonl.gz`, one JSON record per pair), `summaries/`, `admbound/` (reruns at larger admissibility bounds), and `checks/` (the checks of the final version, RQ5, and the vacuous answers of RQ1, with the rerun that excludes them) |
| `supplement/` | supplemental material: full proofs, detailed results, experiment settings |

## Setup

Python 3.11 with the packages in `requirements.txt`, plus VeriEQL:

```
git clone https://github.com/VeriEQL/VeriEQL ../external/verieql
git -C ../external/verieql checkout 493cbb8
pip install -r ../external/verieql/requirements.txt
pip install -r requirements.txt
# VeriEQL's patched z3 bindings add a ctx= argument to And/Or; they match z3-solver 4.12.1.0 exactly
cp ../external/verieql/z3py_libs/*.py $(python -c 'import z3, os; print(os.path.dirname(z3.__file__))')/
export VERIEQL_DIR=$PWD/../external/verieql
python -m pytest -q tests          # tests that need PostgreSQL, MySQL or QED are skipped if it is not configured
```

PALAT imports VeriEQL from `VERIEQL_DIR` and applies its corrections at import time
(`flipsql/_patches.py`); VeriEQL's own files are not modified.

## Example

The last example of the paper's introduction: customers who have never placed an order. Save it as `example.py` in
the root of this repository and run it with `python example.py` (no DBMS needed).

```python
from flipsql import FlipChecker, atoms as A
from flipsql.candidates import template_pool
from flipsql.relax import enumerate_minimal_relaxations
from flipsql.strengthen import strengthen

schema = {'CUSTOMERS': {'ID': 'INT', 'NAME': 'VARCHAR'}, 'ORDERS': {'ID': 'INT', 'CUSTOMERID': 'INT'}}
q1 = 'SELECT NAME FROM CUSTOMERS WHERE ID NOT IN (SELECT CUSTOMERID FROM ORDERS)'
q2 = '''SELECT NAME FROM CUSTOMERS C
        WHERE NOT EXISTS (SELECT 1 FROM ORDERS O WHERE O.CUSTOMERID = C.ID)'''
# PRIMARY KEY CUSTOMERS(ID) and the foreign key ORDERS.CUSTOMERID -> CUSTOMERS.ID
sigma = [A.Unique('CUSTOMERS', ('ID',)), A.NotNull('CUSTOMERS', 'ID'),
         A.Inclusion('ORDERS', ('CUSTOMERID',), 'CUSTOMERS', ('ID',))]

# strengthening: which constraint makes the two queries equivalent?
answer = strengthen(schema, q1, q2, sigma, template_pool(schema, q1, q2, sigma), n_max=2, M=2)
print(answer.summary())

# relaxation: with this constraint, which ones does the equivalence depend on?
sigma = sigma + answer.delta
for removed, witness in enumerate_minimal_relaxations(FlipChecker(schema, q1, q2, sigma, bound=2), sigma):
    print('remove', ', '.join(map(str, removed)), '| witness:', witness.pretty())
```

The first line of the output is `Bounded at N=2: add {NN(ORDERS.CUSTOMERID)} ...`: the two queries agree once
`Orders.CustomerId` is `NOT NULL`. `scripts/run_worked_examples.py` runs the worked examples of the supplement
(it needs PostgreSQL).

## Databases and external tools

**DBMS for witness validation.** PostgreSQL 17 (`FLIP_PG_DSN`, a libpq connection string),
MySQL 8.0 (`FLIP_MYSQL_SOCKET`, user `root`, default collation `utf8mb4_0900_ai_ci`), SQLite
(built in). Each experiment uses the dialect of its benchmark: PostgreSQL for Calcite and
TPC-H, MySQL for LeetCode, SQLite for BIRD.

**External tools** (only for the experiments that use them):

| Tool | Used for | Version | Configuration |
|---|---|---|---|
| QED parser and prover | unbounded confirmation (RQ3) | qed-solver/parser 684daf2, qed-solver/prover 9e9c262, cvc5 1.2.1, Java 21 | `FLIP_EXTERNAL` (directory with `qed-parser/`, `qed-prover/`, `bin/cvc5-*`), optional `FLIP_QED_ENV` |
| Calcite 1.35 | TPC-H pilot | any jar with Calcite 1.35 and its dependencies (we used QED's parser jar) | `tools/tpch/TpchRewrite.java` |
| vLLM + Qwen3.5-35B-A3B | LLM baselines and pool (RQ2, RQ8) | vLLM 0.25.1, model snapshot `59d61f3c` | an OpenAI-compatible endpoint (`--url`, `--model`) |

## Data

| Benchmark | Source | Pairs |
|---|---|---|
| Calcite | VeriEQL's `benchmarks/calcite/calcite2.jsonlines` | 397 |
| LeetCode | VeriEQL's `benchmarks/leetcode/leetcode.jsonlines`, VeriEQL labels from its `experiments/2025_10_31/leetcode.out` | 23,994 |
| BIRD | text-to-SQL predictions and declared keys from [SpotIt](https://github.com/atremante26/VeriEQL) (commit `fb1bdaa`), mined constraints from [SpotIt+](https://github.com/ai-ar-research/SpotIt-plus) (commit `abee2ba`); clone them to `../external/spotit-verieql` and `../external/spotit-plus` and run `scripts/build_bird.py OUTDIR` | 11,606 per constraint set |
| TPC-H pilot | `data/tpch/tpch_calcite.jsonlines` (this repository) | 261 |

The benchmark files are not redistributed here; the scripts read them from the paths above
(arguments `BENCH`).

## Reproducing the results

The drivers run one forked process per pair with a wall-clock limit. Most of them accept
`--workers`, `--timeout`, `--only 1,2,3 | --only @LINES.txt`, `--shard K/N` and `--resume` (see `--help`).
`scripts/shards.py run N OUT -- <command with {out}>` runs N shards in parallel and merges
them. Settings used in the paper: bound N = 2 (relaxation also N = 1 and 3), admissibility
bound M = 2, 600 s per pair (1,200 s at N = 3), 300 s per method in RQ2. All experiments except the
synthetic families of RQ2 use the fresh-solver fallback: a query still running after 10 s is asked again on a fresh
solver for up to 10 s, then on another one for the rest of the limit (`--fresh-retry 10`, or the environment variable
`FLIP_FRESH_RETRY=10` for the scripts without this option).

Some file names contain the number of an experiment: `e2` (baselines, RQ2), `e3` (synthetic families, RQ2), `e4` (candidate
pools, RQ8), `e5` (QED and larger bounds, RQ3), `e6` (cost versus strength, RQ7) and `e9` (dropped constraints, RQ6).

The commands below read uncompressed files (`gunzip -k results/*.gz` keeps the originals) unless they take the whole
`results/` directory.

| Paper | Command (LeetCode shown; other benchmarks analogous) | Result file |
|---|---|---|
| RQ1 relaxation (Table 5) | `python scripts/run_relax_benchmark.py BENCH out.jsonl --bounds 1 2 --dbms mysql --verieql-out leetcode.out --fresh-retry 10` | `results/leetcode_relax.jsonl.gz`, `leetcode_relax_n3.jsonl.gz` |
| RQ1 strengthening | `python scripts/run_strengthen_benchmark.py BENCH out.jsonl --from-relax RELAX --bound 2 --adm-bound 2 --fresh-retry 10 --dbms mysql` (every loop witness is run on the DBMS; `--dbms none` skips this) | `results/*_strengthen.jsonl.gz` |
| RQ1 realizable flips (supplement) | `python scripts/realizable.py strengthen BENCH RELAX STRENGTHEN out.jsonl --dbms mysql`; `python scripts/realizable.py check BENCH RELAX`; `python scripts/realizable.py summarize results` | `results/*_realizable.jsonl.gz`, `results/summaries/realizable.txt` |
| RQ2 algorithms vs baselines | `python scripts/run_baselines.py {relax,strengthen} BENCH RELAX out.jsonl --fresh-retry 10` | `results/*_e2_*.jsonl.gz` |
| RQ2 scalability and ablations | `python scripts/run_e3.py out.jsonl` | `results/e3.jsonl.gz` |
| Figure 1 (RQ2) | `python scripts/make_figures.py results/ OUT_DIR` | `scaling.pdf` |
| RQ3 unbounded confirmation | `python scripts/run_prover.py BENCH RELAX out.jsonl --strengthen STRENGTHEN` (`--keys` passes keys to QED, which is unsound) | `results/*_prover.jsonl.gz`, `results/leetcode_prover_keys.jsonl.gz` (with keys) |
| RQ3 bound sensitivity | `python scripts/recheck_bounds.py BENCH RELAX out.jsonl --strengthen STRENGTHEN --only @results/leetcode_sample300.txt --dbms mysql` | `results/*_bounds*.jsonl.gz` |
| RQ4 re-labeling | `python scripts/explain_relabels.py BENCH RELAX 2 WORKERS out.jsonl` | `results/leetcode_relabels_n2.jsonl.gz`, `_n3` |
| RQ5 random databases | `python scripts/random_check.py BENCH RELAX out.jsonl --strengthen STRENGTHEN --dbms mysql --small 400 --large 200 --seed 7` | `results/checks/random_*.jsonl.gz` |
| RQ5 rows of the formula against the DBMS | `python scripts/output_check.py BENCH all out.jsonl --dbms mysql --count 30 --seed 7` | `results/checks/rows_*.jsonl.gz` |
| RQ5 renamed tables and columns | `python scripts/rename_check.py BENCH all out.jsonl --dbms mysql --sample 2500` (Calcite: all 397 pairs; BIRD: 1,500) | `results/checks/renamed_*.jsonl.gz` |
| Constraints judged by the formula, Python and the DBMS (supplement) | `python scripts/constraint_check.py BENCH out.jsonl --dbms mysql --count 5 --sample 1500` | `results/checks/constraints_*.jsonl.gz` |
| Vacuous answers for aggregates (RQ1 and supplement) | `python scripts/vacuous_check.py BENCH STRENGTHEN out.jsonl --bound 2` (and 3); `python scripts/vacuous_check.py --summarize results` | `results/checks/vacuous_*.jsonl.gz`, `results/summaries/vacuous.txt` |
| Strengthening with a stricter admissibility test (RQ1 and supplement) | `FLIP_STRICT_ADM=1 python scripts/run_strengthen_benchmark.py BENCH out.jsonl --from-relax RELAX --bound 2 --adm-bound 2 --fresh-retry 10 --dbms mysql --only @LINES` on the non-equivalent pairs of two aggregates without `GROUP BY` (field `line` of the result file) | `results/checks/strict_*.jsonl.gz` (only these pairs), `results/summaries/vacuous.txt` |
| RQ5 defects and corrections | `python scripts/audit_defects.py` (original VeriEQL and ours), `scripts/check_every_fix.py`, `scripts/edge_cases.py`, `scripts/collation_check.py`; reproductions in `supplement/reproductions/` | — |
| RQ6 constraints and rewrites | `python scripts/summarize_e9.py BENCH RELAX`; TPC-H: `tools/tpch/` then `run_relax_benchmark.py data/tpch/tpch_calcite.jsonlines ... --dbms postgres` | `results/tpch_calcite_relax.jsonl.gz` |
| RQ7 cost versus strength, repair | `python scripts/run_e6.py BENCH STRENGTHEN out.jsonl`; `python scripts/run_refine.py BENCH STRENGTHEN out.jsonl` | `results/*_e6.jsonl.gz`, `*_refine.jsonl.gz` |
| RQ8 candidate pools | `python scripts/run_e4.py BENCH RELAX out.jsonl --sample 600 --seed 0` (595 LeetCode and 579 BIRD pairs remain after the last corrections of the encoding) | `results/*_e4.jsonl.gz` |
| Admissibility bound (supplement) | `python scripts/kstar_stats.py BENCH STRENGTHEN`; `python scripts/pool_check.py BENCH out.jsonl --only @LINES`; `run_strengthen_benchmark.py ... --adm-bound 3` (and 4) on the pairs without an admissible answer; `python scripts/summarize_admbound.py` | `results/admbound/*.jsonl.gz` |
| Paper numbers | `python scripts/paper_numbers.py results results/leetcode_relax_n3.jsonl.gz` (RQ1, RQ2); `python scripts/result_tables.py RESULTS_DIR PAPER_DIR` (the paper's result tables; needs the paper's sources) | — |
| RQ2/RQ8 LLM baselines | `python scripts/run_llm.py BENCH STRENGTHEN out.jsonl --url URL --model NAME --only @results/llm_lines_leetcode.txt` | `results/*_llm.jsonl.gz` |

`scripts/summarize_all.sh` regenerates `results/summaries/` from the result files
(`VERIEQL_DIR=... BIRD_DIR=...` adds the E9 summary).

`python scripts/summarize_checks.py` prints the RQ5 numbers from `results/checks/`. Two details:

* 13 of the 22,714 equivalent pairs are Calcite queries without a table, so there is no random database for them. Both
  queries of each pair return the same rows on PostgreSQL.
* Of the 4,380 pairs whose answer does not change after renaming, 1,475 are pairs that PALAT reports as unsupported, with
  the old names and with the new ones.

The scripts in the row "RQ5 defects and corrections" have no stored output. They print their results when they are run again.

## Result records

One JSON object per pair (and bound). Common fields: `line` (0-based line in the benchmark
file), `bound`, `status` (`eq_without_constraints`, `relaxed`, `neq_under_sigma`; `strengthened`,
`pool_insufficient`, `no_admissible_answer`, `witness_refuted`; `unsupported_query`, `unsupported_constraint`,
`nondeterministic`, `timeout`), `sigma` (the
declared constraints as atoms), `witness` (a database, `{table: [row, ...]}`), `validation`
(`confirmed`, `inconclusive`, `nondeterministic`, `invalid_after_relaxation` — the DBMS outcome), and for relaxed
pairs `mcs` (every minimal relaxation with its witness and validation). Atoms print as
`NN(T.C)`, `UQ(T.C,...)` (SQL UNIQUE), `UQ=(T.C,...)` (UNIQUE NULLS NOT DISTINCT),
`IND(R.A <= S.B)` (foreign key) and `CHK(T: predicate)`.

## Defects found in other tools

Testing the encoding (RQ5) exposed 23 defects in the query encodings of VeriEQL and SpotIt+'s fork of it, and
defects in the provers QED and SQLSolver. PALAT corrects the encoding or reports the query as unsupported
(`flipsql/_patches.py`, `flipsql/rewrite.py`), guards the translation to QED (`flipsql/prover.py`), and does not use
SQLSolver. Part V of the supplement lists all defects, with reproductions in `supplement/reproductions/`.

## License

The code written for this project is under the **MIT License** (`LICENSE`). Some parts are under
other licenses because they derive from other projects: `flipsql/_patches.py` (adapted from
VeriEQL) and the result files derived from the LeetCode, Calcite and BIRD benchmarks are under
**CC BY-NC-SA 4.0**, the TPC-H queries keep DuckDB's MIT notice, and the supplement's text is under
**CC BY 4.0**. `LICENSING.md` lists every part with its license and attribution; the license texts
are in `LICENSES/`. Running PALAT requires VeriEQL, which is under CC BY-NC-SA 4.0.
