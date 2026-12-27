"""Local decision journal. No broker, trade approval, or synthetic reviewer."""

import fcntl
import hashlib
import json
import re
import sys
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal, localcontext

import evolution
import model
import storage
from storage import now, read, save

CENT = Decimal(".01")
HORIZONS = (1, 4, 13)
FIELDS = {
    "surplus",
    "peak",
    "auto",
    "autoExposure",
    "autoCost",
    "overlap",
    "fixed",
    "rate",
    "lot",
}
POLICY = "cash-equity-2"
FUNDING = {
    "currency",
    "venue",
    "fundingDate",
    "eligible",
    "pockets",
    "optionFree",
    "assetType",
}
ROUTES = {("CNY", "onshore"), ("USD", "offshore")}


def prohibited(text):
    if type(text) is not str:
        return True
    text = unicodedata.normalize("NFKC", text).upper()
    compact = "".join(c for c in text if c.isalnum())
    if re.search(r"(?:^|[^A-Z])(?:JEPI|JEPQ|QYLD|RYLD|XYLD)(?:[^A-Z]|$)", text):
        return True
    return bool(
        re.search(
            r"期[权權]|[認认][沽购購]|[看买賣][涨跌權]|備兌|备兑|期指|期货|權證|权证|窝轮|涡轮|牛熊证|雪球结构|双币理财|雙幣|结构性|結構性|OPTION|COVEREDCALL|PUTSPREAD|COLLAR|STRADDLE|STRANGLE|^USO[A-Z]+[0-9]|[0-9]{6}[CP][0-9]|^OCC[A-Z]+[0-9]",
            compact,
        )
        or re.search(
            r"(?:^|[^A-Z])(?:PUTS?|CALLS?|OCC|ELN|FCN|DLC|WARRANTS?|OPRA|LEAPS)(?:[^A-Z]|$)",
            text,
        )
    )


def funding(order, day):
    """Spendable native units. Cash in another location is never a substitute."""
    deny = lambda reason: (Decimal(0), reason)
    if (
        not isinstance(order, dict)
        or not FUNDING.issubset(order)
        or order["fundingDate"] != str(day)
    ):
        return deny("缺当日分币种、分地区资金核验")
    code = order.get("instrument")
    if (
        order["assetType"] not in ("equity", "index")
        or order["optionFree"] is not True
        or prohibited(code)
        or not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,17}", code)
    ):
        return deny("仅核验普通股票与不含期权策略的指数份额。期权一律禁止")
    route = (order["currency"], order["venue"])
    if (
        not all(type(x) is str for x in route)
        or route not in ROUTES
        or order["eligible"] is not True
    ):
        return deny("结算通道、投资资格或资金用途未确认")
    if not isinstance(order["pockets"], list) or not 1 <= len(order["pockets"]) <= 4:
        return deny("缺原币资金分区")
    seen = set()
    available = Decimal(0)
    for row in order["pockets"]:
        if (
            type(row) is not dict
            or set(row)
            != {"currency", "venue", "settled", "pending", "reserve", "authorized"}
            or type(row["authorized"]) is not bool
        ):
            return deny("分区字段不完整")
        key = (row["currency"], row["venue"])
        if (
            key[0] not in ("CNY", "USD")
            or key[1] not in ("onshore", "offshore")
            or key in seen
        ):
            return deny("资金分区无效或重复")
        seen.add(key)
        values = []
        for k in ("settled", "reserve", "pending"):
            x = row[k]
            if (
                type(x) not in (float, int)
                or not 0 <= x <= 1e13
                or Decimal(str(x)).as_tuple().exponent < -2
            ):
                return deny("分区金额须为非负数且精确到分")
            values.append(Decimal(str(x)))
        free = values[0] - values[1] - values[2]
        if free < 0:
            return deny("至少一个地区的原币余额不足支付当地储备及待扣款")
        if row["authorized"] and key not in ROUTES:
            return deny("仅支持已核验境内人民币和境外美元投资")
        if key == route and row["authorized"]:
            available = free
    if not available:
        return deny("该通道无已核准的同币种、同地区可投资资金。不得跨区垫付")
    return available, "仅使用原币已结算、已核准余额"


def reconciled(order, p, q, day):
    native, why = funding(order, day)
    if not native:
        raise ValueError(why)
    if order["currency"] == "USD" and not re.fullmatch(
        r"[A-Z]{1,6}(?:[.-][A-Z])?", order["instrument"]
    ):
        raise ValueError("境外普通股票或指数份额需要标准现货代码")
    if order["currency"] == "CNY" and not re.fullmatch(
        r"(?:[0-9]{6}|[A-Z]{2,8}[0-9]{2,6})", order["instrument"]
    ):
        raise ValueError("境内仅接受普通股票或指数份额代码")
    # FX is a valuation factor only. No purchase, remittance or credit is implied.
    rate = order["valuationFX"]
    if (
        type(rate) not in (int, float)
        or not 0 < rate <= 100
        or Decimal(str(rate)).as_tuple().exponent < -6
    ):
        raise ValueError("需核对当日美元兑人民币估值汇率")
    fx = Decimal(str(rate))

    def total(field):
        return sum(
            Decimal(str(t[field])) * (fx if t["currency"] == "USD" else 1)
            for t in order["pockets"]
        )

    keys = {(t["currency"], t["venue"]) for t in order["pockets"]}
    if keys != {
        ("CNY", "onshore"),
        ("USD", "offshore"),
        ("USD", "onshore"),
        ("CNY", "offshore"),
    }:
        raise ValueError("请逐项核对四个资金分区，确认不存在的余额填零")
    if total("settled").quantize(CENT) != p["cash"].quantize(CENT):
        raise ValueError("原币分区折算总额与家庭现金不一致")
    if (
        total("reserve") < max(p["monthly"] * p["months"] + p["due"], q["peak"])
        or total("pending") < q["auto"] + q["autoCost"]
    ):
        raise ValueError("原币储备或待扣金额未覆盖家庭压力路径与计划扣款")
    return native, fx if order["currency"] == "USD" else Decimal(1)


def clock():
    return datetime.fromisoformat(now()).astimezone(model.SHANGHAI)


@contextmanager
def lock():
    with (storage.HOME / "committee.lock").open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def latest(history):
    # A backfilled statement must not replace more recent evidence.
    return max(
        reversed(history), key=lambda h: (h["data"]["date"], h["time"]), default=None
    )


def numbers(order):
    if (
        not isinstance(order, dict)
        or set(order)
        != FIELDS
        | FUNDING
        | {
            "valuationFX",
            "quoteSource",
            "verified",
            "instrument",
            "independent",
            "netSurplus",
            "boundedFees",
        }
        or order["verified"] is not True
        or order["independent"] is not True
        or order["netSurplus"] is not True
        or order["boundedFees"] is not True
    ):
        raise ValueError("需核对资金来源、产品可成交性和独立现金压力路径")
    if (
        not isinstance(order["instrument"], str)
        or not 1 <= len(order["instrument"].strip()) <= 80
    ):
        raise ValueError("填写具体份额、币种和报价依据")
    if (
        type(order["quoteSource"]) is not str
        or not 1 <= len(order["quoteSource"].strip()) <= 120
        or prohibited(order["quoteSource"])
    ):
        raise ValueError("缺现货凭据或标的含禁用策略")
    values = {}
    for k in FIELDS:
        v = order[k]
        if type(v) not in (float, int) or not 0 <= v <= 1e13:
            raise ValueError("金额或费率无效")
        values[k] = Decimal(str(v))
        places = 6 if k in ("rate", "overlap") else 2
        if values[k].as_tuple().exponent < -places:
            raise ValueError("金额精确到分，百分数最多六位小数")
    if (
        values["autoExposure"] > values["auto"]
        or values["lot"] < CENT
        or values["overlap"] > 100
        or values["rate"] > 100
    ):
        raise ValueError("核对重合金额、百分数和最小交易单位")
    return values


def stop(reason):
    return dict(limit=0, reason=reason)


def screen(profile, order, day):
    try:
        return _screen(profile, order, day)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        return stop("证据不完整或未确认，需重新核对后录入。")


def _screen(profile, order, day):
    if not profile or not profile["checked"] or profile["date"] != str(day):
        return stop("缺当日已对账快照。核实现金、负债、归属股去重和基金穿透。")
    model.validate(profile)
    if not order:
        return stop("缺本次资金、压力路径及产品条款。不能把初筛差额当作可用额度。")
    with localcontext() as ctx:
        ctx.prec = 60
        q = numbers(order)
        p = {k: Decimal(str(profile[k])) for k in model.FIELDS}
        try:
            native, fx = reconciled(order, p, q, day)
        except ValueError as exc:
            return stop(str(exc))
        cash = p["cash"] - q["auto"] - q["autoCost"]
        gross = p["assets"] - q["autoCost"]
        equity = p["equity"] + q["auto"]
        issuer = p["direct"] + p["indirect"] + q["autoExposure"]
        reserve = max(p["monthly"] * p["months"] + p["due"], q["peak"])
        cap, target = p["cap"] / 100, p["target"] / 100
        if gross <= p["debt"] or cash < reserve:
            return stop("先处理负债或现金储备缺口，复核待扣款。")
        if q["surplus"] > cash:
            return stop("申报净结余超过扣款后的可用现金。")
        if issuer > cap * gross:
            return stop("已超发行人上限。立即单独复核集中风险。")
        if equity >= (target - p["band"] / 100) * gross:
            return stop("计入在途投资后，权益未低于下沿。")
        budget = min(q["surplus"], cash - reserve, native * fx)
        step = q["lot"]

        def check(x):
            fee = (q["fixed"] + x * q["rate"] / 100).quantize(
                CENT, rounding=ROUND_CEILING
            )
            if x + fee > native:
                return "同币同地可投资余额"
            x, fee = x * fx, fee * fx
            assets = gross - fee
            position = issuer + x * q["overlap"] / 100
            stressed = (
                assets
                - p["debt"]
                - Decimal(".30") * (equity + x)
                - Decimal(".20") * position
            )
            if x + fee > budget:
                return "结余或现金底线"
            if position > cap * assets:
                return "发行人穿透上限"
            if equity + x > target * assets:
                return "权益目标"
            if stressed <= 0:
                return "压力净值不为正"
            return ""

        # Every constraint is monotone, including fees rounded up to cents.
        lo, hi = 0, int(budget // (step * fx)) + 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if check(mid * step):
                hi = mid
            else:
                lo = mid
        bound = check(hi * step)
        if not lo or check(lo * step):
            return stop("首个交易单位未通过 · " + bound)
        return dict(
            limit=str((lo * step).quantize(CENT)),
            currency=order["currency"],
            reason="再增加一个交易单位将触及约束 · " + bound,
        )


def evidence():
    row = latest(read("snapshots", []))
    ledger = read("ledger", {})
    ledger.pop("imported", None)
    basis = fingerprint([POLICY, row, ledger, read("review-register")])
    return row["data"] if row else None, basis


def set_terms(data):
    with lock():
        p, basis = evidence()
        if (
            data.get("basis") != basis
            or not p
            or p["date"] != str(clock().date())
            or not p["checked"]
        ):
            raise ValueError("快照已变更或不在今天，请重新核对")
        order = {k: v for k, v in data.items() if k != "basis"}
        q = numbers(order)
        reconciled(
            order, {k: Decimal(str(p[k])) for k in model.FIELDS}, q, clock().date()
        )
        save("order-terms", dict(basis=basis, order=order, recorded=now()))


def context(day, freeze=False):
    p, basis = evidence()
    saved = read("order-terms", {})
    terms = saved.get("order") if saved.get("basis") == basis else None
    result = screen(p, terms, day)
    ready = bool(p and p["checked"] and p["date"] == str(day))
    # Discrete gates let both reviewers challenge a proposal without balances.
    flags = []
    if ready:
        if p["cash"] < p["monthly"] * p["months"] + p["due"]:
            flags.append("现金未覆盖储备")
        if (p["direct"] + p["indirect"]) * 100 > p["cap"] * p["assets"]:
            flags.append("发行人超限")
        if p["equity"] * 100 < (p["target"] - p["band"]) * p["assets"]:
            flags.append("权益低于下沿")
        if p["equity"] * 100 > (p["target"] + p["band"]) * p["assets"]:
            flags.append("权益高于上沿")
        if model.budget(p)["stress"] <= 0:
            flags.append("压力净值不为正")
        if not terms:
            flags.append("缺当日交易条件")
    else:
        flags.append("缺同日已核快照")
    state = dict(
        basis=basis,
        flags=flags,
        current=ready,
        instrument=terms.get("instrument")
        if isinstance(terms, dict) and ready
        else None,
        revision=fingerprint([basis, saved]),
        **result,
    )
    if freeze and ready:
        state["inputs"] = {"profile": p, "order": terms}
    return state


def feedback(cases, outcomes):
    # The last decision for an anchor week counts once, even after revisions.
    weeks = {c["anchor"]: c for c in cases}
    missing = 0
    after = None
    for start in sorted(weeks, reverse=True):
        d = date.fromisoformat(start)
        if weeks[start]["current"] or (after and after - d != model.WEEK):
            break
        missing += 1
        after = d
    rows = {}
    for n in HORIZONS:
        points = [
            outcomes[c["ticket"]][str(n)]["change"]
            for c in weeks.values()
            if c["result"] == "hold" and str(n) in outcomes.get(c["ticket"], {})
        ]
        rows[str(n)] = dict(
            total=len(points),
            ahead=sum(x > 0 for x in points),
            behind=sum(x < 0 for x in points),
        )
    # A policy block can never be counted as a missed executable trade.
    reasons = dict(noEvidence=0, blocked=0, optional=0, unresolved=0)
    for case in weeks.values():
        if case["result"] == "unresolved":
            reasons["unresolved"] += 1
        elif case["result"] == "hold":
            amount = case.get("limit")
            if not case.get("current") or amount is None or not case.get("instrument"):
                reasons["noEvidence"] += 1
            elif Decimal(str(amount)) > 0:
                reasons["optional"] += 1
            else:
                reasons["blocked"] += 1
    return dict(missing=missing, holds=rows, reasons=reasons)


def anchor_week(day):
    return str(day + timedelta(days=7 - day.weekday()))


METHOD = "review-1"
METHOD_TASKS = {
    "baseline": "先核对提案资格，要求反方给出能推翻当前判断的证据。",
    "checklist": "连续两周缺快照。为下次审议列出账户、股权去重、基金穿透三项核对清单。",
    "trace": "清单后仍缺快照。追查资料来源和可用时间，未知项明确写成未知。",
    "manual": "保留失败或异议记录，交家庭复核数据流程，不再重复同一补救。",
}


def improvement(day, state, cases):
    """Choose how to review, never what to buy. Same-week retries replace observations."""
    current = date.fromisoformat(anchor_week(day))
    prior_week = str(current - model.WEEK)
    previous = next((c for c in reversed(cases) if c["anchor"] == prior_week), None)
    action, trial = "baseline", None
    observation = "尚无相邻审议周的改动可验证"
    if previous:
        prior = previous.get("method", {})
        review = previous.get("methodReview", {})
        if prior.get("version") == METHOD and prior.get("step") in (
            "checklist",
            "trace",
        ):
            if (
                review.get("step") == prior["step"]
                and review.get("verdict") == "accept"
            ):
                trial = prior["step"]
                if state["current"]:
                    observation = "本周已有当日已核快照，单次恢复不能证明因果"
                else:
                    observation = "本周仍缺当日已核快照，换一种方法复核"
                    action = "trace" if trial == "checklist" else "manual"
            else:
                observation = "上次方法未获独立确认，不归因"
                action = "manual"
        elif not state["current"] and not previous["current"]:
            action = "manual" if prior.get("step") == "manual" else "checklist"
            observation = "连续两周缺当日已核快照"
        else:
            observation = "尚无待验证的对账改动"
    return dict(
        version=METHOD,
        step=action,
        task=METHOD_TASKS[action],
        source=prior_week if previous else None,
        evaluated=trial,
        observation=observation,
        metric="下一审议周最终是否有当日已核快照，缺周不评分。",
    )


def brief(day, state, cases):
    # Never share account values, product identifiers, journal text or credentials.
    method = improvement(day, state, cases)
    alerts = evolution.agenda(evolution.private(cases=cases))
    agenda = evolution.agenda(evolution.public())
    return dict(
        day=str(day),
        policy=POLICY,
        constraints=[
            "禁止所有期权、保护性期权及期权策略产品",
            "只复核本票标的，按已核准原币同地资金审议，不预支购汇或汇出",
        ],
        ticket=fingerprint(
            [str(day), state["revision"], len(cases), method, alerts, agenda]
        ),
        alerts=alerts,
        research=agenda,
        method=method,
        current=state["current"],
        eligible=bool(state["limit"]),
        reviewProposal="复核本票已核标的",
        reason=state["reason"],
        flags=state["flags"],
        feedback=feedback(cases, read("committee-results", {})),
        reviewed=bool(
            cases
            and cases[-1]["day"] == str(day)
            and cases[-1]["revision"] == state["revision"]
        ),
    )


def proposal_key(text):
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum()
    )


def validate_rounds(rounds, eligible):
    fields = {"proposal", "action", "challenge", "verdict", "cost", "reopen"}
    if not isinstance(rounds, list) or not 1 <= len(rounds) <= 3:
        raise ValueError("轮数无效")
    for i, r in enumerate(rounds):
        if (
            not isinstance(r, dict)
            or set(r) != fields
            or any(type(v) != str or not 1 <= len(v.strip()) <= 800 for v in r.values())
        ):
            raise ValueError("缺提案、反方依据、机会成本或重开条件")
        if r["action"] not in ("hold", "review") or r["verdict"] not in (
            "veto",
            "accept",
        ):
            raise ValueError("动作或裁定无效")
        if r["action"] == "review" and prohibited(r["proposal"]):
            raise ValueError("期权及含期权策略的提案禁止送审")
        key = proposal_key(r["proposal"])
        if not key or key in {proposal_key(prev["proposal"]) for prev in rounds[:i]}:
            raise ValueError("否决后必须修订")
        if r["verdict"] == "accept":
            if i != len(rounds) - 1 or (r["action"] == "review" and not eligible):
                raise ValueError("未通过家庭约束或擅改已接受的记录")
    return rounds[-1]["action"] if rounds[-1]["verdict"] == "accept" else "unresolved"


def record(data):
    with lock():
        stamp = clock()
        day = stamp.date()
        state = context(day, freeze=True)
        cases = read("committee", [])
        b = brief(day, state, cases)
        if (
            set(data) - {"methodReview"} != {"ticket", "rounds", "reviewer"}
            or data["ticket"] != b["ticket"]
            or b["reviewed"]
        ):
            raise ValueError("证据已变或本期已记录")
        if data["reviewer"] != "Astra":
            raise ValueError("缺独立审查人")
        # Old journals stay readable. A proposed intervention needs a separate
        # process review. Neither its text nor the financial vote is a proxy for it.
        if "methodReview" in data or b["method"]["step"] in ("checklist", "trace"):
            review = data.get("methodReview")
            if (
                not isinstance(review, dict)
                or set(review) != {"step", "change", "challenge", "verdict"}
                or review["step"] != b["method"]["step"]
                or review["verdict"] not in ("accept", "veto")
                or any(
                    type(x) != str or not 1 <= len(x.strip()) <= 800
                    for x in review.values()
                )
            ):
                raise ValueError("缺本轮流程改动与独立复核")
        result = validate_rounds(data["rounds"], b["eligible"])
        if result == "review":
            if data["rounds"][-1]["proposal"] != "复核本票已核标的":
                raise ValueError(
                    "仅接受固定动作「复核本票已核标的」，不得替换产品、币种或资金来源"
                )
        cases.append(
            dict(
                **data,
                **state,
                day=str(day),
                created=stamp.isoformat(),
                policy=POLICY,
                result=result,
                next=str(day + timedelta(days=1)),
                anchor=anchor_week(day),
                method=b["method"],
                alerts=b["alerts"],
                research=b["research"],
                proxy="AMEX:SPY",
                horizons=list(HORIZONS),
            )
        )
        save("committee", cases)
        return result


def settle(cases, outcomes, markets, stamp):
    quotes = {}
    for case in cases:
        key, code = case["ticket"], case["proxy"]
        if code not in quotes:
            quotes[code] = dict(
                model.closed(markets.get(code, []), model._market_date(stamp))
            )
        prices = quotes[code]
        start = case["anchor"]
        if start not in prices:
            continue
        rows = outcomes.setdefault(key, {})
        for n in case["horizons"]:
            end = str(date.fromisoformat(start) + timedelta(weeks=n))
            if end in prices and str(n) not in rows:
                rows[str(n)] = dict(
                    end=end,
                    entry=prices[start],
                    close=prices[end],
                    change=round((prices[end] / prices[start] - 1) * 100, 4),
                    checked=stamp.isoformat(),
                )


def recheck():
    with lock():
        cases = read("committee", [])
        stamp = clock()
        evolution.household(stamp, cases)
        if not cases:
            return
        state = context(stamp.date())
        outcomes = read("committee-results", {})
        settle(cases, outcomes, read("markets", {}, False), stamp)
        save("committee-results", outcomes)
        last = cases[-1]
        save(
            "committee-check",
            dict(
                ticket=last["ticket"],
                checked=stamp.isoformat(),
                expired=last["day"] != str(stamp.date())
                or last["revision"] != state["revision"],
                reason=state["reason"],
            ),
        )


def panel():
    day = clock().date()
    state = context(day)
    cases = read("committee", [])
    outcomes = read("committee-results", {})
    checked = read("committee-check", {})
    visible = (
        "day",
        "result",
        "reviewer",
        "rounds",
        "anchor",
        "horizons",
        "method",
        "methodReview",
    )
    return dict(
        **state,
        method=improvement(day, state, cases),
        evolution=evolution.private(cases=cases),
        feedback=feedback(cases, outcomes),
        same=brief(day, state, cases)["reviewed"],
        checked=checked.get("checked")
        if cases and checked.get("ticket") == cases[-1]["ticket"]
        else None,
        cases=[
            dict(
                {k: c[k] for k in visible if k in c},
                scores=outcomes.get(c["ticket"], {}),
            )
            for c in reversed(cases[-16:])
        ],
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["brief", "record", "check"])
    mode = parser.parse_args().mode
    if mode == "brief":
        with lock():
            day = clock().date()
            print(
                json.dumps(
                    brief(day, context(day), read("committee", [])), ensure_ascii=False
                )
            )
    else:
        if mode == "record":
            print(record(json.load(sys.stdin)))
        recheck()
