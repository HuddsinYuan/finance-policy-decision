"""Audit-first household limits and a separate prequential experiment."""

import fcntl
import json
import math
import statistics
import sys
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from zoneinfo import ZoneInfo

import storage
from storage import now, read, save

UNIVERSE = {
    "AMEX:VT": "全球股票",
    "AMEX:SPY": "标普 500",
    "NASDAQ:QQQ": "纳斯达克 100",
    "SSE:510300": "沪深 300",
    "HKEX:2800": "香港恒指",
    "AMEX:EWJ": "日本股票",
    "AMEX:VGK": "欧洲股票",
    "NASDAQ:IEF": "美国中期国债",
    "AMEX:GLD": "黄金",
}
ANCHOR = "AMEX:VT"
VERSION = "weekly-rsi-1"
SHADOW = "weekly-rsi-half-1"
CANDIDATES = {VERSION: "周线相对强弱", SHADOW: "周线相对强弱 · 50% 收缩"}
SHANGHAI = ZoneInfo("Asia/Shanghai")
WEEK = timedelta(weeks=1)


@contextmanager
def _research_lock():
    """Serialize CLI imports and scheduled forecast read-modify-write cycles."""
    with (storage.HOME / "model.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _timestamp(value):
    clock = datetime.fromisoformat(value)
    if clock.tzinfo is None:
        raise ValueError("missing time zone")
    return clock.astimezone(SHANGHAI)


def _market_date(clock):
    # Shanghai midnight on Saturday can still be Friday afternoon in New York.
    if clock.weekday() == 5 and clock.hour < 6:
        return clock.date() - timedelta(days=1)
    return clock.date()


def _expected(day):
    last = day - timedelta(days=5)
    return last - timedelta(days=last.weekday())


def week(t):
    dt = datetime.fromtimestamp(t, timezone.utc).date()
    return dt - timedelta(days=dt.weekday())


def closed(rows, asof=None):
    asof = asof or _market_date(_timestamp(now()))
    result = {}
    for t, c in rows:
        if (
            type(t) != int
            or type(c) not in [int, float]
            or not math.isfinite(c)
            or c <= 0
        ):
            raise ValueError("invalid close")
        monday = week(t)
        if monday + timedelta(days=5) > asof:
            continue
        if str(monday) in result:
            raise ValueError("duplicate week")
        result[str(monday)] = c
    return sorted(result.items())


def ingest(data):
    with _research_lock():
        _ingest(data, _market_date(_timestamp(now())))


def _ingest(data, asof):
    source = read("markets", {}, False)
    for symbol, rows in data.items():
        if symbol not in UNIVERSE:
            raise ValueError("symbol")
        checked = closed(rows, asof)
        if not checked:
            raise ValueError("empty")
        prev = source.get(symbol, [])
        merged = {week(t): (t, c) for t, c in prev}
        for t, c in rows:
            mon = week(t)
            if mon + timedelta(days=5) > asof:
                continue
            if mon in merged and merged[mon][1] != c:
                raise ValueError("historical price revision requires review")
            merged.setdefault(mon, (t, c))
        source[symbol] = [list(merged[k]) for k in sorted(merged)]
    save("markets", source, False)


def wilder(values, n=14):
    out = [None] * len(values)
    if len(values) <= n:
        return out
    moves = [b - a for a, b in pairwise(values)]
    gain = sum(max(x, 0) for x in moves[:n]) / n
    loss = sum(max(-x, 0) for x in moves[:n]) / n
    for i in range(n, len(values)):
        if i > n:
            gain = (gain * (n - 1) + max(moves[i - 1], 0)) / n
            loss = (loss * (n - 1) + max(-moves[i - 1], 0)) / n
        out[i] = 100 * gain / (gain + loss) if gain + loss else 50.0
    return out


def predict(series):
    values = [r[1] for r in series]
    strength = wilder(values)
    # Each row uses only previously settled outcomes. Smoothing prior = 26 weeks.
    bins = [[0, 0] for _ in range(3)]
    ups = n = 0
    tests = []
    for i in range(14, len(series)):
        x = strength[i]
        idx = 0 if x < 30 else 2 if x > 70 else 1
        wins, k = bins[idx]
        base = (ups + 1) / (n + 2)
        pred = (wins + 26 * base) / (k + 26)
        if i + 1 == len(series):
            break
        if (
            date.fromisoformat(series[i + 1][0]) - date.fromisoformat(series[i][0])
        ).days != 7:
            continue
        outcome = int(values[i + 1] > values[i])
        if n >= 156:
            tests.append(dict(week=series[i][0], p=pred, b=base, y=outcome, samples=k))
        bins[idx] = [wins + outcome, k + 1]
        ups += outcome
        n += 1
    return tests, dict(week=series[-1][0], p=pred, b=base, samples=k, version=VERSION)


def score(rows):
    if not rows:
        return dict(n=0, model=None, base=None, edge=None)
    a, b = [statistics.mean((r[col] - r["y"]) ** 2 for r in rows) for col in ["p", "b"]]
    return dict(n=len(rows), model=round(a, 6), base=round(b, 6), edge=round(b - a, 6))


def _candidate(row, version):
    if version == VERSION:
        return row
    return dict(row, p=(row["p"] + row["b"]) / 2, version=version)


def _key(row):
    if isinstance(row, dict):
        version, signal = row.get("version"), row.get("week")
        if isinstance(version, str) and version and isinstance(signal, str):
            return version, signal
    return None


def _validate_issue(row, clock, replay):
    version, signal = _key(row)
    monday = date.fromisoformat(signal)
    issued = _timestamp(row["issued"])
    if (
        str(monday) != signal
        or monday.weekday() != 0
        or issued > clock
        or (_market_date(issued) - monday).days not in (5, 6)
        or row.get("symbol", ANCHOR) != ANCHOR
        or any(
            type(row[k]) not in (int, float) or not 0 <= row[k] <= 1 for k in ("p", "b")
        )
        or type(row["samples"]) != int
        or row["samples"] < 0
    ):
        raise ValueError("invalid signal")
    # A replay can disqualify a conflicting row, never replace its original values.
    if version in CANDIDATES and replay:
        if signal < next(iter(replay)):
            raise ValueError("signal predates model warmup")
        if signal not in replay:
            # Stale market data can end before an otherwise valid issue.
            return monday, issued
        ref = _candidate(replay[signal], version)
        if row["samples"] != ref["samples"] or any(
            not math.isclose(row[k], ref[k], rel_tol=0, abs_tol=1e-12)
            for k in ("p", "b")
        ):
            raise ValueError("forecast conflicts with replay")
    return monday, issued


def _settlement(row, target, quotes, clock):
    signal = row["week"]
    outcome = (
        int(quotes[str(target)] > quotes[signal])
        if str(target) in quotes and signal in quotes
        else None
    )
    if "y" in row or "settled" in row:
        settled = _timestamp(row["settled"])
        if (
            type(row["y"]) != int
            or row["y"] != outcome
            or _expected(_market_date(settled)) < target
            or settled > clock
        ):
            raise ValueError("invalid settlement")
    return outcome


def _audit(quotes, replay, forecasts, clock, expected, record):
    """Validate frozen rows, including retired versions. Never backfill an issue."""
    valid = {v: {} for v in CANDIDATES}
    saved = read("forecasts", [], False)
    if not isinstance(saved, list):
        return valid, 1, 0, 0
    saved = list(saved)
    counts = Counter(map(_key, saved))
    invalid = pending = overdue = 0
    last_issue = None
    changed = False
    for i, row in enumerate(saved):
        key = _key(row)
        if key is None or counts[key] != 1:
            invalid += 1
            continue
        version, signal = key
        try:
            monday, issued = _validate_issue(row, clock, replay)
            if last_issue and issued < last_issue:
                raise ValueError("out of order")
            target = monday + WEEK
            outcome = _settlement(row, target, quotes, clock)
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid += 1
            continue
        last_issue = issued
        if "y" not in row:
            if target > expected:
                pending += 1
            elif record and outcome is not None:
                saved[i] = row = dict(row, y=outcome, settled=clock.isoformat())
                changed = True
            else:
                overdue += 1
        if version in valid:
            valid[version][signal] = row

    if record and not invalid and not overdue and clock.weekday() >= 5:
        for version, forecast in forecasts.items():
            signal = forecast["week"]
            if (
                signal == str(expected)
                and signal not in valid[version]
                and (_market_date(clock) - expected).days in (5, 6)
            ):
                row = dict(forecast, issued=clock.isoformat())
                saved.append(row)
                valid[version][signal] = row
                pending += 1
                changed = True
    if changed:
        save("forecasts", saved, False)
    return valid, invalid, pending, overdue


def _gate(series, continuous, expected, valid, invalid, pending, overdue, common):
    latest = series[-1][0] if series else None
    fresh = latest == str(expected)
    issued = sum(str(expected) in book for book in valid.values())
    # Missing live signals cannot be reconstructed. Continue collecting, and require
    # an unbroken recent run before review without poisoning all future runs.
    live_continuous = all(
        str(expected - i * WEEK) in book
        for book in valid.values()
        if book
        for i in range(
            1, min(52, (expected - date.fromisoformat(min(book))).days // 7) + 1
        )
    )
    reasons = []
    if not fresh:
        reasons.append("全球股票周线尚未更新")
    if series and not continuous:
        reasons.append("周线缺失或顺序异常")
    if continuous and len(series) < 172:
        reasons.append("周线历史不足")
    if invalid:
        reasons.append("预测或结算记录未通过核验")
    if overdue:
        reasons.append("存在到期未结算预测")
    if not live_continuous:
        reasons.append("近期前瞻登记缺周")
    if fresh and continuous and len(series) >= 172 and issued < len(CANDIDATES):
        reasons.append("本期两版尚未共同登记")
    return dict(
        fresh=fresh,
        continuous=continuous,
        live_continuous=live_continuous,
        expected_week=str(expected),
        latest_week=latest,
        issued=issued,
        pending=pending,
        overdue=overdue,
        invalid=invalid,
        common_n=len(common),
        reasons=reasons,
    )


def _state(gate, history, blocks, forward, reference=None):
    if gate["reasons"]:
        return "暂停评审"
    if len(blocks) < 3:
        return "样本不足"
    if history["edge"] <= 0 or sum(s["edge"] > 0 for s in blocks[:3]) < 2:
        return "未通过历史检验"
    if forward["n"] < 52:
        return "等待前瞻检验"
    if forward["edge"] <= 0 or (
        reference is not None and forward["model"] >= reference["model"]
    ):
        return "未通过前瞻检验"
    return "进入人工复核"


def experiment(series, record=False):
    with _research_lock() if record else nullcontext():
        return _experiment(series, record, _timestamp(now()))


def _experiment(series, record, clock):
    expected = _expected(_market_date(clock))
    dates = [date.fromisoformat(s) for s, _ in series]
    ordered = all(d.weekday() == 0 and d <= expected for d in dates) and all(
        a < b for a, b in pairwise(dates)
    )
    continuous = (
        bool(dates) and ordered and all(b - a == WEEK for a, b in pairwise(dates))
    )
    rows, forecasts, replay = [], {}, {}
    if continuous and len(series) >= 172:
        rows, nextp = predict(series)
        replay = {r["week"]: r for r in rows + [nextp]}
        if dates[-1] == expected:
            forecasts = {v: _candidate(nextp, v) for v in CANDIDATES}

    valid, invalid, pending, overdue = _audit(
        dict(series) if ordered else {}, replay, forecasts, clock, expected, record
    )
    settled = {
        version: {s: r for s, r in book.items() if "y" in r and s in replay}
        for version, book in valid.items()
    }
    common = sorted(set(settled[VERSION]) & set(settled[SHADOW]))
    gate = _gate(series, continuous, expected, valid, invalid, pending, overdue, common)
    matched = {v: score([book[s] for s in common]) for v, book in settled.items()}
    candidates = []
    for version, name in CANDIDATES.items():
        # The first frozen signal ends this version's historical evaluation.
        cutoff = min(valid[version], default=None)
        past = [
            _candidate(r, version) for r in rows if not cutoff or r["week"] < cutoff
        ]
        history = score(past)
        blocks = [score(past[i - 52 : i]) for i in range(len(past), 51, -52)]
        live = score(list(settled[version].values()))
        if version == VERSION:
            original_blocks = blocks
            state = _state(gate, history, blocks, live)
        else:
            state = _state(gate, history, blocks, matched[version], matched[VERSION])
        candidates.append(
            dict(
                version=version,
                name=name,
                state=state,
                history=history,
                live=live,
                common=matched[version],
                forecast=forecasts.get(version),
                cutoff=cutoff,
            )
        )
    primary = candidates[0]
    return dict(
        state=primary["state"],
        history=primary["history"],
        live=primary["live"],
        blocks=original_blocks,
        forecast=primary["forecast"],
        version=VERSION,
        candidates=candidates,
        gate=gate,
    )


def markets(record=False):
    with _research_lock() if record else nullcontext():
        series = read("markets", {}, False)
        clock = _timestamp(now())
        asof = _market_date(clock)
        anchor = closed(series.get(ANCHOR, []), asof)
        lab = _experiment(anchor, record, clock)
    rows = []
    for symbol, name in UNIVERSE.items():
        seq = anchor if symbol == ANCHOR else closed(series.get(symbol, []), asof)
        if len(seq) < 15:
            continue
        values = [r[1] for r in seq]
        dt = seq[-1][0]
        rows.append(
            dict(
                name=name,
                symbol=symbol,
                code=symbol.split(":")[1],
                week=dt,
                stale=dt != str(_expected(asof))
                or date.fromisoformat(dt) - date.fromisoformat(seq[-2][0]) != WEEK,
                close=values[-1],
                change=(values[-1] / values[-2] - 1) * 100,
                rsi=round(wilder(values)[-1], 1),
                data=seq[-261:],
            )
        )
    return dict(rows=rows, lab=lab)


FIELDS = [
    "cash",
    "monthly",
    "due",
    "debt",
    "assets",
    "direct",
    "indirect",
    "cap",
    "months",
    "target",
    "equity",
    "band",
]


def validate(p):
    if set(p) != set(FIELDS + ["date", "checked"]):
        raise ValueError("字段不完整")
    if date.fromisoformat(p["date"]) > date.today():
        raise ValueError("日期晚于今天")
    for k in FIELDS:
        v = p[k]
        if type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 1e13:
            raise ValueError("数字超出范围")
    if (
        type(p["checked"]) != bool
        or not p["monthly"]
        or not p["assets"]
        or not p["months"]
        or p["months"] > 120
    ):
        raise ValueError("核对支出、期限和资产")
    if (
        p["cash"] + p["equity"] > p["assets"]
        or p["direct"] + p["indirect"] > p["equity"]
    ):
        raise ValueError("现金、权益或穿透敞口重复计算")
    if (
        p["cap"] > 100
        or p["target"] > 100
        or p["band"] > min(p["target"], 100 - p["target"])
    ):
        raise ValueError("核对目标和区间")
    return p


def budget(p):
    if not p:
        return dict(
            action="暂停新增风险敞口",
            reason="尚缺同日家庭快照。先核对现金、负债、权益和已归属股份。",
        )
    validate(p)
    reserve = p["monthly"] * p["months"] + p["due"]
    coverage = (p["cash"] - p["due"]) / p["monthly"]
    concentration = (p["direct"] + p["indirect"]) / p["assets"] * 100
    weight = p["equity"] / p["assets"] * 100
    stress = (
        p["assets"]
        - 0.3 * p["equity"]
        - 0.2 * (p["direct"] + p["indirect"])
        - p["debt"]
    )
    delta = p["target"] - weight
    slack = max(0, p["cash"] - reserve)
    checks = [
        (
            not p["checked"] or p["date"] != str(date.today()),
            "暂停新增风险敞口",
            "快照未核对或非当日。重新核对全部账户。",
        ),
        (
            reserve > p["cash"],
            "优先补齐现金储备",
            "停止新增风险投资。先覆盖应付支出和家庭缓冲期。",
        ),
        (
            concentration > p["cap"],
            "冻结集中标的新增",
            "已突破单一发行人上限。将新增储蓄转入分散资产待分配池，复核税费和归属日。",
        ),
        (
            stress <= 0,
            "暂停新增风险敞口",
            "压力情景净值不为正。复核债务与现金流。",
        ),
        (
            weight > p["target"] + p["band"],
            "停止补充权益",
            "权益超出上沿。将新现金流用于防守资产，复核再平衡成本。",
        ),
        (
            delta > p["band"] and slack > 0,
            "先核对原币支付能力",
            "总额仅作估值。期权禁入，逐区核对可用资金和本币支付后再送审。",
        ),
        (
            delta > p["band"],
            "保留现金储备",
            "权益低于下沿，当前无可调配现金。等待新增结余。",
        ),
    ]
    action, reason = next(
        ((a, b) for f, a, b in checks if f),
        ("维持现有配置", "未触发约定阈值。下一次按月核对。"),
    )
    return dict(
        action=action,
        reason=reason,
        coverage=coverage,
        reserve=reserve,
        concentration=concentration,
        weight=weight,
        stress=stress,
        net=p["assets"] - p["debt"],
        limit=0,
        gap=min(slack, max(0, delta * p["assets"] / 100))
        if action == "先核对原币支付能力"
        else 0,
    )


if __name__ == "__main__":
    if "--import" in sys.argv:
        ingest(json.load(sys.stdin))
    data = markets(True)
    print(len(data["rows"]), data["lab"])
