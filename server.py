"""Local, read-only interactive replay and fresh budgeted inference."""

import json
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
    c = load_example(key, args.get("invalid") == "1")
    c.threshold = int(args.get("threshold", "25"))
    budget = int(args.get("budget", sum(e.cost for e in c.edges)))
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


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        try:
            if url.path == "/api/run":
                data = inference({k: v[0] for k, v in parse_qs(url.query).items()})
                self.send_json(data)
            elif url.path == "/api/evidence":
                self.send_bytes((ROOT / "results/evidence.json").read_bytes(), "application/json")
            elif url.path == "/witnesses.csv":
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", "attachment; filename=witnesses.csv")
                self.end_headers()
                self.wfile.write((ROOT / "results/witnesses.csv").read_bytes())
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
            elif url.path == "/trials.csv":
                self.send_bytes((ROOT / "results/trials.csv").read_bytes(), "text/csv", True)
            else:
                self.send_error(404)
        except ValueError as err:
            self.send_json({"error": str(err)}, 400)

    def send_json(self, value, status=200):
        self.send_bytes(
            json.dumps(value, ensure_ascii=False).encode(),
            "application/json; charset=utf-8",
            status=status,
        )

    def send_bytes(self, data, mime, download=False, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="trials.csv"')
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
