-- SPDX-License-Identifier: MIT
SELECT a.i FROM a WHERE a.i NOT IN (SELECT b.i FROM b)
SELECT DISTINCT a.i FROM a
SELECT a.i FROM a WHERE a.j = 1 OR a.j <> 1
