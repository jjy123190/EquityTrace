"""Budget sensitivity on the fourth batch, plus timing on two disclosed graphs."""

import csv
import json
import platform
import statistics
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter_ns

import unicom
from engine import UNIT, paths, reference, sample, solve
from experiment import BUDGETS, dump
from policy_eval import FRESH, RESULTS, savings_interval


METHODS = ('decisive', 'guarded')
WARMUP = 10
REPEATS = 101


def evaluate_graph(task):
    seed, split, graph, cfg = task
    rows = []
    for query in range(cfg['snapshots']):
        case = sample(seed, split, graph, query)
        routes = paths(case)
        full = sum(case.edges[i].cost for i in {i for path, _ in routes for i in path})
        truth = reference(case)
        for percent in BUDGETS:
            budget = full * percent // 100
            row = dict(batch=4, split=split, seed=seed, graph=graph, query=query,
                       id=case.key, full=full, budget_percent=percent, budget=budget, truth=truth)
            for method in (*METHODS, 'basic'):
                policy = 'guarded' if method == 'basic' else method
                result = solve(case, routes, policy, budget, cfg['prior'], cfg['strength'],
                               use_knapsack=method != 'basic')
                assert result['low'] <= truth <= result['high']
                row[method] = result['verdict']
                row[method + '_cost'] = result['cost']
                row[method + '_width'] = result['high'] - result['low']
            rows.append(row)
    return rows


def summarize(rows, original):
    # Match the full set of fourth-batch IDs at each budget and reconcile the original 25% run.
    baseline = {row['id']: row for row in original if int(row['batch']) == 4}
    assert len(baseline) == 1600
    groups = defaultdict(list)
    for row in rows:
        prior = baseline[row['id']]
        assert row['batch'] == 4 and row['id'] == f"{row['split']}-{row['seed']}-{row['graph']}-{row['query']}"
        assert row['truth'] == int(prior['truth'])
        assert row['budget'] == row['full'] * row['budget_percent'] // 100
        assert 0 <= row['guarded_cost'] <= row['basic_cost'] <= row['decisive_cost'] <= row['budget']
        assert 0 <= row['decisive_width'] <= row['basic_width'] <= row['guarded_width'] <= UNIT
        expected = 'yes' if row['truth'] >= UNIT // 4 else 'no'
        assert row['guarded'] == row['basic'] == row['decisive'] and row['guarded'] in ('wait', expected)
        if row['guarded'] != 'wait':
            assert row['guarded_cost'] == row['decisive_cost']
            assert row['guarded_width'] == row['decisive_width']
        if row['budget_percent'] == 25:
            assert row['budget'] == int(prior['budget'])
            for method in METHODS:
                assert int(row[method] != 'wait') == int(prior[method])
                for suffix in ('_cost', '_width'):
                    assert row[method + suffix] == int(prior[method + suffix])
        groups[row['budget_percent']].append(row)
    assert sorted(groups) == BUDGETS
    summary = []
    for percent in BUDGETS:
        group = groups[percent]
        assert len(group) == len(baseline) and {r['id'] for r in group} == baseline.keys()
        before = sum(r['decisive_cost'] for r in group)
        after = sum(r['guarded_cost'] for r in group)
        basic = sum(r['basic_cost'] for r in group)
        basic_increase = sum(r['basic_width'] - r['decisive_width'] for r in group)
        increase = sum(r['guarded_width'] - r['decisive_width'] for r in group)
        summary.append(dict(budget_percent=percent, n=len(group),
                            decided=sum(r['guarded'] != 'wait' for r in group),
                            stopped=sum(r['guarded_cost'] < r['decisive_cost'] for r in group),
                            decisive_cost=before, guarded_cost=after,
                            saved_percent=100 * (before - after) / before,
                            width_increase_pp=100 * increase / (UNIT * len(group)),
                            mean_saving=(before - after) / len(group),
                            saving_ci95=savings_interval(group),
                            basic_cost=basic,
                            basic_stopped=sum(r['basic_cost'] < r['decisive_cost'] for r in group),
                            basic_saved_percent=100 * (before - basic) / before,
                            basic_width_increase_pp=100 * basic_increase / (UNIT * len(group)),
                            knapsack_saved=basic - after,
                            knapsack_affected=sum(r['guarded_cost'] < r['basic_cost'] for r in group),
                            knapsack_mean_ci95=savings_interval(group, baseline='basic_cost')))
    return summary


def time_disclosures(cfg):
    # Measure solving a transcribed graph. File checks and construction are outside the timer.
    results = {}
    for key in unicom.REPORTS:
        unicom.source(key)
        case = unicom.example(key)
        truth = reference(case)
        costs = {}
        for method in METHODS:
            costs[method] = [solve(case, paths(case), method, budget, cfg['prior'], cfg['strength'])['cost']
                             for budget in range(1, 7)]
        samples = {method: [] for method in METHODS}
        for iteration in range(WARMUP + REPEATS):
            order = METHODS if iteration % 2 == 0 else reversed(METHODS)
            for method in order:
                start = perf_counter_ns()
                result = solve(case, paths(case), method, 6, cfg['prior'], cfg['strength'])
                elapsed = perf_counter_ns() - start
                assert result['verdict'] == 'yes' and result['low'] == result['high'] == truth
                if iteration >= WARMUP:
                    samples[method].append(elapsed)
        medians = {method: statistics.median(values) / 1000 for method, values in samples.items()}
        results[key] = dict(costs_at_budgets_1_to_6=costs, samples_ns=samples, median_us=medians)
    return dict(platform=platform.system() + ' ' + platform.release(), python=platform.python_version(),
                budget=6, threshold_percent=50, warmup=WARMUP, repeats=REPEATS, reports=results)


def verify(original, cfg):
    with (RESULTS / 'early_stop_pairs.csv').open(encoding='utf8', newline='') as stream:
        text_fields = {'id', 'split', 'basic', *METHODS}
        rows = [{key: val if key in text_fields else int(val) for key, val in row.items()}
                for row in csv.DictReader(stream)]
    assert summarize(rows, original) == json.loads((RESULTS / 'early_stop.json').read_text(encoding='utf8'))
    timing = json.loads((RESULTS / 'unicom_timing.json').read_text(encoding='utf8'))
    assert (timing['warmup'], timing['repeats'], timing['budget'], timing['threshold_percent']) == (WARMUP, REPEATS, 6, 50)
    assert timing['reports'].keys() == unicom.REPORTS.keys()
    for key, report in timing['reports'].items():
        case = unicom.example(key)
        for method in METHODS:
            samples = report['samples_ns'][method]
            assert len(samples) == REPEATS and min(samples) > 0
            assert statistics.median(samples) / 1000 == report['median_us'][method]
            for budget in range(1, 7):
                run = solve(case, paths(case), method, budget, cfg['prior'], cfg['strength'])
                assert run['cost'] == report['costs_at_budgets_1_to_6'][method][budget - 1] == budget
                assert run['verdict'] == ('yes' if budget == 6 else 'wait')
    print('Verified 8,000 three-way budget comparisons, the 25% overlap and both annual-report timing records.')


def main():
    cfg = json.loads((RESULTS / 'protocol.json').read_text(encoding='utf8'))
    tasks = [(seed, split, graph, cfg) for seed in FRESH for split in ('test', 'shift')
             for graph in range(cfg[split])]
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = [row for graph_rows in pool.map(evaluate_graph, tasks) for row in graph_rows]
    with (RESULTS / 'policy_pairs.csv').open(encoding='utf8', newline='') as stream:
        summary = summarize(rows, csv.DictReader(stream))
    timing = time_disclosures(cfg)
    with NamedTemporaryFile('w', encoding='utf8', newline='', dir=RESULTS, delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    Path(stream.name).replace(RESULTS / 'early_stop_pairs.csv')
    dump(RESULTS / 'early_stop.json', summary)
    dump(RESULTS / 'unicom_timing.json', timing)
    for group in summary:
        print(group)
    for key, report in timing['reports'].items():
        print(key, report['median_us'])


if __name__ == '__main__':
    main()
