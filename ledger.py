"""Read Beancount positions without booking, changing prices, or duplicating lots."""

from collections import defaultdict, Counter
from decimal import Decimal
from datetime import date
import re
import json
import sys
import hashlib
import os
import tempfile
from pathlib import Path
from beancount import loader
from beancount.core import data, prices, realization
from storage import ROOT, save, read, now


def book():
    return Path(
        os.environ.get("HOMEFINANCE_BOOK")
        or read("source", {}).get("book", str(ROOT.parent / "ledger"))
    )


def snapshot():
    # In this Beancount version disabling the cache also removes an existing
    # sidecar. Point its cleanup at an isolated non-existent file first.
    with tempfile.TemporaryDirectory() as scratch:
        old = os.environ.get("BEANCOUNT_LOAD_CACHE_FILENAME")
        try:
            os.environ["BEANCOUNT_LOAD_CACHE_FILENAME"] = str(
                Path(scratch) / "disabled"
            )
            loader.initialize(False)
            entries, errors, _ = loader.load_file(str(book() / "demo.bean"))
        finally:
            if old is None:
                os.environ.pop("BEANCOUNT_LOAD_CACHE_FILENAME", None)
            else:
                os.environ["BEANCOUNT_LOAD_CACHE_FILENAME"] = old
    if errors:
        raise ValueError("ledger errors: " + str(len(errors)))
    entries = [e for e in entries if e.date <= date.today()]
    tx = [e for e in entries if isinstance(e, data.Transaction)]
    units = defaultdict(Decimal)
    books = defaultdict(set)
    for a in realization.iter_children(realization.realize(entries)):
        if a.account.startswith("Assets:Invest:") and a.account.endswith(":Positions"):
            for p in a.balance:
                units[p.units.currency] += p.units.number
                books[p.units.currency].add(a.account.split(":")[3])
    pm = prices.build_price_map(entries)
    names = {
        e.currency: e.meta.get("name", e.currency)
        for e in entries
        if isinstance(e, data.Commodity)
    }
    cfg = read("source", {})
    rows = []
    for symbol, n in sorted(units.items()):
        if not n:
            continue
        group = (
            "代客理财"
            if cfg.get("bank_account", "Bank") in books[symbol]
            else "境内基金"
            if "FUND" in symbol
            else "港股"
            if symbol.startswith("HK_")
            else "美股与 ETF"
        )
        currency = (
            "USD"
            if symbol.startswith("US_")
            else "HKD"
            if symbol.startswith("HK_")
            else "CNY"
        )
        dt, price = prices.get_price(pm, (symbol, currency))
        fxdt, rate = (
            (dt, Decimal(1))
            if currency == "CNY"
            else prices.get_price(pm, (currency, "CNY"), dt)
            if dt
            else (None, None)
        )
        rows.append(
            dict(
                symbol=symbol,
                name=names.get(symbol, symbol),
                group=group,
                units=str(n),
                currency=currency,
                priceDate=dt.isoformat() if dt else None,
                fxDate=fxdt.isoformat() if fxdt else None,
                price=str(price) if price else None,
                fx=str(rate) if rate else None,
            )
        )
    return dict(
        asof=str(max(t.date for t in tx)),
        transactions=len(tx),
        rows=rows,
        groups=dict(Counter(x["group"] for x in rows)),
        imported=now(),
        years=dict(sorted(Counter(str(x.date.year) for x in tx).items())),
    )


def refresh():
    data = snapshot()
    save("ledger", data)
    return data


def products():
    raw = json.loads(
        (book() / read("source", {}).get("products", "data/products.json")).read_text()
    )
    extras = read("bank-extra", {})
    raw.update(extras)
    return list(raw.values())


def topics(path):
    cfg = read("source", {})
    rows = []
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            group = re.sub(r"^## \d+\s*", "", line)
        if line.startswith("# 四、"):
            group = "Codex 专项研究与系统开发"
        m = re.fullmatch(
            r"\|\s*(\d+)\s*\|\s*(.*?)\s*\|\s*(\d+)\s*\|\s*(.*?)\s*\|", line
        )
        if not m or "个回合" in line:
            continue
        n, title, count, subject = m.groups()
        if int(n) != len(rows) + 1:
            continue
        title = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", title)
        rows.append(
            dict(id=int(n), group=group, title=title, count=int(count), subject=subject)
        )
    if len(rows) != 118:
        raise ValueError(f"unexpected index coverage: {len(rows)}")
    save("topics", rows)
    print(
        "index",
        len(rows),
        sum(r["count"] for r in rows),
        len(set(r["group"] for r in rows)),
    )


if __name__ == "__main__":
    from pathlib import Path

    if len(sys.argv) > 1:
        topics(Path(sys.argv[1]))
    d = refresh()
    print("ledger", d["asof"], d["transactions"], len(d["rows"]), d["groups"])
    print(
        "positions digest",
        hashlib.sha256(
            "|".join(
                sorted(
                    r["symbol"] + "=" + format(Decimal(r["units"]), ".5f")
                    for r in d["rows"]
                )
            ).encode()
        ).hexdigest(),
    )
