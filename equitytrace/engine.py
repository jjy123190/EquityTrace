"""Finite DAGs and exact ownership certificates at a 10^-12 share resolution."""

from dataclasses import dataclass, asdict
from collections import defaultdict, deque
from fractions import Fraction
from math import prod
import heapq
import random

from equitytrace.storage import ROOT

DEPTH = 6
UNIT = 100**DEPTH
METHODS = {
    "random": "随机核验",
    "bfs": "广度优先",
    "astar": "A* 路径优先",
    "single": "最大单路径",
    "mass": "累计贡献",
    "static": "静态评分",
    "raw": "原始频率",
    "uniform": "等成本评分",
    "local": "单路径评分",
    "ga": "遗传排序",
    "gain": "自适应校准",
}
# Keep the eleven-method experiment and its original denominators fixed.
EXTRA_METHODS = {
    "mass_per_cost": "单位成本贡献",
    "immediate": "即时收益",
    "decision_first": "判定优先",
    "decisive": "双向必判优先",
}
SOURCES = ["公告摘录", "年报摘录", "历史档案", "第三方记录"]


@dataclass(frozen=True)
class Edge:
    a: str
    b: str
    pct: int | float
    cost: int
    src: int


@dataclass
class Case:
    key: str
    edges: list
    outcome: list
    counts: list
    threshold: int = 25
    start: str = "P"
    target: str = "T"

    def serialize(self):
        return asdict(self)

    @classmethod
    def load(cls, d):
        return cls(**{**d, "edges": [Edge(**e) for e in d["edges"]]})


def paths(case):
    """Enumerate target-relevant candidate paths without truncation."""
    out, order = _graph_structure(case)
    reachable = {case.start}
    for node in order:
        if node in reachable:
            reachable.update(case.edges[index].b for index in out[node])

    can_reach_target = {case.target}
    for node in reversed(order):
        if any(case.edges[index].b in can_reach_target for index in out[node]):
            can_reach_target.add(node)

    relevant_out = defaultdict(list)
    for index, edge in enumerate(case.edges):
        if edge.a in reachable and edge.b in can_reach_target:
            relevant_out[edge.a].append(index)

    longest = {case.start: 0}
    for node in order:
        if node not in longest:
            continue
        for index in relevant_out[node]:
            edge = case.edges[index]
            longest[edge.b] = max(longest.get(edge.b, 0), longest[node] + 1)
    if longest.get(case.target, 0) > DEPTH:
        raise ValueError("路径超出六跳，拒绝截断")

    found = []

    def visit(node, prefix, weight):
        if node == case.target:
            found.append((prefix, weight))
            return
        for index in relevant_out[node]:
            edge = case.edges[index]
            if isinstance(edge.pct, int):
                product, remainder = divmod(weight * edge.pct, 100)
            else:
                ratio = Fraction(str(edge.pct)) / 100
                product, remainder = divmod(weight * ratio.numerator, ratio.denominator)
            if remainder:
                raise ValueError('路径乘积超过定点精度，拒绝向下截断')
            visit(edge.b, prefix + (index,), product)

    visit(case.start, (), UNIT)
    return found


def _graph_structure(case):
    """Validate a candidate graph and return its adjacency lists and topological order."""
    out = defaultdict(list)
    totals = defaultdict(int)
    pairs = set()
    for i, e in enumerate(case.edges):
        if not (0 < e.pct <= 100 and isinstance(e.cost, int) and e.cost > 0) or (e.a, e.b) in pairs:
            raise ValueError("比例、成本或重复边异常")
        pairs.add((e.a, e.b))
        totals[e.b] += e.pct if isinstance(e.pct, int) else Fraction(str(e.pct))
        if totals[e.b] > 100:
            raise ValueError("同一企业的股东比例合计超过100%")
        out[e.a].append(i)
    indegree = defaultdict(int)
    for e in case.edges:
        indegree[e.b] += 1
        indegree[e.a] += 0
    free = deque(a for a in indegree if not indegree[a])
    order = []
    while free:
        a = free.popleft()
        order.append(a)
        for i in out[a]:
            b = case.edges[i].b
            indegree[b] -= 1
            if not indegree[b]:
                free.append(b)
    if len(order) != len(indegree):
        raise ValueError("本实验只接受无环持股图")
    return out, order


def reference(case):
    """Independent backward DP over verified true edges, using rational arithmetic."""
    incoming = defaultdict(list)
    for e, ok in zip(case.edges, case.outcome, strict=True):
        if ok:
            incoming[e.b].append(e)
    memo = {case.start: Fraction(1)}

    def ownership(node):
        if node not in memo:
            memo[node] = sum((ownership(e.a) * Fraction(str(e.pct)) / 100 for e in incoming[node]), Fraction())
        return memo[node]

    value = ownership(case.target) * UNIT
    assert value.denominator == 1
    return int(value)


def sample(seed, split, index, q, n=5):
    # One graph family shares source quality, topology and calibration history across queries.
    key = f"{split}-{seed}-{index}"
    rng = random.Random(key)
    shifted = split == "shift"
    centers = (0.94, 0.86, 0.71, 0.56) if not shifted else (0.83, 0.75, 0.60, 0.44)
    actual = [min(0.99, max(0.2, p + rng.uniform(-0.1, 0.1))) for p in centers]
    hist = random.Random(key + "-hist")
    trials = [[int(hist.random() < p) for _ in range(50)] for p in actual]
    counts = [(sum(h[:n]), n) for h in trials]
    depth = rng.choice([3, 4, 5, 6] if not shifted else [5, 6])
    k = rng.randint(2, 4) if not shifted else rng.randint(4, 6)
    layers = [["P"]] + [[f"N{d}{i}" for i in range(k)] for d in range(1, depth)] + [["T"]]
    edges = []
    for d in range(1, len(layers)):
        for b in layers[d]:
            prev = layers[d - 1]
            size = min(len(prev), rng.randint(1, 3) if not shifted else rng.randint(2, 4))
            parents = rng.sample(prev, size)
            if d > 1 and rng.random() < 0.47:
                parents.append("P")
            total = rng.randint(72, 100) if d > 1 else rng.randint(50, 100)
            cuts = [0] + sorted(rng.sample(range(1, total), len(parents) - 1)) + [total]
            for a, x, y in zip(parents, cuts, cuts[1:]):
                edges.append(Edge(a, b, y - x, rng.choice([1, 1, 2, 3, 5, 8]), rng.randrange(4)))
    rng.shuffle(edges)
    # Each q is a distinct evidence snapshot of the same ownership graph.
    obs = random.Random(key + f"-obs-{q}")
    truth = [int(obs.random() < actual[e.src]) for e in edges]
    return Case(key + f"-{q}", edges, truth, counts)


def demo(invalid=False):
    """Construct the P1 to C3 subgraph directly from the classroom holdings table."""
    import csv
    from decimal import Decimal

    ids = {"P1": "P", "C1": "A", "C2": "B", "C3": "T"}
    records = {}
    with (ROOT / "data" / "holdings.csv").open(encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        next(reader)
        for a, b, fraction in reader:
            if a in ids and b in ids:
                pct = Decimal(fraction) * 100
                if pct != int(pct) or (ids[a], ids[b]) in records:
                    raise ValueError("案例存在小数百分比或重复记录")
                records[ids[a], ids[b]] = int(pct)
    pairs = [("P", "A"), ("A", "B"), ("B", "T"), ("A", "T")]
    if set(records) != set(pairs):
        raise ValueError("恒通案例拓扑已变化，请重新指定证据来源")
    edges = [Edge(a, b, records[a, b], 1, i) for i, (a, b) in enumerate(pairs)]
    return Case("heng-tong", edges, [1, 1, 1, int(not invalid)], [(5, 5), (5, 5), (4, 5), (3, 5)])


def estimates(case, prior, strength):
    values = [
        (x + strength * p) / (n + strength) if n + strength else p
        for (x, n), p in zip(case.counts, prior)
    ]
    return [values[e.src] for e in case.edges]


def priority_order(case, routes, method):
    """Baseline traversal order over relevant edges. A* uses -log share via products."""
    relevant = sorted({i for r, _ in routes for i in r})
    if not relevant:
        return []
    if method == "random":
        random.Random(case.key + "-order").shuffle(relevant)
        return relevant
    if method == "bfs":
        order = {}
        for route, _ in routes:
            for depth, i in enumerate(route):
                order[i] = min(depth, order.get(i, DEPTH))
        return sorted(relevant, key=order.get)
    if method == "astar":
        # Exact best suffix on the DAG gives the admissible heuristic for max product.
        out = defaultdict(list)
        for i in relevant:
            out[case.edges[i].a].append(i)
        best = {case.target: 1.0}

        def suffix(a):
            if a not in best:
                best[a] = max(case.edges[i].pct / 100 * suffix(case.edges[i].b) for i in out[a])
            return best[a]

        queue = [(-suffix(case.start), (), case.start, 1.0)]
        seen = {}
        while queue:
            _, r, a, w = heapq.heappop(queue)
            if a == case.target:
                for i in r:
                    seen[i] = None
            for i in out[a]:
                e = case.edges[i]
                nw = w * e.pct / 100
                heapq.heappush(queue, (-nw * suffix(e.b), r + (i,), e.b, nw))
        return list(seen)
    return []


def rank(open_paths, edges, probs, method, weights=None):
    values = {}
    for pending, w in open_paths:
        joint = prod(probs[i] for i in pending)
        for i in pending:
            if method == "ga":
                a, b, c, d = weights
                score = w * (a + b * (1 - probs[i]) + c / len(pending)) / (edges[i].cost ** d)
            elif method in ("single", "mass"):
                score = w
            else:
                # All still-possible paths shrink on failure. A success settles only the last edge.
                score = w * (
                    (1 - probs[i]) + (probs[i] if len(pending) == 1 else joint / len(pending))
                )
                if method != "uniform":
                    score /= edges[i].cost
            if method in ("single", "local"):
                values[i] = max(values.get(i, 0), score)
            else:
                values[i] = values.get(i, 0) + score
    return values


def bound_changes(pending):
    """Return the lower-bound rise on success and upper-bound drop on failure."""
    rise, drop = defaultdict(int), defaultdict(int)
    for route, weight in pending:
        if len(route) == 1:
            rise[route[0]] += weight
        for edge in route:
            drop[edge] += weight
    return {edge: (rise[edge], weight) for edge, weight in drop.items()}


def extra_scores(
    pending,
    edges,
    probs,
    method,
    low,
    candidate_high,
    unmodeled_upper,
    threshold,
    changes,
):
    """The two threshold policies use the original adaptive score as tie-breaker."""
    if method in ("decision_first", "decisive"):
        fallback = rank(pending, edges, probs, "gain")
    scores = {}
    for edge, (rise, drop) in changes.items():
        cost, prob = edges[edge].cost, probs[edge]
        if method == "mass_per_cost":
            scores[edge] = drop / cost
        elif method == "immediate":
            scores[edge] = (rise + (1 - prob) * (drop - rise)) / cost
        else:
            on_pass = low + rise >= threshold
            fail_high = min(UNIT, candidate_high - drop + unmodeled_upper)
            on_fail = fail_high < threshold
            if method == "decisive":
                # With either outcome decisive, every sound continuation needs this edge.
                priority = on_pass and on_fail
            else:
                priority = (prob * on_pass + (1 - prob) * on_fail) / cost
            scores[edge] = (priority, fallback[edge])
    return scores


def budget_bounds(pending, edges, balance, low, unmodeled_upper, *, use_knapsack=True):
    """Optimistic final lower bound and unavoidable final upper bound, before observations."""
    reachable_low = low
    high = low + unmodeled_upper
    uncuttable = high
    impact = defaultdict(int)
    for route, weight in pending:
        high += weight
        if sum(edges[i].cost for i in route) <= balance:
            reachable_low += weight
        can_cut = False
        for i in route:
            if edges[i].cost <= balance:
                impact[i] += weight
                can_cut = True
        if not can_cut:
            uncuttable += weight
    if not use_knapsack:
        # Ablation: keep the reachable lower bound Y and only the uncuttable mass J.
        return reachable_low, min(UNIT, uncuttable)
    # Upper-bound the removable weight by allowing fractional checks and double counting.
    # Exact density comparisons and integer-valued weights keep the bound conservative.
    ordered = sorted(impact, key=lambda i: Fraction(impact[i], edges[i].cost), reverse=True)
    for i in ordered:
        cost = edges[i].cost
        high -= impact[i] * min(cost, balance) // cost
        balance -= cost
        if balance <= 0:
            break
    return reachable_low, min(UNIT, max(uncuttable, high))


def solve(
    case,
    routes,
    method,
    budget,
    prior,
    strength,
    explain=False,
    rng_order=None,
    weights=None,
    unmodeled_upper=0,
    *,
    use_knapsack=True,
    max_widening_pp=100,
):
    if method == "ga" and weights is None:
        raise ValueError("遗传排序需要验证集选定的权重")
    early_stop = method in ('gain_stop', 'guarded')
    if method == 'guarded':
        method = 'decisive'
    elif method == 'gain_stop':
        method = 'gain'
    if method not in METHODS and method not in EXTRA_METHODS:
        raise ValueError("未知算法")
    if not isinstance(unmodeled_upper, int) or not 0 <= unmodeled_upper <= UNIT:
        raise ValueError("候选图外权益上限必须在0%至100%之间")
    if type(max_widening_pp) is not int or not 0 <= max_widening_pp <= 100:
        raise ValueError('早停额外加宽上限必须是0至100之间的整数（百分点）')
    width_limit = max_widening_pp * (UNIT // 100)
    probs = estimates(case, prior, 0 if method == "raw" else strength)
    order = priority_order(case, routes, method) if rng_order is None else rng_order
    threshold = case.threshold * (UNIT // 100)
    static = rank(routes, case.edges, probs, "gain") if method == "static" else None
    cost = checks = low = 0
    left = list(routes)
    history = []
    seen = {}
    while True:
        candidate_high = low + sum(w for _, w in left)
        high = min(UNIT, candidate_high + unmodeled_upper)
        verdict = "yes" if low >= threshold else "no" if high < threshold else "wait"
        feasible = {i for r, _ in left for i in r if case.edges[i].cost + cost <= budget}
        choice = None
        widening_bound = None
        if early_stop and verdict == 'wait' and feasible:
            reachable, unavoidable = budget_bounds(
                left, case.edges, budget - cost, low, unmodeled_upper, use_knapsack=use_knapsack
            )
            if reachable < threshold <= unavoidable:
                # Any continuation leaves width at least Z - Y (Section 3.4).
                widening_bound = (high - low) - (unavoidable - reachable)
                if widening_bound <= width_limit:
                    feasible.clear()
        if verdict == "wait" and feasible:
            if method in EXTRA_METHODS:
                changes = bound_changes(left)
                scores = extra_scores(
                    left,
                    case.edges,
                    probs,
                    method,
                    low,
                    candidate_high,
                    unmodeled_upper,
                    threshold,
                    changes,
                )
                choice = max(feasible, key=lambda i: (scores[i], -i))
            elif order:
                choice = next(i for i in order if i in feasible)
            else:
                scores = static or rank(left, case.edges, probs, method, weights)
                choice = max(feasible, key=lambda i: (scores[i], -i))
        if explain:
            history.append(
                dict(
                    low=low, high=high, cost=cost, seen=dict(seen), verdict=verdict, choice=choice
                )
            )
            if widening_bound is not None:
                history[-1]['widening_bound'] = widening_bound
                if choice is None:
                    history[-1].update(reachable_low=reachable, unavoidable_high=unavoidable)
            if choice is not None and method in EXTRA_METHODS:
                rise, drop = changes[choice]
                history[-1].update(
                    pass_low=low + rise,
                    fail_high=min(UNIT, candidate_high - drop + unmodeled_upper),
                )
        if choice is None:
            return dict(
                cost=cost, checks=checks, low=low, high=high, verdict=verdict, history=history
            )
        ok = case.outcome[choice]
        seen[choice] = ok
        cost += case.edges[choice].cost
        checks += 1
        remaining = []
        for route, w in left:
            if choice not in route:
                remaining.append((route, w))
            elif ok and len(route) == 1:
                low += w
            elif ok:
                remaining.append((tuple(i for i in route if i != choice), w))
        left = remaining
