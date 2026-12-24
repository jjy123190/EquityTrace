"""Verify the operation of the evidence policies and export diagnostic examples."""

import itertools
import json
import csv
from pathlib import Path
from dataclasses import replace
from collections import defaultdict
from engine import Case, Edge, METHODS, UNIT, paths, reference, solve, demo, sample
from server import PROTOCOL as cfg, load_example

ROOT = Path(__file__).resolve().parent


def check():
    total = 0
    for key in ["demo", "joint", "near"]:
        case = load_example(key, False)
        routes = paths(case)
        full = sum(e.cost for e in case.edges)
        for flags in itertools.product([0, 1], repeat=len(case.edges)):
            c = replace(case, outcome=list(flags))
            truth = reference(c)
            for m in METHODS:
                for b in range(full + 1):
                    a = solve(
                        c, routes, m, b, cfg["prior"], cfg["strength"], True, weights=cfg["ga"]
                    )
                    assert a["cost"] <= b and a["low"] <= truth <= a["high"]
                    assert a["verdict"] in ("wait", "yes" if truth >= UNIT // 4 else "no")
                    assert a["verdict"] != "wait" or b < full
                    for prev, now in zip(a["history"], a["history"][1:]):
                        assert prev["low"] <= now["low"] <= truth <= now["high"] <= prev["high"]
                        assert now["cost"] - prev["cost"] == c.edges[prev["choice"]].cost
                    total += 1
    for bad in [Edge("T", "P", 10, 1, 0), Edge("C", "T", 60, 1, 0), Edge("A", "T", 1, 1, 0)]:
        c = demo()
        c.edges.append(bad)
        try:
            paths(c)
        except ValueError:
            continue
        raise AssertionError("Invalid graph accepted")
    long_chain = [Edge(str(i), str(i + 1), 90, 1, 0) for i in range(7)]
    too_deep = Case("too-deep", long_chain, [1] * 7, [(4, 5)] * 4, start="0", target="7")
    try:
        paths(too_deep)
    except ValueError as error:
        assert "六跳" in str(error)
    else:
        raise AssertionError("A seven-hop path was silently truncated")
    with (ROOT / "results/trials.csv").open(encoding="utf8", newline="") as f:
        counts = defaultdict(lambda: [0, 0])
        for r in csv.DictReader(f):
            assert int(r["low"]) <= int(r["truth"]) <= int(r["high"])
            assert int(r["cost"]) * 100 <= int(r["ratio"]) * int(r["full"])
            assert r["decided"] == r["correct"]
            if r["n"] == "5":
                k = r["split"], r["method"], r["ratio"]
                counts[k][0] += int(r["correct"])
                counts[k][1] += 1
    results = json.loads((ROOT / "results/summary.json").read_text(encoding="utf8"))
    for (sp, m, b), (x, n) in counts.items():
        row = results[sp]["metrics"][m][b]
        assert row["count"] == x and row["N"] == n
    assert len(counts) == 110
    print(f"Passed {total} teaching-case decisions and {len(counts)} main summary cells.")


if __name__ == "__main__":
    check()
