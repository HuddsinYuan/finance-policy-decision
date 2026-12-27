"""Bounded program synthesis. A program only combines contemporaneous estimates.
No I/O, imports from candidates, executable expressions or portfolio decisions.
"""

import hashlib
import json
import math
import random
import statistics as stats

VERSION = "selector-1"
BASE = "stable"
WINDOW = 26
NAMES = {
    "stable": "长期均值",
    "fast": "短期均值",
    "core": "稳健中值",
    "local": "近期中值",
    "last": "上次观测",
    "slow": "中期均值",
}
FACTORS = {
    "level": "近期水平",
    "surprise": "最近偏差",
    "trend": "快慢差",
    "spread": "方法分歧",
    "shock": "近期峰值",
    "bias": "低估频率",
}
OPERATORS = ("组合", "分段", "纠错")
BUDGET = 48


def digest(x):
    raw = json.dumps(x, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def version(track, tree):
    return ("F-" if track == "family" else "R-") + digest([VERSION, track, tree])[:10]


def frame(history, family=False):
    """Build a set of experts from the strictly preceding observations only."""
    if not history or any(
        type(x) not in (int, float)
        or not math.isfinite(x)
        or x < 0
        or (family and x not in (0, 1))
        for x in history
    ):
        raise ValueError("invalid observations")
    data = history[-52:]

    def average(n):
        span = data[-n:]
        return (sum(span) + 1) / (len(span) + 2) if family else stats.fmean(span)

    base, fast = average(52), average(4)
    values = {
        BASE: base,
        "fast": fast,
        "core": stats.median(data[-26:]),
        "local": stats.median(data[-8:]),
        "last": data[-1],
        "slow": average(13),
    }
    scale = 1 if family else max(base, 0.001)
    span = data[-8:]
    return dict(
        **values,
        scale=scale,
        level=fast / scale,
        surprise=(data[-1] - base) / scale,
        trend=(fast - base) / scale,
        spread=(max(values.values()) - min(values.values())) / scale,
        shock=max(span) / scale,
        bias=sum(x > base for x in span) / len(span),
    )


def size(tree, depth=0):
    """Validate the complete tree, including untaken branches."""
    if depth > 4:
        raise ValueError("depth")
    if type(tree) is str and tree in NAMES:
        return 1
    if not isinstance(tree, list):
        raise ValueError("syntax")
    if (
        len(tree) == 5
        and tree[0] == "if"
        and tree[1] in FACTORS
        and type(tree[2]) in (int, float)
        and math.isfinite(tree[2])
    ):
        pass
    elif (
        len(tree) == 4
        and tree[0] == "mix"
        and type(tree[1]) is int
        and 1 <= tree[1] <= 3
    ):
        pass
    else:
        raise ValueError("operator")
    return 1 + size(tree[-2], depth + 1) + size(tree[-1], depth + 1)


def estimate(tree, x):
    if isinstance(tree, str):
        return x[tree]
    if tree[0] == "mix":
        w = tree[1] / 4
        return w * estimate(tree[-2], x) + (1 - w) * estimate(tree[-1], x)
    return estimate(tree[-2] if x[tree[1]] <= tree[2] else tree[-1], x)


def formula(tree):
    if isinstance(tree, str):
        return NAMES[tree]
    a, b = formula(tree[-2]), formula(tree[-1])
    if tree[0] == "mix":
        return f"({25 * tree[1]}%×{a} + {100 - 25 * tree[1]}%×{b})"
    return f"若{FACTORS[tree[1]]}≤{tree[2]:.4g}，取〔{a}〕，否则取〔{b}〕"


def loss(family, prediction, actual, scale):
    if (
        not all(math.isfinite(x) and x >= 0 for x in (prediction, actual, scale))
        or not scale
    ):
        raise ValueError("nonfinite")
    if family:
        if prediction > 1 or actual not in (0, 1):
            raise ValueError("invalid alert")
        return (prediction - actual) ** 2
    return abs(prediction - actual) / scale


def allocation(credits):
    # Reserve eight attempts per grammar. Redistribute the rest by their
    # out-of-sample scores, never by the number of training winners.
    weights = [math.exp(3 * credits.get(op, 0)) for op in OPERATORS]
    counts = [8] * len(weights)
    for _ in range(BUDGET - sum(counts)):
        i = max(range(len(weights)), key=lambda j: weights[j] / (counts[j] - 7))
        counts[i] += 1
    return dict(zip(OPERATORS, counts))


def propose(track, incumbent, samples, credits, excluded):
    """Induce mixtures, conditional programs and patches on high-error cases."""
    family = track == "family"
    rng = random.Random(
        digest([VERSION, track, incumbent, samples, credits, sorted(excluded)])
    )

    def error(tree, row):
        x, y = row
        return loss(family, estimate(tree, x), y, x["scale"])

    def cost(tree):
        return stats.fmean(error(tree, r) for r in samples) + 0.0005 * size(tree)

    hard = sorted(samples, key=lambda r: error(incumbent, r), reverse=True)[
        : max(2, len(samples) // 4)
    ]
    # The repair operator conditions a parent's behavior on a region where it
    # fails. Its replacement is trained using only those difficult examples.
    repairs = sorted(NAMES, key=lambda t: sum(error(t, r) for r in hard))[:2]
    counts = allocation(credits)
    seen = set(excluded) | {version(track, incumbent), version(track, BASE)}
    finals = {}
    for op, n in counts.items():
        hall = []
        tries = 0
        while len(hall) < n and tries < 20 * n:
            tries += 1
            pool = [incumbent, *NAMES, *[t for _, t in hall[:3]]]
            a, b = rng.sample(pool, 2)
            if op == "组合":
                tree = ["mix", rng.randint(1, 3), a, b]
            else:
                col = rng.choice(list(FACTORS))
                values = sorted({r[0][col] for r in samples})
                # Sparse histories can be constant. Use blends as exploration
                # only in the mixture grammar, never count a dead branch.
                if len(values) < 2:
                    continue
                cut = round(rng.choice(values[:-1]), 6)
                if op == "纠错":
                    a, b = rng.choice(repairs), rng.choice([incumbent, *NAMES])
                    if sum(x[col] <= cut for x, _ in hard) * 2 < len(hard):
                        a, b = b, a
                tree = ["if", col, cut, a, b]
            if a == b:
                continue
            try:
                nodes = size(tree)
            except ValueError:
                continue
            key = version(track, tree)
            if nodes > 15 or key in seen:
                continue
            if tree[0] == "if":
                left = sum(r[0][col] <= cut for r in samples)
                if min(left, len(samples) - left) < max(1, len(samples) // 12):
                    continue
            seen.add(key)
            hall.append((cost(tree), tree))
            hall.sort(key=lambda pair: pair[0])
        if hall:
            finals[op] = hall[0]
    if not finals:
        raise ValueError("search exhausted")
    return dict(
        nominees={op: t for op, (_, t) in finals.items()},
        explored=len(
            seen - (set(excluded) | {version(track, incumbent), version(track, BASE)})
        ),
        allocation=counts,
        train=digest(samples),
        hypotheses={
            "组合": "用两种方法互补，减少单个估计器的偏差。",
            "分段": "训练样本显示，不同条件下表现最好的估计器不同。",
            "纠错": "针对现行版本误差最大的四分之一样本，重新选择估计器。",
        },
    )


def change(old, new):
    return 100 * (old - new) / old if old > 0 else (0 if new == 0 else -100)


def judge(rows, family):
    """One fixed, paired endpoint. The outer judge cannot be synthesized."""
    if len(rows) != WINDOW:
        raise ValueError("incomplete trial")

    def avg(role, group=rows):
        return stats.fmean(stats.fmean(r["loss"][role]) for r in group)

    def gain(old, new, group=rows):
        return change(avg(old, group), avg(new, group))

    stresses = [r for r in rows if r["stress"]]
    calm = [r for r in rows if not r["stress"]]

    def guards(role):
        reasons = []
        for j in range(len(rows[0]["loss"]["parent"])):
            if sum(r["loss"][role][j] for r in rows) > 1.10 * sum(
                r["loss"]["parent"][j] for r in rows
            ):
                reasons.append("单项误差恶化超过 10%")
                break
        if family:
            if min(len(stresses), len(calm)) < 4:
                reasons.append("缺证与齐备样本各需至少四周")
            elif gain("parent", role, calm) < -5:
                reasons.append("齐备周误差上升超过 5%")
            # With a 0.5 alert cutoff, a miss on y=1 has loss > 0.25,
            # while a false alarm on y=0 has loss >= 0.25.
            for group, wrong, label in (
                (stresses, lambda v: v > 0.25, "漏报"),
                (calm, lambda v: v >= 0.25, "误报"),
            ):
                if sum(wrong(r["loss"][role][0]) for r in group) > sum(
                    wrong(r["loss"]["parent"][0]) for r in group
                ):
                    reasons.append(label + "次数增加")
        if len(stresses) < 3:
            reasons.append("压力周不足三次")
        elif gain("parent", role, stresses) < -5:
            reasons.append("压力周误差恶化超过 5%")
        return reasons

    def assessment(role):
        reasons = guards(role)
        if gain("parent", role) < 2 or avg(role) >= avg("base"):
            reasons.append("未同时超过父版 2% 和固定基准")
        wins = sum(
            gain("parent", role, rows[i : i + n]) > 0
            for i, n in [(0, 9), (9, 9), (18, 8)]
        )
        if wins < 2:
            reasons.append("三个连续时段中胜出不足两段")
        return wins, reasons

    wins, reasons = assessment("candidate")
    safe = [
        k
        for k in ("fallback", "base")
        if not guards(k) and avg("parent") > 1.05 * avg(k)
    ]
    restore = min(safe, key=avg) if safe else None
    # Every juror is graded on the outcome that could actually be deployed
    # under identical fixed vetoes. A vetoed nominee earns no improvement.
    applied = {
        op: avg(restore or ("parent" if assessment(op)[1] else op))
        for op in OPERATORS
        if op in rows[0]["loss"]
    }
    return dict(
        delta=round(gain("parent", "candidate"), 3),
        reasons=reasons,
        wins=wins,
        stress=len(stresses),
        scores={k: round(avg(k), 8) for k in rows[0]["loss"]},
        applied=applied,
        feedback={
            op: max(-0.5, min(0.5, change(avg("parent"), cost) / 100))
            for op, cost in applied.items()
        },
        restore=restore,
        restoreDelta=round(gain("parent", restore), 3) if restore else None,
    )


# A second tournament learns *how to choose* from independently proposed programs.
# Only its incumbent can nominate. The outer acceptance test stays out of reach.
AXES = ("训练误差", "近期误差", "高压力误差", "最差分段", "复杂度", "历史失利")
ORIGIN = [20, 0, 0, 0, 0, 0]
JURY_WINDOW = 4


def judge_id(weights):
    return "M-" + digest([VERSION, weights])[:8]


def explain(weights):
    return " · ".join(
        f"{name} {n * 5}%" for name, n in zip(AXES, weights, strict=True) if n
    )


def choose(weights, metrics):
    if (
        len(weights) != len(AXES)
        or any(type(i) is not int or i < 0 for i in weights)
        or sum(weights) != 20
    ):
        raise ValueError("jury")
    return min(
        metrics,
        key=lambda k: (sum(x * y for x, y in zip(weights, metrics[k], strict=True)), k),
    )


def new_jury():
    return dict(
        active=ORIGIN, fallback=ORIGIN, shadow=None, rounds=[], archive=[], history=[]
    )


def invent(jury):
    """Rank candidate scoring formulas by regret on previous, settled tournaments."""
    past = jury["archive"][-12:]
    rng = random.Random(digest(past))

    def regret(weights):
        total = 0
        for r in past:
            costs = r["cost"]
            total += (costs[choose(weights, r["metrics"])] - min(costs.values())) / max(
                stats.fmean(costs.values()), 1e-9
            )
        return round(total, 9), sum(n > 0 for n in weights), weights

    banned = {judge_id(jury["active"]), *(e["challenger"] for e in jury["history"])}
    pool = []
    for _ in range(96):
        w = [0] * len(AXES)
        for i in range(2):
            w[rng.randrange(len(w))] += 5
        for i in range(10):
            w[rng.randrange(len(w))] += 1
        if judge_id(w) not in banned:
            pool.append(w)
    return min(pool, key=regret)


def nominate(jury, trial, samples, credits, family):
    if len(jury["archive"]) >= 3 and jury["shadow"] is None:
        jury["shadow"] = invent(jury)
    metrics = {}
    for op, tree in trial["nominees"].items():
        errors = [loss(family, estimate(tree, x), y, x["scale"]) for x, y in samples]
        hard = [
            e
            for e, (x, y) in zip(errors, samples)
            if y >= (1 if family else 1.5 * x["scale"])
        ]
        k = max(1, len(errors) // 4)
        metrics[op] = [
            stats.fmean(errors) + 0.0005 * size(tree),
            stats.fmean(errors[-k:]),
            stats.fmean(hard or errors),
            max(stats.fmean(errors[i : i + k]) for i in range(0, len(errors), k)),
            size(tree) / 15,
            0.5 - credits.get(op, 0),
        ]
    # Unitless per-contest features keep a single scale from dominating selection.
    for j in range(len(AXES)):
        col = [m[j] for m in metrics.values()]
        for m in metrics.values():
            m[j] = (m[j] - min(col)) / max(max(col) - min(col), 1e-12)
    ballot = {
        role: choose(w, metrics)
        for role, w in (
            ("active", jury["active"]),
            ("shadow", jury["shadow"]),
            ("fallback", jury["fallback"]),
            ("base", ORIGIN),
        )
        if w
    }
    trial.update(
        metrics=metrics,
        ballot=ballot,
        operator=ballot["active"],
        jury=judge_id(jury["active"]),
        rules={k: jury[k] for k in ("active", "shadow", "fallback")},
    )
    trial["why"] = trial.pop("hypotheses")[trial["operator"]]


def grade_jury(jury, trial, scores, week, kind):
    ballot = trial["ballot"]
    costs = {op: scores[op] for op in trial["metrics"]}
    jury["archive"].append(dict(metrics=trial["metrics"], cost=costs))
    if "shadow" not in ballot:
        return
    rows = jury["rounds"]
    rows.append({k: costs[op] for k, op in ballot.items()})
    if len(rows) < JURY_WINDOW:
        return
    totals = {role: sum(r[role] for r in rows) for role in ballot}
    event = "reject"
    active, shadow = jury["active"], jury["shadow"]
    alt = min(("base", "fallback"), key=totals.get)
    if totals["active"] > totals[alt] * 1.05:
        event = "rollback"
        jury["active"] = ORIGIN if alt == "base" else jury["fallback"]
        jury["fallback"] = ORIGIN
    elif (
        change(totals["active"], totals["shadow"]) >= 2
        and totals["shadow"] < totals["base"]
        and sum(r["shadow"] < r["active"] for r in rows) >= 2
        and all(r["shadow"] <= 1.1 * r["active"] for r in rows)
    ):
        event = "promote"
        jury.update(active=shadow, fallback=active)
    jury["history"].append(
        dict(
            week=week,
            kind=kind,
            event=event,
            parent=judge_id(active),
            challenger=judge_id(shadow),
            selected=judge_id(jury["active"]),
            formula=shadow,
            totals=totals,
            observations=rows,
        )
    )
    jury.update(shadow=None, rounds=[])
