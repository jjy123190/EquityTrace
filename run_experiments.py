"""Rebuild the paper's experiments in dependency order, then verify the results."""

import argparse
import subprocess
import sys
from pathlib import Path

from equitytrace.storage import ROOT


STAGES = (
    ('experiments.benchmark', '基准策略与实验参数'),
    ('experiments.diagnostics', '失效率、规模与计算耗时'),
    ('experiments.evidence', '多路径证据集'),
    ('experiments.budget_audit', '最低证据成本与追加预算'),
    ('experiments.strategy.replication', '前三批策略复测'),
    ('experiments.strategy.decision_audit', '同图判定上限'),
    ('experiments.disclosures.external_audit', '公开披露核对'),
    ('experiments.robustness', '候选关系遗漏与鲁棒性'),
    ('equitytrace.evidence_rag', '年报证据检索与拒答'),
    ('experiments.strategy.policy_eval', '四批策略配对与消融'),
    ('experiments.retrieval_eval', 'FinQA 页内定位评测'),
    ('experiments.disclosures.unicom', '联通股权结构核验'),
    ('experiments.strategy.stopping_study', '预算敏感性与回放计时'),
    ('experiments.disclosures.filings', '年报持股图回放'),
    ('experiments.disclosures.filing_costs', '年报计费与逐条失效回放'),
    ('experiments.strategy.stop_loss', '区间加宽上限与年报查页量'),
    ('verify', '逐项核对实验结果'),
)


def main():
    parser = argparse.ArgumentParser(description='按依赖顺序复算并核对课程论文的实验。')
    parser.add_argument('--timing-records', type=Path, help='可选，存放 16 份人工核验计时导出的目录')
    args = parser.parse_args()
    timing_records = args.timing_records
    if timing_records is not None and not timing_records.is_dir():
        parser.error('请指定存放计时记录的文件夹。')

    python = [sys.executable, '-E', '-B', '-X', 'utf8']
    if sys.flags.no_site:
        python.append('-S')
    for index, (module, title) in enumerate(STAGES, 1):
        print(f'[{index}/{len(STAGES)}] {title}  ({module})', flush=True)
        # Individual modules print their full data tables when run on their own.
        output = None if module == 'verify' else subprocess.DEVNULL
        subprocess.run([*python, '-m', module], cwd=ROOT, stdout=output, check=True)
    if timing_records is not None:
        print('汇总人工核验计时', flush=True)
        subprocess.run([*python, '-m', 'experiments.disclosures.timing_pairs', str(timing_records.resolve())],
                       cwd=ROOT, check=True)
    print('复算和核对完成，结果已写入 results/。')


if __name__ == '__main__':
    main()
