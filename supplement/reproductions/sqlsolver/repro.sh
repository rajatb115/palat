#!/bin/bash
# SPDX-License-Identifier: MIT
# Run upstream SQLSolver (SJTU-IPADS/SQLSolver dcc2a91, sqlsolver-v1.1.0.jar, JDK 17) on a
# case folder holding sql1.sql, sql2.sql (one query per line, paired by line) and schema*.sql.
EXT=${EXT:-${FLIP_EXTERNAL:-$(cd "$(dirname "$0")/../../../.." && pwd)/../external}}
JAVA=${JAVA:-java}   # JDK 17
JAR=${SQLSOLVER_JAR:-$EXT/sqlsolver/build/libs/sqlsolver-v1.1.0.jar}
LIB=${SQLSOLVER_LIB:-$EXT/sqlsolver/lib}   # libz3java.so, libz3.so
cd "$1" || exit 1
for s in schema*.sql; do
  echo "-- schema $s:"; cat "$s"
  LD_LIBRARY_PATH=$LIB $JAVA -Djava.library.path=$LIB -jar "$JAR" -sql1=sql1.sql -sql2=sql2.sql -schema="$s" -print 2>&1 \
    | grep -v -i slf4j | grep -E '^[0-9]+ (EQ|NEQ|UNKNOWN)|^\[|Exception' | head -5
done
