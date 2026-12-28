"""Bounded exhaustive checks of Part I's examples and algorithms (standard library only).

Queries and CHECK predicates run in SQLite; NN, UQ, UQ= and IND are evaluated in Python
with the semantics of Definition 1. Evidence within the stated bounds, not proof.
"""
import itertools
import sqlite3
from itertools import combinations, combinations_with_replacement, product


def powerset(xs):
    xs = sorted(xs)
    return [frozenset(c) for r in range(len(xs) + 1) for c in combinations(xs, r)]


# ---------------------------------------------------------------- dialect dependence (Definition 2)
def dialect():
    c = sqlite3.connect(":memory:")

    def q(sql):
        try:
            return c.execute(sql).fetchall()
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    c.execute("CREATE TABLE s(b INT)")
    c.executemany("INSERT INTO s VALUES (?)", [(1,), (2,)])
    print("Dialect dependence, SQLite", sqlite3.sqlite_version)
    print("  1/0, 1.0/0                       ->", q("SELECT 1/0, 1.0/0"))
    print("  CAST('abc'), CAST('12abc') AS INT ->", q("SELECT CAST('abc' AS INTEGER), CAST('12abc' AS INTEGER)"))
    print("  two-row scalar subquery          ->", q("SELECT (SELECT b FROM s)"))
    print("  UNIQUE NULLS NOT DISTINCT        ->", q("CREATE TABLE u(d INT UNIQUE NULLS NOT DISTINCT)"))


# ---------------------------------------------------------------- generic machinery
con = sqlite3.connect(":memory:")


class Setting:
    """Precomputes, for every instance within the bound: size (max rows per table),
    separating?, all referenced tables non-empty?, some result non-empty?, and the set of
    constraint names it satisfies."""

    def __init__(self, tables, q1, q2, constraints, domains, nmax):
        self.tables, self.cons = tables, constraints
        for t, cols in tables.items():
            con.execute(f"DROP TABLE IF EXISTS {t}")
            con.execute(f"CREATE TABLE {t}({', '.join(cols)})")
        bags = {t: [b for r in range(nmax + 1)
                    for b in combinations_with_replacement(sorted(domains[t], key=repr), r)]
                for t in tables}
        self.data = []
        for choice in product(*(bags[t] for t in tables)):
            inst = dict(zip(tables, choice))
            for t, rows in inst.items():
                con.execute(f"DELETE FROM {t}")
                con.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(tables[t]))})", rows)
            r1, r2 = self.bag(q1), self.bag(q2)
            sat = frozenset(n for n, c in constraints.items() if self.holds(c, inst))
            self.data.append((max(len(r) for r in inst.values()), r1 != r2,
                              all(inst.values()), bool(r1 or r2), sat))

    @staticmethod
    def bag(sql):
        return sorted(con.execute(sql).fetchall(), key=repr)

    def holds(self, c, inst):
        kind = c[0]
        if kind == "CHK":  # fails only where the predicate is FALSE
            _, t, pred = c
            return con.execute(f"SELECT COUNT(*) FROM {t} WHERE ({pred}) = 0").fetchone()[0] == 0
        if kind == "NN":
            _, t, i = c
            return all(r[i] is not None for r in inst[t])
        if kind in ("UQ", "UQ="):
            _, t, idx = c
            keys = [tuple(r[i] for i in idx) for r in inst[t]]
            if kind == "UQ":
                keys = [k for k in keys if None not in k]
            return len(keys) == len(set(keys))
        if kind == "IND":
            _, t1, i1, t2, i2 = c
            targets = {tuple(r[i] for i in i2) for r in inst[t2]}
            return all(tuple(r[i] for i in i1) in targets
                       for r in inst[t1] if None not in tuple(r[i] for i in i1))
        raise ValueError(kind)

    # Gamma is a set of constraint names
    def separating_sat(self, gamma, n):
        for size, sep, _, _, sat in self.data:
            if size <= n and sep and gamma <= sat:
                return sat
        return None

    def sufficient(self, gamma, n):
        return self.separating_sat(gamma, n) is None

    def adm(self, gamma, m, result=True):
        return any(size <= m and nonempty and (ne or not result) and gamma <= sat
                   for size, _, nonempty, ne, sat in self.data)

    def realizable(self, gamma):
        for n in gamma:
            c = self.cons[n]
            if c[0] == "IND":
                _, _, _, t2, i2 = c
                if not any(self.cons[u][0] in ("UQ", "UQ=") and self.cons[u][1] == t2
                           and tuple(self.cons[u][2]) == tuple(i2) for u in gamma):
                    return False
        return True


def minimal(family):
    return {D for D in family if not any(E < D for E in family)}


def show(family):
    return sorted(sorted(D) for D in family)


def pick(C, w, K, blocked, allowed=lambda D: True):
    cand = [D for D in powerset(C) if allowed(D)
            and all(D & k for k in K) and not any(b <= D for b in blocked)]
    return min(cand, key=lambda D: (sum(w[c] for c in D), sorted(D))) if cand else None


def strengthen(S, sigma, C, w, n0, nmax, m, prove):  # Algorithm 2
    n, K, B = n0, [], []
    while True:
        D = pick(C, w, K, B)
        if D is None:
            return ("Infeasible", n)
        if not S.adm(sigma | D, m):
            B.append(D)
            continue
        sat = S.separating_sat(sigma | D, n)
        if sat is not None:
            kill = frozenset(C) - sat
            if not kill:
                return ("Infeasible",)
            K.append(kill)
        elif prove(sigma | D):
            return (sorted(D), "Confirmed", sum(w[c] for c in D))
        elif n == nmax:
            return (sorted(D), "Bounded", sum(w[c] for c in D))
        else:
            n = min(2 * n, nmax)


def enumerate_(S, sigma, C, w, n, m):  # Algorithm 3
    K, B, F = [], [], []
    while True:
        D = pick(C, w, K, B + F)
        if D is None:
            return F
        if not S.adm(sigma | D, m):
            B.append(D)
            continue
        sat = S.separating_sat(sigma | D, n)
        if sat is not None:
            kill = frozenset(C) - sat
            if not kill:
                return F
            K.append(kill)
        else:
            F.append(D)


def W(S, sigma, C, n, m, only_realizable=False):
    return [D for D in powerset(C) if S.sufficient(sigma | D, n) and S.adm(sigma | D, m)
            and (not only_realizable or S.realizable(sigma | D))]


# ---------------------------------------------------------------- Example 2 (K = 2)
def example_adm_gap():
    K = 2
    phi = f"(a >= 0 AND a < {K} AND b = a + 1) OR (a = {K} AND b = 0)"
    vals = [None, 0, 1, 2]
    cons = {"nn_a": ("NN", "R", 0), "nn_b": ("NN", "R", 1), "uq_a": ("UQ", "R", (0,)),
            "ind": ("IND", "R", (1,), "R", (0,)), "c1": ("CHK", "R", phi), "c2": ("CHK", "R", "a = b")}
    S = Setting({"R": ["a", "b"]}, "SELECT a FROM R", f"SELECT a FROM R WHERE ({phi}) OR a = b",
                cons, {"R": list(product(vals, vals))}, 3)
    sigma, C, w = frozenset({"nn_a", "nn_b", "uq_a", "ind"}), ["c1", "c2"], {"c1": 1, "c2": 2}
    print("Example 2 (K=2):")
    for D in powerset(C):
        adm = [m for m in (1, 2, 3) if S.adm(sigma | D, m)]
        print(f"  {sorted(D)!s:13} sufficient@3={S.sufficient(sigma | D, 3)!s:5} "
              f"result-admissible within M in {adm}")
    # UnboundedProve stand-in: exhaustive check at N=3 ({c2} is sufficient by inspection).
    print("  Algorithm 2, N0=1, Nmax=M=2:",
          strengthen(S, sigma, C, w, 1, 2, 2, lambda g: S.sufficient(g, 3)))
    for m in (2, 3):
        out = enumerate_(S, sigma, C, w, 2, m)
        print(f"  Algorithm 3, N=2, M={m}: {[sorted(D) for D in out]}  "
              f"complete: {set(out) == minimal(W(S, sigma, C, 2, m))}")


# ---------------------------------------------------------------- Example 3
def example_objective():
    cons = {"ca": ("CHK", "T", "x > 7"), "cb": ("CHK", "T", "x <> 6"), "cc": ("CHK", "T", "x <> 7")}
    S = Setting({"T": ["x"]}, "SELECT * FROM T WHERE x > 5", "SELECT * FROM T WHERE x > 7",
                cons, {"T": [(v,) for v in (None, 5, 6, 7, 8)]}, 2)
    C, w = ["ca", "cb", "cc"], {"ca": 1, "cb": 1, "cc": 1}
    suff = [D for D in powerset(C) if S.sufficient(D, 2)]
    ms = minimal(suff)
    print("Example 3: minimal sufficient", show(ms),
          "| result-admissible:", all(S.adm(D, 2) for D in ms),
          "| Algorithm 3 order:", [sorted(D) for D in enumerate_(S, frozenset(), C, w, 2, 2)])


# ---------------------------------------------------------------- Proposition NOT IN (d)
def prop_notin_realizable():
    cons = {"nn_Ra": ("NN", "R", 0), "nn_Sb": ("NN", "S", 0), "ind": ("IND", "R", (0,), "S", (0,)),
            "uq_Ra": ("UQ", "R", (0,)), "uq_Sb": ("UQ", "S", (0,))}
    S = Setting({"R": ["a"], "S": ["b"]},
                "SELECT * FROM R WHERE a NOT IN (SELECT b FROM S)",
                "SELECT * FROM R WHERE NOT EXISTS (SELECT 1 FROM S WHERE S.b = R.a)",
                cons, {"R": [(v,) for v in (None, 1, 2)], "S": [(v,) for v in (None, 1, 2)]}, 2)
    C = sorted(cons)
    suff = [D for D in powerset(C) if S.sufficient(D, 2)]
    real = [D for D in suff if S.realizable(D)]
    big = frozenset({"ind", "uq_Sb", "nn_Ra"})
    print("Prop. NOT IN: minimal sufficient", show(minimal(suff)))
    print("  minimal realizable sufficient", show(minimal(real)),
          f"| {sorted(big)}: admissible={S.adm(big, 2, result=False)}, "
          f"result-admissible={S.adm(big, 2)}")


# ---------------------------------------------------------------- Proposition join (d)
def prop_join_realizable():
    cons = {"ind": ("IND", "emp", (1,), "dept", (0,)), "uq": ("UQ", "dept", (0,)),
            "nn": ("NN", "emp", 1)}
    S = Setting({"emp": ["name", "did"], "dept": ["id"]},
                "SELECT e.name FROM emp e JOIN dept d ON e.did = d.id",
                "SELECT e.name FROM emp e",
                cons, {"emp": list(product(["A", "B"], [None, 1, 2])),
                       "dept": [(v,) for v in (None, 1, 2)]}, 2)
    sigma = frozenset(cons)
    relax = [D for D in powerset(sigma) if not S.sufficient(sigma - D, 2)]
    real = [D for D in relax if S.realizable(sigma - D)]
    print("Prop. join (bag): Gamma* sufficient:", S.sufficient(sigma, 2),
          "| minimal relaxations", show(minimal(relax)),
          "| minimal realizable relaxations", show(minimal(real)))


# ---------------------------------------------------------------- Theorem 1 with Algorithm 3
def theorem_setcover_enum():
    sets = {"c1": {1, 2}, "c2": {2, 3}, "c3": {3}, "c4": {1}}
    cons = {c: ("CHK", "T", f"x NOT IN ({','.join(map(str, sorted(s)))})") for c, s in sets.items()}
    S = Setting({"T": ["x"]}, "SELECT x FROM T", "SELECT x FROM T WHERE x IS NULL OR x NOT IN (1,2,3)",
                cons, {"T": [(v,) for v in (None, 0, 1, 2, 3)]}, 2)
    C, w = sorted(sets), {c: 1 for c in sets}
    out = enumerate_(S, frozenset(), C, w, 2, 2)
    covers = [D for D in powerset(C) if set().union(*[sets[c] for c in D]) >= {1, 2, 3}]
    print("Theorem 1 with Algorithm 3, N=M=2:", [sorted(D) for D in out],
          "| equals minimal covers:", set(out) == minimal(covers),
          "| non-decreasing weight:", all(len(a) <= len(b) for a, b in zip(out, out[1:])))


# ---------------------------------------------------------------- Theorem 2
def theorem_relax_hard():
    clauses = [((1, 1), (2, 1)), ((1, 0), (2, 1)), ((1, 1), (2, 0)), ((1, 0), (2, 0)),
               ((3, 1), (3, 1)), ((3, 0), (3, 0))]
    cons = {f"s{j}": ("CHK", "X", " OR ".join(f"x{v} = {s}" for v, s in cl))
            for j, cl in enumerate(clauses)}
    q2 = "SELECT * FROM X WHERE " + " OR ".join(f"x{i} IS NULL OR x{i} NOT IN (0,1)" for i in (1, 2, 3))
    S = Setting({"X": ["x1", "x2", "x3"]}, "SELECT * FROM X", q2, cons,
                {"X": list(product([None, 0, 1, 2], repeat=3))}, 2)
    sigma = frozenset(cons)
    relax = [D for D in powerset(sigma) if not S.sufficient(sigma - D, 2)]
    min_del = min(sum(not any(a[v - 1] == s for v, s in cl) for cl in clauses)
                  for a in itertools.product([0, 1], repeat=3))
    print("Theorem 2: equivalent under Sigma_F:", S.sufficient(sigma, 2),
          "| minimum relaxation:", min(map(len, relax)), "| del(F):", min_del)


# ---------------------------------------------------------------- Theorem 3
def theorem_not_null(m=3, n=3):
    """Every set system with n sets over m elements that has a cover: NOT NULL constraints only."""
    checked = agree = 0
    elems = range(1, m + 1)
    for sets in product(powerset(elems), repeat=n):
        T = [[i for i in range(n) if j in sets[i]] for j in elems]
        if not all(T):
            continue
        cons = {f"n{i}": ("NN", "X", i) for i in range(n)}
        sigma = frozenset(cons)
        covers = {frozenset(f"n{i}" for i in I) for r in range(n + 1) for I in combinations(range(n), r)
                  if set().union(*(sets[i] for i in I)) >= set(elems)}
        atom = [f"x{i} IS NOT NULL" for i in range(n)]
        q = {k: "SELECT * FROM X WHERE " + a.join("(" + b.join(atom[i] for i in t) + ")" for t in T)
             for k, a, b in (("str", " AND ", " OR "), ("rel", " OR ", " AND "))}
        rows = {"X": list(product([None, 1], repeat=n))}
        for bound in (1, 2):
            S = Setting({"X": [f"x{i}" for i in range(n)]}, "SELECT * FROM X", q["str"], cons, rows, bound)
            strong = {D for D in powerset(sigma) if S.sufficient(D, bound)}
            S = Setting({"X": [f"x{i}" for i in range(n)]}, "SELECT * FROM X", q["rel"], cons, rows, bound)
            relax = {D for D in powerset(sigma) if not S.sufficient(sigma - D, bound)}
            checked += 1
            agree += strong == covers == relax and S.sufficient(sigma, bound)
    print(f"Theorem 3: {checked} instances ({n} sets, {m} elements, bounds 1 and 2) | sufficient sets = relaxations = covers in {agree}")


if __name__ == "__main__":
    dialect()
    example_adm_gap()
    example_objective()
    prop_notin_realizable()
    prop_join_realizable()
    theorem_setcover_enum()
    theorem_relax_hard()
    theorem_not_null(2, 3)
    theorem_not_null(3, 3)
