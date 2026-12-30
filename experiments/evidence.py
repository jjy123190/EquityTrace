"""Matched evidence audit: compare complete-information witnesses against the same totals."""

import csv
import json
from collections import defaultdict
from dataclasses import replace

from equitytrace.storage import ROOT, RESULTS, read_result
from equitytrace.engine import Case, UNIT, demo, paths, reference, solve, estimates


def old_runs():
    rows = defaultdict(list)
    with (ROOT / "data/search_runs.csv").open(encoding="utf-8-sig") as stream:
        for r in csv.DictReader(stream):
            rows[r["split"], int(r["budget"]), r["method"]].append(r)
    assert sum(map(len, rows.values())) == 3888
    table = {}
    for (split, budget, method), trials in rows.items():
        if budget == 8:
            table.setdefault(split, {})[method] = [
                sum(r["found"] == "True" and r["valid"] == "True" for r in trials),
                len(trials),
            ]
    return table


def perturb(cfg):
    base = demo()
    rows = []
    for target in [-1, 0, 1, 2, 3]:
        flags = [int(i != target) for i in range(4)]
        c = replace(base, outcome=flags)
        gold = reference(c)
        run = solve(c, paths(c), "gain", 4, cfg["prior"], cfg["strength"], True)
        order = list(run["history"][-1]["seen"])
        assert run["low"] <= gold <= run["high"] and len(order) == len(set(order))
        assert run["verdict"] == ("yes" if gold >= UNIT // 4 else "no")
        rows.append(
            dict(
                failed=target + 1,
                value=gold * 100 / UNIT,
                order=[i + 1 for i in order],
                cost=run["cost"],
                low=100 * run["low"] / UNIT,
                high=100 * run["high"] / UNIT,
            )
        )
    return rows


def matched(cfg):
    results = {}
    bins = defaultdict(lambda: [[0, 0.0, 0] for _ in range(10)])
    with (RESULTS / "queries.jsonl").open(encoding="utf8") as f, (RESULTS / "witnesses.tmp").open(
        "w", newline="", encoding="utf8"
    ) as target:
        writer = csv.writer(target)
        writer.writerow(
            [
                "id",
                "paths",
                "valid_paths",
                "max_pct",
                "sum_pct",
                "threshold_pct",
                "missed",
                "gain25",
                "mass25",
                "ga25",
            ]
        )
        for line in f:
            c = Case.load(json.loads(line))
            split = c.key.split("-")[0]
            routes = paths(c)
            valid = [w for r, w in routes if all(c.outcome[i] for i in r)]
            best = max(valid, default=0)
            total = reference(c)
            assert sum(valid) == total >= best
            row = results.setdefault(
                split,
                dict(
                    n=0,
                    positive=0,
                    single=0,
                    missed=0,
                    top2_missed=0,
                    gain_win=0,
                    mass_win=0,
                    both=0,
                    neither=0,
                    ga_win=0,
                    gain_over_ga=0,
                    miss_decided=0,
                ),
            )
            threshold = UNIT // 4
            missed = best < threshold <= total
            row["n"] += 1
            row["positive"] += total >= threshold
            row["single"] += best >= threshold
            row["missed"] += missed
            row["top2_missed"] += sum(sorted(valid, reverse=True)[:2]) < threshold <= total
            budget = sum(c.edges[i].cost for i in {j for r, _ in routes for j in r}) // 4
            answers = [
                solve(c, routes, m, budget, cfg["prior"], cfg["strength"], weights=cfg["ga"])[
                    "verdict"
                ]
                for m in ["gain", "mass", "ga"]
            ]
            a, b, g = [v != "wait" for v in answers]
            row["gain_win"] += a and not b
            row["mass_win"] += b and not a
            row["both"] += a and b
            row["neither"] += not (a or b)
            row["gain_over_ga"] += a and not g
            row["ga_win"] += g and not a
            row["miss_decided"] += missed and a
            for method, k in [("gain", cfg["strength"]), ("raw", 0)]:
                for p, y in zip(estimates(c, cfg["prior"], k), c.outcome, strict=True):
                    bucket = bins[split, method][min(9, int(10 * p))]
                    bucket[0] += 1
                    bucket[1] += p
                    bucket[2] += y
            writer.writerow(
                [
                    c.key,
                    len(routes),
                    len(valid),
                    best * 100 / UNIT,
                    total * 100 / UNIT,
                    25,
                    int(missed),
                    *answers,
                ]
            )
    (RESULTS / "witnesses.tmp").replace(RESULTS / "witnesses.csv")
    for (split, m), counts in bins.items():
        results[split]["ece_" + m] = round(
            sum(abs(b - c) for _, b, c in counts) / sum(n for n, _, _ in counts), 6
        )
    return results


if __name__ == "__main__":
    cfg = read_result('protocol.json')
    data = dict(search=old_runs(), counterfactual=perturb(cfg), paired=matched(cfg))
    print(data)
    (RESULTS / "evidence.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
