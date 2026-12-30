"""Frozen evaluation, Python 3.10+ standard library. Run with python -m experiments.benchmark."""

import csv
import json
import random
import statistics as st
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

from equitytrace.storage import RESULTS, dump
from equitytrace.engine import (
    sample,
    paths,
    reference,
    estimates,
    priority_order,
    solve,
    METHODS,
    UNIT,
)

SEEDS = [113, 227, 349, 461, 587]
BUDGETS = [10, 25, 50, 75, 100]
TRAIN, VALID, TEST, SHIFT, REPS = 8, 6, 25, 15, 8


def fit():
    hits = [0] * 4
    size = [0] * 4
    for s in SEEDS:
        for i in range(TRAIN):
            c = sample(s, "train", i, 0, 50)
            for j, (x, n) in enumerate(c.counts):
                hits[j] += x
                size[j] += n
    prior = [x / n for x, n in zip(hits, size)]
    valid = [sample(s, "validation", i, q) for s in SEEDS for i in range(VALID) for q in range(4)]
    grid = {}
    for k in (0, 2, 5, 10, 20, 50):
        grid[k] = st.mean(
            (p - y) ** 2 for c in valid for p, y in zip(estimates(c, prior, k), c.outcome)
        )
    strength = min(grid, key=grid.get)
    rows = []
    for case in valid:
        routes = paths(case)
        full = sum(case.edges[i].cost for i in {i for r, _ in routes for i in r})
        rows.append((case, routes, full // 4, full))
    rng = random.Random(2729)

    def score(w):
        done = 0
        cost = 0
        for case, routes, limit, full in rows:
            ans = solve(case, routes, "ga", limit, prior, strength, weights=w)
            done += ans["verdict"] != "wait"
            cost += ans["cost"] / full
        return (done, -cost)

    pop = [tuple(rng.random() for _ in range(4)) for _ in range(12)]
    trace = []
    for _ in range(6):
        ranked = sorted([(score(w), w) for w in pop], reverse=True)
        trace.append([ranked[0][0][0], ranked[0][1]])
        elites = [w for _, w in ranked[:4]]
        pop = elites.copy()
        for _ in range(8):
            x, y = rng.sample(elites, 2)
            pop.append(
                tuple(
                    min(1.0, max(0.0, rng.choice([a, b]) + rng.gauss(0, 0.12)))
                    for a, b in zip(x, y)
                )
            )
    return dict(
        prior=prior,
        strength=strength,
        brier_grid=grid,
        ga=elites[0],
        evolution=trace,
        seeds=SEEDS,
        train=TRAIN,
        validation=VALID,
        test=TEST,
        shift=SHIFT,
        snapshots=REPS,
    )


def evaluate(task):
    split, s, i, cfg = task
    rows = []
    cases = []
    prior = cfg["prior"]
    for q in range(REPS):
        c = sample(s, split, i, q)
        truth = reference(c)
        routes = paths(c)
        full = sum(c.edges[j].cost for j in {j for r, _ in routes for j in r})
        expected = "yes" if truth >= UNIT // 4 else "no"
        assert sum(w for r, w in routes if all(c.outcome[j] for j in r)) == truth
        cases.append(c.serialize())
        common = dict(
            split=split,
            seed=s,
            graph=i,
            query=q,
            truth=truth,
            full=full,
            edges=len(c.edges),
            paths=len(routes),
            depth=max(len(r) for r, w in routes),
            positive=int(expected == "yes"),
        )

        def evaluate_one(case, method, ratio, n, order):
            limit = full * ratio // 100
            prediction = solve(
                case,
                routes,
                method,
                limit,
                prior,
                cfg["strength"],
                rng_order=order,
                weights=cfg["ga"],
            )
            verdict = prediction.pop("verdict")
            prediction.pop("history")
            assert (
                prediction["low"] <= truth <= prediction["high"] and prediction["cost"] <= limit
            )
            assert verdict in (expected, "wait") and (ratio < 100 or verdict == expected)
            rows.append(
                dict(
                    **common,
                    n=n,
                    method=method,
                    ratio=ratio,
                    decided=int(verdict != "wait"),
                    correct=int(verdict == expected),
                    **prediction
                )
            )

        for method in METHODS:
            order = (
                priority_order(c, routes, method) if method in ("random", "bfs", "astar") else []
            )
            for ratio in BUDGETS:
                evaluate_one(c, method, ratio, 5, order)
        for n in [1, 10, 20, 50]:
            case = sample(s, split, i, q, n)
            assert case.edges == c.edges and case.outcome == c.outcome
            for method in ("gain", "raw"):
                evaluate_one(case, method, 25, n, [])
    briers = []
    for n in (1, 5, 10, 20, 50):
        c = sample(s, split, i, 0, n)
        for method in ("gain", "raw"):
            probs = estimates(c, prior, cfg["strength"] if method == "gain" else 0)
            errors = [(p - y) ** 2 for snap in cases for p, y in zip(probs, snap["outcome"])]
            briers.append([split, n, method, sum(errors), len(errors)])
    return rows, cases, briers


def summary(rows):
    return dict(
        N=len(rows),
        count=sum(r["correct"] for r in rows),
        acc=round(100 * st.mean(r["correct"] for r in rows), 5),
        errors=sum(r["decided"] - r["correct"] for r in rows),
        cost=round(st.mean(r["cost"] / r["full"] for r in rows) * 100, 5),
        checks=round(st.mean(r["checks"] for r in rows), 4),
        width=round(st.mean(r["high"] - r["low"] for r in rows) / UNIT * 100, 5),
    )


def paired(ours, other):
    # All budgets and methods use the very same ordered graph snapshots.
    groups = defaultdict(list)
    for a, b in zip(ours, other, strict=True):
        key = (a["seed"], a["graph"], a["query"])
        assert key == (b["seed"], b["graph"], b["query"])
        groups[key[:2]].append((a["correct"] - b["correct"]) * 100)
    rng = random.Random(9127)
    values = [st.mean(v) for v in groups.values()]
    sims = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(2000))
    return [round(v, 4) for v in (st.mean(values), sims[49], sims[1949])]


def report(rows, briers):
    result = {}
    for split in ("test", "shift"):
        selected = [r for r in rows if r["split"] == split]
        primary = [r for r in selected if r["n"] == 5]
        index = defaultdict(list)
        for r in primary:
            index[(r["method"], r["ratio"])].append(r)
        measures = {m: {str(b): summary(index[m, b]) for b in BUDGETS} for m in METHODS}
        section = {"metrics": measures}
        for b in (25, 50):
            section["ci" + str(b)] = {
                m: paired(index["gain", b], index[m, b]) for m in METHODS if m != "gain"
            }
        center = index["gain", 25]
        section["description"] = dict(
            positive=sum(r["positive"] for r in center),
            graphs=len(center) // REPS,
            **{
                k: [min(v), round(st.mean(v), 3), max(v)]
                for k in ["paths", "edges", "depth", "full"]
                for v in [[r[k] for r in center]]
            }
        )
        section["groups"] = {}
        for name, test in [
            ("yes", lambda r: r["positive"]),
            ("no", lambda r: not r["positive"]),
            ("near", lambda r: abs(r["truth"] - UNIT // 4) <= UNIT // 20),
            ("far", lambda r: abs(r["truth"] - UNIT // 4) > UNIT // 20),
            ("shallow", lambda r: r["depth"] <= 4),
            ("deep", lambda r: r["depth"] > 4),
        ]:
            if any(test(r) for r in center):
                section["groups"][name] = {
                    m: summary([r for r in index[m, 25] if test(r)])
                    for m in ("mass", "gain", "ga")
                }
        section["calibration"] = {}
        for n in (1, 5, 10, 20, 50):
            cal = {}
            for method in ("raw", "gain"):
                records = [
                    r
                    for r in selected
                    if r["n"] == n and r["method"] == method and r["ratio"] == 25
                ]
                scores = [
                    (x, l)
                    for group, num, m, x, l in briers
                    if (group, num, m) == (split, n, method)
                ]
                cal[method] = dict(
                    brier=round(sum(x for x, l in scores) / sum(l for x, l in scores), 6),
                    acc=summary(records)["acc"],
                )
            section["calibration"][str(n)] = cal
        result[split] = section
    return result


def main():
    RESULTS.mkdir(exist_ok=True)
    cfg = fit()
    dump(RESULTS / "protocol.json", cfg)
    print("Validation locked:", cfg, flush=True)
    tasks = [
        (sp, s, i, cfg)
        for sp, num in [("test", TEST), ("shift", SHIFT)]
        for s in SEEDS
        for i in range(num)
    ]
    rows = []
    briers = []
    cases = []
    with ProcessPoolExecutor(max_workers=8) as pool:
        for part, batch, errors in pool.map(evaluate, tasks):
            rows.extend(part)
            cases.extend(batch)
            briers.extend(errors)
    with (RESULTS / "trials.tmp").open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (RESULTS / "trials.tmp").replace(RESULTS / "trials.csv")
    with (RESULTS / "queries.tmp").open("w", encoding="utf8") as f:
        for c in cases:
            f.write(json.dumps(c, separators=(",", ":")) + "\n")
    (RESULTS / "queries.tmp").replace(RESULTS / "queries.jsonl")
    result = report(rows, briers)
    dump(RESULTS / "summary.json", result)
    for split, r in result.items():
        print(split, r["description"], {k: v["25"]["acc"] for k, v in r["metrics"].items()})
    print("Checked", len(rows), "decisions")


if __name__ == "__main__":
    main()
