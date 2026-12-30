"""Pair verification policies on disclosed graphs with explicitly simulated costs."""

import csv
import json
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from equitytrace.storage import ROOT, RESULTS, dump, read_result
from experiments.disclosures import filings
from experiments.disclosures import unicom
from equitytrace.engine import Case, Edge, UNIT, paths, reference, solve

EXTRA = json.loads((ROOT / 'data/extended_filings.json').read_text(encoding='utf8'))
# Each pair gives the price of checking an intermediate link and a terminal stake.
COSTS = {'uniform': (1, 1), 'terminal': (1, 2), 'intermediate': (2, 1)}
THRESHOLDS = (25, 50)


def excerpt(key):
    data = (ROOT / 'data/annual_reports' / f'{key}.pdf').read_bytes()
    if sha256(data).hexdigest() != EXTRA[key]['excerpt_sha256']:
        raise ValueError(f'{key} 年报摘页校验失败')
    return data


def disclosed_graphs():
    for key in unicom.REPORTS:
        yield unicom.example(key), '联通香港', [unicom.source(key)['page']]
    for key, filing in filings.REPORTS.items():
        filings.excerpt(key)
        yield filings.build_case(key, filing), filing['company'], filing['pages']
    for key, filing in EXTRA.items():
        excerpt(key)
        if key == 'ctg2025':
            # The group figure includes concert parties. Keep it out of the matched panel.
            continue
        if 'links' in filing:
            edges = [Edge(a, b, pct, 1, 1) for a, b, pct in filing['links']]
            case = Case(key, edges, [1] * len(edges), [(0, 0)] * 4)
            terminal_sum = sum(Decimal(str(e.pct)) for e in edges if e.b == 'T')
            assert terminal_sum == Decimal('29.96')
            weighted = terminal_sum - Decimal('1.89') * Decimal('0.5') - Decimal('0.22') * Decimal('0.7241')
            assert reference(case) == int(weighted * UNIT / 100)
        else:
            case = filings.build_case(key, filing)
            shares = sum(filing['shares'].values())
            exact = Decimal(shares) * 100 / filing['shares_outstanding']
            assert round(exact, 2) == Decimal(filing['reported_percent'])
            assert abs(exact - Decimal(reference(case)) * 100 / UNIT) <= Decimal('0.0000005') * len(filing['shares'])
        yield case, filing['company'], filing['pages']


def replay_grid(case, cfg, policies=('decisive', 'guarded')):
    routes = paths(case)
    truth = reference(case)
    assert truth == sum(weight for route, weight in routes if all(case.outcome[i] for i in route))
    limit = sum(e.cost for e in case.edges)
    expected = 'yes' if truth >= case.threshold * (UNIT // 100) else 'no'
    rows = []
    for budget in range(1, limit + 1):
        before, after = [solve(case, routes, policy, budget, cfg['prior'], cfg['strength'], True)
                         for policy in policies]
        assert before['verdict'] == after['verdict']
        assert after['verdict'] in ('wait', expected)
        assert after['cost'] <= before['cost'] <= budget
        assert after['low'] <= before['low'] <= truth <= before['high'] <= after['high']
        if after['verdict'] != 'wait':
            assert after['cost'] == before['cost']
        if after['cost'] < before['cost']:
            final = after['history'][-1]
            assert final['reachable_low'] < case.threshold * (UNIT // 100) <= final['unavoidable_high']
        row = dict(budget=budget, verdict=after['verdict'], before=before['cost'], after=after['cost'],
                   lower=after['low'], upper=after['high'], before_lower=before['low'], before_upper=before['high'])
        for name, run in [('checked', after), ('baseline_checked', before)]:
            row[name] = [step['choice'] + 1 for step in run['history'] if step['choice'] is not None]
        assert row['checked'] == row['baseline_checked'][:len(row['checked'])]
        rows.append(row)
    assert rows[-1]['verdict'] == expected
    return rows


def summarize(rows):
    before = sum(row['before'] for row in rows)
    after = sum(row['after'] for row in rows)
    return dict(n=len(rows), decided=sum(row['verdict'] != 'wait' for row in rows),
                stopped=sum(row['after'] < row['before'] for row in rows), before=before, after=after,
                saved=before-after, saved_percent=100 * (before-after) / before if before else None,
                width_increase_pp=sum(row['upper'] - row['lower'] - row['before_upper'] + row['before_lower']
                                      for row in rows) * 100 / (UNIT * len(rows)))


def missing_links(cfg):
    filing = EXTRA['ctg2025']
    case = filings.build_case('ctg2025', filing)
    routes = paths(case)
    outputs = []
    for reserve in (0, 1, 100):
        for threshold in (50, 53):
            current = replace(case, threshold=threshold)
            run = solve(current, routes, 'guarded', len(case.edges), cfg['prior'], cfg['strength'],
                        unmodeled_upper=reserve * (UNIT // 100))
            outputs.append(dict(threshold=threshold, reserve=reserve, verdict=run['verdict'],
                                lower=run['low'], upper=run['high'], cost=run['cost']))
    return dict(company=filing['company'], shares=sum(filing['shares'].values()),
                total=filing['shares_outstanding'], percent=100 * reference(case) / UNIT, runs=outputs)


def check_original_steps(case, rows):
    # A still affordable edge that could rule out the threshold prevents early deferral.
    routes = paths(case)
    witnesses = []
    for row in rows:
        if row['verdict'] != 'wait':
            continue
        seen = set()
        for step, edge in enumerate(row['checked'], start=1):
            choices = [i + 1 for i in range(len(case.edges)) if i not in seen and
                       sum(w for route, w in routes if i not in route) < UNIT // 2]
            assert choices and step <= row['budget']
            witnesses.append(dict(budget=row['budget'], step=step, can_reject=choices))
            seen.add(edge - 1)
    return witnesses


def cost_breakdown():
    with (RESULTS / 'policy_pairs.csv').open(encoding='utf8', newline='') as stream:
        fresh = [row for row in csv.DictReader(stream) if row['batch'] == '4']
    assert len(fresh) == 1600 and all(row['gain'] == row['decisive'] == row['guarded'] for row in fresh)
    deferred = [row for row in fresh if row['decisive'] == '0']
    values = {}
    for name, rows in [('all', fresh), ('deferred', deferred)]:
        costs = {policy: sum(int(row[f'{policy}_cost']) for row in rows)
                 for policy in ('gain', 'decisive', 'guarded')}
        values[name] = dict(n=len(rows), costs=costs,
                            vs_gain=100 * (costs['gain'] - costs['guarded']) / costs['gain'],
                            vs_decisive=100 * (costs['decisive'] - costs['guarded']) / costs['decisive'])
    return values


def single_failures(case, cfg, pricing):
    """Flip one hidden state at a time, keeping candidate records and their IDs fixed."""
    threshold = case.threshold * (UNIT // 100)
    original = reference(case)
    for index in range(len(case.edges)):
        outcomes = list(case.outcome)
        outcomes[index] = 0
        changed = replace(case, outcome=outcomes)
        truth = reference(changed)
        adaptive = replay_grid(changed, cfg, ('gain', 'gain_stop'))
        priority = replay_grid(changed, cfg)
        for base, result in zip(adaptive, priority, strict=True):
            assert base['budget'] == result['budget']
            if base['verdict'] != 'wait':
                assert result['verdict'] == base['verdict'] and result['before'] <= base['before']
            yield dict(key=case.key, failed_edge=index + 1, threshold=case.threshold, pricing=pricing,
                       truth=truth, flipped=int(truth < threshold <= original), budget=result['budget'],
                       gain_verdict=base['verdict'], gain_cost=base['before'], gain_stop_cost=base['after'],
                       verdict=result['verdict'], before=result['before'], after=result['after'],
                       lower=result['lower'], upper=result['upper'],
                       before_lower=result['before_lower'], before_upper=result['before_upper'])


def stress_summary(rows):
    trials = {(r['key'], r['failed_edge'], r['threshold']) for r in rows}
    flips = {(r['key'], r['failed_edge'], r['threshold']) for r in rows if r['flipped']}
    return dict(edge_thresholds=len(trials), flips=len(flips), **summarize(rows),
                gain_decided=sum(r['gain_verdict'] != 'wait' for r in rows),
                gain_cost=sum(r['gain_cost'] for r in rows),
                gain_stop_cost=sum(r['gain_stop_cost'] for r in rows))


def audit(cfg, stress_rows=None):
    graphs = []
    if stress_rows is None:
        stress_rows = []
    for case, company, pages in disclosed_graphs():
        groups = []
        for threshold in THRESHOLDS:
            for label, (intermediate, terminal) in COSTS.items():
                edges = [replace(edge, cost=terminal if edge.b == case.target else intermediate)
                         for edge in case.edges]
                current = replace(case, edges=edges, threshold=threshold)
                rows = replay_grid(current, cfg)
                stress_rows.extend(single_failures(current, cfg, label))
                group = dict(threshold=threshold, pricing=label, runs=rows, **summarize(rows))
                if label == 'uniform' and threshold == 50 and case.key not in EXTRA:
                    group['witnesses'] = check_original_steps(case, rows)
                groups.append(group)
        entities = unicom.NAMES if case.key in unicom.REPORTS else (filings.REPORTS | EXTRA)[case.key]['entities']
        graphs.append(dict(key=case.key, company=company, year=int(case.key[-4:]), pages=pages, entities=entities,
                           local=f'/sources/{case.key}.pdf', percent=100 * reference(case) / UNIT,
                           paths_percent=[w * 100 / UNIT for _, w in paths(case)],
                           links=[[e.a, e.b, e.pct] for e in case.edges], groups=groups))
    summaries = []
    for index, group in enumerate(graphs[0]['groups']):
        rows = [r for graph in graphs for r in graph['groups'][index]['runs']]
        summaries.append(dict(threshold=group['threshold'], pricing=group['pricing'], **summarize(rows)))
    stress_groups = []
    for threshold in THRESHOLDS:
        for label in COSTS:
            subset = [r for r in stress_rows if r['threshold'] == threshold and r['pricing'] == label]
            stress_groups.append(dict(threshold=threshold, pricing=label, **stress_summary(subset)))
    stress = dict(groups=stress_groups, total=stress_summary(stress_rows))
    return dict(graphs=graphs, summaries=summaries, missing=missing_links(cfg), fresh=cost_breakdown(), stress=stress)


if __name__ == '__main__':
    config = read_result('protocol.json')
    details = []
    report = audit(config, details)
    with NamedTemporaryFile('w', encoding='utf8', newline='', dir=RESULTS, delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(details[0]))
        writer.writeheader()
        writer.writerows(details)
    Path(stream.name).replace(RESULTS / 'filing_stress.csv')
    dump(RESULTS / 'filing_costs.json', report)
    for row in report['summaries']:
        print(row)
    print(report['missing'], report['fresh'])
    print(report['stress'])
