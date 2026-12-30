"""Local, read-only interactive replay and fresh budgeted inference."""

import csv
import io
import json
import re
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.parse import unquote
import argparse
import webbrowser
from threading import Timer

from equitytrace.engine import Case, Edge, demo, paths, solve, EXTRA_METHODS, METHODS, SOURCES, UNIT
from equitytrace.evidence_rag import (
    load_index as load_public_evidence_records,
    answer as retrieve_public_evidence,
    page_context as find_public_evidence_page,
    page_preview as get_public_evidence_preview,
    verify_source_page as audit_public_source_pdf,
)

from equitytrace.storage import ROOT, RESULTS, read_result
from experiments.disclosures import filing_costs, filings, unicom

PROTOCOL = read_result('protocol.json')
INTERACTIVE = METHODS | EXTRA_METHODS | {'gain_stop': '自适应校准＋早停', 'guarded': '双向必判＋早停'}
CSV_FIELDS = ['股东', '被投资企业', '持股比例(%)', '核验成本', '来源类型', '有效状态']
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


def imported_case(args):
    if not isinstance(args, dict) or not all(isinstance(v, str) for v in args.values()):
        raise ValueError('请用文本提交 CSV 和查询参数')
    start = args.get('start', '').strip()
    target = args.get('target', '').strip()
    if not start or not target or start == target:
        raise ValueError('请指定不同的查询股东和目标企业')
    names = {'P': start, 'T': target}
    ids = {start: 'P', target: 'T'}
    rows = csv.reader(io.StringIO(args.get('csv', '').lstrip('\ufeff'), newline=''), strict=True)
    if next(rows, []) != CSV_FIELDS:
        raise ValueError('请保留示例的六列表头，并使用英文逗号分隔')
    edges, outcomes = [], []
    for fields in rows:
        if not fields:
            continue
        if len(edges) >= 20:
            raise ValueError('一次最多导入 20 条持股记录')
        if len(fields) != len(CSV_FIELDS):
            raise ValueError(f'第 {rows.line_num} 行应有六列')
        a, b, pct, cost, src, valid = (value.strip() for value in fields)
        for name in (a, b):
            if not 1 <= len(name) <= 60 or not name.isprintable():
                raise ValueError(f'第 {rows.line_num} 行的主体名称须为 1 至 60 个可打印字符')
            if name not in ids:
                ids[name] = f'N{len(ids) - 1}'
                names[ids[name]] = name
        if not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,6})?', pct) or not 0 < float(pct) <= 100:
            raise ValueError(f'第 {rows.line_num} 行的百分数须大于 0 且不超过 100，最多六位小数')
        if not re.fullmatch(r'[1-9][0-9]{0,3}', cost):
            raise ValueError(f'第 {rows.line_num} 行的核验成本须为 1 至 9999 的整数')
        if src not in SOURCES or valid not in ('0', '1'):
            raise ValueError(f'第 {rows.line_num} 行请检查来源类型和有效状态（1 或 0）')
        edges.append(Edge(ids[a], ids[b], float(pct), int(cost), SOURCES.index(src)))
        outcomes.append(int(valid))
    return Case('custom', edges, outcomes, [(0, 0)] * len(SOURCES)), names


def inference(args, *, imported=False):
    if imported:
        c, names = imported_case(args)
        return run_case(c, args, names)
    key = args.get("case", "demo")
    if args.get("invalid", "0") not in ("0", "1"):
        raise ValueError("请选择原始记录或关键边失效")
    c = load_example(key, args.get("invalid") == "1")
    disclosure = unicom.source(key) if key in unicom.REPORTS else None
    names = unicom.NAMES if disclosure else EXAMPLES[key][1]
    return run_case(c, args, names, disclosure, key)


def run_case(c, args, names, disclosure=None, key='custom'):
    full = sum(e.cost for e in c.edges)
    try:
        c.threshold = int(args.get("threshold", c.threshold))
        budget = int(args.get("budget", full))
        unmodeled_percent = int(args.get("unmodeled", "0"))
        max_widening_pp = int(args.get('max_widening_pp', '100'))
    except ValueError as err:
        raise ValueError("阈值、预算、候选图外上限和早停加宽上限必须是整数") from err
    if not (
        1 <= c.threshold <= 100
        and 0 <= budget <= full
        and 0 <= unmodeled_percent <= 100
    ):
        raise ValueError("请检查阈值、核验预算或候选图外权益上限")
    routes = paths(c)
    if not routes:
        raise ValueError('查询股东与目标企业之间没有持股路径，请核对名称和方向')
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
            max_widening_pp=max_widening_pp,
        )
    return dict(
        key=key,
        names=names,
        sources=['公告摘录', '联通年报第3页'] if disclosure else SOURCES,
        disclosure=disclosure,
        unit=UNIT,
        threshold=c.threshold,
        budget=budget,
        unmodeled_percent=unmodeled_percent,
        max_widening_pp=max_widening_pp,
        edges=[vars(e) for e in c.edges],
        routes=routes,
        methods=methods,
        labels=INTERACTIVE,
    )


def read_results(filename):
    with (RESULTS / filename).open(encoding="utf-8-sig", newline="") as stream:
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
    with (RESULTS / "queries.jsonl").open(encoding="utf8") as stream:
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
                    raise ValueError("核验轨迹与预算曲线不一致，请运行 python run_experiments.py。")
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
            raise ValueError('最低成本记录与持股路径数据不匹配，请运行 python run_experiments.py。')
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
    report = read_result('replication.json')
    ceiling = read_result('decision_audit.json')
    examples = {'test-227-17-1', 'test-227-17-3'}
    expected = {r['id']: r for r in report['trials'] if r['id'] in examples}
    cases = {}
    with (RESULTS / 'queries.jsonl').open(encoding='utf8') as stream:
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
                    raise ValueError('复测与保存的轨迹不一致，请运行 python run_experiments.py。')
                example[method] = run['history']
            cases[case.key] = example
            if cases.keys() == examples:
                break
    if cases.keys() != examples:
        raise ValueError('原始快照缺失，请重新解压完整项目。')
    comparison = read_result('policy_eval.json')
    sensitivity = read_result('early_stop.json')
    ownership = read_result('ownership_replay.json')
    panel = read_result('filing_costs.json')
    return dict(unit=UNIT, labels=INTERACTIVE, examples=cases, comparison=comparison, sensitivity=sensitivity,
                filing_costs=panel, tradeoff=read_result('tradeoff.json'),
                ownership=ownership,
                original=report['table3'], holdout=report['table4'],
                policy_ceiling=ceiling['policy_ceiling'])


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if urlsplit(self.path).path != '/api/import':
            self.send_error(404)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 65536:
                raise ValueError('请提交不超过 64 KB 的请求')
            payload = json.loads(self.rfile.read(length).decode('utf8'))
            self.send_json(inference(payload, imported=True))
        except (csv.Error, json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            self.send_json({'error': '请检查 UTF-8 编码、CSV 引号及请求格式'}, 400)
        except ValueError as err:
            self.send_json({'error': str(err)}, 400)

    def do_GET(self):
        url = urlsplit(self.path)
        try:
            if url.path == "/api/run":
                data = inference({k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()})
                self.send_json(data)
            elif url.path == "/api/evidence":
                self.send_bytes((RESULTS / "evidence.json").read_bytes(), "application/json")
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
                report_path = RESULTS / "evidence_rag_audit.json"
                if not report_path.is_file():
                    from equitytrace.evidence_rag import audit as audit_public_evidence

                    audit_public_evidence()
                self.send_bytes(report_path.read_bytes(), "application/json")
            elif url.path == '/api/finqa':
                self.send_bytes((RESULTS / 'finqa_eval.json').read_bytes(), 'application/json')
            elif url.path == "/public-evidence.csv":
                export_path = RESULTS / "public_evidence.csv"
                if not export_path.is_file():
                    from equitytrace.evidence_rag import export_results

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
            elif url.path in ("/filing_costs.json", "/ownership_replay.json", "/replication.json",
                              "/tradeoff.json", "/supplement.json"):
                # Older bookmarks for the three-batch dataset still work.
                name = "replication.json" if url.path == "/supplement.json" else url.path[1:]
                self.send_bytes((RESULTS / name).read_bytes(), "application/json", name)
            elif url.path in ("/witnesses.csv", "/trials.csv", "/budget_audit.csv", "/budget_curve.csv",
                             "/policy_pairs.csv", "/early_stop_pairs.csv", "/filing_stress.csv",
                             "/width_pairs.csv", "/page_pairs.csv"):
                name = url.path[1:]
                self.send_bytes((RESULTS / name).read_bytes(), "text/csv; charset=utf-8", name)
            elif url.path == "/api/research":
                self.send_bytes((RESULTS / "summary.json").read_bytes(), "application/json")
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
