import csv
import itertools
import json
import random
import statistics as st
import time

from equitytrace.storage import ROOT, RESULTS, read_result
from equitytrace.engine import Case, Edge, UNIT, paths, reference, solve, sample

cfg = read_result('protocol.json')


def disclosures():
    import decimal

    D = decimal.Decimal
    with (ROOT / "data/disclosures.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        a, b = D(r["first"]), D(r["second"])
        value = a * b / D(100)
        assert value == D(r["derived_percent"])
        if a == int(a) and b == int(b):
            c = Case(
                r["id"],
                [Edge("P", "A", int(a), 1, 0), Edge("A", "T", int(b), 1, 1)],
                [1, 1],
                [(5, 5)] * 4,
            )
            assert reference(c) == int(value * UNIT / 100)
        print(r["id"], value, "%", r["pdf_pages"])


def timing():
    # Repeat the entire query including path generation. No I/O in the timed region.
    measured = []
    for sp in ("test", "shift"):
        cases = [sample(s, sp, i, 0) for s in cfg["seeds"] for i in range(10)]
        for m in ["mass", "astar", "ga", "gain", "decisive", "guarded"]:
            values = []
            for c in cases:
                routes = paths(c)
                cap = sum(c.edges[i].cost for i in {i for r, _ in routes for i in r}) // 4
                timings = []
                for _ in range(6):
                    start = time.perf_counter_ns()
                    solve(c, paths(c), m, cap, cfg["prior"], cfg["strength"], weights=cfg["ga"])
                    timings.append((time.perf_counter_ns() - start) / 1e6)
                values.append(st.median(timings[1:]))
            measured.append(
                dict(
                    split=sp,
                    method=m,
                    median=round(st.median(values), 4),
                    p95=round(sorted(values)[47], 4),
                )
            )
    return measured


def controlled():
    stats = []
    for fail in (0, 10, 20, 30, 40):
        for m in ("mass", "ga", "gain"):
            yes = done = 0
            for seed, i in itertools.product(cfg["seeds"], range(20)):
                c = sample(seed, "stress", i, 0)
                rng = random.Random(c.key + "-fault")
                c.outcome = [int(rng.random() >= fail / 100) for _ in c.edges]
                routes = paths(c)
                full = sum(c.edges[idx].cost for idx in {j for r, _ in routes for j in r})
                result = solve(
                    c, routes, m, full // 4, cfg["prior"], cfg["strength"], weights=cfg["ga"]
                )
                truth = reference(c)
                assert result["low"] <= truth <= result["high"]
                yes += truth >= UNIT // 4
                done += result["verdict"] != "wait"
            stats.append(dict(failure=fail, method=m, positive=yes, decided=done, n=100))
    return stats


def scale():
    result = []
    for n in [50, 100, 200, 500]:
        for k in [2, 3, 4, 5, 6]:
            edges = []
            # A fan of edge-disjoint k-hop chains. At most 100 shareholders per company.
            width = min(100, (n - 2) // (k - 1))
            for i in range(width):
                people = ["P"] + [f"A{i}-{z}" for z in range(k - 1)] + ["T"]
                for j, (a, b) in enumerate(zip(people, people[1:])):
                    pct = 90 if b != "T" else 100 // width + int(i < 100 % width)
                    edges.append(Edge(a, b, pct, 1, j % 4))
            for i in range(n - 2 - width * (k - 1)):
                edges.append(Edge("P", f"X{i}", 10, 1, 0))
            c = Case(f"scale-{n}-{k}", edges, [1] * len(edges), [(4, 5)] * 4)
            assert len({v for e in edges for v in (e.a, e.b)}) == n
            a = solve(c, paths(c), "gain", k * width, cfg["prior"], cfg["strength"])
            assert a["low"] <= reference(c) <= a["high"] and a["verdict"] == "yes"
            result.append(
                dict(
                    n=n,
                    hops=k,
                    paths=width,
                    checks=a["checks"],
                    share=round(reference(c) * 100 / UNIT, 6),
                )
            )
    return result


if __name__ == "__main__":
    disclosures()
    data = dict(timing=timing(), fault=controlled(), scale=scale())
    (RESULTS / "diagnostics.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf8"
    )
    print(data["timing"], data["fault"], data["scale"][-5:])
