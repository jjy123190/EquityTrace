"""Measure the effect of omitted candidate relations on threshold decisions."""

from __future__ import annotations

import json
import random
from collections import defaultdict

from equitytrace.storage import RESULTS, read_result
from equitytrace.engine import Case, EXTRA_METHODS, METHODS, SOURCES, UNIT, paths, reference, sample, solve

PROTOCOL = read_result('protocol.json')


OMISSION_RATES = (0.0, 0.05, 0.10, 0.20)
METHODS_TO_COMPARE = ("gain", "decisive")
COMPLETENESS_MODES = ("assumed_complete", "unverified")
GRAPHS_PER_SEED = 50


def incomplete_case(case: Case, random_values: list[float], omission_rate: float) -> Case:
    kept_indices = [
        index
        for index, random_value in enumerate(random_values)
        if random_value >= omission_rate
    ]
    return Case(
        key=f"{case.key}-omission-{omission_rate:.2f}",
        edges=[case.edges[index] for index in kept_indices],
        outcome=[case.outcome[index] for index in kept_indices],
        counts=case.counts,
        threshold=case.threshold,
        start=case.start,
        target=case.target,
    )


def omission_audit() -> dict:
    observations = defaultdict(list)
    seeds = PROTOCOL["seeds"]

    for seed in seeds:
        for graph_index in range(GRAPHS_PER_SEED):
            full_case = sample(seed, "omission-stress", graph_index, 0)
            true_value = reference(full_case)
            true_positive = true_value >= full_case.threshold * (UNIT // 100)
            omission_rng = random.Random(full_case.key + "-candidate-omission")
            random_values = [omission_rng.random() for _ in full_case.edges]

            for omission_rate in OMISSION_RATES:
                partial_case = incomplete_case(full_case, random_values, omission_rate)
                candidate_paths = paths(partial_case)
                observed_edges = {edge for route, _ in candidate_paths for edge in route}
                realized_omission = 1 - len(partial_case.edges) / max(1, len(full_case.edges))

                for method in METHODS_TO_COMPARE:
                    for completeness_mode in COMPLETENESS_MODES:
                        unmodeled_upper = UNIT if completeness_mode == "unverified" else 0
                        result = solve(
                            partial_case,
                            candidate_paths,
                            method,
                            sum(partial_case.edges[index].cost for index in observed_edges) // 4,
                            PROTOCOL["prior"],
                            PROTOCOL["strength"],
                            weights=PROTOCOL["ga"],
                            unmodeled_upper=unmodeled_upper,
                        )
                        false_yes = result["verdict"] == "yes" and not true_positive
                        false_no = result["verdict"] == "no" and true_positive
                        interval_contains_truth = result["low"] <= true_value <= result["high"]
                        if completeness_mode == "unverified":
                            assert interval_contains_truth
                            assert not false_yes and not false_no
                        if omission_rate == 0 and completeness_mode == "assumed_complete":
                            assert interval_contains_truth and not false_yes and not false_no
                        observations[(omission_rate, method, completeness_mode)].append(
                            {
                                "false_yes": int(false_yes),
                                "false_no": int(false_no),
                                "decided": int(result["verdict"] != "wait"),
                                "interval_contains_truth": int(interval_contains_truth),
                                "realized_omission": realized_omission,
                                "truth_positive": int(true_positive),
                            }
                        )

    rows = []
    for omission_rate in OMISSION_RATES:
        for method in METHODS_TO_COMPARE:
            for completeness_mode in COMPLETENESS_MODES:
                cases = observations[(omission_rate, method, completeness_mode)]
                positives = sum(case["truth_positive"] for case in cases)
                false_yes = sum(case["false_yes"] for case in cases)
                false_no = sum(case["false_no"] for case in cases)
                rows.append(
                    {
                        "omission_rate": omission_rate,
                        "method": method,
                        "completeness_mode": completeness_mode,
                        "n": len(cases),
                        "positive_cases": positives,
                        "mean_realized_omission": round(
                            sum(case["realized_omission"] for case in cases) / len(cases), 6
                        ),
                        "decided": sum(case["decided"] for case in cases),
                        "false_yes": false_yes,
                        "false_no": false_no,
                        "false_no_rate_among_positive": round(false_no / max(1, positives), 6),
                        "interval_contains_truth": sum(
                            case["interval_contains_truth"] for case in cases
                        ),
                    }
                )

    return {
        "scope": "uniform random omission of candidate edges from independently generated test graphs",
        "assumption": "The omitted edges remain present in the hidden full graph and retain their generated states.",
        "threshold_percent": 25,
        "seeds": seeds,
        "graphs_per_seed": GRAPHS_PER_SEED,
        "graphs_per_omission_rate": len(seeds) * GRAPHS_PER_SEED,
        "methods": [
            METHODS[method] if method in METHODS else EXTRA_METHODS[method]
            for method in METHODS_TO_COMPARE
        ],
        "completeness_modes": list(COMPLETENESS_MODES),
        "rates": list(OMISSION_RATES),
        "results": rows,
    }


def without_source(case: Case, source_index: int) -> Case:
    kept_indices = [
        index for index, edge in enumerate(case.edges) if edge.src != source_index
    ]
    return Case(
        key=f"{case.key}-source-{source_index}",
        edges=[case.edges[index] for index in kept_indices],
        outcome=[case.outcome[index] for index in kept_indices],
        counts=case.counts,
        threshold=case.threshold,
        start=case.start,
        target=case.target,
    )


def source_class_omission_audit() -> dict:
    observations = defaultdict(list)
    seeds = PROTOCOL["seeds"]

    for source_index, source_name in enumerate(SOURCES):
        for seed in seeds:
            for graph_index in range(GRAPHS_PER_SEED):
                full_case = sample(seed, "source-class-omission", graph_index, 0)
                true_value = reference(full_case)
                true_positive = true_value >= full_case.threshold * (UNIT // 100)
                partial_case = without_source(full_case, source_index)
                candidate_paths = paths(partial_case)
                observed_edges = {edge for route, _ in candidate_paths for edge in route}
                realized_omission = 1 - len(partial_case.edges) / max(1, len(full_case.edges))

                for method in METHODS_TO_COMPARE:
                    for completeness_mode in COMPLETENESS_MODES:
                        unmodeled_upper = UNIT if completeness_mode == "unverified" else 0
                        result = solve(
                            partial_case,
                            candidate_paths,
                            method,
                            sum(partial_case.edges[index].cost for index in observed_edges) // 4,
                            PROTOCOL["prior"],
                            PROTOCOL["strength"],
                            weights=PROTOCOL["ga"],
                            unmodeled_upper=unmodeled_upper,
                        )
                        false_yes = result["verdict"] == "yes" and not true_positive
                        false_no = result["verdict"] == "no" and true_positive
                        interval_contains_truth = result["low"] <= true_value <= result["high"]
                        if completeness_mode == "unverified":
                            assert interval_contains_truth
                            assert not false_yes and not false_no
                        observations[(source_name, method, completeness_mode)].append(
                            {
                                "false_yes": int(false_yes),
                                "false_no": int(false_no),
                                "decided": int(result["verdict"] != "wait"),
                                "interval_contains_truth": int(interval_contains_truth),
                                "realized_omission": realized_omission,
                                "truth_positive": int(true_positive),
                            }
                        )

    rows = []
    for source_name in SOURCES:
        for method in METHODS_TO_COMPARE:
            for completeness_mode in COMPLETENESS_MODES:
                cases = observations[(source_name, method, completeness_mode)]
                positives = sum(case["truth_positive"] for case in cases)
                false_yes = sum(case["false_yes"] for case in cases)
                false_no = sum(case["false_no"] for case in cases)
                rows.append(
                    {
                        "source": source_name,
                        "method": method,
                        "completeness_mode": completeness_mode,
                        "n": len(cases),
                        "positive_cases": positives,
                        "mean_realized_omission": round(
                            sum(case["realized_omission"] for case in cases) / len(cases), 6
                        ),
                        "decided": sum(case["decided"] for case in cases),
                        "false_yes": false_yes,
                        "false_no": false_no,
                        "false_no_rate_among_positive": round(false_no / max(1, positives), 6),
                        "interval_contains_truth": sum(
                            case["interval_contains_truth"] for case in cases
                        ),
                    }
                )

    return {
        "scope": "remove every candidate edge assigned to one source category from each independently generated test graph",
        "assumption": "The removed edges remain present in the hidden full graph and retain their generated states.",
        "sources": SOURCES,
        "graphs_per_source": len(seeds) * GRAPHS_PER_SEED,
        "methods": [
            METHODS[method] if method in METHODS else EXTRA_METHODS[method]
            for method in METHODS_TO_COMPARE
        ],
        "completeness_modes": list(COMPLETENESS_MODES),
        "results": rows,
    }


def main() -> None:
    result = omission_audit()
    result["source_class_omission"] = source_class_omission_audit()
    path = RESULTS / "robustness.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
