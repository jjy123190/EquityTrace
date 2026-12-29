"""Local, read-only interactive replay and fresh budgeted inference."""

import csv
import json
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.parse import unquote
import argparse
import webbrowser
from threading import Timer
import unicom
import filings
import filing_costs
from engine import Case, Edge, demo, paths, solve, EXTRA_METHODS, METHODS, SOURCES, UNIT
from evidence_rag import (
    load_index as load_public_evidence_records,
    answer as retrieve_public_evidence,
    page_context as find_public_evidence_page,
    page_preview as get_public_evidence_preview,
    verify_source_page as audit_public_source_pdf,
)

ROOT = Path(__file__).resolve().parent
PROTOCOL = json.loads((ROOT / "results/protocol.json").read_text(encoding="utf8"))
INTERACTIVE = METHODS | EXTRA_METHODS | {'guarded': '双向必判＋早停'}
EXAMPLES = {
    "demo": (
        "恒通科技 · 双路径",
        {"P": "王建国", "A": "华鑫控股", "B": "华鑫实业", "T": "恒通科技"},
    ),
    "joint": (
        "澄海科技 · 共享证据",
        {"P": "陈岚", "A": "远山资本", "B": "云启实业", "C": "成舟投资", "T": "澄海科技"},
    ),
    "near": (
        "启明物流 · 临界值",
        {"P": "周宁", "A": "东恒集团", "B": "普元投资", "T": "启明物流"},
    ),
}


def load_example(key, invalid):
    if key in unicom.REPORTS:
        return unicom.example(key, invalid)
    if key == "demo":
        return demo(invalid)
    if key == "joint":
        edges = [
            ("P", "A", 70, 2, 0),
            ("P", "B", 60, 1, 1),
            ("A", "C", 55, 3, 2),
            ("B", "C", 35, 1, 1),
            ("C", "T", 40, 1, 3),
            ("A", "T", 15, 4, 0),
            ("B", "T", 20, 2, 2),
        ]
        out = [1, 1, 1, 1, int(not invalid), 1, 0]
    elif key == "near":
        edges = [
            ("P", "A", 50, 1, 2),
            ("P", "B", 60, 1, 1),
            ("A", "T", 20, 2, 0),
            ("B", "T", 25, 2, 3),
        ]
        out = [1, 1, 1, int(not invalid)]
    else:
        raise ValueError("未知案例")
    return Case(key, [Edge(*x) for x in edges], out, [(5, 5), (4, 5), (4, 5), (2, 5)])


def inference(args):
    key = args.get("case", "demo")
    if args.get("invalid", "0") not in ("0", "1"):
        raise ValueError("请选择原始记录或关键边失效")
    c = load_example(key, args.get("invalid") == "1")
    try:
        c.threshold = int(args.get("threshold", c.threshold))
        budget = int(args.get("budget", sum(e.cost for e in c.edges)))
        unmodeled_percent = int(args.get("unmodeled", "0"))
    except ValueError as err:
        raise ValueError("阈值、预算和候选图外上限必须是整数") from err
    if not (
        1 <= c.threshold <= 100
        and 0 <= budget <= sum(e.cost for e in c.edges)
        and 0 <= unmodeled_percent <= 100
    ):
        raise ValueError("请检查阈值、核验预算或候选图外权益上限")
    routes = paths(c)
    unmodeled_upper = unmodeled_percent * (UNIT // 100)
    methods = {}
    for name in INTERACTIVE:
        methods[name] = solve(
            c,
            routes,
            name,
            budget,
            PROTOCOL["prior"],
            PROTOCOL["strength"],
            True,
            weights=PROTOCOL["ga"],
            unmodeled_upper=unmodeled_upper,
        )
    disclosure = unicom.source(key) if key in unicom.REPORTS else None
    return dict(
        key=key,
        names=unicom.NAMES if disclosure else EXAMPLES[key][1],
        sources=['公告摘录', '联通年报第3页'] if disclosure else SOURCES,
        disclosure=disclosure,
        unit=UNIT,
        threshold=c.threshold,
        budget=budget,
        unmodeled_percent=unmodeled_percent,
        edges=[vars(e) for e in c.edges],
        routes=routes,
        methods=methods,
        labels=INTERACTIVE,
    )


def read_results(filename):
    with (ROOT / "results" / filename).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def replay_snapshot(case, extras):
    routes = paths(case)
    full = sum(case.edges[i].cost for i in {i for route, _ in routes for i in route})
    runs = {}
    for extra in sorted(extras):
        budget = min(full, full // 4 + extra)
        result = solve(case, routes, "gain", budget, PROTOCOL["prior"], PROTOCOL["strength"], True)
        steps = []
        history = result["history"]
        for before, after in zip(history, history[1:]):
            edge = before["choice"]
            steps.append({"edge": edge + 1, "valid": after["seen"][edge], "cost": after["cost"]})
        runs[extra] = {
            "budget": budget, "steps": steps, "low": result["low"],
            "high": result["high"], "verdict": result["verdict"],
        }
    return runs


def replay_changes(curve):
    """Recompute each requested (snapshot, budget) once across both comparisons."""
    requested = defaultdict(set)
    for point in curve:
        extra = point["extra"]
        for key in point["lost_ids"]:
            requested[key].update((0, extra))
        for key in point["prev_gained_ids"] + point["prev_lost_ids"]:
            requested[key].update((extra - 1, extra))

    replays = {}
    if not requested:
        return replays
    with (ROOT / "results/queries.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            raw = json.loads(line)
            key = raw["key"]
            if key in requested:
                replays[key] = replay_snapshot(Case.load(raw), requested[key])
    if replays.keys() != requested.keys():
        raise ValueError("预算曲线与快照编号不一致，请重新生成实验结果。")
    for point in curve:
        extra = point["extra"]
        for field, start, gained in (
            ("lost_ids", 0, False),
            ("prev_lost_ids", extra - 1, False),
            ("prev_gained_ids", extra - 1, True),
        ):
            for key in point[field]:
                runs = replays[key]
                was_decided = runs[start]["verdict"] != "wait"
                now_decided = runs[extra]["verdict"] != "wait"
                if was_decided == now_decided or now_decided != gained:
                    raise ValueError("核验轨迹与预算曲线不一致，请重新运行 budget_audit.py。")
    return replays


def budget_report():
    """Read the offline analysis separately from interactive inference."""
    # The audit lists deferrals only. Use every original snapshot for Table 2 totals.
    categories = {}
    totals = Counter()
    for witness in read_results('witnesses.csv'):
        key = witness['id']
        if float(witness['sum_pct']) < int(witness['threshold_pct']):
            category = 'negative'
        else:
            category = 'multi' if int(witness['missed']) else 'single'
        categories[key] = category
        split = key.split('-', 1)[0]
        totals[f'{split}_{category}'] += 1
    rows = read_results("budget_audit.csv")
    for row in rows:
        if row['id'] not in categories:
            raise ValueError('最低成本记录与持股路径数据不匹配，请重新运行 evidence.py 和 budget_audit.py。')
        row['category'] = categories[row['id']]
        for name in ("positive", "budget", "feasible", "min_cost", "gap",
                     "truth", "gain_low", "gain_high", "low", "high"):
            row[name] = int(row[name])
        row["other_deciding_methods"] = [METHODS[m] for m in row["other_deciding_methods"].split()]
    curve = []
    for record in read_results("budget_curve.csv"):
        lists = {field: record.pop(field, "").split()
                 for field in ("lost_ids", "prev_gained_ids", "prev_lost_ids")}
        point = {key: int(v) for key, v in record.items()}
        point.update(lists)
        curve.append(point)
    return {"rows": rows, "totals": totals, "curve": curve, "unit": UNIT, "replays": replay_changes(curve)}


def replication_report():
    """Recompute both E11 examples from the original snapshots at their 25% budgets."""
    report = json.loads((ROOT / 'results/supplement.json').read_text(encoding='utf8'))
    ceiling = json.loads((ROOT / 'results/decision_audit.json').read_text(encoding='utf8'))
    examples = {'test-227-17-1', 'test-227-17-3'}
    expected = {r['id']: r for r in report['trials'] if r['id'] in examples}
    cases = {}
    with (ROOT / 'results/queries.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            raw = json.loads(line)
            if raw['key'] not in examples:
                continue
            case = Case.load(raw)
            routes = paths(case)
            relevant = {i for route, _ in routes for i in route}
            budget = sum(case.edges[i].cost for i in relevant) // 4
            example = {'budget': budget, 'threshold': case.threshold}
            for method in ('gain', 'decisive'):
                run = solve(case, routes, method, budget, PROTOCOL['prior'], PROTOCOL['strength'], True)
                saved = expected.get(case.key, {}).get(method, {})
                if any(run[k] != saved.get(k) for k in ('low', 'high', 'cost')):
                    raise ValueError('复测与保存的轨迹不一致，请运行 supplement.py。')
                example[method] = run['history']
            cases[case.key] = example
            if cases.keys() == examples:
                break
    if cases.keys() != examples:
        raise ValueError('原始快照缺失，请重新解压完整项目。')
    comparison = json.loads((ROOT / 'results/policy_eval.json').read_text(encoding='utf8'))
    sensitivity = json.loads((ROOT / 'results/early_stop.json').read_text(encoding='utf8'))
    ownership = json.loads((ROOT / 'results/ownership_replay.json').read_text(encoding='utf8'))
    panel = json.loads((ROOT / 'results/filing_costs.json').read_text(encoding='utf8'))
    return dict(unit=UNIT, labels=INTERACTIVE, examples=cases, comparison=comparison, sensitivity=sensitivity,
                filing_costs=panel,
                ownership=ownership,
                original=report['table3'], holdout=report['table4'],
                policy_ceiling=ceiling['policy_ceiling'])


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        try:
            if url.path == "/api/run":
                data = inference({k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()})
                self.send_json(data)
            elif url.path == "/api/evidence":
                self.send_bytes((ROOT / "results/evidence.json").read_bytes(), "application/json")
            elif url.path == "/api/budget":
                self.send_json(budget_report())
            elif url.path == "/api/replication":
                self.send_json(replication_report())
            elif url.path == "/api/public-evidence":
                params = parse_qs(url.query, keep_blank_values=True)
                try:
                    top_k = int(params.get("top_k", ["5"])[0])
                except ValueError as err:
                    raise ValueError("top_k 必须是 1 至 10 的整数") from err
                self.send_json(retrieve_public_evidence(params.get("q", [""])[0], top_k))
            elif url.path == "/api/public-evidence/audit":
                report_path = ROOT / "results" / "evidence_rag_audit.json"
                if not report_path.is_file():
                    from evidence_rag import audit as audit_public_evidence

                    audit_public_evidence()
                self.send_bytes(report_path.read_bytes(), "application/json")
            elif url.path == '/api/finqa':
                self.send_bytes((ROOT / 'results/finqa_eval.json').read_bytes(), 'application/json')
            elif url.path == "/public-evidence.csv":
                export_path = ROOT / "results" / "public_evidence.csv"
                if not export_path.is_file():
                    from evidence_rag import export_results

                    export_results()
                self.send_bytes(export_path.read_bytes(),
                                "text/csv; charset=utf-8", "public-evidence.csv")
            elif url.path == "/api/public-evidence/page":
                params = parse_qs(url.query, keep_blank_values=True)
                try:
                    year = int(params.get("year", [""])[0])
                    page = int(params.get("page", [""])[0])
                except ValueError as err:
                    raise ValueError("年报年份和页码必须是整数") from err
                record = find_public_evidence_page(year, page)
                self.send_json(record if record else {"error": "该页没有可预览的公开证据摘录"},
                               200 if record else 404)
            elif url.path == '/filing_costs.json':
                self.send_bytes((ROOT / 'results/filing_costs.json').read_bytes(),
                                'application/json', 'filing_costs.json')
            elif url.path == '/ownership_replay.json':
                self.send_bytes((ROOT / 'results/ownership_replay.json').read_bytes(),
                                'application/json', 'ownership_replay.json')
            elif url.path == "/supplement.json":
                self.send_bytes((ROOT / 'results/supplement.json').read_bytes(),
                                'application/json', 'supplement.json')
            elif url.path in ("/witnesses.csv", "/trials.csv", "/budget_audit.csv", "/budget_curve.csv",
                             "/policy_pairs.csv", "/early_stop_pairs.csv"):
                name = url.path[1:]
                self.send_bytes((ROOT / "results" / name).read_bytes(), "text/csv; charset=utf-8", name)
            elif url.path == "/api/research":
                self.send_bytes((ROOT / "results/summary.json").read_bytes(), "application/json")
            elif url.path in ("/", "/style.css", "/app.js"):
                page = {"/": "index.html", "/style.css": "style.css", "/app.js": "app.js"}[
                    url.path
                ]
                mime = {"/": "text/html", "/style.css": "text/css", "/app.js": "text/javascript"}[
                    url.path
                ]
                self.send_bytes((ROOT / "web" / page).read_bytes(), mime + "; charset=utf-8")
            elif url.path.startswith("/sources/"):
                filename = Path(unquote(url.path.removeprefix("/sources/"))).name
                if filename.endswith('.pdf') and filename[:-4] in filings.REPORTS:
                    self.send_bytes(filings.excerpt(filename[:-4]), 'application/pdf')
                elif filename.endswith('.pdf') and filename[:-4] in filing_costs.EXTRA:
                    self.send_bytes(filing_costs.excerpt(filename[:-4]), 'application/pdf')
                elif filename.endswith('.pdf') and filename[:-4] in unicom.REPORTS:
                    unicom.source(filename[:-4])
                    self.send_bytes((ROOT / 'data' / 'annual_reports' / filename).read_bytes(), 'application/pdf')
                elif not filename.endswith(".pdf") or filename[:-4] not in {"2022", "2023", "2024"}:
                    self.send_error(404)
                else:
                    record = next(item for item in load_public_evidence_records()[0] if item["year"] == int(filename[:-4]))
                    result = audit_public_source_pdf(record)
                    target = ROOT / "data" / "annual_reports" / filename
                    if result["status"] != "verified":
                        self.send_json({"error": "本地年报 PDF 与清单校验值不匹配"}, 409)
                        return
                    if not target.is_file():
                        self.send_json({"error": "本地年报 PDF 缺失，请重新解压完整代码包。"}, 404)
                        return
                    self.send_bytes(target.read_bytes(), "application/pdf", target.name)
            elif url.path == "/api/public-evidence/page-text":
                params = parse_qs(url.query, keep_blank_values=True)
                try:
                    year = int(params.get("year", [""])[0])
                    page = int(params.get("page", [""])[0])
                except ValueError as err:
                    raise ValueError("年报年份和页码必须是整数") from err
                record = find_public_evidence_page(year, page)
                if not record:
                    self.send_json({"error": "未找到对应的年报证据页"}, 404)
                else:
                    self.send_json({"text": get_public_evidence_preview(year, page)})
            else:
                self.send_error(404)
        except FileNotFoundError:
            self.send_json({"error": "缺少实验记录或公开年报 PDF，请重新解压完整项目或按说明复算。"}, 404)
        except ValueError as err:
            self.send_json({"error": str(err)}, 400)

    def send_json(self, value, status=200):
        self.send_bytes(
            json.dumps(value, ensure_ascii=False).encode(),
            "application/json; charset=utf-8",
            status=status,
        )

    def send_bytes(self, data, mime, download=None, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8756)
    parser.add_argument("--open", action="store_true")
    opts = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", opts.port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if opts.open:
            Timer(0.6, webbrowser.open, args=[url]).start()
        server.serve_forever()
