#!/bin/bash
# SPDX-License-Identifier: MIT
# Launch relaxation runs in the background.
# usage: scripts/launch_relax.sh NAME BENCH VERIEQL_OUT WORKERS [extra args...]
set -e
cd "$(dirname "$0")/.."
NAME=$1; BENCH=$2; VOUT=$3; WORKERS=$4; shift 4
nohup ${PYTHON:-python} -W ignore scripts/run_relax_benchmark.py \
  "$BENCH" "results/${NAME}_relax.jsonl" --bounds 1 2 3 --workers "$WORKERS" --timeout 600 \
  --verieql-out "$VOUT" "$@" > "results/${NAME}_relax.log" 2>&1 &
echo "$NAME started, pid $!"
