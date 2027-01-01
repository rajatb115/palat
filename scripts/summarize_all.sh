#!/bin/bash
# SPDX-License-Identifier: MIT
# Regenerate every summary in results/summaries/ from the result files in results/*.jsonl.gz.
# usage: scripts/summarize_all.sh   (E9 also needs the benchmark files, see README, "Data":
#   VERIEQL_DIR=... for Calcite and LeetCode, BIRD_DIR=... with bird_declared.jsonlines and bird_spotit.jsonlines)
set -e
cd "$(dirname "$0")/.."
PY=${PYTHON:-python}
T=$(mktemp -d)
for f in results/*.jsonl.gz; do gunzip -c "$f" > "$T/$(basename "${f%.gz}")"; done
# RQ6 (E9) and RQ8 (E4) start from the run without the fresh-solver fallback, if there is one
B1=$T; [ -d results/noretry ] && B1=$T/noretry && mkdir -p $B1
for f in results/noretry/*.jsonl.gz; do [ -f "$f" ] || continue; gunzip -c "$f" > "$T/noretry/$(basename "${f%.gz}")"; done
O=results/summaries
mkdir -p $O
s() { echo "$*" >&2; "$@"; }
for b in calcite leetcode leetcode_relax_n3 bird_declared bird_spotit; do
  f=$T/${b}_relax.jsonl; [ $b = leetcode_relax_n3 ] && f=$T/leetcode_relax_n3.jsonl && b=leetcode_n3
  [ -f "$f" ] && s $PY -W ignore scripts/summarize_relax.py "$f" > $O/${b}_relax.txt
done
for b in calcite leetcode bird_declared bird_spotit; do
  s $PY -W ignore scripts/summarize_strengthen.py $T/${b}_strengthen.jsonl > $O/${b}_strengthen.txt
  for k in relax strengthen; do
    s $PY -W ignore scripts/summarize_e2.py $k $T/${b}_e2_$k.jsonl > $O/${b}_e2_$k.txt
  done
  s $PY -W ignore scripts/run_e6.py --summarize $T/${b}_e6.jsonl > $O/${b}_e6.txt
  s $PY -W ignore scripts/run_refine.py --summarize $T/${b}_refine.jsonl $T/${b}_e6.jsonl > $O/${b}_refine.txt
done
s $PY -W ignore scripts/summarize_e5.py $T/leetcode_prover.jsonl $T/leetcode_bounds_sample.jsonl > $O/leetcode_e5.txt
s $PY -W ignore scripts/summarize_e5.py $T/calcite_prover.jsonl $T/calcite_bounds.jsonl > $O/calcite_e5.txt
for c in declared spotit; do
  s $PY -W ignore scripts/summarize_e5.py $T/bird_${c}_prover.jsonl $T/bird_${c}_bounds_sample.jsonl > $O/bird_${c}_e5.txt
done
s $PY -W ignore scripts/realizable.py summarize results > $O/realizable.txt
s $PY -W ignore scripts/summarize_admbound.py results > $O/admbound.txt
s $PY -W ignore scripts/summarize_checks.py results > $O/checks.txt
s $PY -W ignore scripts/vacuous_check.py --summarize results > $O/vacuous.txt
s $PY -W ignore scripts/run_e3.py --summarize $T/e3.jsonl > $O/e3.txt
s $PY -W ignore scripts/run_e4.py --summarize $T/leetcode_e4.jsonl $B1/leetcode_strengthen.jsonl > $O/leetcode_e4.txt
s $PY -W ignore scripts/run_e4.py --summarize $T/bird_declared_e4.jsonl $B1/bird_declared_strengthen.jsonl > $O/bird_declared_e4.txt
s $PY -W ignore scripts/summarize_relax.py $T/tpch_calcite_relax.jsonl > $O/tpch_relax.txt
if [ -n "$VERIEQL_DIR" ] && [ -n "$BIRD_DIR" ]; then
  B=$VERIEQL_DIR/benchmarks
  for x in calcite:$B/calcite/calcite2 leetcode:$B/leetcode/leetcode \
           bird_declared:$BIRD_DIR/bird_declared bird_spotit:$BIRD_DIR/bird_spotit; do
    s $PY -W ignore scripts/summarize_e9.py "${x#*:}.jsonlines" $B1/${x%%:*}_relax.jsonl
  done > $O/e9_all.txt
fi
for f in $T/*_llm.jsonl; do [ -f "$f" ] && s $PY -W ignore scripts/run_llm.py --summarize "$f" > $O/$(basename "${f%.jsonl}").txt; done
sed -i "s#$T/#results/#g" $O/*.txt
rm -rf "${T:?}"
echo "summaries in $O" >&2
