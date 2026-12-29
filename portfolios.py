"""Paper ledgers. The public proxy, private replay and forward run never share data."""

import fcntl
import hashlib
import json
import math
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP
from decimal import Decimal as D

import model
import storage

VERSION = "separate-cash-1"
SYMBOLS = ("SSE:510300", "AMEX:SPY", "NASDAQ:QQQ")
UNIT = D("0.01")
ZERO = D(0)
SCENARIOS = ("base", "locked", "restricted", "payment", "weaker", "stronger")
SALE_LABEL = "卖出集中资产 · USD"
# All balances below are illustrative, not estimates of family balances.
EXAMPLE = dict(
    cny=50000,
    usd=3000,
    onshoreUSD=2000,
    offshoreCNY=0,
    localUnits=3000,
    broadUnits=2,
    singleUnits=20,
    reserveCNY=40000,
    reserveUSD=2500,
    depositCNY=10000,
    depositUSD=1500,
    feeBps=10,
    usdAuthorized=True,
    saleAllowed=True,
    lookThrough=None,
)


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def decimal(x):
    if type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 1e13:
        raise ValueError("invalid numeric input")
    return D(str(x))


def money(x):
    return float(x.quantize(UNIT, rounding=ROUND_HALF_UP))


def validate(tape, config):
    if not isinstance(config, dict) or set(config) != set(EXAMPLE) or not tape:
        raise ValueError("missing assumptions")
    for k, x in config.items():
        if k in ("usdAuthorized", "saleAllowed"):
            if type(x) is not bool:
                raise ValueError("missing clearance")
        elif k == "lookThrough" and x is None:
            continue
        elif decimal(x).as_tuple().exponent < -2 or (
            k.endswith("Units") and type(x) is not int
        ):
            raise ValueError("wrong precision")
    if config["feeBps"] > 1000 or (
        config["lookThrough"] is not None and config["lookThrough"] > 100
    ):
        raise ValueError("bad percentage")
    prev = ""
    for point in tape:
        if (
            len(point) != 5
            or date.fromisoformat(point[0]).isoformat() != point[0]
            or point[0] <= prev
            or not all(decimal(v) > 0 for v in point[1:])
        ):
            raise ValueError("unaligned prices")
        prev = point[0]


def simulate(tape, case="base", config=None, *, sizes=None, double_cost=False):
    """Each path sees an identical opening deposit. At most one order per leg.
    Only these model slots exist: unlevered local index, USD index and legacy risk.
    There is no arbitrary instrument, borrowing, FX order or transfer instruction.
    """
    if case not in SCENARIOS:
        raise ValueError("unknown case")
    if config is not None and type(config) is not dict:
        raise ValueError("缺少模拟假设")
    c = dict(EXAMPLE if config is None else config)
    validate(tape, c)
    # Only the public shadow tournament supplies these precommitted percentages.
    # The original books, including the private simulator, keep their original sizes.
    if sizes is not None and (
        config is not None
        or type(sizes) is not dict
        or set(sizes) != set("ABDEF")
        or any(
            type(v) is not int or v not in (0, 25, 50, 75, 100) for v in sizes.values()
        )
    ):
        raise ValueError("unapproved paper size")
    if case == "locked":
        c["usdAuthorized"] = False
    if case == "restricted":
        c["saleAllowed"] = False
    if case == "payment":
        c["reserveUSD"] += 3000
    if double_cost:
        if sizes is None:
            raise ValueError("stress only")
        c["feeBps"] *= 2
    rate = decimal(c["feeBps"]) / 10000
    usdOK = c["usdAuthorized"]

    def fee(value):
        return (value * rate).quantize(UNIT, rounding=ROUND_CEILING)

    initialCN = decimal(c["cny"]) + decimal(c["depositCNY"])
    initialUS = decimal(c["usd"]) + decimal(c["depositUSD"])
    lockedCN = decimal(c["offshoreCNY"])
    lockedUS = decimal(c["onshoreUSD"])
    floorCN = decimal(c["reserveCNY"])
    floorUS = decimal(c["reserveUSD"])
    shortageCN = max(ZERO, floorCN - initialCN)
    shortageUS = max(ZERO, floorUS - initialUS)
    blocked = bool(shortageCN or shortageUS)
    paths = []
    for code in "ABCDEF":
        size = (
            sizes.get(code, 0)
            if sizes is not None
            else {"A": 50, "C": 0}.get(code, 100)
        )
        share = D(size) / 100
        cn, us = initialCN, initialUS
        home, broad, single = (
            c[k] for k in ("localUnits", "broadUnits", "singleUnits")
        )
        receivable = ZERO
        trace = []
        points = []
        drawdown = ZERO
        start = peak = None

        def purchase(budget, price, lot, free, label):
            limit = min(budget, free)
            lots = max(0, int(limit // (price * lot * (1 + rate))))
            while lots:
                value = price * lot * lots
                cost = fee(value)
                if value + cost <= limit:
                    trace.append([day, label, lot * lots, money(value), money(cost)])
                    return lot * lots, value + cost
                lots -= 1
            return 0, ZERO

        why = ""
        for i, (day, fx, local, benchmark, stock) in enumerate(tape):
            fx, local, benchmark, stock = map(decimal, (fx, local, benchmark, stock))
            if i == len(tape) - 1 and i and case in ("weaker", "stronger"):
                fx *= D("1.1") if case == "weaker" else D(".9")
            if not i:
                start = peak = (
                    cn
                    + lockedCN
                    + home * local
                    + (us + lockedUS + broad * benchmark + single * stock) * fx
                )
                if start <= 0:
                    raise ValueError("empty opening")
                if blocked:
                    why = "当地储备不足，停止新增"
                elif not size:
                    why = "维持原仓"
                elif code == "E":
                    if not c["saleAllowed"] or not usdOK:
                        why = "未通过出售或再投资条件，维持原仓"
                    elif not int(single * share):
                        why = "无直接持仓"
                    else:
                        sold = int(single * share)
                        value = sold * stock
                        receivable = value - fee(value)
                        trace.append(
                            [
                                day,
                                SALE_LABEL,
                                sold,
                                money(value),
                                money(fee(value)),
                            ]
                        )
                        single -= sold
                else:
                    # A represents an explicitly fictional half-deposit execution.
                    if code in ("A", "B", "D"):
                        count, out = purchase(
                            share * decimal(c["depositCNY"]),
                            local,
                            100,
                            cn - floorCN,
                            "买入境内宽基 · CNY",
                        )
                        cn -= out
                        home += count
                    if code in ("A", "D", "F"):
                        if not usdOK:
                            why = (
                                "美元未核准，仅保留符合条件的动作"
                                if code != "F"
                                else "美元不可用，否决案不合格"
                            )
                        else:
                            count, out = purchase(
                                share * decimal(c["depositUSD"]),
                                benchmark,
                                1,
                                us - floorUS,
                                "买入境外宽基 · USD",
                            )
                            us -= out
                            broad += count
                            if not count:
                                why = "美元不足一份，保留现金"
            elif i == 1 and receivable:
                # The paper sale becomes spendable only on this next observation.
                us += receivable
                count, out = purchase(
                    receivable, benchmark, 1, us - floorUS, "到账后买入宽基 · USD"
                )
                broad += count
                us -= out
                receivable = ZERO
            if not blocked and (cn < floorCN or us < floorUS):
                raise ArithmeticError("local reserve violation")
            domestic = cn + lockedCN + home * local
            offshore = us + lockedUS + receivable + broad * benchmark + single * stock
            end = domestic + offshore * fx
            peak = max(peak, end)
            drawdown = min(drawdown, end / peak - 1)
            value = (end / start - 1) * 100
            points.append(money(value) if sizes is None else float(value))
        denied = (code == "F" and (blocked or not trace)) or (code == "E" and not trace)
        paths.append(
            dict(
                code=code,
                nav=money(end),
                change=points[-1],
                drawdown=money(100 * drawdown),
                cashCNY=money(cn),
                cashUSD=money(us),
                pendingUSD=money(receivable),
                status=why or ("已模拟" if trace else "保留现金"),
                directUSD=money(single * stock),
                directDeltaUSD=money(c["singleUnits"] * (stock - decimal(tape[0][4])))
                if code == "C"
                else None,
                insideUSD=None
                if c["lookThrough"] is None
                else money(broad * benchmark * decimal(c["lookThrough"]) / 100),
                eligible=not denied and not blocked,
                fxEffect=money(offshore * (fx - decimal(tape[0][1]))),
                trades=trace,
                points=points,
            )
        )
    for path in paths:
        path["diff"] = (
            round(path["nav"] - paths[2]["nav"], 2) if path["eligible"] else None
        )
    return dict(
        case=case,
        start=tape[0][0],
        end=tape[-1][0],
        dates=[r[0] for r in tape],
        openFX=tape[0][1],
        endFX=float(fx),
        initial=money(start),
        shortCNY=money(shortageCN),
        shortUSD=money(shortageUS),
        consolidated=money(
            initialCN + lockedCN - floorCN + (initialUS + lockedUS - floorUS) * fx
        ),
        settings=c,
        paths=paths,
    )


def weekly(day):
    quotes = storage.read("markets", {}, False)
    columns = [dict(model.closed(quotes.get(symbol, []), day)) for symbol in SYMBOLS]
    common = sorted(set.intersection(*(set(x) for x in columns)))
    # Constant valuation assumption, never treated as executable FX.
    return [[w, 7, *[col[w] for col in columns]] for w in common]


def report(tape):
    return {s: simulate(tape, s) for s in SCENARIOS} if len(tape) >= 2 else {}


def public():
    day = model._market_date(model._timestamp(storage.now()))
    tape = weekly(day)[-53:]
    state = storage.read("paper-forward", {}, False)
    forward = {k: state[k] for k in ("first", "gap", "issued", "result") if k in state}
    # Changes after observation are a review case. Never reprice the old run in place.
    if state:
        panel = {r[0]: r for r in weekly(day)}
        forward["invalid"] = state.get("spec") != digest(
            [VERSION, EXAMPLE, SYMBOLS, 7]
        ) or any(panel.get(r[0]) != r for r in state["rows"])
    return dict(
        version=VERSION,
        weekly=report(tape),
        stale=not tape or tape[-1][0] != str(model._expected(day)),
        forward=forward,
    )


def private(config=None):
    case = storage.read("currency-study", {})
    if not case:
        return {}
    if config is not None:
        validate(case["rows"], config)
    return dict(
        symbols=case["symbols"],
        scenarios={s: simulate(case["rows"], s, config) for s in SCENARIOS},
    )


def update():
    # Seal the rules before the first eligible week. Only fully closed
    # observations from the predeclared universe can extend this paper book.
    with (storage.HOME / "paper.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        stamp = model._timestamp(storage.now())
        day = model._market_date(stamp)
        name = "paper-forward"
        state = storage.read(name, {}, False)
        spec = digest([VERSION, EXAMPLE, SYMBOLS, 7])
        if not state:
            first = (
                stamp.date()
                if stamp.weekday() == 0 and stamp.hour < 9
                else stamp.date() + timedelta(days=7 - stamp.weekday())
            )
            state = dict(
                version=VERSION,
                spec=spec,
                issued=stamp.isoformat(),
                first=str(first),
                rows=[],
                result=None,
            )
        if state["spec"] != spec or state["version"] != VERSION:
            raise ValueError("paper policy changed")
        existing = state["rows"]
        tape = {r[0]: r for r in weekly(day)}
        for offset, r in enumerate(existing):
            if (
                r[0] != str(date.fromisoformat(state["first"]) + offset * model.WEEK)
                or tape.get(r[0]) != r
            ):
                raise ValueError("paper price revision")
        expected = model._expected(day)
        nxt = (
            date.fromisoformat(existing[-1][0]) + model.WEEK
            if existing
            else date.fromisoformat(state["first"])
        )
        while nxt <= expected and str(nxt) in tape:
            existing.append(tape[str(nxt)])
            nxt += model.WEEK
        state["gap"] = str(nxt) if nxt <= expected else None
        if existing:
            state["result"] = simulate(existing)
        storage.save(name, state, False)
        return len(existing)


if __name__ == "__main__":
    print("closed paper observations", update())
