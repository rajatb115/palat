#!/bin/bash
# SPDX-License-Identifier: MIT
# Run QED (parser + prover) on .sql files: each file has CREATE TABLE statements and two queries.
# usage: tools/qed.sh FILE.sql...   (prints the prover's last line per file)
# FLIP_EXTERNAL: directory with qed-parser/, qed-prover/ and bin/cvc5-*/ (default ../external);
# FLIP_QED_ENV: optional prefix with Java 21, z3 and their libraries.
HERE=$(cd "$(dirname "$0")/.." && pwd)
EXT=${FLIP_EXTERNAL:-$HERE/../external}
if [ -n "$FLIP_QED_ENV" ]; then
  export PATH=$FLIP_QED_ENV/bin:$PATH LD_LIBRARY_PATH=$FLIP_QED_ENV/lib:$LD_LIBRARY_PATH
fi
export PATH=$EXT/bin/cvc5-Linux-x86_64-static/bin:$PATH
java --enable-preview -jar "$EXT/qed-parser/target/qed-parser-1.0-SNAPSHOT-jar-with-dependencies.jar" "$@" >/dev/null 2>&1
for f in "$@"; do
  j="${f%.sql}.json"
  if [ -f "$j" ]; then "$EXT/qed-prover/target/release/qed-prover" "$j" 2>&1 | tail -1; else echo "$f: parse-error"; fi
done
