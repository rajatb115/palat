# SPDX-License-Identifier: MIT
"""DBMS evidence for the QED and SQLSolver reports: a small database on which the pair the
tool proves equivalent returns different results (PostgreSQL 17 and SQLite)."""
from harness import run_on, same, version

CASES = {
    'X1': (['CREATE TABLE CUSTOMERS (CUSTOMER_ID INTEGER NOT NULL, CUSTOMER_NAME VARCHAR(10))',
            'CREATE TABLE ORDERS (ORDER_ID INTEGER NOT NULL, CUSTOMER_ID INTEGER, PRODUCT_NAME VARCHAR(10), UNIQUE (ORDER_ID))',
            "INSERT INTO CUSTOMERS VALUES (0, 'x'), (0, 'x')",
            "INSERT INTO ORDERS VALUES (1, 0, 'A'), (2, 0, 'B')"],
           "SELECT CUSTOMER_ID FROM CUSTOMERS WHERE CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'A') AND CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'B')",
           "SELECT DISTINCT CUSTOMER_ID FROM CUSTOMERS WHERE CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'A') AND CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'B')"),
    'X2a': (['CREATE TABLE A (I INTEGER, J INTEGER, UNIQUE (I))', 'INSERT INTO A VALUES (NULL, 1), (NULL, 2)'],
            'SELECT DISTINCT A.I FROM A', 'SELECT A.I FROM A'),
    'X2b': (['CREATE TABLE A (I INTEGER NOT NULL, J INTEGER)', 'INSERT INTO A VALUES (1, NULL)'],
            'SELECT COUNT(A.J) FROM A', 'SELECT COUNT(*) FROM A'),
    'X3a-1': (['CREATE TABLE a (i INTEGER, j INTEGER)', 'CREATE TABLE b (i INTEGER, j INTEGER)',
               'INSERT INTO a VALUES (1, 0)', 'INSERT INTO b VALUES (NULL, 0)'],
              'SELECT a.i FROM a WHERE a.i NOT IN (SELECT b.i FROM b)',
              'SELECT a.i FROM a WHERE NOT EXISTS (SELECT b.i FROM b WHERE b.i = a.i)'),
    'X3a-2': (['CREATE TABLE a (i INTEGER, j INTEGER, UNIQUE (i))', 'CREATE TABLE b (i INTEGER, j INTEGER)',
               'INSERT INTO a VALUES (NULL, 0), (NULL, 1)'],
              'SELECT DISTINCT a.i FROM a', 'SELECT a.i FROM a'),
    'X3a-3': (['CREATE TABLE a (i INTEGER, j INTEGER)', 'CREATE TABLE b (i INTEGER, j INTEGER)',
               'INSERT INTO a VALUES (1, NULL)'],
              'SELECT a.i FROM a WHERE a.j = 1 OR a.j <> 1', 'SELECT a.i FROM a'),
}

if __name__ == '__main__':
    for cid, (setup, q1, q2) in CASES.items():
        print(f'=== {cid}')
        print('database:\n  ' + ';\n  '.join(setup) + ';')
        print(f'Q1: {q1}\nQ2: {q2}')
        for d in ('postgres', 'sqlite'):
            a, b = run_on(d, setup, [q1, q2])
            print(f'{version(d)}: Q1 -> {a}; Q2 -> {b}; {"identical" if same(a, b, False) else "DIFFERENT"}')
