#!/bin/bash
# SPDX-License-Identifier: MIT
# Run upstream QED (qed-solver/parser 684daf2 + qed-solver/prover 9e9c262) on each pair file.
# Each .sql file has CREATE TABLE statements, then the two queries. Set QED_PARSER_JAR and
# QED_PROVER to your builds (default: ../external next to the repository).
EXT=${EXT:-${FLIP_EXTERNAL:-$(cd "$(dirname "$0")/../../../.." && pwd)/../external}}
JAVA=${JAVA:-java}   # Java 21
PARSER=${QED_PARSER_JAR:-$EXT/qed-parser/target/qed-parser-1.0-SNAPSHOT-jar-with-dependencies.jar}
PROVER=${QED_PROVER:-$EXT/qed-prover/target/release/qed-prover}
export PATH=$EXT/bin/cvc5-Linux-x86_64-static/bin:$PATH   # cvc5; z3 must be on PATH
work=$(mktemp -d)
for f in "$@"; do
  cp "$f" "$work/$(basename "$f")"
  (cd "$work" && $JAVA --enable-preview -jar "$PARSER" "$(basename "$f")" >/dev/null 2>&1)
  j="$work/$(basename "${f%.sql}").json"
  if [ -f "$j" ]; then echo "$f: $($PROVER "$j" 2>&1 | tail -1)"; else echo "$f: parse error"; fi
done
rm -rf "${work:?}"
