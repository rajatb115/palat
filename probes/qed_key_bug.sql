-- SPDX-License-Identifier: MIT
-- QED (qed-solver/prover 9e9c262, parser 684daf2) proves these two queries equivalent,
-- but CUSTOMERS has no key, so Q1 can return duplicate rows and Q2 cannot
-- (CUSTOMERS = {(0,'x'),(0,'x')}, ORDERS = {(1,0,'A'),(2,0,'B')}: Q1 = {0,0}, Q2 = {0} on PostgreSQL 17).
-- Without the unrelated UNIQUE (ORDER_ID) on ORDERS, QED does not prove them; with only one of the
-- two IN predicates (or the same one twice, or without the WHERE in the subqueries) it does not
-- either. Found on LeetCode problem 1398, which adds AND CUSTOMER_ID NOT IN (... = 'C');
-- that predicate is not needed. (Finding F15, bug X1 in the research log.)
CREATE TABLE CUSTOMERS (CUSTOMER_ID INTEGER NOT NULL, CUSTOMER_NAME VARCHAR);
CREATE TABLE ORDERS (ORDER_ID INTEGER NOT NULL, CUSTOMER_ID INTEGER, PRODUCT_NAME VARCHAR, UNIQUE (ORDER_ID));
SELECT CUSTOMER_ID FROM CUSTOMERS WHERE CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'A') AND CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'B');
SELECT DISTINCT CUSTOMER_ID FROM CUSTOMERS WHERE CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'A') AND CUSTOMER_ID IN (SELECT CUSTOMER_ID FROM ORDERS WHERE PRODUCT_NAME = 'B');
