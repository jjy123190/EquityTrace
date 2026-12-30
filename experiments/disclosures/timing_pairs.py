"""Validate and summarize the 16 human review exports. No synthetic data are used."""

import argparse
import json
import statistics
from datetime import datetime
from pathlib import Path

from equitytrace.storage import read_result


# Company, threshold, pricing and budget in the same order as the task sheet.
CASES = [
    ('cmb2025', 25, 'uniform', 7),
    ('coscodev2025', 25, 'intermediate', 2),
    ('sinotrans2025', 50, 'terminal', 4),
    ('ceair2025', 50, 'uniform', 4),
]


def task_list():
    graphs = {g['key']: g for g in read_result('filing_costs.json')['graphs']}
    for reviewer in ('A', 'B'):
        for index in range(8):
            i = index % len(CASES)
            key, threshold, pricing, budget = CASES[i]
            graph = graphs[key]
            group = next(g for g in graph['groups'] if g['threshold'] == threshold and g['pricing'] == pricing)
            run = next(r for r in group['runs'] if r['budget'] == budget)
            first_is_baseline = (i % 2 == 0) == (reviewer == 'A')
            baseline = first_is_baseline == (index < 4)
            yield dict(id=f'{reviewer}{index+1:02}', key=key, company=graph['company'], year=graph['year'],
                       threshold=threshold, pricing=pricing, budget=budget, pages=graph['pages'],
                       policy='decisive' if baseline else 'guarded',
                       order=run['baseline_checked'] if baseline else run['checked'])


def validate(record, task):
    label = task['id']
    for name, value in task.items():
        if record.get(name) != value:
            raise ValueError(f'{label} 的 {name} 与任务表不符')
    entries = record['entries']
    if record['status'] != 'complete' or [e['edge'] for e in entries] != task['order']:
        raise ValueError(f'{label} 未完成或顺序有误')
    seen = set()
    times = {'首次查页': 0, '同页追加': 0, '未定位': 0}
    flags = []
    for entry in entries:
        page = entry['page']
        if page is not None and page not in task['pages']:
            raise ValueError(f'{label} 页码超出摘页范围')
        access = '未定位' if page is None else ('同页追加' if page in seen else '首次查页')
        ms = entry['ms']
        if entry['access'] != access or type(ms) is not int or ms <= 0:
            raise ValueError(f'{label} 计时或查页类型有误')
        if entry['result'] not in ('一致', '不符', '待定'):
            raise ValueError(f'{label} 缺少判断')
        if page is None or entry['result'] != '一致':
            flags.append(f"{label}-E{entry['edge']} {entry['result']} {access}")
        times[access] += ms
        seen.add(page)
    start = datetime.fromisoformat(record['started'].replace('Z', '+00:00'))
    end = datetime.fromisoformat(record['ended'].replace('Z', '+00:00'))
    if sum(times.values()) > (end - start).total_seconds() * 1000 + len(entries) + 2:
        raise ValueError(f'{label} 逐条用时超过整轮时长')
    return start, end, times, flags


def summarize(directory):
    tasks = {t['id']: t for t in task_list()}
    records = {}
    for path in directory.rglob('核验计时-*.json'):
        record = json.loads(path.read_text(encoding='utf-8-sig'))
        label = record['id']
        if label not in tasks or label in records:
            raise ValueError(f'{path.name} 轮次重复或不在任务表内，请只放入本次的16份记录')
        records[label] = record
    if len(records) != len(tasks):
        absent = '、'.join(sorted(tasks.keys() - records.keys()))
        raise ValueError(f'尚缺轮次 {absent}。暂不计算配对结果。')
    previous = {}
    pairs = {}
    flags = []
    for label, task in tasks.items():
        who = label[0]
        start, end, times, issues = validate(records[label], task)
        if who in previous and start < previous[who]:
            raise ValueError(f'{label} 开始时间与规定顺序不符')
        previous[who] = end
        flags.extend(issues)
        key = (who, task['company'])
        pairs.setdefault(key, {})[task['policy']] = sum(times.values())
        print(f"{label} {task['company']} {sum(times.values()) / 1000:.3f} 秒，各类毫秒数 {times}")
    differences = []
    for (who, company), pair in pairs.items():
        delta = (pair['decisive'] - pair['guarded']) / 1000
        differences.append(delta)
        print(f'{who} {company} 无早停减早停 {delta:+.3f} 秒')
    print(f'8 对用时差中位数 {statistics.median(differences):+.3f} 秒，正值表示早停较快。')
    print('待复核项', '、'.join(flags) if flags else '无')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='存放两人导出记录的文件夹')
    args = parser.parse_args()
    try:
        if not args.directory.is_dir():
            raise ValueError('请指定存放计时记录的文件夹。')
        summarize(args.directory)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))
