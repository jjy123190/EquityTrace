"""Reproduce the empirical policy ceiling and the paired cost breakdown."""

import json
from functools import cache
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile

from budget_audit import certificate
from engine import Case, UNIT, paths


RESULTS = Path(__file__).resolve().parent / 'results'


def graph_ceiling(snapshots, routes, budget):
    """Maximize certified decisions with one adaptive policy for the whole graph.

    The data may be used to fit the tree. The next check in that tree depends
    only on past observations. A leaf counts only when the evidence certifies
    the decision over all completions, including states absent from the data.
    """
    example = snapshots[0]
    threshold = example.threshold * (UNIT // 100)
    relevant = {edge for route, _ in routes for edge in route}
    checks = sorted(relevant, key=lambda edge: (example.edges[edge].cost, edge))
    passing = {
        edge: sum(1 << i for i, case in enumerate(snapshots) if case.outcome[edge])
        for edge in checks
    }

    @cache
    def feasible_mask(state, balance, compatible):
        # Removing snapshots that cannot be certified never changes the maximum.
        return sum(
            1 << i for i, case in enumerate(snapshots)
            if compatible & (1 << i) and certificate(case, state, balance) is not None
        )

    def branches(state, balance, feasible):
        pending = {edge for route, _ in state for edge in route}
        for edge in checks:
            cost = example.edges[edge].cost
            if cost > balance:
                break
            if edge not in pending:
                continue
            remaining = balance - cost
            after_pass = tuple((tuple(i for i in route if i != edge), w) for route, w in state)
            after_fail = tuple((route, w) for route, w in state if edge not in route)
            pass_mask = feasible_mask(after_pass, remaining, feasible & passing[edge])
            fail_mask = feasible_mask(after_fail, remaining, feasible & ~passing[edge])
            yield edge, remaining, after_pass, pass_mask, after_fail, fail_mask

    @cache
    def optimum(state, balance, feasible):
        upper = feasible.bit_count()
        if upper <= 1:
            # A single feasible snapshot has a certificate, whose checks can be
            # ordered along its one observed branch of the policy.
            return upper
        low = sum(w for route, w in state if not route)
        high = sum(w for _, w in state)
        if low >= threshold or high < threshold:
            return upper
        best = 0
        for _, remaining, passed, on_pass, failed, on_fail in branches(state, balance, feasible):
            if on_pass.bit_count() + on_fail.bit_count() <= best:
                continue
            best = max(best, optimum(passed, remaining, on_pass) + optimum(failed, remaining, on_fail))
            if best == upper:
                break
        return best

    initial = tuple(routes)
    feasible = feasible_mask(initial, budget, (1 << len(snapshots)) - 1)
    total = feasible.bit_count()
    first_checks = {}
    if sum(w for _, w in initial) < threshold or sum(w for route, w in initial if not route) >= threshold:
        return total, total, total, first_checks
    for edge, _, _, on_pass, _, on_fail in branches(initial, budget, feasible):
        first_checks[f'E{edge + 1}'] = on_pass.bit_count() + on_fail.bit_count()
        if first_checks[f'E{edge + 1}'] == total:
            break
    first = max(first_checks.values(), default=0)
    shared_policy = optimum(initial, budget, feasible)
    assert shared_policy <= first <= total
    return total, first, shared_policy, first_checks if first < total else {}


def policy_bounds():
    with (RESULTS / 'queries.jsonl').open(encoding='utf8') as stream:
        cases = [Case.load(json.loads(line)) for line in stream]
    groups = {
        split: dict(snapshots=0, per_snapshot=0, shared_first_check=0, shared_policy=0)
        for split in ('test', 'shift')
    }
    tightened_graphs = []
    for graph, group in groupby(cases, key=lambda case: case.key.rsplit('-', 1)[0]):
        snapshots = list(group)
        example = snapshots[0]
        assert all((c.edges, c.counts, c.start, c.target, c.threshold) ==
                   (example.edges, example.counts, example.start, example.target, 25) for c in snapshots)
        routes = paths(example)
        relevant = {edge for route, _ in routes for edge in route}
        budget = sum(example.edges[i].cost for i in relevant) // 4
        individual, first, policy, first_checks = graph_ceiling(snapshots, routes, budget)
        totals = groups[graph.split('-', 1)[0]]
        totals['snapshots'] += len(snapshots)
        totals['per_snapshot'] += individual
        totals['shared_first_check'] += first
        totals['shared_policy'] += policy
        if policy < individual:
            detail = dict(graph=graph, budget=budget, per_snapshot=individual,
                          shared_first_check=first, shared_policy=policy)
            if first_checks:
                detail['first_checks'] = first_checks
            tightened_graphs.append(detail)
    return dict(groups=groups, tightened_graphs=tightened_graphs)


def paired_costs(rows):
    result = dict(snapshots=len(rows), baseline_decisions=0, priority_decisions=0,
                  saving_queries=0, common_savings=0, additional_decision_cost=0,
                  baseline_cost=0, priority_cost=0)
    for row in rows:
        baseline, priority = row['gain'], row['decisive']
        saving = baseline['cost'] - priority['cost']
        result['baseline_decisions'] += baseline['correct']
        result['priority_decisions'] += priority['correct']
        result['baseline_cost'] += baseline['cost']
        result['priority_cost'] += priority['cost']
        if baseline['correct']:
            assert priority['correct'] and saving >= 0
            result['saving_queries'] += saving > 0
            result['common_savings'] += saving
        elif priority['correct']:
            result['additional_decision_cost'] -= saving
        else:
            assert saving == 0
    assert (result['baseline_cost'] - result['priority_cost'] ==
            result['common_savings'] - result['additional_decision_cost'])
    return result


def audit():
    supplement = json.loads((RESULTS / 'supplement.json').read_text(encoding='utf8'))
    holdout_seeds = set(supplement['holdout_seeds'])
    rows = supplement['trials']
    return dict(policy_ceiling=policy_bounds(), all_batches=paired_costs(rows),
                third_batch=paired_costs([r for r in rows if int(r['seed']) in holdout_seeds]))


if __name__ == '__main__':
    report = audit()
    temporary = NamedTemporaryFile('w', encoding='utf8', dir=RESULTS, delete=False)
    temporary_path = Path(temporary.name)
    target = RESULTS / 'decision_audit.json'
    try:
        with temporary:
            json.dump(report, temporary, ensure_ascii=False, indent=2)
            temporary.write('\n')
        temporary_path.replace(target)
    finally:
        temporary_path.unlink(missing_ok=True)

    print(json.dumps(report, ensure_ascii=False, indent=2))
