"""Audit-first household limits and a separate prequential experiment."""

from datetime import datetime, date, timedelta, timezone
import math
import json
import sys
import statistics
from storage import read, save, now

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


def week(t):
    dt = datetime.fromtimestamp(t, timezone.utc).date()
    return dt - timedelta(days=dt.weekday())


def closed(rows, asof=None):
    asof = asof or date.today()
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
    source = read("markets", {}, False)
    for symbol, rows in data.items():
        if symbol not in UNIVERSE:
            raise ValueError("symbol")
        checked = closed(rows)
        if not checked:
            raise ValueError("empty")
        prev = source.get(symbol, [])
        merged = {week(t): (t, c) for t, c in prev}
        for t, c in rows:
            mon = week(t)
            if mon + timedelta(days=5) > date.today():
                continue
            if mon in merged and abs(merged[mon][1] - c) > 1e-6:
                raise ValueError("historical price revision requires review")
            merged[mon] = (t, c)
        source[symbol] = [list(merged[k]) for k in sorted(merged)]
    save("markets", source, False)


def wilder(values, n=14):
    out = [None] * len(values)
    if len(values) <= n:
        return out
    moves = [b - a for a, b in zip(values, values[1:])]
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
            tests.append(dict(week=series[i][0], p=pred, b=base, y=outcome))
        bins[idx] = [wins + outcome, k + 1]
        ups += outcome
        n += 1
    return tests, dict(week=series[-1][0], p=pred, b=base, samples=k, version=VERSION)


def score(rows):
    if not rows:
        return dict(n=0, model=None, base=None, edge=None)
    a, b = [statistics.mean((r[col] - r["y"]) ** 2 for r in rows) for col in ["p", "b"]]
    return dict(n=len(rows), model=round(a, 6), base=round(b, 6), edge=round(b - a, 6))


def experiment(series, record=False):
    if len(series) < 172:
        return {
            "state": "样本不足",
            "history": score([]),
            "live": score([]),
            "blocks": [],
        }
    rows, nextp = predict(series)
    saved = read("forecasts", [], False)
    quotes = dict(series)
    for item in saved:
        if item["version"] != VERSION or "y" in item:
            continue
        following = str(date.fromisoformat(item["week"]) + timedelta(days=7))
        if following in quotes and item["week"] in quotes and record:
            item.update(y=int(quotes[following] > quotes[item["week"]]), settled=now())
    age = (date.today() - date.fromisoformat(nextp["week"])).days
    if (
        record
        and age in (5, 6)
        and not any(
            r["week"] == nextp["week"] and r["version"] == VERSION for r in saved
        )
    ):
        saved.append(dict(nextp, issued=now()))
    if record:
        save("forecasts", saved, False)
    blocks = [score(rows[i - 52 : i]) for i in range(len(rows), 51, -52)]
    live = score([r for r in saved if r["version"] == VERSION and "y" in r])
    hist = score(rows)
    failed = (
        hist["edge"] is None
        or hist["edge"] <= 0
        or sum(s["edge"] > 0 for s in blocks[:3]) < 2
    )
    ready = not failed and len(blocks) >= 3 and live["n"] >= 52 and live["edge"] > 0
    state = "进入人工复核" if ready else "未通过历史检验" if failed else "等待前瞻检验"
    return dict(
        state=state,
        history=hist,
        live=live,
        blocks=blocks,
        forecast=nextp,
        version=VERSION,
    )


def markets(record=False):
    series = read("markets", {}, False)
    rows = []
    for symbol, name in UNIVERSE.items():
        seq = closed(series.get(symbol, []))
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
                stale=(date.today() - date.fromisoformat(dt)).days > 11,
                close=values[-1],
                change=(values[-1] / values[-2] - 1) * 100,
                rsi=round(wilder(values)[-1], 1),
                data=seq[-261:],
            )
        )
    return dict(rows=rows, lab=experiment(closed(series.get(ANCHOR, [])), record))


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
    delta = p["target"] - weight
    slack = max(0, p["cash"] - reserve)
    checks = [
        (
            not p["checked"] or (date.today() - date.fromisoformat(p["date"])).days > 7,
            "暂停新增风险敞口",
            "快照未核对或已超过七天。重新核对全部账户。",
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
            weight > p["target"] + p["band"],
            "停止补充权益",
            "权益超出上沿。将新现金流用于防守资产，复核再平衡成本。",
        ),
        (
            delta > p["band"] and slack > 0,
            "提交再平衡复核",
            "仅使用储备之外的现金。核对底层重合、费用和到账时间后由家庭签字。",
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
        stress=p["assets"]
        - 0.3 * p["equity"]
        - 0.2 * (p["direct"] + p["indirect"])
        - p["debt"],
        net=p["assets"] - p["debt"],
        limit=min(slack, max(0, delta * p["assets"] / 100))
        if action == "提交再平衡复核"
        else 0,
    )


if __name__ == "__main__":
    if "--import" in sys.argv:
        ingest(json.load(sys.stdin))
    data = markets(True)
    print(len(data["rows"]), data["lab"])
