"""复算论文表2至表4与同图案例。Python 3.10+，仅依赖项目源码和标准库。"""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from engine import Case, EXTRA_METHODS, UNIT, paths, reference, sample, solve
from experiment import paired
from budget_audit import minimum_certificate, read_trials


RESULTS = Path(__file__).resolve().parent / 'results'
REPLICATION_SEEDS = [1113, 1227, 1349, 1461, 1587]
ORIGINAL = ('mass', 'ga', 'gain')
HOLDOUT_SEEDS = [2113, 2227, 2349, 2461, 2587]
EXTRA = tuple(EXTRA_METHODS)


def evaluate(case, cfg, frozen=None):
    routes = paths(case)
    relevant = {i for route, _ in routes for i in route}
    full = sum(case.edges[i].cost for i in relevant)
    budget = full // 4
    threshold = UNIT // 4
    assert case.threshold == 25
    answers = {}
    for method in ORIGINAL + EXTRA:
        answers[method] = solve(case, routes, method, budget, cfg['prior'], cfg['strength'],
                                weights=cfg['ga'])

    truth = reference(case)
    best = max((w for route, w in routes if all(case.outcome[i] for i in route)), default=0)
    category = 'negative' if truth < threshold else 'single' if best >= threshold else 'multi'
    split, seed, graph, query = case.key.split('-')
    row = dict(id=case.key, split=split, seed=seed, graph=graph, query=query,
               category=category, budget=budget, truth=truth)
    for method, result in answers.items():
        low, high = result['low'], result['high']
        assert low <= truth <= high and result['cost'] <= budget
        correct = int(low >= threshold or high < threshold)
        row[method] = dict(correct=correct, cost=result['cost'], low=low, high=high)
        if frozen is not None and method in ORIGINAL:
            assert all(int(frozen[method][k]) == v for k, v in row[method].items())
    # First divergence means immediate termination. Both resolved => no higher cost.
    if row['gain']['correct']:
        assert row['decisive']['correct']
        assert row['decisive']['cost'] <= row['gain']['cost']
    if case.key in ('test-227-17-1', 'test-227-17-3', 'test-349-22-0', 'test-349-22-7'):
        minimum, witness = minimum_certificate(case, routes, full)
        row['certificate'] = dict(cost=minimum, edges=[i + 1 for i in witness])
    return row


def read_index(filename):
    with (RESULTS / filename).open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    indexed = {row['id']: row for row in rows}
    assert len(indexed) == len(rows)
    return indexed


def decompose(rows):
    witnesses = read_index('witnesses.csv')
    deferred = read_index('budget_audit.csv')
    assert len(rows) == len(witnesses) == len({r['id'] for r in rows})
    assert deferred.keys() == {r['id'] for r in rows if not r['gain']['correct']}
    counts = defaultdict(Counter)
    for row in rows:
        key = row['id']
        assert int(witnesses[key]['missed']) == (row['category'] == 'multi')
        group = counts[row['split'] + '_' + row['category']]
        group['n'] += 1
        if key not in deferred:
            group['decided'] += 1
        elif int(deferred[key]['min_cost']) > row['budget']:
            group['over_budget'] += 1
            assert not deferred[key]['other_deciding_methods']
        else:
            group['feasible_wait'] += 1
            group['other_decided'] += bool(deferred[key]['other_deciding_methods'])
    for group in counts.values():
        group['ceiling'] = group['decided'] + group['feasible_wait']
        assert group['ceiling'] + group['over_budget'] == group['n']
    fields = ('n', 'decided', 'over_budget', 'feasible_wait', 'other_decided', 'ceiling')
    return {key: {f: count[f] for f in fields} for key, count in counts.items()}


def aggregate(rows):
    def series(method):
        return [dict(seed=r['seed'], graph=r['graph'], query=r['query'],
                     correct=r[method]['correct']) for r in rows]

    summary = {'n': len(rows)}
    for method in ORIGINAL + EXTRA:
        counts = Counter(r['category'] for r in rows if r[method]['correct'])
        wins = sum(r[method]['correct'] > r['gain']['correct'] for r in rows)
        losses = sum(r[method]['correct'] < r['gain']['correct'] for r in rows)
        summary[method] = dict(decided=sum(counts.values()), by_type=dict(counts),
                               wins_vs_gain=wins, losses_vs_gain=losses,
                               delta_ci_vs_gain=paired(series(method), series('gain')),
                               gain_minus_method_ci=paired(series('gain'), series(method)))
    common = [r for r in rows if r['gain']['correct']]
    summary['common_cost'] = dict(
        saved=sum(r['gain']['cost'] - r['decisive']['cost'] for r in common),
        reduced=sum(r['gain']['cost'] > r['decisive']['cost'] for r in common),
        increased=sum(r['gain']['cost'] < r['decisive']['cost'] for r in common),
    )
    summary['total_cost'] = {m: sum(r[m]['cost'] for r in rows) for m in ORIGINAL + EXTRA}
    return summary


def main():
    cfg = json.loads((RESULTS / 'protocol.json').read_text(encoding='utf8'))
    seeds = cfg['seeds'] + REPLICATION_SEEDS + HOLDOUT_SEEDS
    assert len(seeds) == len(set(seeds))
    frozen = read_trials()
    with (RESULTS / 'queries.jsonl').open(encoding='utf8') as stream:
        original = []
        for line in stream:
            case = Case.load(json.loads(line))
            original.append(evaluate(case, cfg, frozen.pop(case.key)))
    assert not frozen
    report = dict(table2=decompose(original), seeds=REPLICATION_SEEDS,
                  holdout_seeds=HOLDOUT_SEEDS, table3={}, table4={})
    trials = list(original)
    for split in ('test', 'shift'):
        old = [r for r in original if r['split'] == split]
        report['table3'][split] = aggregate(old)
        for seeds, table, key in ((REPLICATION_SEEDS, 'table3', split + '_new'),
                                  (HOLDOUT_SEEDS, 'table4', split)):
            new = [evaluate(sample(seed, split, graph, query), cfg)
                   for seed in seeds for graph in range(cfg[split])
                   for query in range(cfg['snapshots'])]
            assert len(old) == len(new)
            report[table][key] = aggregate(new)
            trials.extend(new)
    assert len({r['id'] for r in trials}) == len(trials) == 4800
    for table in ('table3', 'table4'):
        for key, group in report[table].items():
            print(table, key, {m: group[m]['decided'] for m in ORIGINAL + EXTRA})
            print('decisive vs gain:', group['decisive'], group['common_cost'], group['total_cost'])
    report['trials'] = trials
    tmp = NamedTemporaryFile('w', encoding='utf8', dir=RESULTS, delete=False)
    temp = Path(tmp.name)
    try:
        with tmp:
            json.dump(report, tmp, ensure_ascii=False, separators=(',', ':'))
        temp.replace(RESULTS / 'supplement.json')
    finally:
        temp.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
