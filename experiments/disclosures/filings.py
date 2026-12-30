"""Trace year-end stakes from primary filings and replay a common 50% screen."""

import json
from decimal import Decimal
from hashlib import sha256

from equitytrace.storage import ROOT, RESULTS, dump, read_result
from experiments.disclosures import unicom
from equitytrace.engine import UNIT, Case, Edge, paths, reference, solve

REPORTS = json.loads((ROOT / 'data/ownership_filings.json').read_text(encoding='utf8'))


def excerpt(key):
    data = (ROOT / 'data/annual_reports' / (key + '.pdf')).read_bytes()
    if sha256(data).hexdigest() != REPORTS[key]['excerpt_sha256']:
        raise ValueError(f'{key} 年报摘页校验失败')
    return data


def build_case(key, filing):
    # Keep share counts as integers. Only the terminal stakes are rounded, once, to 6 decimal places in percent.
    holder_shares = filing['shares']
    edges = [Edge(parent, child, 100, 1, 1) for parent, child in filing['wholly_owned']]
    total = filing['shares_outstanding']
    for holder, count in holder_shares.items():
        percent = round(Decimal(count) * 100 / total, 6)
        edges.append(Edge(holder, 'T', float(percent), 1, 1))
    return Case(key, edges, [1] * len(edges), [(0, 0)] * 4, threshold=50)


def replay(case, cfg):
    routes = paths(case)
    truth = reference(case)
    assert truth == sum(weight for _, weight in routes)
    full = sum(edge.cost for edge in case.edges)
    runs = []
    for budget in range(1, full + 1):
        baseline = solve(case, routes, 'decisive', budget, cfg['prior'], cfg['strength'])
        guarded = solve(case, routes, 'guarded', budget, cfg['prior'], cfg['strength'], explain=True)
        assert baseline['verdict'] == guarded['verdict']
        assert guarded['cost'] <= baseline['cost'] <= budget
        assert guarded['low'] <= truth <= guarded['high']
        if guarded['verdict'] != 'wait':
            assert guarded['verdict'] == ('yes' if truth >= UNIT // 2 else 'no')
            assert guarded['cost'] == baseline['cost']
        runs.append(dict(budget=budget, verdict=guarded['verdict'], before=baseline['cost'],
                         after=guarded['cost'], lower=guarded['low'], upper=guarded['high'],
                         checked=[step['choice'] + 1 for step in guarded['history'] if step['choice'] is not None]))
    assert runs[-1]['verdict'] != 'wait'
    return dict(key=case.key, paths_percent=[weight * 100 / UNIT for _, weight in routes],
                percent=truth * 100 / UNIT, edge_count=len(case.edges), runs=runs,
                first_cost=next(row['after'] for row in runs if row['verdict'] != 'wait'),
                saved=sum(row['before'] - row['after'] for row in runs))


def audit(cfg):
    results = []
    for key in unicom.REPORTS:
        src = unicom.source(key)
        item = replay(unicom.example(key), cfg)
        item.update(company='联通香港', year=src['year'], pages=[src['page']], url=src['url'], local=src['local'])
        results.append(item)
    for key, filing in REPORTS.items():
        excerpt(key)
        case = build_case(key, filing)
        item = replay(case, cfg)
        held = sum(filing['shares'].values())
        total = filing['shares_outstanding']
        exact = Decimal(held) * 100 / total
        assert len(item['paths_percent']) == len(filing['shares'])
        assert round(exact, 2) == Decimal(filing['reported_percent'])
        assert abs(exact - Decimal(str(item['percent']))) <= Decimal('0.0000005') * len(filing['shares'])
        assert (held * 2 >= total) == (item['runs'][-1]['verdict'] == 'yes')
        item.update(company=filing['company'], year=2025, pages=filing['pages'], url=filing['url'],
                    local=f'/sources/{key}.pdf', total_held=held, shares_outstanding=total,
                    reported_percent=filing['reported_percent'])
        results.append(item)
    return results


if __name__ == '__main__':
    protocol = read_result('protocol.json')
    results = audit(protocol)
    dump(RESULTS / 'ownership_replay.json', results)
    for item in results:
        print(item['company'], item['year'], item['percent'], item['first_cost'],
              [(r['budget'], r['verdict'], r['before'], r['after']) for r in item['runs']])
