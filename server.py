"""Local, read-only interactive replay and fresh budgeted inference."""

import csv
import json
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import argparse
import webbrowser
from threading import Timer
from engine import Case, Edge, demo, paths, solve, METHODS, SOURCES, UNIT

ROOT = Path(__file__).resolve().parent
PROTOCOL = json.loads((ROOT / "results/protocol.json").read_text(encoding="utf8"))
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
        c.threshold = int(args.get("threshold", "25"))
        budget = int(args.get("budget", sum(e.cost for e in c.edges)))
    except ValueError as err:
        raise ValueError("阈值和预算必须是整数") from err
    if not (1 <= c.threshold <= 100 and 0 <= budget <= sum(e.cost for e in c.edges)):
        raise ValueError("请检查阈值或核验预算")
    routes = paths(c)
    methods = {}
    for name in METHODS:
        methods[name] = solve(
            c,
            routes,
            name,
            budget,
            PROTOCOL["prior"],
            PROTOCOL["strength"],
            True,
            weights=PROTOCOL["ga"],
        )
    return dict(
        key=key,
        names=EXAMPLES[key][1],
        sources=SOURCES,
        unit=UNIT,
        threshold=c.threshold,
        budget=budget,
        edges=[vars(e) for e in c.edges],
        routes=routes,
        methods=methods,
        labels=METHODS,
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
    rows = read_results("budget_audit.csv")
    for row in rows:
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
    return {"rows": rows, "curve": curve, "unit": UNIT, "replays": replay_changes(curve)}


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
            elif url.path in ("/witnesses.csv", "/trials.csv", "/budget_audit.csv", "/budget_curve.csv"):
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
            else:
                self.send_error(404)
        except FileNotFoundError:
            self.send_json({"error": "缺少实验记录，请重新解压完整项目或按说明复算。"}, 404)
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
