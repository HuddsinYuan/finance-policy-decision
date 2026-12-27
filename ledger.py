"""Read Beancount positions without booking, changing prices, or duplicating lots."""

import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from beancount import loader
from beancount.core import data, prices, realization

from storage import ROOT, now, read, save


def book():
    return Path(
        os.environ.get("HOMEFINANCE_BOOK")
        or read("source", {}).get("book", str(ROOT.parent / "ledger"))
    )


def loaded_entries():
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
    return [e for e in entries if e.date <= date.today()]


def snapshot():
    entries = loaded_entries()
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
        audit=attribution(tx, rows, book() / "Generated" / "alignment_report.csv"),
        years=dict(sorted(Counter(str(x.date.year) for x in tx).items())),
    )


# The attribution report lives inside the encrypted ledger snapshot. Nothing here
# changes accounting postings, imports, order eligibility or market forecasts.
TRADES = {"broker_trade", "broker_trade_detail"}
ZERO = Decimal(0)


def cents(x):
    return str(x.quantize(Decimal("0.01")))


def category(symbol):
    for prefix, label, currency in (
        ("US_STOCK_", "美股与 ETF", "USD"),
        ("USO_", "美股期权", "USD"),
        ("HK_STOCK_", "港股", "HKD"),
        ("SH_FUND_", "境内基金", "CNY"),
    ):
        if symbol.startswith(prefix):
            return label, currency
    return None, None


def kinds(e):
    return e.meta.get("source_kind", e.meta.get("reconciliation_kind", "manual"))


def platform(p):
    return p.account.split(":")[3]


def ending(p):
    return p.account.split(":")[-1]


def fund_index(path):
    index = defaultdict(list)
    if path and path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if (
                    r["source_kind"] == "fund_transaction"
                    and r["status"] == "generated"
                    and r["quantity"]
                    and Decimal(r["quantity"]) == 0
                    and r["amount"]
                ):
                    index[(r["platform"], r["date"], Decimal(r["amount"]))].append(
                        r["commodity"]
                    )
    return index


def income(tx, groups, path):
    # A cash credit can be a tax reversal. Match the actual broker account,
    # currency and ticker as a word, never a substring or underlying option.
    tickers = defaultdict(dict)
    for k in groups:
        site, symbol = k
        if symbol.startswith("US_STOCK_"):
            tickers[site][symbol.removeprefix("US_STOCK_")] = k
    dist = defaultdict(Counter)
    floating = Counter()
    fund = fund_index(path)
    used = Counter()
    ids = Counter(e.meta.get("import_id") for e in tx if e.meta.get("import_id"))
    unmapped = []
    for e in tx:
        if not any(
            ending(p) in ("Returns", "Dividends", "WithholdingTax", "Reconciliation")
            for p in e.postings
        ):
            continue
        cash = [
            p
            for p in e.postings
            if ending(p) == "Cash" and p.account.startswith("Assets:Invest:")
        ]
        if len(cash) != 1:
            continue
        p = cash[0]
        site = platform(p)
        units = p.units.number
        col = "dividend"
        key = None
        if kinds(e) == "fund_transaction" and p.units.currency == "CNY":
            idx = (site, str(e.date), units)
            options = fund.get(idx, [])
            if len(options) == 1:
                key = (site, options[0])
                used[idx] += 1
        elif (
            kinds(e) in ("broker_cash_flow", "broker_adjustment")
            and p.units.currency == "USD"
        ):
            words = set(re.findall(r"[A-Z0-9.]+", e.narration.upper()))
            keys = [key for ticker, key in tickers[site].items() if ticker in words]
            if "TAX" in words or "TAXES" in words:
                col = "tax"
            elif not words.intersection({"DIVIDEND", "DIVIDENDS"}):
                keys = []
            if (
                len(keys) == 1
                and e.meta.get("source_account")
                and e.meta.get("source_account") in groups[keys[0]]["accounts"]
            ):
                key = keys[0]
        elif kinds(e) in ("broker_cash_flow", "broker_adjustment", "fund_transaction"):
            # No reliable foreign-language/security matcher for this currency.
            key = None
        else:
            continue
        if not e.meta.get("import_id") or ids[e.meta["import_id"]] != 1:
            key = None
        if not key or key not in groups:
            floating[(site, p.units.currency)] += 1
            unmapped.append([str(e.date), site, p.units.currency])
            continue
        dist[key][col] += units
        dist[key]["count"] += 1
        groups[key]["lastCash"] = str(e.date)
        if e.date < groups[key]["legs"][0][0].date:
            groups[key]["flags"].add("首笔交易前已有派息")
    for idx, count in used.items():
        if count > 1:
            floating[(idx[0], "CNY")] += count
            unmapped.extend([[idx[1], idx[0], "CNY"]] * count)
    return dist, floating, unmapped


def cash_stats(rows):
    net = [r["value"] for r in rows]
    result = sum(net, ZERO)
    best = max(net, default=ZERO)
    worst = min(net, default=ZERO)
    return dict(
        count=len(net),
        trades=sum(r["trades"] for r in rows),
        wins=sum(v > 0 for v in net),
        losses=sum(v < 0 for v in net),
        fee=cents(sum((r["fee"] for r in rows), ZERO)),
        price=cents(sum((r["price"] for r in rows), ZERO)),
        dividend=cents(sum((r["dividend"] for r in rows), ZERO)),
        tax=cents(sum((r["tax"] for r in rows), ZERO)),
        net=cents(result),
        withoutBest=cents(result - best) if len(rows) > 1 else None,
        withoutWorst=cents(result - worst) if len(rows) > 1 else None,
    )


def attribution(tx, positions, path=None):
    groups = defaultdict(lambda: dict(legs=[], accounts=set(), flags=set()))
    ids = Counter(e.meta.get("import_id") for e in tx if e.meta.get("import_id"))
    shapes = Counter()
    fees = Counter()
    years = defaultdict(Counter)
    bank = []
    for e in tx:
        kind = kinds(e)
        years[str(e.date.year)][kind] += 1
        for p in e.postings:
            if ending(p) in ("Fees", "Commissions"):
                fees[p.units.currency] += p.units.number
        pos = [
            p
            for p in e.postings
            if p.account.startswith("Assets:Invest:") and ending(p) == "Positions"
        ]
        for p in pos:
            site = platform(p)
            symbol = p.units.currency
            g = groups[site, symbol]
            g["legs"].append((e, p))
            g["accounts"].add(e.meta.get("source_account"))
            charges = [x for x in e.postings if ending(x) in ("Fees", "Commissions")]
            charge = sum((x.units.number for x in charges), ZERO)
            if (
                len(pos) != 1
                or kind not in TRADES | {"fund_transaction"}
                or any(
                    ending(x) not in ("Positions", "Cash", "External", "Fees")
                    for x in e.postings
                )
            ):
                g["flags"].add("含迁移、补差、再投或非交易变动")
                continue
            if (
                not p.price
                or p.price.number <= 0
                or not p.units.number
                or not any(ending(x) in ("Cash", "External") for x in e.postings)
            ):
                g["flags"].add("缺成交价或资金腿")
                continue
            if not e.meta.get("import_id") or ids[e.meta["import_id"]] != 1:
                g["flags"].add("缺唯一流水号")
            if kind in TRADES and not e.meta.get("source_account"):
                g["flags"].add("缺券商账户")
            if len(g["accounts"]) > 1:
                g["flags"].add("涉及多个账户")
            val = p.price.number * abs(p.units.number)
            cash = [x for x in e.postings if ending(x) in ("External", "Cash")]
            if (
                any(x.units.currency != p.price.currency for x in charges + cash)
                or (p.cost and p.cost.currency != p.price.currency)
                or len(cash) != 1
            ):
                g["flags"].add("币种或资金腿不一致")
                continue
            gap = cash[0].units.number + charge + p.price.number * p.units.number
            # The booking engine interpolates cash from rounded cost, not @@.
            # Never substitute its balancing entry for the quoted trade amount.
            g["maxGap"] = max(g.get("maxGap", ZERO), abs(gap))
            if abs(gap).quantize(Decimal("0.000001")) >= Decimal("1"):
                g["flags"].add("成交与资金腿差额达一个原币单位")
            if symbol.startswith("CN_FUND_") and p.units.number > 0:
                bank.append(
                    dict(
                        date=str(e.date),
                        symbol=symbol,
                        currency=p.price.currency,
                        stated=cents(val + charge),
                        fee=cents(charge),
                        booked=cents(-cash[0].units.number),
                        gap=str(val + charge + cash[0].units.number),
                    )
                )
            shape = (e.date, tuple((x.account, x.units, x.price) for x in e.postings))
            shapes[shape] += 1
            if shapes[shape] > 1:
                g["flags"].add("存在同日同形分录")
    dist, floating, unmapped = income(tx, groups, path)
    marks = {r["symbol"]: r for r in positions}
    counts = Counter(symbol for site, symbol in groups)
    included = defaultdict(list)
    marked = []
    excluded = []
    repeated = []
    for key, g in sorted(groups.items()):
        site, symbol = key
        label, ccy = category(symbol)
        legs = g["legs"]
        flags = g["flags"]
        if not label:
            flags.add("单独核验的产品或科目")
        if floating[site, ccy]:
            flags.add("现金派发未唯一归属")
        if any(not p.price or p.price.currency != ccy for e, p in legs):
            flags.add("缺同币种成交数据")
        if any((kinds(e) in TRADES) != (ccy != "CNY") for e, p in legs):
            flags.add("产品与流水类型不符")
        qty = ZERO
        for e, p in legs:
            qty += p.units.number
            if qty < 0:
                flags.add("出现负库存")
        first = legs[0][0].date
        last = legs[-1][0].date
        mark = marks.get(symbol)
        if qty and not (
            qty > 0
            and counts[symbol] == 1
            and mark
            and mark.get("price")
            and mark["currency"] == ccy
            and Decimal(mark["units"]) == qty
            and Decimal(mark["price"]) > 0
            and mark.get("priceDate")
            and mark["priceDate"] >= max(str(last), g.get("lastCash", ""))
        ):
            flags.add("缺可用期末价或余额不符")
        if flags - {"存在同日同形分录"}:
            excluded.append([site, symbol, len(legs), "、".join(sorted(flags))])
            continue
        fee = sum(
            (
                x.units.number
                for e, p in legs
                for x in e.postings
                if ending(x) == "Fees"
            ),
            ZERO,
        )
        spread = -sum((p.price.number * p.units.number for e, p in legs), ZERO) - fee
        dividends = dist[key]["dividend"]
        tax = -dist[key]["tax"]
        value = spread + dividends - tax
        record = dict(
            site=site,
            symbol=symbol,
            category=label,
            currency=ccy,
            trades=len(legs),
            first=str(first),
            last=str(last),
            span=(last - first).days,
            refs=[
                f"{Path(e.meta['filename']).name}#{e.meta['lineno']}" for e, p in legs
            ],
            maxGap=g["maxGap"].quantize(Decimal("0.000001")),
            fee=fee,
            price=spread,
            dividend=dividends,
            tax=tax,
            value=value,
        )
        if flags:
            excluded.append([site, symbol, len(legs), "存在同日同形分录"])
            if not qty:
                repeated.append(record)
        elif qty:
            market = qty * Decimal(mark["price"])
            marked.append(
                dict(
                    record, asof=mark["priceDate"], market=market, value=value + market
                )
            )
        else:
            included[label, ccy].append(record)
    closed = []
    groupsummary = []
    for (label, ccy), rows in sorted(included.items()):
        closed.extend(sorted(rows, key=lambda r: r["value"]))
        strict = [r for r in rows if r["maxGap"] <= Decimal("0.01")]
        groupsummary.append(
            dict(
                label=label,
                currency=ccy,
                strict=cash_stats(strict) if strict else None,
                **cash_stats(rows),
            )
        )

    markedTotals = []
    for label, ccy, asof in sorted(
        {(r["category"], r["currency"], r["asof"]) for r in marked}
    ):
        subset = [
            r
            for r in marked
            if (r["category"], r["currency"], r["asof"]) == (label, ccy, asof)
        ]
        markedTotals.append(
            dict(
                label=label,
                currency=ccy,
                asof=asof,
                count=len(subset),
                net=cents(sum((r["value"] for r in subset), ZERO)),
            )
        )

    def clean(r):
        return {k: cents(v) if isinstance(v, Decimal) else v for k, v in r.items()}

    return dict(
        first=str(min(e.date for e in tx)),
        classified=sum(
            kinds(e) == "broker_adjustment"
            and any(ending(p) in ("Reconciliation", "Returns") for p in e.postings)
            for e in tx
        ),
        summary=groupsummary,
        closed=list(map(clean, closed)),
        marked=list(map(clean, marked)),
        markedTotals=markedTotals,
        flagged=list(map(clean, repeated)),
        excluded=excluded,
        bank=bank,
        missing=unmapped,
        fees={k: cents(v) for k, v in fees.items()},
        years=dict(sorted(years.items())),
        duplicates=sum(n > 1 for n in ids.values()),
        weekends=sum(kinds(e) in TRADES and e.date.weekday() > 4 for e in tx),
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
