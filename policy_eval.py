"""Paired comparison of decision retention, early stopping and residual uncertainty."""

import csv
import json
import random
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from engine import UNIT, paths, reference, sample, solve
from experiment import dump
from supplement import HOLDOUT_SEEDS, REPLICATION_SEEDS


RESULTS = Path(__file__).resolve().parent / 'results'
FRESH = (3113, 3227, 3349, 3461, 3587)
ORIGINAL = ('mass', 'mass_per_cost', 'immediate', 'ga', 'gain', 'decision_first', 'decisive')
STOP_PAIRS = (('gain', 'gain_stop'), ('decisive', 'guarded'))
STRATEGIES = ORIGINAL + ('gain_stop', 'guarded')


def check_pairs(row):
    for base, stopped in STOP_PAIRS:
        assert row[stopped] == row[base]
        assert row[stopped + '_cost'] <= row[base + '_cost'] <= row['budget']
        assert row[stopped + '_width'] >= row[base + '_width']
        if row[base]:
            assert row[stopped + '_cost'] == row[base + '_cost']
            assert row[stopped + '_width'] == row[base + '_width']
    assert row['decisive'] >= row['gain']
    if row['gain']:
        assert row['guarded_cost'] <= row['gain_cost']


def evaluate_graph(task):
    batch, seed, split, graph, cfg = task
    rows = []
    for q in range(cfg['snapshots']):
        case = sample(seed, split, graph, q)
        routes = paths(case)
        budget = sum(case.edges[i].cost for i in {i for r, _ in routes for i in r}) // 4
        truth = reference(case)
        expected = 'yes' if truth >= UNIT // 4 else 'no'
        row = dict(batch=batch, split=split, seed=seed, graph=graph, query=q, id=case.key,
                   budget=budget, truth=truth)
        for method in STRATEGIES:
            result = solve(case, routes, method, budget, cfg['prior'], cfg['strength'], weights=cfg['ga'])
            assert result['verdict'] in ('wait', expected)
            assert result['low'] <= truth <= result['high'] and result['cost'] <= budget
            row[method] = int(result['verdict'] != 'wait')
            row[method + '_cost'] = result['cost']
            if method in ('gain', 'gain_stop', 'decisive', 'guarded'):
                row[method + '_width'] = result['high'] - result['low']
        check_pairs(row)
        rows.append(row)
    return rows


def savings_interval(rows, *, baseline='decisive_cost', comparison='guarded_cost'):
    # Resample whole graphs within each batch and distribution, retaining all eight paired outcomes.
    cells = defaultdict(lambda: defaultdict(list))
    for r in rows:
        groups = cells[r['batch'], r['split']]
        groups[r['seed'], r['graph']].append(r[baseline] - r[comparison])
    strata = [[sum(group) for group in groups.values()] for groups in cells.values()]
    rng = random.Random(8821)
    estimates = sorted(sum(sum(rng.choices(cell, k=len(cell))) for cell in strata) / len(rows)
                       for _ in range(2000))
    return [round(estimates[i], 5) for i in (49, 1949)]


def summarize(rows):
    methods = {}
    for method in STRATEGIES:
        methods[method] = dict(decided=sum(r[method] for r in rows),
                               added=sum(r[method] > r['gain'] for r in rows),
                               lost=sum(r[method] < r['gain'] for r in rows),
                               cost=sum(r[method + '_cost'] for r in rows))
    stopped = [r for r in rows if r['guarded_cost'] < r['decisive_cost']]
    savings = methods['decisive']['cost'] - methods['guarded']['cost']
    no_priority = methods['gain']['cost'] - methods['gain_stop']['cost']
    factorial = dict(
        stopping_without_priority=no_priority,
        stopping_with_priority=savings,
        priority_without_stopping=methods['gain']['cost'] - methods['decisive']['cost'],
        priority_with_stopping=methods['gain_stop']['cost'] - methods['guarded']['cost'],
        interaction=no_priority - savings,
        stopping_without_priority_ci95=savings_interval(rows, baseline='gain_cost', comparison='gain_stop_cost'),
        priority_without_stopping_ci95=savings_interval(rows, baseline='gain_cost', comparison='decisive_cost'),
        graphs_saving=len({(r['batch'], r['split'], r['seed'], r['graph']) for r in stopped}),
    )
    return dict(n=len(rows), methods=methods, earlier_stops=len(stopped), saved=savings,
                mean_saving=savings / len(rows), saving_ci95=savings_interval(rows), factorial=factorial,
                width_increase_pp=mean(r['guarded_width'] - r['decisive_width'] for r in rows) * 100 / UNIT)


def report(rows):
    return dict(fresh_seeds=list(FRESH), threshold_percent=25, budget_percent=25,
                previous=summarize([r for r in rows if r['batch'] < 4]),
                fresh=summarize([r for r in rows if r['batch'] == 4]),
                by_batch={str(i): summarize([r for r in rows if r['batch'] == i]) for i in range(1, 5)})


def validate(rows, cfg):
    batches = (cfg['seeds'], REPLICATION_SEEDS, HOLDOUT_SEEDS, FRESH)
    expected = {(batch, f'{sp}-{seed}-{i}-{q}') for batch, seeds in enumerate(batches, 1)
                for seed in seeds for sp in ('test', 'shift') for i in range(cfg[sp])
                for q in range(cfg['snapshots'])}
    assert len(expected) == len(rows) == 6400
    assert {(r['batch'], r['id']) for r in rows} == expected
    archive = json.loads((RESULTS / 'supplement.json').read_text(encoding='utf8'))
    saved = {r['id']: r for r in archive['trials']}
    for row in rows:
        assert row['id'] == f"{row['split']}-{row['seed']}-{row['graph']}-{row['query']}"
        check_pairs(row)
        if row['batch'] == 4:
            continue
        old = saved.pop(row['id'])
        assert old['truth'] == row['truth'] and old['budget'] == row['budget']
        for method in ORIGINAL:
            assert row[method] == old[method]['correct']
            assert row[method + '_cost'] == old[method]['cost']
    assert not saved


def main():
    cfg = json.loads((RESULTS / 'protocol.json').read_text(encoding='utf8'))
    batches = (cfg['seeds'], REPLICATION_SEEDS, HOLDOUT_SEEDS, FRESH)
    tasks = [(batch, seed, split, graph, cfg) for batch, seeds in enumerate(batches, 1)
             for seed in seeds for split in ('test', 'shift') for graph in range(cfg[split])]
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = [r for group in pool.map(evaluate_graph, tasks) for r in group]
    validate(rows, cfg)
    data = report(rows)
    with NamedTemporaryFile('w', encoding='utf8', newline='', dir=RESULTS, delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    Path(stream.name).replace(RESULTS / 'policy_pairs.csv')
    dump(RESULTS / 'policy_eval.json', data)
    for key in ('previous', 'fresh'):
        print(key, data[key])


if __name__ == '__main__':
    main()
