"""Daily ingest and immutable, dated weekly editions."""

from datetime import date, timedelta
import sys
import fcntl
import ledger
import collect
import model
from storage import read, save, HOME, now


def review():
    d = date.today()
    start = str(d - timedelta(days=6))
    end = str(d)
    markets = model.markets(record=True)
    fresh = [x for x in markets["rows"] if not x["stale"]]
    news = read("news", {}, False)
    recent = [x for x in news.get("rows", []) if start <= x["date"] <= end]
    items = []
    for name in collect.FEEDS:
        group = [x for x in recent if x["source"] == name]
        if group:
            items.append(
                next(
                    (
                        x
                        for x in group
                        if any(
                            s in x["title"].lower()
                            for s in [
                                "monetary policy",
                                "interest rates",
                                "market committee",
                                "financial stability",
                            ]
                        )
                    ),
                    group[0],
                )
            )
    items.extend([x for x in recent if x["source"].startswith("X · ")][:3])
    report = dict(
        start=start,
        end=end,
        generated=now(),
        items=items,
        newsCount=len(recent),
        status=news.get("status", {}),
        assets=[
            {k: r[k] for k in ("name", "week", "change", "rsi", "code")} for r in fresh
        ],
        lab=markets["lab"]["state"],
        sources=len(set(x["source"] for x in recent)),
    )
    equity = [x for x in fresh if x["code"] not in ("GLD", "IEF", "QQQ")]
    if len(set(x["week"] for x in equity)) == 1 and len(equity) == 6:
        winners = sum(x["change"] > 0 for x in equity)
        report["lead"] = f"六个股票市场代理中有 {winners} 个收涨。"
        report["detail"] = (
            "按各自交易币种观察，基金间有重合。先核对汇率、利率和持仓重叠，再评估组合影响。"
        )
    else:
        report["lead"] = "市场数据待对齐"
        report["detail"] = "样本缺失或周次不一致，暂停跨市场比较。"
    editions = read("editions", [], False)
    if d.weekday() == 6:
        name = "archive/" + end
        if end not in editions:
            save(name, report, False)
            save("editions", sorted(editions + [end], reverse=True), False)
    save("digest", report, False)
    return report


def daily():
    status = {}
    for key, fn in [
        ("ledger", ledger.refresh),
        ("news", lambda: collect.news(date.today().weekday() == 6)),
        ("bank", collect.collect_bank),
        ("report", review),
    ]:
        try:
            fn()
            status[key] = "ok"
        except Exception as e:
            status[key] = type(e).__name__
    save("health", dict(checked=now(), status=status))
    if any(x != "ok" for x in status.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    with open(HOME / "daily.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if "--report" in sys.argv:
            print(review()["lead"])
        else:
            daily()
