"""Check the teaching cases, frozen trials, sufficient evidence and paired replays."""

import itertools
import json
import csv
import random
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from collections import defaultdict

from equitytrace.storage import ROOT, RESULTS, read_result
from equitytrace.engine import Case, Edge, METHODS, UNIT, paths, reference, solve, demo, sample, budget_bounds
from server import CSV_FIELDS, INTERACTIVE, PROTOCOL as cfg, budget_report, inference, load_example, replication_report
from experiments.strategy.replication import aggregate, decompose, HOLDOUT_SEEDS, REPLICATION_SEEDS
from experiments.strategy.decision_audit import audit as audit_policy_ceiling
from experiments.disclosures.external_audit import audit_disclosures
from experiments.robustness import omission_audit, source_class_omission_audit
from equitytrace.evidence_rag import audit as audit_public_evidence, export_results as export_public_evidence
from equitytrace.evidence_rag import answer as answer_public_evidence
from equitytrace.evidence_rag import search as search_public_evidence
from equitytrace.evidence_rag import load_index, page_preview
from experiments import retrieval_eval
from experiments.disclosures import filing_costs, filings, unicom
from experiments.strategy import policy_eval, stop_loss, stopping_study


def check_budget(deferred, baseline):
    report = budget_report()
    rows = {r['id']: r for r in report['rows']}
    assert len(rows) == len(report['rows']) and rows.keys() == deferred.keys()
    replication = read_result('replication.json')
    assert report['totals'].keys() == replication['table2'].keys()
    for key, group in replication['table2'].items():
        split, category = key.split('_')
        waiting = [r for r in rows.values() if r['split'] == split and r['category'] == category]
        assert report['totals'][key] == group['n'] == group['decided'] + len(waiting)
        assert sum(r['feasible'] for r in waiting) == group['feasible_wait']
        assert sum(not r['feasible'] for r in waiting) == group['over_budget']
        assert sum(bool(r['other_deciding_methods']) for r in waiting) == group['other_decided']
    regular = {key: trial for key, trial in deferred.items() if trial['split'] == 'test'}
    regular.update(baseline)
    with (RESULTS / 'queries.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            case = Case.load(json.loads(line))
            if case.key not in rows:
                continue
            row = rows[case.key]
            trial = deferred.pop(case.key)
            selected = {int(edge[1:]) - 1 for edge in row['edge_ids_1based'].split()}
            assert selected <= set(range(len(case.edges)))
            assert sum(case.edges[i].cost for i in selected) == row['min_cost']
            assert row['budget'] == int(trial['full']) // 4
            assert row['gap'] == max(0, row['min_cost'] - row['budget'])
            assert row['feasible'] == (row['gap'] == 0)
            assert row['truth'] == reference(case) == int(trial['truth'])
            assert row['gain_low'] == int(trial['low']) and row['gain_high'] == int(trial['high'])
            routes = paths(case)
            low = sum(w for r, w in routes if all(i in selected and case.outcome[i] for i in r))
            high = sum(w for r, w in routes if all(i not in selected or case.outcome[i] for i in r))
            assert (low, high) == (row['low'], row['high'])
            assert low <= row['truth'] <= high
            assert low >= UNIT // 4 if row['positive'] else high < UNIT // 4
    assert not deferred
    gaps = [row['gap'] for row in rows.values() if row['split'] == 'test']
    assert len(report['curve']) == max(gaps) + 1
    decided = set(baseline)
    adjacent = 0
    for extra, point in enumerate(report['curve']):
        assert point['extra'] == extra
        assert point['online'] == len(baseline) + point['gained'] - point['lost']
        assert point['online'] <= point['ceiling'] == len(baseline) + sum(g <= extra for g in gaps)
        assert point['lost'] == len(point['lost_ids']) == len(set(point['lost_ids']))
        gained = set(point['prev_gained_ids'])
        lost = set(point['prev_lost_ids'])
        assert point['prev_gained'] == len(gained) == len(point['prev_gained_ids'])
        assert point['prev_lost'] == len(lost) == len(point['prev_lost_ids'])
        assert gained <= regular.keys() - decided and lost <= decided
        decided = (decided - lost) | gained
        assert len(decided) == point['online']
        assert baseline.keys() - decided == set(point['lost_ids'])
        adjacent += len(lost) + len(gained)
        for key in lost | gained:
            trial = regular[key]
            full = int(trial['full'])
            truth = int(trial['truth'])
            for level in (extra - 1, extra):
                run = report['replays'][key][level]
                assert run['budget'] == min(full, full // 4 + level)
                assert run['steps'][-1]['cost'] <= run['budget']
                assert run['low'] <= truth <= run['high']
                waiting = run['low'] < UNIT // 4 <= run['high']
                assert waiting == (key in (gained if level < extra else lost))
        for key in point['lost_ids']:
            trial = baseline[key]
            original = report['replays'][key][0]
            raised = report['replays'][key][extra]
            assert original['budget'] == int(trial['full']) // 4
            assert original['steps'][-1]['cost'] == int(trial['cost'])
            assert original['low'] == int(trial['low']) and original['high'] == int(trial['high'])
            assert raised['budget'] == min(int(trial['full']), original['budget'] + extra)
            assert raised['steps'][-1]['cost'] <= raised['budget']
            assert raised['low'] < UNIT // 4 <= raised['high']
            assert raised['low'] <= int(trial['truth']) <= raised['high']
            assert any(a['edge'] != b['edge'] for a, b in zip(original['steps'], raised['steps']))
    changes = sum(p['lost'] for p in report['curve'])
    print(f"Verified {len(rows)} evidence sets, {len(report['curve'])} budget levels, "
          f"{changes} baseline reversals and {adjacent} adjacent changes.")


def check_replication():
    report = read_result('replication.json')
    rows = report['trials']
    assert report['seeds'] == REPLICATION_SEEDS and report['holdout_seeds'] == HOLDOUT_SEEDS
    assert len({r['id'] for r in rows}) == len(rows) == 4800
    assert report['table2'] == decompose([r for r in rows if int(r['seed']) in cfg['seeds']])
    for split in ('test', 'shift'):
        for seeds, table, key in ((cfg['seeds'], 'table3', split),
                                  (REPLICATION_SEEDS, 'table3', split + '_new'),
                                  (HOLDOUT_SEEDS, 'table4', split)):
            group = [r for r in rows if r['split'] == split and int(r['seed']) in seeds]
            expected_ids = {f'{split}-{seed}-{graph}-{query}' for seed in seeds
                            for graph in range(cfg[split]) for query in range(cfg['snapshots'])}
            assert {r['id'] for r in group} == expected_ids
            summary = aggregate(group)
            assert summary == report[table][key]
            assert summary['decisive']['losses_vs_gain'] == summary['common_cost']['increased'] == 0
            for row in group:
                for method in summary['total_cost']:
                    run = row[method]
                    assert run['low'] <= row['truth'] <= run['high'] and run['cost'] <= row['budget']
                    assert run['correct'] == (run['low'] >= UNIT // 4 or run['high'] < UNIT // 4)
    examples = replication_report()['examples']
    for key, sample in examples.items():
        gain, decisive = sample['gain'], sample['decisive']
        assert [step['choice'] for step in gain[:4]] == [3, 5, 8, 4]
        assert [step['choice'] for step in decisive[:4]] == [3, 5, 8, 10]
        assert decisive[3]['fail_high'] < UNIT // 4 <= decisive[3]['pass_low']
        assert gain[-1]['verdict'] == 'wait'
        assert decisive[-1]['verdict'] == ('yes' if key.endswith('-3') else 'no')
    print(f'Checked {len(rows)} paired snapshots, six groups and both E11 outcomes.')


def check_policy_ceiling():
    calculated = audit_policy_ceiling()
    frozen = read_result('decision_audit.json')
    assert calculated == frozen
    regular = frozen['policy_ceiling']['groups']['test']
    shifted = frozen['policy_ceiling']['groups']['shift']
    assert (regular['per_snapshot'], regular['shared_first_check'], regular['shared_policy']) == (815, 810, 799)
    assert (shifted['per_snapshot'], shifted['shared_first_check'], shifted['shared_policy']) == (588, 588, 588)
    print('Checked first-check and full-policy sample ceilings on 1,600 snapshots.')


def check_target_relevant_paths():
    original = demo()
    original_paths = paths(original)
    original_edges = {edge for route, _ in original_paths for edge in route}
    unrelated = replace(
        original,
        edges=original.edges + [
            Edge('P', 'D0', 10, 100, 0),
            Edge('D0', 'D1', 100, 100, 0),
            Edge('D1', 'D2', 100, 100, 0),
            Edge('D2', 'D3', 100, 100, 0),
            Edge('D3', 'D4', 100, 100, 0),
            Edge('D4', 'D5', 100, 100, 0),
            Edge('D5', 'D6', 100, 100, 0),
            Edge('D6', 'D7', 100, 100, 0),
        ],
    )
    unrelated_paths = paths(unrelated)
    assert unrelated_paths == original_paths
    assert {edge for route, _ in unrelated_paths for edge in route} == original_edges
    assert sum(unrelated.edges[index].cost for index in original_edges) == sum(
        original.edges[index].cost for index in original_edges
    )

    disconnected = replace(original, target='missing-target')
    assert paths(disconnected) == []
    fractional = Case('fractional', [Edge('P', 'T', 0.25, 1, 0)], [1], [(0, 0)] * 4)
    assert paths(fractional) == [((0,), UNIT // 400)]
    assert reference(fractional) == UNIT // 400
    too_precise = replace(fractional, edges=[Edge('P', 'T', 0.12345678901, 1, 0)])
    try:
        paths(too_precise)
    except ValueError as exc:
        assert '精度' in str(exc)
    else:
        raise AssertionError('A path weight was silently rounded down')
    print('Checked unreachable branches, disconnected targets and relevant depth limits.')


def check_stop_bounds(case, routes, state, balance):
    """Check every affordable continuation against the reported optimistic bounds."""
    seen = state['seen']
    confirmed = {i for i, value in seen.items() if value}
    rejected = set(seen) - confirmed
    available = [i for i, edge in enumerate(case.edges) if i not in seen and edge.cost <= balance]
    for size in range(len(available) + 1):
        for chosen in itertools.combinations(available, size):
            if sum(case.edges[i].cost for i in chosen) > balance:
                continue
            # All successes maximize confirmations, all failures minimize remaining weight.
            passed = confirmed.union(chosen)
            failed = rejected.union(chosen)
            best_low = sum(w for route, w in routes if passed.issuperset(route))
            best_high = sum(w for route, w in routes if failed.isdisjoint(route))
            assert best_low <= state['reachable_low'] < case.threshold * (UNIT // 100)
            assert best_high >= state['unavoidable_high'] >= case.threshold * (UNIT // 100)


def check_decisive_policy_exhaustive():
    rng = random.Random(8675309)
    cfg = read_result('protocol.json')
    thresholds = (10, 25, 50, 75, 90)
    unmodeled_bounds = (0, UNIT // 10, UNIT)
    graph_count = 0
    state_count = 0
    budget_count = 0

    for graph_index in range(80):
        depth = rng.randint(2, 4)
        width = rng.randint(2, 3)
        layers = [['P']]
        layers.extend([
            [f'N{level}_{index}' for index in range(width)]
            for level in range(1, depth)
        ])
        layers.append(['T'])
        edges = []
        for level in range(1, len(layers)):
            for target in layers[level]:
                parents = layers[level - 1]
                selected = rng.sample(parents, rng.randint(1, len(parents)))
                remaining = 100
                for position, source in enumerate(selected):
                    if position + 1 == len(selected):
                        percentage = remaining
                    else:
                        minimum = 1
                        maximum = remaining - (len(selected) - position - 1)
                        percentage = rng.randint(minimum, maximum)
                    remaining -= percentage
                    edges.append(Edge(source, target, percentage, rng.randint(1, 4), rng.randrange(4)))

        edge_count = len(edges)
        template = Case(
            f'exhaustive-{graph_index}', edges, [1] * edge_count,
            [(rng.randint(0, 5), 5) for _ in range(4)],
            threshold=thresholds[graph_index % len(thresholds)],
        )
        routes = paths(template)
        if not routes or edge_count > 15:
            continue

        full_cost = sum(edge.cost for edge in edges)
        budgets = sorted({0, 1, full_cost // 4, full_cost // 2, full_cost})
        unmodeled_upper = unmodeled_bounds[graph_index % len(unmodeled_bounds)]
        graph_count += 1
        for flags in itertools.product((0, 1), repeat=edge_count):
            case = replace(template, outcome=list(flags))
            truth = reference(case)
            expected = 'yes' if truth >= case.threshold * (UNIT // 100) else 'no'
            state_count += 1
            for budget in budgets:
                baseline = solve(
                    case, routes, 'gain', budget, cfg['prior'], cfg['strength'],
                    weights=cfg['ga'], unmodeled_upper=unmodeled_upper,
                )
                guarded = solve(
                    case, routes, 'decisive', budget, cfg['prior'], cfg['strength'],
                    weights=cfg['ga'], unmodeled_upper=unmodeled_upper,
                )
                stopped = solve(case, routes, 'guarded', budget, cfg['prior'], cfg['strength'],
                                weights=cfg['ga'], unmodeled_upper=unmodeled_upper)
                assert stopped['verdict'] == guarded['verdict']
                assert stopped['cost'] <= guarded['cost']
                assert stopped['low'] <= guarded['low'] <= guarded['high'] <= stopped['high']
                if stopped['verdict'] != 'wait':
                    assert stopped['cost'] == guarded['cost']
                assert baseline['low'] <= truth <= baseline['high']
                assert guarded['low'] <= truth <= guarded['high']
                assert guarded['verdict'] in ('wait', expected)
                if baseline['verdict'] != 'wait':
                    assert guarded['verdict'] == expected
                    assert guarded['cost'] <= baseline['cost']
                budget_count += 1

    assert graph_count >= 60
    assert state_count >= 10_000
    print(
        f'Exhaustively checked decisive-policy outcomes on {graph_count} generated DAGs, '
        f'{state_count} hidden states and {budget_count} state-budget pairs, '
        f'covering thresholds {thresholds} and unmodeled bounds '
        f'{[round(value / UNIT * 100) for value in unmodeled_bounds]}%.'
    )


def check_scope_audits():
    public = audit_disclosures()
    assert public == read_result('external_audit.json')
    assert public["rows"] == public["matched_rows"] == 7
    assert public["model_cases"] == public["matched_model_cases"] == 2
    assert [item["engine_percent"] for item in public["model_checks"]] == ["23", "69"]

    calculated = omission_audit()
    calculated["source_class_omission"] = source_class_omission_audit()
    frozen = read_result('robustness.json')
    assert calculated == frozen
    for row in calculated["results"]:
        if row["completeness_mode"] == "unverified":
            assert row["false_yes"] == row["false_no"] == 0
            assert row["interval_contains_truth"] == row["n"]
    source_audit = calculated["source_class_omission"]
    assert source_audit["graphs_per_source"] == 250
    assert len(source_audit["results"]) == 16
    for row in source_audit["results"]:
        if row["completeness_mode"] == "unverified":
            assert row["false_yes"] == row["false_no"] == 0
            assert row["interval_contains_truth"] == row["n"]
    print('Checked two official ownership chains and incomplete-candidate safeguards.')


def check_public_evidence_retrieval():
    archived = json.loads((ROOT / 'data/source_pages_raw.json').read_text(encoding='utf8'))
    for record in load_index()[0]:
        year, page = record['year'], record['pdf_page']
        snapshot = archived[str(year)]
        assert snapshot['sha256'] == record['sha256']
        assert ' '.join(snapshot['pages'][str(page)].split()) == ' '.join(page_preview(year, page).split())
    with TemporaryDirectory() as directory:
        calculated = audit_public_evidence(Path(directory) / 'audit.json')
        exported = export_public_evidence(Path(directory) / 'public_evidence.csv')
        assert exported.read_bytes().splitlines() == (RESULTS / 'public_evidence.csv').read_bytes().splitlines()
    frozen = read_result('evidence_rag_audit.json')
    assert calculated == frozen
    assert calculated['corpus_documents'] == 8
    assert calculated['query_count'] == 8
    assert calculated['hit_at_1'] == calculated['hit_at_3'] == calculated['mrr'] == 1.0
    assert calculated['evidence_recall_at_3'] == 1.0
    assert calculated['numeric_cases'] == calculated['numeric_cases_passed'] == 5
    assert calculated['unsupported_query_abstention']
    assert calculated['unrelated_query_count'] == 32
    assert calculated['unrelated_queries_abstained'] == calculated['unrelated_query_count']
    assert calculated['challenge_query_count'] == 16
    assert calculated['challenge_hit_at_1'] == calculated['challenge_hit_at_3'] == 1.0
    assert calculated['challenge_mrr'] == calculated['challenge_evidence_recall_at_3'] == 1.0
    assert calculated['challenge_answer_successes'] == calculated['challenge_query_count']
    assert calculated['challenge_answer_relevant_top1'] == calculated['challenge_query_count']
    answer_query_ids = {item['id'] for item in calculated['challenge_answer_queries']}
    assert len(answer_query_ids) == calculated['challenge_query_count']
    assert all(
        item['answer_status'] == 'evidence_found' and item['relevant_top1']
        for item in calculated['challenge_answer_queries']
    )
    assert calculated['unique_source_pages'] == 6
    assert calculated['source_attribution_complete']
    assert calculated['official_source_hashes_match']
    assert calculated['reverse_ownership_guard']['supported_relation_pairs'] == 6
    assert len(calculated['ownership_relation_probes']) == 7
    assert all(
        item['answer_status'] == item['expected_status']
        and item['record_id'] == item['expected_record_id']
        for item in calculated['ownership_relation_probes']
    )
    assert len(calculated['ambiguous_relation_probes']) == 9
    assert all(
        item['answer_status'] == 'insufficient_evidence' and item['result_count'] == 0
        for item in calculated['ambiguous_relation_probes']
    )
    assert calculated['ownership_relation_probe_count'] == 16
    assert calculated['ownership_relation_probes_passed'] == 16
    assert len(set(calculated['unsupported_queries'])) == 32
    records = search_public_evidence('2022 年报伯克希尔能源 92% 持股比例', 5)
    assert records[0]['id'] == 'bh-2022-bhe'
    assert records[0]['year'] == 2022 and records[0]['pdf_page'] == 24
    assert records[0]['source_verification']['page_excerpt_matched']
    for query, expected in (
        ('2022 年报伯克希尔能源 92% 持股比例', 'bh-2022-bhe'),
        ('2022 年报伯克希尔能源持股比例', 'bh-2022-bhe'),
        ('2022 年伯克希尔持有伯克希尔能源多少股份？', 'bh-2022-bhe'),
        ('2022年伯克希尔持有伯克希尔能源多少股权？', 'bh-2022-bhe'),
        ('2022 年报 BHE 持股比例', 'bh-2022-bhe'),
        ('Berkshire BHE 92% 2022', 'bh-2022-bhe'),
        ('2023 Pilot 80%', 'bh-2023-pilot'),
        ('How much more of Pilot Travel Centers was acquired in January 2023?', 'bh-2023-pilot'),
    ):
        response = answer_public_evidence(query)
        assert response['answer_status'] == 'evidence_found'
        assert response['results'][0]['id'] == expected
    for query in (
        '2022 年伯克希尔能源持有伯克希尔多少股份？',
        '2022 年伯克希尔持有伯克希尔能源多少股？',
        '2024 年伯克希尔持有未知企业多少股权？',
        '2024 年伯克希尔持有微软多少普通股？',
        '2024 年伯克希尔持有英伟达多少普通股？',
        '2024 年伯克希尔持有可口可乐多少普通股？',
        '2024 年伯克希尔持有比亚迪多少普通股？',
        'How many shares of Microsoft did Berkshire hold at year end 2024?',
    ):
        response = answer_public_evidence(query)
        assert response['answer_status'] == 'insufficient_evidence'
    for query in (
        'What percentage of Berkshire does Occidental own?',
        'What was the percentage of Berkshire owned by Pilot?',
        'What percentage of Berkshire Hathaway is owned by Kraft Heinz?',
        'How much Berkshire Hathaway stock does Occidental own?',
        'Cove Point owns what percentage of Berkshire Hathaway?',
    ):
        response = answer_public_evidence(query)
        assert response['answer_status'] == 'insufficient_evidence'
        assert not response['results']
    for query in (
        'What percentage of Disney did Berkshire hold in 2024?',
        '2024 年伯克希尔持有星巴克多少普通股？',
        '2024年伯克希尔对百事可乐的持股？',
        '2024年伯克希尔持有美国运通普通股的比例？',
        '在 2024 年伯克希尔持有 Chevron 的比例多少？',
        '伯克希尔在 2024 年拥有微软公司多少股份？',
        'What share of Walmart did Berkshire own in 2024?',
        '2024 年伯克希尔持有丰田股份比例？',
        'How much of JPMorgan was owned in 2024?',
        '2023 年伯克希尔持有星巴克多少普通股？',
        "What were Berkshire's 2024 dividend payments from Kraft Heinz?",
        '截至2024年，伯克希尔持有Adobe多少股份？',
        'How many shares of Nike did Berkshire own in 2023?',
    ):
        response = answer_public_evidence(query)
        assert response['answer_status'] == 'insufficient_evidence'
    print('Checked eight directed queries, 16 bilingual challenge queries, five calculations, 32 scope abstentions and 16 ownership-relation probes.')


def check_knapsack_example():
    # The last item fits only fractionally. The cheaper bound alone leaves the verdict open.
    case = sample(3587, 'test', 0, 3)
    routes = paths(case)
    budget = sum(case.edges[i].cost for i in {i for route, _ in routes for i in route}) // 4
    assert budget == 8
    basic = solve(case, routes, 'guarded', budget, cfg['prior'], cfg['strength'], use_knapsack=False)
    full = solve(case, routes, 'guarded', budget, cfg['prior'], cfg['strength'], explain=True)
    assert basic['verdict'] == full['verdict'] == 'wait'
    assert (basic['cost'], full['cost']) == (5, 3)
    state = full['history'][-1]
    seen = state['seen']
    unresolved = [(tuple(i for i in route if i not in seen), weight) for route, weight in routes
                  if any(i not in seen for i in route) and all(seen.get(i, 1) for i in route)]
    reachable, uncuttable = budget_bounds(unresolved, case.edges, budget - full['cost'],
                                          full['low'], 0, use_knapsack=False)
    assert (reachable, uncuttable) == (224675 * UNIT // 1000000, 2142 * UNIT // 10000)
    assert state['high'] == 615566 * UNIT // 1000000
    assert state['unavoidable_high'] == 269541 * UNIT // 1000000
    check_stop_bounds(case, routes, state, budget - full['cost'])


def check_filing_costs(original):
    stress_rows = []
    panel = filing_costs.audit(cfg, stress_rows)
    assert panel == read_result('filing_costs.json')
    assert len(panel['graphs']) == 8 and len({g['company'] for g in panel['graphs']}) == 7
    assert sum(s['n'] for s in panel['summaries']) == 456
    original_by_key = {item['key']: item for item in original}
    steps = 0
    for graph in panel['graphs']:
        if graph['key'] not in original_by_key:
            continue
        group = next(g for g in graph['groups'] if g['threshold'] == 50 and g['pricing'] == 'uniform')
        steps += len(group['witnesses'])
        old = original_by_key[graph['key']]['runs']
        assert len(group['runs']) == len(old)
        for new, prior in zip(group['runs'], old):
            assert all(new[key] == value for key, value in prior.items())
    assert steps == 39
    assert [x['verdict'] for x in panel['missing']['runs'] if x['threshold'] == 53] == ['no', 'wait', 'wait']
    assert panel['fresh']['deferred']['n'] == 379
    assert panel['fresh']['deferred']['costs']['decisive'] == 5726
    assert panel['fresh']['deferred']['costs']['guarded'] == 4940
    with (RESULTS / 'filing_stress.csv').open(encoding='utf8', newline='') as stream:
        for actual, saved in zip(stress_rows, csv.DictReader(stream), strict=True):
            assert {k: str(v) for k, v in actual.items()} == saved
    stress = panel['stress']['total']
    assert (stress['edge_thresholds'], stress['flips'], stress['n']) == (114, 36, 4264)
    assert (stress['decided'], stress['stopped'], stress['saved']) == (3401, 215, 215)
    for row in stress_rows:
        assert row['gain_verdict'] == row['verdict']
        assert row['gain_cost'] == row['before'] and row['gain_stop_cost'] == row['after']
    print('Verified 4,264 single-failure replays across 114 edge-threshold pairs.')
    print('Verified 456 paired replays on eight filing graphs, 39 rejection witnesses and the coverage case.')


def check_policy_and_filings():
    with (RESULTS / 'policy_pairs.csv').open(encoding='utf8', newline='') as stream:
        rows = [{key: val if key in ('id', 'split') else int(val) for key, val in row.items()}
                for row in csv.DictReader(stream)]
    policy_eval.validate(rows, cfg)
    fresh = [r for r in rows if r['batch'] == 4]
    assert all(r['gain'] == r['decisive'] for r in fresh)
    assert sum(r['gain_stop_cost'] for r in fresh) == 15041
    assert sum(r['guarded_width'] > r['decisive_width'] for r in fresh) == 165
    stopping_study.verify(rows, cfg)
    check_knapsack_example()
    replay = filings.audit(cfg)
    assert replay == read_result('ownership_replay.json')
    assert {r['company'] for r in replay} == {'联通香港', '中国国航', '中国东航', '中远海控'}
    assert len(replay) == 5 and sum(len(r['runs']) for r in replay) == 28
    assert all(r['saved'] == 0 for r in replay)
    print('Verified five filing snapshots from four issuers, including 28 budget replays.')
    check_filing_costs(replay)
    assert policy_eval.report(rows) == read_result('policy_eval.json')
    subset = json.loads(retrieval_eval.SUBSET.read_text(encoding='utf8'))
    assert retrieval_eval.evaluate(subset) == read_result('finqa_eval.json')
    assert unicom.audit(cfg) == read_result('unicom.json')
    print('Verified 6,400 paired cases, 198 external text-retrieval questions and two Unicom disclosures.')


def check_import():
    header = ','.join(CSV_FIELDS) + '\n'
    rows = '甲,乙,50,1,公告摘录,1\n乙,丙,50,1,年报摘录,1\n'
    query = dict(start='甲', target='丙', csv=header + rows)
    imported = inference(query, imported=True)
    assert imported['names']['P'] == '甲' and imported['names']['T'] == '丙'
    assert imported['methods'].keys() == INTERACTIVE.keys()
    assert all(r['low'] == UNIT // 4 and r['verdict'] == 'yes' for r in imported['methods'].values())
    failed = inference(dict(query, csv=header + rows.replace('年报摘录,1', '年报摘录,0')), imported=True)
    assert all(r['verdict'] == 'no' for r in failed['methods'].values())
    for malformed in [rows, header, header + rows * 2, header + rows + '丙,甲,1,1,公告摘录,1',
                      header + rows.replace('50,1,公告', '50,0,公告'), header + rows.replace('乙,丙', '乙,丁'),
                      header + rows.replace('50,1,', '33.333333,1,')]:
        try:
            inference(dict(query, csv=malformed), imported=True)
        except ValueError:
            continue
        raise AssertionError('Invalid import accepted')
    print('Checked CSV import and replay with decimal precision, graph and schema validation.')


def check_width_limit():
    # With one unit left, the joint case cannot be decided, but its interval can shrink.
    query = dict(case='joint', threshold='25', budget='3')
    original = inference(query)['methods']
    capped = inference(dict(query, max_widening_pp='5'))['methods']
    point = UNIT // 100
    for method, base in [('guarded', 'decisive'), ('gain_stop', 'gain')]:
        early = original[method]
        assert early['cost'] == 2 and early['verdict'] == 'wait'
        assert early['history'][-1]['widening_bound'] == 168 * point // 10
        continued = capped[method]
        assert continued['history'][2]['choice'] is not None
        assert continued['cost'] == 3 and continued['low'] == 84 * point // 10
        for field in ('cost', 'low', 'high', 'verdict'):
            assert continued[field] == original[base][field]
    for invalid in ('-1', '101', '1.5'):
        try:
            inference(dict(query, max_widening_pp=invalid))
        except ValueError:
            continue
        raise AssertionError('Invalid widening limit accepted')
    print('Verified the interval-widening limit for both early-stopping strategies.')


def check_tradeoff():
    widths, pages, report = stop_loss.calculate()
    for filename, rows in [('width_pairs.csv', widths), ('page_pairs.csv', pages)]:
        with (RESULTS / filename).open(encoding='utf-8-sig', newline='') as stream:
            archived = csv.DictReader(stream)
            assert archived.fieldnames == list(rows[0]), filename
            for index, (saved, calculated) in enumerate(zip(archived, rows, strict=True), 2):
                assert saved == {k: str(v) for k, v in calculated.items()}, (filename, index)
    assert report == read_result('tradeoff.json')
    print(f'Verified {len(widths):,} snapshots at {len(stop_loss.LIMITS)} widening limits '
          f'and {len(pages)} annual-report page replays.')


def check():
    if not __debug__:
        raise RuntimeError('核对实验需要启用 Python 断言，请使用默认设置运行。')
    check_import()
    check_width_limit()
    total = 0
    for key in ["demo", "joint", "near"]:
        case = load_example(key, False)
        routes = paths(case)
        full = sum(e.cost for e in case.edges)
        for flags in itertools.product([0, 1], repeat=len(case.edges)):
            c = replace(case, outcome=list(flags))
            truth = reference(c)
            for b in range(full + 1):
                for m in INTERACTIVE:
                    a = solve(
                        c, routes, m, b, cfg["prior"], cfg["strength"], True, weights=cfg["ga"]
                    )
                    assert a["cost"] <= b and a["low"] <= truth <= a["high"]
                    assert a["verdict"] in ("wait", "yes" if truth >= UNIT // 4 else "no")
                    assert a["verdict"] != "wait" or b < full
                    if m == 'gain':
                        adaptive = a
                    if m == 'decisive':
                        guarded = a
                    if m in ('gain_stop', 'guarded'):
                        base = adaptive if m == 'gain_stop' else guarded
                        assert a['verdict'] == base['verdict'] and a['cost'] <= base['cost']
                        assert a['history'][:-1] == base['history'][:a['checks']]
                        final = a['history'][-1]
                        if 'reachable_low' in final:
                            check_stop_bounds(c, routes, final, b - a['cost'])
                    for prev, now in zip(a["history"], a["history"][1:]):
                        assert prev["low"] <= now["low"] <= truth <= now["high"] <= prev["high"]
                        assert now["cost"] - prev["cost"] == c.edges[prev["choice"]].cost
                    total += 1
                if adaptive['verdict'] != 'wait':
                    assert guarded['verdict'] == adaptive['verdict'] and guarded['cost'] <= adaptive['cost']
    for bad in [Edge("T", "P", 10, 1, 0), Edge("C", "T", 60, 1, 0), Edge("A", "T", 1, 1, 0)]:
        c = demo()
        c.edges.append(bad)
        try:
            paths(c)
        except ValueError:
            continue
        raise AssertionError("Invalid graph accepted")
    long_chain = [Edge(str(i), str(i + 1), 90, 1, 0) for i in range(7)]
    too_deep = Case("too-deep", long_chain, [1] * 7, [(4, 5)] * 4, start="0", target="7")
    try:
        paths(too_deep)
    except ValueError as error:
        assert "六跳" in str(error)
    else:
        raise AssertionError("A seven-hop path was silently truncated")
    with (RESULTS / "trials.csv").open(encoding="utf8", newline="") as f:
        counts = defaultdict(lambda: [0, 0])
        deferred = {}
        baseline = {}
        for r in csv.DictReader(f):
            assert int(r["low"]) <= int(r["truth"]) <= int(r["high"])
            assert int(r["cost"]) * 100 <= int(r["ratio"]) * int(r["full"])
            assert r["decided"] == r["correct"]
            if r["n"] == "5":
                k = r["split"], r["method"], r["ratio"]
                counts[k][0] += int(r["correct"])
                counts[k][1] += 1
                if r['method'] == 'gain' and r['ratio'] == '25':
                    key = '-'.join(r[field] for field in ('split', 'seed', 'graph', 'query'))
                    if r['decided'] == '0':
                        deferred[key] = r
                    elif r['split'] == 'test':
                        baseline[key] = r
    results = read_result('summary.json')
    for (sp, m, b), (x, n) in counts.items():
        row = results[sp]["metrics"][m][b]
        assert row["count"] == x and row["N"] == n
    assert len(counts) == len(METHODS) * 2 * 5
    print(f"Passed {total} teaching-case decisions and {len(counts)} main summary cells.")
    assert len(baseline) == counts['test', 'gain', '25'][0]
    check_budget(deferred, baseline)
    check_replication()
    check_policy_ceiling()
    check_target_relevant_paths()
    check_decisive_policy_exhaustive()
    check_scope_audits()
    check_public_evidence_retrieval()
    check_policy_and_filings()
    check_tradeoff()


if __name__ == "__main__":
    check()
