"""Reproduce the interval-loss and annual-report page analyses with Python 3.10+."""

import csv
import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
if not (PROJECT / 'engine.py').is_file():
    PROJECT = HERE.parent / 'EquityTrace'
if not (PROJECT / 'engine.py').is_file():
    PROJECT = HERE.parent.parent / 'EquityTrace'
sys.path.insert(0, str(PROJECT))

from engine import UNIT, budget_bounds, paths, reference, sample, solve
from policy_eval import FRESH, RESULTS, savings_interval


# Keep the fourth-batch analysis exploratory. Use new seeds for the fixed grid.
FIFTH = (4113, 4227, 4349, 4461, 4587)
LIMITS = (0, 1, 5, 10, 100)  # percentage points; 100 permits every original stop
POINT = UNIT // 100

# Printed pages, in filing_costs.json edge order. For a share-derived edge,
# both the holder's share count and the outstanding share count are checked.
PAGES = {
    'unicom2024': [(3,)] * 6,
    'unicom2025': [(3,)] * 6,
    'airchina2025': [(62,), (60, 61), (60, 61)],
    'ceair2025': [(89,), (89,), (86, 89), (87, 89), (87, 89)],
    'cosco2025': [(87,)] * 4 + [(82, 85)] * 4,
    'sinotrans2025': [(157,)] * 3 + [(150, 153)] * 4,
    'coscodev2025': [(77,), (77,), (74,), (74,), (74, 75)],
    'cmb2025': [(115,)] * 17,
}


def read_result(name):
    return json.loads((RESULTS / name).read_text(encoding='utf8'))


def stop_candidates(routes, edges, budget, threshold, history):
    """Each stopping decision uses the current prefix only, before the next observation."""
    for step in history:
        if step['choice'] is None:
            yield UNIT, step
            return
        seen = step['seen']
        pending = []
        for route, weight in routes:
            if any(seen.get(i) == 0 for i in route):
                continue
            missing = tuple(i for i in route if i not in seen)
            if missing:
                pending.append((missing, weight))
        remaining = budget - step['cost']
        y, z = budget_bounds(pending, edges, remaining, step['low'], 0)
        if y < threshold <= z:
            width = step['high'] - step['low']
            max_loss = width - (z - y)
            assert 0 <= max_loss <= width
            yield max_loss, step


def evaluate_graph(job):
    batch, seed, split, graph, cfg = job
    records = []
    for query in range(cfg['snapshots']):
        case = sample(seed, split, graph, query)
        routes = paths(case)
        relevant = {i for path, _ in routes for i in path}
        budget = sum(case.edges[i].cost for i in relevant) // 4
        args = budget, cfg['prior'], cfg['strength']
        baseline = solve(case, routes, 'decisive', *args, explain=True)
        truth = reference(case)
        threshold = case.threshold * POINT
        assert baseline['verdict'] in ('wait', 'yes' if truth >= threshold else 'no')
        # The no-stop run has exactly the same choices up to a stop. Save the
        # first eligible prefix for every limit without consulting future outcomes.
        choices = {}
        for bound, step in stop_candidates(routes, case.edges, budget, threshold, baseline['history']):
            for limit in LIMITS:
                if step['choice'] is None or bound <= limit * POINT:
                    choices.setdefault(limit, step)
            if len(choices) == len(LIMITS):
                break
        row = dict(batch=batch, split=split, seed=seed, graph=graph, id=case.key,
                   budget=budget, truth=truth, verdict=baseline['verdict'],
                   decisive_cost=baseline['cost'], low=baseline['low'], high=baseline['high'])
        previous = baseline
        for limit in LIMITS:
            step = choices[limit]
            # Cross-check the paper's prefix replay against the interactive solver.
            online = solve(case, routes, 'guarded', *args, max_widening_pp=limit)
            for field in ('low', 'high', 'cost', 'verdict'):
                assert online[field] == step[field], (case.key, limit, field)
            assert step['verdict'] == baseline['verdict']
            assert 0 <= step['cost'] <= previous['cost'] <= budget
            assert step['low'] <= previous['low'] <= truth <= previous['high'] <= step['high']
            loss = (step['high'] - step['low']) - (baseline['high'] - baseline['low'])
            assert 0 <= loss <= limit * POINT
            row[f'cost_{limit}'] = step['cost']
            row[f'low_{limit}'] = step['low']
            row[f'high_{limit}'] = step['high']
            previous = step
        records.append(row)
    return records


def summarize(rows):
    total = sum(r['decisive_cost'] for r in rows)
    deferred = [r for r in rows if r['verdict'] == 'wait']
    output = dict(n=len(rows), decided=len(rows) - len(deferred), baseline=total, limits=[])
    for limit in LIMITS:
        cost = f'cost_{limit}'
        losses = {r['id']: r[f'high_{limit}'] - r[f'low_{limit}'] - (r['high'] - r['low'])
                  for r in deferred}
        saved = total - sum(r[cost] for r in rows)
        output['limits'].append(dict(
            limit_pp=limit, saved=saved, saved_percent=100 * saved / total,
            mean_saving_ci95=savings_interval(rows, comparison=cost),
            stopped=sum(r[cost] < r['decisive_cost'] for r in rows),
            wider=sum(x > 0 for x in losses.values()), over_10_pp=sum(x > 10 * POINT for x in losses.values()),
            mean_wait_pp=sum(losses.values()) / len(deferred) / POINT,
            mean_all_pp=sum(losses.values()) / len(rows) / POINT,
            max_pp=max(losses.values()) / POINT, max_id=max(losses, key=losses.get)))
    return output


def verify_fourth(rows):
    with (RESULTS / 'early_stop_pairs.csv').open(encoding='utf8', newline='') as stream:
        stored = {r['id']: r for r in csv.DictReader(stream) if r['budget_percent'] == '25'}
    assert len(rows) == len(stored) == len({r['id'] for r in rows}) == 1600
    for row in rows:
        ref = stored[row['id']]
        assert row['verdict'] == ref['decisive'] == ref['guarded']
        assert row['decisive_cost'] == int(ref['decisive_cost'])
        assert row['cost_100'] == int(ref['guarded_cost'])
        assert row['high'] - row['low'] == int(ref['decisive_width'])
        assert row['high_100'] - row['low_100'] == int(ref['guarded_width'])


def page_replay():
    rows = []
    for item in read_result('filing_costs.json')['graphs']:
        mapping = PAGES[item['key']]
        assert len(mapping) == len(item['links'])
        assert all(set(pages) <= set(item['pages']) for pages in mapping)
        for group in item['groups']:
            for run in group['runs']:
                before, after = run['baseline_checked'], run['checked']
                assert before[:len(after)] == after
                row = dict(key=item['key'], threshold=group['threshold'], pricing=group['pricing'],
                           budget=run['budget'], verdict=run['verdict'])
                for name, order in [('before', before), ('after', after)]:
                    assert all(1 <= i <= len(mapping) for i in order)
                    pages = sorted({page for i in order for page in mapping[i - 1]})
                    row[name + '_edges'] = len(order)
                    row[name + '_pages'] = len(pages)
                    row[name + '_list'] = ' '.join(map(str, pages))
                rows.append(row)
    assert len(rows) == 456
    return rows


def page_summary(rows):
    return dict(n=len(rows), fewer_edges=sum(r['before_edges'] > r['after_edges'] for r in rows),
                fewer_pages=sum(r['before_pages'] > r['after_pages'] for r in rows),
                **{key: sum(r[key] for r in rows) for key in
                   ('before_edges', 'after_edges', 'before_pages', 'after_pages')})


def write_result(name, data):
    with NamedTemporaryFile('w', dir=HERE, encoding='utf8', newline='', delete=False) as stream:
        if name.endswith('.csv'):
            writer = csv.DictWriter(stream, fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)
        else:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write('\n')
    Path(stream.name).replace(HERE / name)


def main():
    if not __debug__:
        raise RuntimeError('请使用默认 Python 设置运行，需启用断言进行逐题核对。')
    cfg = read_result('protocol.json')
    jobs = [(batch, seed, split, graph, cfg) for batch, seeds in [(4, FRESH), (5, FIFTH)]
            for seed in seeds for split in ('test', 'shift') for graph in range(cfg[split])]
    batches = defaultdict(list)
    with ProcessPoolExecutor(max_workers=4) as pool:
        for group in pool.map(evaluate_graph, jobs):
            batches[group[0]['batch']].extend(group)
    verify_fourth(batches[4])
    assert len({r['id'] for r in batches[4] + batches[5]}) == 3200
    report = {f'batch_{k}': summarize(rows) for k, rows in batches.items()}
    pages = page_replay()
    report['pages'] = page_summary(pages)
    report['by_filing'] = {k: page_summary([r for r in pages if r['key'] == k]) for k in PAGES}
    write_result('width_pairs.csv', batches[4] + batches[5])
    write_result('page_pairs.csv', pages)
    write_result('tradeoff.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
