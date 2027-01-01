# SPDX-License-Identifier: MIT
"""Unbounded confirmation of equivalence answers with QED (experiment E5).

QED (Wang et al., VLDB 2024) proves equivalence for all database sizes; it never proves
non-equivalence. Probing it on pairs with known answers (supplement, Part V: X2a, X2b) shows
two places where its semantics differ from SQL, so the translation is guarded:

  * UNIQUE is treated as a key even on nullable columns (DISTINCT on a nullable UNIQUE
    column is "proved" redundant). A UNIQUE atom is passed only when all its columns are
    NOT NULL in the same constraint set; otherwise it is dropped.
  * COUNT(e) counts rows whether or not e is NULL (COUNT(j) and COUNT(*) are "proved"
    equal). A pair is unsupported when it counts an expression that may be NULL.

  * QED's parser can assign a key to another column (qed-solver/parser issue 39), so QED proved
    non-equivalent pairs (probes/qed_key_bug.sql: duplicates vs DISTINCT under IN/IN/NOT IN filters; found
    by the calibration run). Keys are therefore not passed at all unless keys=True.

Dropping constraints is sound for confirmation: equivalence under fewer constraints implies
equivalence under more. QED does not support foreign keys (IND atoms are dropped) or
UNIQUE NULLS NOT DISTINCT (dropped). CHECK is written into the input, but QED's parser (684daf2)
fails to translate it and ignores it silently ("guaranteed" stays empty). Calibration: run_prover.py also feeds QED every pair our
checker separates with a DBMS-confirmed witness; QED must prove none of them.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field

from . import atoms as A

# Locations (see README, "External tools"): FLIP_EXTERNAL holds the QED parser/prover builds and
# cvc5; FLIP_QED_ENV is an optional prefix (e.g. a conda environment) with Java 21, z3 and their libs.
_EXT = os.path.abspath(os.environ.get('FLIP_EXTERNAL', os.path.join(os.path.dirname(__file__), '..', '..', 'external')))
_QED_ENV = os.environ.get('FLIP_QED_ENV', '')
PARSER_JAR = os.environ.get('FLIP_QED_PARSER_JAR', os.path.join(
    _EXT, 'qed-parser', 'target', 'qed-parser-1.0-SNAPSHOT-jar-with-dependencies.jar'))
PROVER = os.environ.get('FLIP_QED_PROVER', os.path.join(_EXT, 'qed-prover', 'target', 'release', 'qed-prover'))
CVC5_DIR = os.environ.get('FLIP_CVC5_DIR', os.path.join(_EXT, 'bin', 'cvc5-Linux-x86_64-static', 'bin'))


class Unsupported(Exception):
    pass


@dataclass
class Translation:
    text: str
    dropped: list = field(default_factory=list)  # atoms not passed to the prover, with reason


def _type(t):
    t = str(t or 'INT').upper()
    if t in ('BOOLEAN', 'BOOL'):
        return 'BOOLEAN'
    if t == 'DATE':
        return 'DATE'
    if t.startswith(('VARCHAR', 'TEXT', 'CHAR', 'ENUM')):
        return 'VARCHAR'
    if t in ('FLOAT', 'REAL', 'DOUBLE', 'DECIMAL', 'NUMERIC'):
        return 'DECIMAL'
    return 'INTEGER'


def _count_args(sql):
    """Arguments of COUNT(...) calls (balanced parentheses), upper case."""
    out = []
    for m in re.finditer(r'\bCOUNT\s*\(', sql, re.I):
        depth, i = 1, m.end()
        while i < len(sql) and depth:
            depth += {'(': 1, ')': -1}.get(sql[i], 0)
            i += 1
        out.append(sql[m.end():i - 1].strip().upper())
    return out


def _count_guard(sql, schema, not_null):
    """Reason the query counts a possibly-NULL expression, or None."""
    upper = sql.upper()
    outer = re.search(r'\b(LEFT|RIGHT|FULL)\s+(OUTER\s+)?JOIN\b', upper)
    aliases = set(re.findall(r'\bAS\s+([A-Z_][A-Z0-9_]*)', upper))
    for arg in _count_args(sql):
        arg = re.sub(r'^DISTINCT\s+', '', arg)
        if arg in ('*', '1') or re.fullmatch(r'\d+', arg):
            continue
        if not re.fullmatch(r'[A-Z_][A-Z0-9_]*(\.[A-Z_][A-Z0-9_]*)?', arg):
            return f'COUNT over an expression ({arg[:40]})'
        col = arg.split('.')[-1]
        owners = [t for t, cols in schema.items() if col in {c.upper() for c in cols}]
        if not owners or col in aliases or outer or not all((t, col) in not_null for t in owners):
            return f'COUNT over a possibly NULL column ({arg})'
    return None


# SQL:2016 reserved words that occur as table/column names or aliases in the benchmarks;
# Calcite rejects them unquoted. Quoting keeps the meaning (all names are upper case).
RESERVED = set("""ABS ALL ALLOCATE ALTER AND ANY ARE ARRAY AS ASYMMETRIC AT AUTHORIZATION AVG BEGIN
BETWEEN BIGINT BINARY BLOB BOOLEAN BOTH BY CALL CALLED CARDINALITY CASCADED CASE CAST CEIL CEILING
CHAR CHARACTER CHECK CLOB CLOSE COLLATE COLLECT COLUMN COMMIT CONDITION CONNECT CONSTRAINT CONVERT
CORR CORRESPONDING COUNT COVAR_POP CREATE CROSS CUBE CURRENT CURSOR CYCLE DATE DAY DEALLOCATE DEC
DECIMAL DECLARE DEFAULT DELETE DESCRIBE DETERMINISTIC DISCONNECT DISTINCT DOUBLE DROP DYNAMIC EACH
ELEMENT ELSE END ESCAPE EVERY EXCEPT EXEC EXECUTE EXISTS EXP EXTERNAL EXTRACT FALSE FETCH FILTER
FLOAT FLOOR FOR FOREIGN FREE FROM FULL FUNCTION FUSION GET GLOBAL GRANT GROUP GROUPING HAVING HOLD
HOUR IDENTITY IN INDICATOR INNER INOUT INSENSITIVE INSERT INT INTEGER INTERSECT INTERSECTION
INTERVAL INTO IS JOIN LANGUAGE LARGE LATERAL LEADING LEFT LIKE LN LOCAL LOCALTIME LOCALTIMESTAMP
LOWER MATCH MAX MEMBER MERGE METHOD MIN MINUTE MOD MODIFIES MODULE MONTH MULTISET NATIONAL NATURAL
NCHAR NCLOB NEW NO NONE NORMALIZE NOT NULL NULLIF NUMERIC OF OLD ON ONLY OPEN OR ORDER OUT OUTER
OVER OVERLAPS OVERLAY PARAMETER PARTITION PERCENT POSITION POWER PRECISION PREPARE PRIMARY
PROCEDURE RANGE RANK READS REAL RECURSIVE REF REFERENCES REFERENCING RELEASE RESULT RETURN RETURNS
REVOKE RIGHT ROLLBACK ROLLUP ROW ROWS SAVEPOINT SCOPE SCROLL SEARCH SECOND SELECT SENSITIVE
SESSION_USER SET SIMILAR SMALLINT SOME SPECIFIC SQL SQLEXCEPTION SQLSTATE SQLWARNING SQRT START
STATIC SUBMULTISET SUM SYMMETRIC SYSTEM SYSTEM_USER TABLE TABLESAMPLE THEN TIME TIMESTAMP
TIMEZONE_HOUR TIMEZONE_MINUTE TO TRAILING TRANSLATE TRANSLATION TREAT TRIGGER TRUE UNION UNIQUE
UNKNOWN UNNEST UPDATE UPPER USER USING VALUE VALUES VARCHAR VARYING WHEN WHENEVER WHERE WIDTH_BUCKET
WINDOW WITH WITHIN WITHOUT YEAR""".split())


def _split_literals(sql):
    """[(is_literal, text)] with MySQL "..." strings normalized to '...'."""
    out, i, buf = [], 0, []
    while i < len(sql):
        ch = sql[i]
        if ch in '\'"':
            if buf:
                out.append((False, ''.join(buf)))
                buf = []
            j = i + 1
            while j < len(sql) and sql[j] != ch:
                j += 1
            body = sql[i + 1:j].replace("'", "''") if ch == '"' else sql[i + 1:j]
            out.append((True, f"'{body}'"))
            i = j + 1
        else:
            buf.append(ch)
            i += 1
    if buf:
        out.append((False, ''.join(buf)))
    return out


def _rewrite_if(code):
    """IF(c, a, b) -> CASE WHEN c THEN a ELSE b END (MySQL's IF is TRUE-only, like CASE)."""
    while True:
        m = re.search(r'\bIF\s*\(', code, re.I)
        if not m:
            return code
        depth, i, commas = 1, m.end(), []
        while i < len(code) and depth:
            if code[i] == '(':
                depth += 1
            elif code[i] == ')':
                depth -= 1
            elif code[i] == ',' and depth == 1:
                commas.append(i)
            i += 1
        if depth or len(commas) != 2:
            raise Unsupported('IF() with an unexpected shape')
        c, a, b = code[m.end():commas[0]], code[commas[0] + 1:commas[1]], code[commas[1] + 1:i - 1]
        code = code[:m.start()] + f'(CASE WHEN {c} THEN {a} ELSE {b} END)' + code[i:]


def mysql_to_calcite(sql, names):
    """Meaning-preserving rewrite of MySQL syntax that Calcite's parser rejects.
    names: identifiers to quote when they are reserved words (columns, tables)."""
    parts = []
    segments = _split_literals(sql)
    aliases = {a for is_lit, text in segments if not is_lit
               for a in re.findall(r'\bAS\s+([A-Za-z_]\w*)', text, re.I)}
    quote = {n.upper() for n in names | aliases} & RESERVED
    for is_lit, text in segments:
        if is_lit:
            parts.append(text)
            continue
        text = text.replace('`', '"').replace('!=', '<>')
        text = re.sub(r'\bIFNULL\s*\(', 'COALESCE(', text, flags=re.I)
        if quote:
            pat = r'(?<![\w"])(' + '|'.join(sorted(quote, key=len, reverse=True)) + r')(?![\w"])(?!\s*\()'
            text = re.sub(pat, lambda m: f'"{m.group(1).upper()}"', text, flags=re.I)
            # EXTRACT(YEAR FROM ...) keeps its keyword
            text = re.sub(r'(EXTRACT\s*\(\s*)"(\w+)"', r'\1\2', text, flags=re.I)
        parts.append(text)
    return _rewrite_if(''.join(parts))


def translate(schema, atoms, sql1, sql2, dialect='mysql', keys=False):
    """QED input text for the pair under `atoms`; raises Unsupported. Queries in the
    MySQL dialect are rewritten with mysql_to_calcite; Calcite queries are passed as is."""
    schema = {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in schema.items()}
    not_null = {(a.table.upper(), a.column.upper()) for a in atoms if isinstance(a, A.NotNull)}
    for q in (sql1, sql2):
        reason = _count_guard(q, schema, not_null)
        if reason:
            raise Unsupported(reason)
    extra = {t: [] for t in schema}
    dropped = []
    for a in atoms:
        if isinstance(a, A.NotNull):
            continue
        t = a.table.upper()
        if t not in schema:
            continue
        if isinstance(a, A.Unique):
            cols = [c.upper() for c in a.columns]
            if not keys:
                dropped.append((str(a), 'keys disabled (QED key reasoning is unsound, probes/qed_key_bug.sql)'))
            elif not a.nulls_distinct:
                dropped.append((str(a), 'UNIQUE NULLS NOT DISTINCT not supported'))
            elif not all((t, c) in not_null for c in cols):
                dropped.append((str(a), 'nullable UNIQUE (prover treats it as a key)'))
            else:
                extra[t].append(f"UNIQUE ({', '.join(cols)})")
        elif isinstance(a, A.Inclusion):
            dropped.append((str(a), 'foreign keys not supported'))
        elif isinstance(a, A.Check):
            extra[t].append(f'CHECK ({a.pred})')
    names = set(schema) | {c for cols in schema.values() for c in cols}

    def q(n):
        return f'"{n}"' if n in RESERVED else n
    lines = []
    for t, cols in schema.items():
        body = [f"{q(c)} {_type(ty)}{' NOT NULL' if (t, c) in not_null else ''}" for c, ty in cols.items()]
        cons = [mysql_to_calcite(e, names) for e in extra[t]]
        lines.append(f"CREATE TABLE {q(t)} ({', '.join(body + cons)});")
    for sql in (sql1, sql2):
        sql = sql.strip().rstrip(';')
        lines.append((mysql_to_calcite(sql, names) if dialect == 'mysql' else sql) + ';')
    return Translation('\n'.join(lines) + '\n', dropped)


def _env():
    env = dict(os.environ)
    prefix = [os.path.join(_QED_ENV, 'bin')] if _QED_ENV else []
    env['PATH'] = os.pathsep.join(prefix + [CVC5_DIR, env.get('PATH', '')])
    if _QED_ENV:
        env['LD_LIBRARY_PATH'] = os.pathsep.join([os.path.join(_QED_ENV, 'lib'), env.get('LD_LIBRARY_PATH', '')])
    return env


def parse_files(paths, timeout=1800):
    """Run QED's parser on .sql files; each produces a .json next to it. The parser stops
    at the first file it cannot parse, so it is restarted after that file."""
    java = os.path.join(_QED_ENV, 'bin', 'java') if _QED_ENV else 'java'
    rest = list(paths)
    while rest:
        try:
            subprocess.run([java, '--enable-preview', '-jar', PARSER_JAR, *rest], env=_env(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
        except subprocess.TimeoutExpired:
            pass
        done = [os.path.exists(p[:-4] + '.json') for p in rest]
        if all(done):
            return
        first = done.index(False)
        rest = rest[first + 1:]


def prove(json_path, timeout=120, smt_timeout_ms=10000):
    """'proved', 'not_proved', 'panic', 'timeout' or 'error: ...' for one parsed case."""
    env = _env()
    env['QED_SMT_TIMEOUT'] = str(smt_timeout_ms)
    try:
        p = subprocess.run([PROVER, json_path], env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 'timeout'
    out = p.stdout + p.stderr
    m = re.search(r'\t(Provable|NotProvable)\(Stats \{ provable: \w+, panicked: (\w+)', out)
    if not m:
        return 'panic' if 'panicked' in out else f'error: {out.strip()[-120:]}'
    if m.group(2) == 'true':
        return 'panic'
    return 'proved' if m.group(1) == 'Provable' else 'not_proved'
