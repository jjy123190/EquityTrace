"""Two annual-report cross sections of the same three-path ownership network."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from engine import Case, Edge, UNIT, paths, reference, solve


ROOT = Path(__file__).resolve().parent
NAMES = {'P': '联通集团', 'A': '联通A股', 'B': '联通BVI', 'C': '集团BVI', 'T': '联通香港'}
# China Unicom (Hong Kong) Limited, annual report, printed p. 3, Shareholding Structure.
# B = China Unicom (BVI) Limited, C = China Unicom Group Corporation (BVI) Limited.
REPORTS = {
    'unicom2024': (35.8, '06f60cd21f14860d7808f0d3a5f03de6e8e4e701372979265d4f6cd04fad0155'),
    'unicom2025': (36.5, '270f7c9d161eb5a3fed914b1359311ccb4c0442a30b73adcc341bee2d85475c3'),
}


def source(key):
    year = int(key[-4:])
    path = ROOT / 'data' / 'annual_reports' / f'{key}.pdf'
    checksum = sha256(path.read_bytes()).hexdigest()
    if checksum != REPORTS[key][1]:
        raise ValueError('联通年报股权结构图校验失败，请核对原始文件。')
    return dict(year=year, page=3, sha256=checksum,
                url=f'https://www.chinaunicom.com.hk/en/ir/reports/ar{year}/ar{year}_03.pdf',
                local=f'/sources/{key}.pdf')


def example(key, invalid=False):
    # One simulated unit per distinct chart relationship. No independent historical observations.
    stake, _ = REPORTS[key]
    links = [('P', 'A', stake), ('A', 'B', 82.1), ('P', 'B', 17.9),
             ('B', 'T', 53.5), ('P', 'C', 100), ('C', 'T', 26.4)]
    return Case(key, [Edge(a, b, pct, 1, 1) for a, b, pct in links],
                [1, 1, 1, int(not invalid), 1, 1], [(0, 0)] * 4, threshold=50)


def rounded_range(key):
    """Sensitivity to +/-0.05 percentage points, with complementary BVI stakes."""
    r = Decimal(str(REPORTS[key][0])) / 100
    values = []
    for eps in (Decimal('-0.0005'), Decimal('0.0005')):
        b = Decimal('0.179') + eps
        holding = (r + eps) * (1 - b) + b
        total = Decimal('0.264') + eps + holding * (Decimal('0.535') + eps)
        values.append(float(total * 100))
    return values


def audit(cfg):
    result = {}
    for key in REPORTS:
        case = example(key)
        routes = paths(case)
        weights = [w for _, w in routes]
        total = sum(weights)
        assert len(weights) == 3 and total == reference(case)
        assert sum(sorted(weights)[-2:]) < UNIT // 2 <= total
        bounds = rounded_range(key)
        assert 50 < bounds[0] < 100 * total / UNIT < bounds[1]
        runs = []
        for invalid in (False, True):
            scenario = example(key, invalid)
            for budget in range(7):
                run = solve(scenario, routes, 'guarded', budget, cfg['prior'], cfg['strength'])
                assert run['low'] <= reference(scenario) <= run['high'] and run['cost'] <= budget
                if not invalid:
                    assert run['verdict'] == ('yes' if budget == 6 else 'wait')
                if invalid and budget == 6:
                    assert run['verdict'] == 'no' and run['high'] == 264 * UNIT // 1000
                runs.append(dict(simulated_failure=invalid, budget=budget, verdict=run['verdict'],
                                 cost=run['cost'], low=run['low'], high=run['high']))
        result[key] = dict(source=source(key), path_percent=[100 * w / UNIT for w in weights],
                           total_percent=100 * total / UNIT, rounding_range_percent=bounds, runs=runs)
    return result


if __name__ == '__main__':
    import json
    from experiment import dump

    data = audit(json.loads((ROOT / 'results/protocol.json').read_text(encoding='utf8')))
    dump(ROOT / 'results/unicom.json', data)
    for year, item in data.items():
        print(year, item['path_percent'], item['total_percent'], item['rounding_range_percent'])
