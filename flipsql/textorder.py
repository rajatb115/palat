# SPDX-License-Identifier: MIT
"""The order of text constants.

VeriEQL turns a text into an integer, and a text constant into the hash of its characters. Python's
hash differs from run to run, so two constants were ordered at random: MIN over 'APPLE' and 'PEAR'
could be 'PEAR' (bug X9a, here for ORDER BY, MIN, MAX and comparisons between two text columns).
``order_literals`` gives the constants of a formula numbers in the order of the target DBMS, far
enough apart for any other text to lie between, before and after them. Only the order changes:
different constants still have different numbers.

``text_key`` is that order for the collations used here: utf8mb4_0900_ai_ci (MySQL), en_US.UTF-8
(PostgreSQL) and BINARY (SQLite). scripts/collation_check.py compares it with the servers.
"""
import unicodedata

from z3 import IntVal, is_const, is_int_value

from ._verieql import Z3_CONTEXT

_MYSQL = ' _-,;:!?.\'"()[]{}@*/\\&#%`^+<=>|~$'
_POSTGRES = ' !"#%&\'()*+,-./:;<=>?@[\\]^_`{|}~$'
GAP = 2 ** 40


def text_key(text, dbms=None):
    """Sort key of a text; without a DBMS, MySQL's order is assumed, as elsewhere."""
    if dbms == 'sqlite':
        return text.encode('utf-8', 'surrogatepass')
    marks = _POSTGRES if dbms == 'postgres' else _MYSQL
    plain = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c)).lower()
    primary = tuple((0, marks.index(c)) if c in marks else (2, int(c)) if c in '0123456789' else
                    (3, ord(c)) if c.isalpha() else (1, ord(c)) for c in plain)
    if dbms != 'postgres':
        return primary
    # letters and digits first, then case (lower before upper), then the other characters
    return (tuple(p for p in primary if p[0] > 1), tuple(c.isupper() for c in text if c.isalnum()),
            tuple((1, 0) if c.isalnum() else (0, marks.find(c) % 1000) for c in text))


def _constant(fact):
    """(symbol, text) if the fact fixes the number of a text constant, else None."""
    from constants import SPACE_STRING
    if fact.decl().name() != '=' or fact.num_args() != 2:
        return None
    for symbol, value in ((fact.arg(0), fact.arg(1)), (fact.arg(1), fact.arg(0))):
        name = str(symbol.decl().name()) if is_const(symbol) else ''
        if is_int_value(value) and name.startswith('String_') and name.endswith('__Int'):
            text = name[len('String_'):-len('__Int')]
            return symbol, '' if text == SPACE_STRING else text
    return None


def order_literals(env, spelling=None, dbms=None):
    """Replace the hash numbers in env.DBMS_facts; returns {number: text} for reading a model.
    ``spelling`` maps an upper-case constant to its spelling in the queries (VeriEQL upper-cases)."""
    spelling = spelling or {}
    found = [_constant(f) for f in env.DBMS_facts]
    texts = {c[1]: spelling.get(c[1].upper(), c[1]) for c in found if c}
    ordered = sorted(texts, key=lambda t: (text_key(texts[t], dbms), t))
    # nothing sorts before the empty text; other texts start above VeriEQL's largest integer
    number = {t: 2 ** 31 if t == '' else GAP * (i + 1) for i, t in enumerate(ordered)}
    env.DBMS_facts[:] = [f if c is None else c[0] == IntVal(str(number[c[1]]), ctx=Z3_CONTEXT)
                         for f, c in zip(env.DBMS_facts, found)]
    return {n: texts[t] for t, n in number.items()}
