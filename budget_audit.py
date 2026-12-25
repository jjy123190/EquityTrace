"""Offline certificate audit for the 25% budget, using only the saved test inputs.

Run with `python -B -X utf8 budget_audit.py`. The search sees the true edge
states solely to diagnose deferrals. Its choices are never fed to a policy.
"""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from engine import Case, METHODS, UNIT, paths, reference, solve


RESULTS = Path(__file__).resolve().parent / 'results'


def positive_certificate(routes, costs, budget, threshold):
    """Select valid paths with enough weight, paying shared edges just once."""
    candidates = sorted(routes, key=lambda route: route[1], reverse=True)

    def search(remaining, chosen, balance, deficit):
        if deficit <= 0:
            return chosen
        affordable = []
        for route, weight in remaining:
            extra = sum(costs[i] for i in route - chosen)
            if extra <= balance:
                affordable.append((route, weight, extra))
        if sum(weight for _, weight, _ in affordable) < deficit:
            return None
        for index, (route, weight, extra) in enumerate(affordable):
            rest = [(r, w) for r, w, _ in affordable[index + 1:]]
            found = search(rest, chosen | route, balance - extra, deficit - weight)
            if found is not None:
                return found
        return None

    return search(candidates, frozenset(), budget, threshold)


def negative_certificate(routes, costs, budget, threshold):
    """Select failed edges until the weight of all unblocked paths is below threshold."""
    def search(open_routes, available, balance):
        if sum(w for _, w in open_routes) < threshold:
            return frozenset()
        affordable = {i for i in available if costs[i] <= balance}
        unavoidable = sum(w for blockers, w in open_routes if blockers.isdisjoint(affordable))
        if unavoidable >= threshold:
            return None
        impact = Counter()
        for blockers, weight in open_routes:
            for i in blockers & affordable:
                impact[i] += weight
        edge = max(impact, key=lambda i: (impact[i] / costs[i], -i))
        others = affordable - {edge}
        remaining = [(r, w) for r, w in open_routes if edge not in r]
        found = search(remaining, others, balance - costs[edge])
        if found is not None:
            return found | {edge}
        return search(open_routes, others, balance)

    return search(routes, set().union(*(r for r, _ in routes)), budget)


def evidence_bounds(routes, valid, selected):
    known_valid = selected & valid
    failed = selected - valid
    low = sum(w for r, w in routes if known_valid.issuperset(r))
    high = sum(w for r, w in routes if failed.isdisjoint(r))
    return low, high


def certificate(case, routes, budget):
    threshold = case.threshold * (UNIT // 100)
    costs = [edge.cost for edge in case.edges]
    valid = {i for i, state in enumerate(case.outcome) if state}
    active = [(frozenset(r), w) for r, w in routes if valid.issuperset(r)]
    total = sum(w for _, w in active)
    if total >= threshold:
        selected = positive_certificate(active, costs, budget, threshold)
    else:
        blockers = [(frozenset(r) - valid, w) for r, w in routes]
        selected = negative_certificate(blockers, costs, budget, threshold)
    if selected is None:
        return None
    assert sum(costs[i] for i in selected) <= budget
    low, high = evidence_bounds(routes, valid, selected)
    assert low <= total <= high and (low >= threshold or high < threshold)
    return sorted(selected)


def minimum_certificate(case, routes, full):
    """A certificate affordable at cost k is also affordable at every larger cost."""
    lower, upper = -1, full
    best = certificate(case, routes, full)
    assert best is not None
    while upper - lower > 1:
        budget = (lower + upper) // 2
        selected = certificate(case, routes, budget)
        if selected is None:
            lower = budget
        else:
            best = selected
            upper = sum(case.edges[i].cost for i in best)
    assert upper == sum(case.edges[i].cost for i in best)
    return upper, best


def read_trials():
    groups = defaultdict(dict)
    with (RESULTS / 'trials.csv').open(encoding='utf8', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['ratio'] != '25' or row['n'] != '5':
                continue
            key = '-'.join(row[k] for k in ('split', 'seed', 'graph', 'query'))
            method = row['method']
            assert method not in groups[key] and row['correct'] == row['decided']
            groups[key][method] = row
    return groups


def audit():
    groups = read_trials()
    with (RESULTS / 'queries.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            case = Case.load(json.loads(line))
            group = groups.pop(case.key)
            assert group.keys() == METHODS.keys()
            gain = group['gain']
            if gain['decided'] == '1':
                continue
            routes = paths(case)
            relevant = {i for route, _ in routes for i in route}
            full = sum(case.edges[i].cost for i in relevant)
            truth = reference(case)
            assert full == int(gain['full']) and truth == int(gain['truth'])
            assert truth == sum(w for r, w in routes if all(case.outcome[i] for i in r))
            minimum, witness = minimum_certificate(case, routes, full)
            valid = {i for i, state in enumerate(case.outcome) if state}
            low, high = evidence_bounds(routes, valid, set(witness))
            assert (truth >= UNIT // 4) == (gain['positive'] == '1')
            assert int(gain['low']) < UNIT // 4 <= int(gain['high'])
            balance = full // 4 - minimum
            others = [m for m in METHODS if group[m]['decided'] == '1']
            assert all(minimum <= int(group[m]['cost']) <= full // 4 for m in others)
            yield {
                'id': case.key, 'split': gain['split'], 'positive': gain['positive'],
                'budget': full // 4, 'feasible': int(balance >= 0),
                'min_cost': minimum, 'gap': max(0, -balance),
                'edge_ids_1based': ' '.join(f'E{i + 1}' for i in witness),
                'other_deciding_methods': ' '.join(others),
                'truth': truth, 'gain_low': gain['low'], 'gain_high': gain['high'],
                'low': low, 'high': high,
            }
    assert not groups


def budget_curve(rows):
    """Rerun the online policy from scratch, then compare with the offline limit."""
    protocol = json.loads((RESULTS / 'protocol.json').read_text(encoding='utf8'))
    gaps = {r['id']: r['gap'] for r in rows if r['split'] == 'test'}
    points = [dict(extra=k, online=0, ceiling=0, gained=0,
                   lost_ids=[], prev_gained_ids=[], prev_lost_ids=[])
              for k in range(max(gaps.values(), default=0) + 1)]
    with (RESULTS / 'queries.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            case = Case.load(json.loads(line))
            if not case.key.startswith('test-'):
                continue
            routes = paths(case)
            full = sum(case.edges[i].cost for i in {i for r, _ in routes for i in r})
            expected = 'yes' if reference(case) >= UNIT // 4 else 'no'
            baseline = case.key not in gaps
            previous = baseline
            for point in points:
                limit = min(full, full // 4 + point['extra'])
                result = solve(case, routes, 'gain', limit, protocol['prior'], protocol['strength'])
                assert result['cost'] <= limit and result['verdict'] in (expected, 'wait')
                decided = result['verdict'] == expected
                feasible = gaps.get(case.key, 0) <= point['extra']
                assert not decided or feasible
                if point['extra'] == 0:
                    assert decided == baseline
                point['online'] += decided
                point['ceiling'] += feasible
                point['gained'] += decided and not baseline
                if baseline and not decided:
                    point['lost_ids'].append(case.key)
                if previous != decided:
                    field = 'prev_gained_ids' if decided else 'prev_lost_ids'
                    point[field].append(case.key)
                previous = decided
    for point in points:
        for field in ('lost', 'prev_gained', 'prev_lost'):
            ids = point.pop(field + '_ids')
            point[field] = len(ids)
            point[field + '_ids'] = ' '.join(ids)
    return points


def save_rows(target, rows):
    out = NamedTemporaryFile('w', encoding='utf8', newline='', dir=RESULTS, delete=False)
    temp = Path(out.name)
    try:
        with out:
            writer = csv.DictWriter(out, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def main():
    rows = list(audit())
    curve = budget_curve(rows)
    save_rows(RESULTS / 'budget_audit.csv', rows)
    save_rows(RESULTS / 'budget_curve.csv', curve)
    print('split / positive / deferred / feasible / infeasible / resolved by another policy')
    for split in ('test', 'shift'):
        for positive in ('1', '0'):
            subset = [r for r in rows if r['split'] == split and r['positive'] == positive]
            count = sum(r['feasible'] for r in subset)
            other = sum(bool(r['other_deciding_methods']) for r in subset)
            print(split, positive, len(subset), count, len(subset) - count, other)
        gaps = [r['gap'] for r in rows if r['split'] == split and r['gap'] > 0]
        if gaps:
            print(split, 'median shortfall:', median(gaps), 'shortfall <= 2:', sum(g <= 2 for g in gaps))
    print('Regular graphs, additional budget per query:')
    for point in curve:
        if point['extra'] in (0, 2, 5, 10, 20, 49):
            print({key: value for key, value in point.items() if not key.endswith('_ids')})


if __name__ == '__main__':
    main()
