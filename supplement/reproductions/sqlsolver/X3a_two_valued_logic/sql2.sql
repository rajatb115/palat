-- SPDX-License-Identifier: MIT
SELECT a.i FROM a WHERE NOT EXISTS (SELECT b.i FROM b WHERE b.i = a.i)
SELECT a.i FROM a
SELECT a.i FROM a
