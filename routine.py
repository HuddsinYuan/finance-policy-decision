"""Daily ingest and immutable, dated weekly editions."""

import fcntl
import hashlib
import json
import re
import sys
from datetime import date, timedelta

import collect
import committee
import evolution
import ledger
import portfolios
import model
from storage import HOME, ROOT, now, read, save


def studies():
    """Only explicitly marked, reviewed public chapters can reach the LAN."""
    files = {
        "docs/家庭投资工作手册.md": ("world",),
        "reference/README.md": ("khoo", "gpfg", "outlook", "profit"),
        "docs/递归自我改进.md": ("review",),
        "docs/家庭投委会.md": ("governance",),
        "docs/CONSTRAINTS.md": ("constraints",),
    }
    chapters = {}
    policy = read("publish-policy", {}, False).get("files", {})
    for name, keys in files.items():
        path = ROOT / name
        if not path.is_file() or path.resolve() != path:
            continue
        raw = path.read_bytes()
        if policy and hashlib.sha256(raw).hexdigest() != policy.get(name):
            continue
        matches = re.findall(
            r"^<!-- study (\w+) -->\n(.*?)\n<!-- end study -->$",
            raw.decode(),
            re.M | re.S,
        )
        for key, block in matches:
            if key in keys and block.startswith("## ") and "<!--" not in block:
                chapters[key] = block
    return chapters


def study_question(day, chapters):
    """Rotate questions, never infer answers or change a decision."""
    text = chapters.get("review", "")
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in text.splitlines()
        if line.startswith("| K")
    ]
    if len(rows) != 8 or any(
        len(row) != 4 or not all(row) or row[0] != f"K{i:02}"
        for i, row in enumerate(rows, 1)
    ):
        return None
    week = day - timedelta(days=day.weekday())
    index = (week - date(2026, 12, 21)).days // 7
    code, question, evidence, counter = rows[index % len(rows)]
    return dict(
        code=code,
        week=str(week),
        version=hashlib.sha256(text.encode()).hexdigest()[:12],
        question=question,
        evidence=evidence,
        counter=counter,
    )


def status_summary():
    """Expose the outcome of the local jobs without account or product details."""
    health = read("health", {})
    sources = read("news", {}, False).get("status", {})
    bank = list(read("bank", {}).values())
    ledger_day = read("ledger", {}).get("asof")
    published = read("publish-state", {}, False)
    return {
        "checked": health.get("checked"),
        "jobs": health.get("status", {}),
        "ledger_asof": ledger_day,
        "bank_unavailable": sum(
            bool(b.get("error")) or not b.get("history") for b in bank
        ),
        "currency_pending": sum(
            bool(b.get("history")) and not b["history"][-1]["verified"] for b in bank
        ),
        "bank_count": len(bank),
        "dealing_pending": sum(
            not b.get("dealingHistory") or None in b["dealingHistory"][-1]["dealing"]
            for b in bank
        ),
        "last_bank_review": read("monthly", {}).get("checked"),
        "feed_count": len(collect.FEEDS),
        "feeds_unavailable": [
            name
            for name in collect.FEEDS
            if not sources.get(name, {}).get("count") or sources[name].get("error")
        ],
        "publish_checked": published.get("checked"),
    }


def bank_review(d, book, previous):
    """Compare like-for-like observations, keeping holes explicit."""
    month = d.isoformat()[:7]
    prev = (d.replace(day=1) - timedelta(days=1)).isoformat()[:7]
    baseline = previous.get("rows", {}) if previous.get("month") == prev else {}
    rows = {}
    for code, item in book.items():
        nav = (item.get("history") or [{}])[-1]
        dealing = (item.get("dealingHistory") or [{}])[-1].get("dealing", [None, None])
        verified = (
            nav.get("verified", False)
            and not item.get("error")
            and item.get("checked", "")[:10] == str(d)
            and 0 <= (d - date.fromisoformat(nav["asof"])).days <= 8
            and sum(x["asof"] == nav["asof"] for x in item["history"]) == 1
        )
        before = baseline.get(code)
        delta = None
        if (
            verified
            and before
            and before["verified"]
            and before["asof"] < nav["asof"]
            and before["labels"] == nav["labels"]
        ):
            delta = round(100 * (float(nav["price"]) / float(before["price"]) - 1), 3)
        rows[code] = dict(
            asof=nav.get("asof"),
            price=nav.get("price"),
            labels=nav.get("labels"),
            verified=verified,
            dealing=dealing,
            change=delta,
            previous_dealing=before["dealing"] if before else None,
            url=nav.get("url"),
            sha256=nav.get("sha256"),
        )
    return dict(month=month, checked=now(), rows=rows, prior=prev if baseline else None)


def monthly():
    d = date.today()
    key = "bank-reviews/" + d.isoformat()[:7]
    result = read(key)
    if not result:
        collect.collect_bank()
        book = read("bank", {})
        if not book or all(b.get("error") for b in book.values()):
            raise ValueError("bank unavailable")
        result = bank_review(d, book, read("monthly", {}))
        save(key, result)
    save("monthly", result)
    print(
        "bank review",
        result["month"],
        "compared",
        sum(r["change"] is not None for r in result["rows"].values()),
    )


def select_item(group, social):
    if not group:
        return None
    for phrase in (
        "monetary policy",
        "interest rate",
        "market committee",
        "financial stability",
        "deliberations",
        "inflation",
        "labor market",
        "employment",
        "economic outlook",
        "growth",
        "exchange rate",
        "bond market",
        "balance sheet",
        "credit risk",
    ):
        for item in group:
            if phrase in item["title"].lower():
                return item
    return None if social else group[0]


def review():
    d = date.today()
    start = str(d - timedelta(days=6))
    end = str(d)
    markets = model.markets(record=True)
    selection = evolution.market()
    fresh = [x for x in markets["rows"] if not x["stale"]]
    news = read("news", {}, False)
    recent = [x for x in news.get("rows", []) if start <= x["date"] <= end]
    items = []
    for name in collect.FEEDS:
        group = [x for x in recent if x["source"] == name]
        item = select_item(group, name in collect.BLUESKY)
        if item:
            items.append(item)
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
        research=evolution.agenda(selection),
        shadow=evolution.shadow.agenda(evolution.shadow.public()),
        study=study_question(d, studies()),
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
        ("news", collect.news),
        ("bank", collect.collect_bank),
        ("shadow", evolution.shadow.update),
        ("report", review),
        ("portfolios", portfolios.update),
        ("committee", committee.recheck),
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
        if "--monthly" in sys.argv:
            monthly()
        elif "--status" in sys.argv:
            print(json.dumps(status_summary(), ensure_ascii=False))
        elif "--report" in sys.argv:
            evolution.shadow.update()
            print(review()["lead"])
            portfolios.update()
            committee.recheck()
        else:
            daily()
