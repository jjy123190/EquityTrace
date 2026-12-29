"""Plot the two stopping rules from the fourth-batch paired records."""

import csv
from collections import defaultdict
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties


HERE = Path(__file__).resolve().parent
source = HERE.parent / 'results' / 'early_stop_pairs.csv'
if not source.exists():
    source = HERE.parents[1] / 'EquityTrace' / 'results' / 'early_stop_pairs.csv'
costs = defaultdict(lambda: defaultdict(int))
with source.open(encoding='utf8', newline='') as stream:
    for row in csv.DictReader(stream):
        group = costs[int(row['budget_percent'])]
        for method in ('decisive', 'basic', 'guarded'):
            group[method] += int(row[method + '_cost'])
        group['count'] += 1
budgets = sorted(costs)
assert budgets == [10, 25, 50, 75, 100]
assert all(item['count'] == 1600 for item in costs.values())


def savings(method):
    return [100 * (1 - costs[b][method] / costs[b]['decisive']) for b in budgets]


mpl.rcParams.update({'font.family': 'Times New Roman', 'font.size': 8.7,
                     'svg.fonttype': 'path', 'axes.linewidth': .6})
zh = FontProperties(fname='C:/Windows/Fonts/simsun.ttc', size=8.4)
fig = plt.figure(figsize=(3.14, 1.97))
axis = fig.add_axes((.176, .22, .77, .74))
axis.spines[['top', 'right']].set_visible(False)
axis.set_xticks(budgets)
axis.set_yticks([0, 3, 6, 9, 12, 15])
axis.set_xlim(5, 104)
axis.set_ylim(-.55, 15)
axis.grid(axis='y', lw=.4, color='0.82', ls=(0, (3, 3)))
axis.set_axisbelow(True)
axis.tick_params(length=2.6, width=.6, pad=2)
axis.set_xlabel('预算占全量核验成本的比例 / %', fontproperties=zh, labelpad=2.4)
axis.set_ylabel('模拟支出降幅 / %', fontproperties=zh, labelpad=2.7)
full = savings('guarded')
basic = savings('basic')
axis.plot(budgets, full, 'o-', ms=3.8, lw=1, color='black', label='完整早停', clip_on=False)
axis.plot(budgets, basic, 's--', ms=3.3, mfc='white', mew=.8, lw=.85, color='0.32',
          label='基础早停', clip_on=False)
axis.legend(loc='upper right', prop=zh, frameon=False, borderpad=.1, handletextpad=.55)
for i in (0, 1, 2):
    axis.annotate(f'{full[i]:.2f}', (budgets[i], full[i]), xytext=(3, 1.6 if i == 0 else 4.3),
                  textcoords='offset points', fontsize=8.1, ha='left')
axis.annotate(f'{basic[0]:.2f}', (10, basic[0]), xytext=(-5, -17), textcoords='offset points',
              fontsize=8.1, color='0.22')
for ext in ('png', 'svg'):
    fig.savefig(HERE / f'图3_预算与早停收益.{ext}', dpi=600, facecolor='white')
