"""Versioned review selectors. Only the scheduled worker advances either journal."""

import fcntl
import json
import math
import statistics
import sys
from contextlib import contextmanager
from datetime import date, timedelta
from itertools import pairwise

import model
import shadow
import storage
import synthesis as synth

SYMBOLS = ("AMEX:VT", "NASDAQ:IEF", "AMEX:GLD")
LABELS = ("全球股票", "中期美债", "黄金")
WEEK = model.WEEK
MARKET = "research"
FAMILY = "family"
WARMUP = 52
TRAIN = 104
MIN_HISTORY = 12


def _clock(clock):
    return model._timestamp(clock.isoformat() if clock else storage.now())


@contextmanager
def _lock():
    with (storage.HOME / "evolution.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _read(track):
    envelope = storage.read("evolution-" + track, None, track == FAMILY)
    if envelope is None:
        return None
    state = envelope["state"]
    if (
        state["track"] != track
        or state["version"] != synth.VERSION
        or synth.digest(state) != envelope["checksum"]
    ):
        raise ValueError("journal")
    return state


def _save(state):
    track = state["track"]
    storage.save(
        "evolution-" + track,
        dict(state=state, checksum=synth.digest(state)),
        track == FAMILY,
    )


def initial(track):
    return dict(
        track=track,
        version=synth.VERSION,
        active=synth.BASE,
        fallback=synth.BASE,
        credits={},
        jury=synth.new_jury(),
        history=[],
        trial=None,
        rows=[],
        pending=None,
        excluded=[],
        live=0,
        replay=0,
        liveStart=None,
        asof=None,
        prefix=None,
    )


def train(state, samples):
    if state["trial"] is not None:
        return
    trial = synth.propose(
        state["track"], state["active"], samples, state["credits"], state["excluded"]
    )
    synth.nominate(
        state["jury"], trial, samples, state["credits"], state["track"] == FAMILY
    )
    trial["parent"] = state["active"]
    trial["fallback"] = state["fallback"]
    trial["id"] = synth.version(state["track"], trial["nominees"][trial["operator"]])
    state["trial"] = trial


def issue(state, features, target, issued):
    trial = state["trial"]
    if state["pending"] or trial["parent"] != state["active"]:
        raise ValueError("unsettled or changed")
    models = dict(
        parent=state["active"],
        fallback=state["fallback"],
        base=synth.BASE,
        candidate=trial["nominees"][trial["operator"]],
        **trial["nominees"],
    )
    outputs = {}
    for role, tree in models.items():
        synth.size(tree)
        pred = [synth.estimate(tree, x) for x in features]
        if not all(
            math.isfinite(v) and v >= 0 and (state["track"] != FAMILY or v <= 1)
            for v in pred
        ):
            raise ValueError("invalid output")
        outputs[role] = pred
    state["pending"] = dict(
        week=target,
        issued=issued,
        trial=synth.digest(trial),
        outputs=outputs,
        scales=[x["scale"] for x in features],
    )
    if issued and state["liveStart"] is None:
        state["liveStart"] = target


def finish(state, kind, week):
    trial = state["trial"]
    decision = synth.judge(state["rows"], state["track"] == FAMILY)
    jury = state["jury"]
    synth.grade_jury(jury, trial, decision["applied"], week, kind)
    event = "reject"
    old = state["active"]
    nominee = trial["nominees"][trial["operator"]]
    candidate = trial["id"]
    reasons = decision["reasons"].copy()
    delta = decision["delta"]
    # Rollback precedes a promotion, even if the challenger also improved.
    if decision["restore"]:
        event = "rollback"
        state["active"] = (
            state["fallback"] if decision["restore"] == "fallback" else synth.BASE
        )
        state["fallback"] = synth.BASE
        candidate = synth.version(state["track"], state["active"])
        delta = decision["restoreDelta"]
        reasons = ["现版误差高于可恢复版本 5% 以上，本轮优先回滚"]
    elif not reasons:
        event = "promote"
        state.update(active=nominee, fallback=old)
        reasons = ["超过父版和固定基准，分段与压力检查通过"]
    for op, gain in decision["feedback"].items():
        state["credits"][op] = round(
            0.65 * state["credits"].get(op, 0) + 0.35 * gain, 8
        )
    state["excluded"].append(trial["id"])
    state["history"].append(
        dict(
            generation=len(state["history"]) + 1,
            event=event,
            kind=kind,
            week=week,
            parent=synth.version(state["track"], old),
            candidate=candidate,
            delta=delta,
            reasons=reasons,
            operator=trial["operator"],
            check=decision,
            trial=trial,
            rows=state["rows"],
        )
    )
    state.update(rows=[], trial=None)


def settle(state, week, values, kind):
    frozen = state["pending"]
    if (
        not frozen
        or frozen["week"] != week
        or frozen["trial"] != synth.digest(state["trial"])
        or bool(frozen["issued"]) != (kind == "live")
    ):
        raise ValueError("unmatched")
    if state["rows"] and date.fromisoformat(
        state["rows"][-1]["week"]
    ) + WEEK != date.fromisoformat(week):
        raise ValueError("nonadjacent")
    family = state["track"] == FAMILY
    scores = {
        role: [
            synth.loss(family, p, y, s)
            for p, y, s in zip(pred, values, frozen["scales"], strict=True)
        ]
        for role, pred in frozen["outputs"].items()
    }
    stressed = (
        bool(values[0])
        if family
        else any(y >= 1.5 * s for y, s in zip(values, frozen["scales"], strict=True))
    )
    state["rows"].append(dict(**frozen, actual=values, loss=scores, stress=stressed))
    state[kind] += 1
    state["pending"] = None
    if len(state["rows"]) == synth.WINDOW:
        finish(state, kind, week)


def interrupt(state, week):
    trial = state["trial"]
    if trial:
        state["history"].append(
            dict(
                generation=len(state["history"]) + 1,
                event="gap",
                kind="live",
                week=week,
                parent=synth.version(state["track"], state["active"]),
                candidate=trial["id"],
                delta=None,
                reasons=["漏签或缺失结果，中止未完成的验证，不补签"],
                operator=trial["operator"],
                trial=trial,
                rows=state["rows"],
                pending=state["pending"],
            )
        )
    state.update(trial=None, rows=[], pending=None)
    state["jury"].update(shadow=None, rounds=[])


def _prices(day):
    book = storage.read("markets", {}, False)
    panel = []
    for name in SYMBOLS:
        series = model.closed(book.get(name, []), day)
        if any(
            date.fromisoformat(b[0]) - date.fromisoformat(a[0]) != WEEK
            for a, b in pairwise(series)
        ):
            raise ValueError("gap")
        panel.append(dict(series))
    keys = sorted(set.intersection(*(set(q) for q in panel)))
    if any(q and keys and max(q) != keys[-1] for q in panel):
        raise ValueError("partial")
    return [[w, [q[w] for q in panel]] for w in keys]


def _check_source(state, prices):
    if state:
        size = state["prefix"]["length"]
        if len(prices) < size or synth.digest(prices[:size]) != state["prefix"]["hash"]:
            raise ValueError("prior data changed")


def _features(data, family):
    return [synth.frame(col, family) for col in zip(*data[-WARMUP:], strict=True)]


def _samples(data, family=False):
    start = 1 if family else WARMUP
    return [
        (x, y)
        for i in range(max(start, len(data) - TRAIN), len(data))
        for x, y in zip(
            _features(data[max(0, i - WARMUP) : i], family), data[i], strict=True
        )
    ]


def _replay(prices, data):
    state = initial(MARKET)
    # Fixed origin and blocks. No alignment chosen after seeing the tail.
    for start in range(WARMUP + TRAIN, len(data) - synth.WINDOW + 1, synth.WINDOW):
        train(state, _samples(data[:start]))
        for i in range(start, start + synth.WINDOW):
            week = prices[i + 1][0]
            issue(state, _features(data[:i], False), week, None)
            settle(state, week, data[i], "replay")
    # Only search experience crosses into the live track. The gate starts
    # from the stable reference. A replay cannot sign a live promotion.
    state.update(
        replayWinner=synth.version(MARKET, state["active"]),
        active=synth.BASE,
        fallback=synth.BASE,
        excluded=[],
    )
    jury = state["jury"]
    jury.update(
        replayWinner=synth.judge_id(jury["active"]),
        active=synth.ORIGIN,
        fallback=synth.ORIGIN,
        rounds=[],
        shadow=None,
    )
    return state


def _advance_market(clock):
    day = model._market_date(clock)
    state = _read(MARKET)
    # Late data never creates a retrospective forecast.
    if clock.weekday() < 5 or clock.date() != day:
        return public(clock)
    prices = _prices(day)
    _check_source(state, prices)
    if len(prices) < WARMUP + TRAIN + synth.WINDOW + 1:
        return summary(state, "waiting", "共同周线样本不足")
    last = prices[-1][0]
    if last != str(model._expected(day)):
        return summary(state, "blocked", "三项周线尚未同时更新")
    if state and state["asof"] == last:
        return public(clock)
    state = _research_step(state, clock, prices)
    _save(state)
    return summary(state)


def _research_step(state, clock, prices):
    last = prices[-1][0]
    data = [
        [abs(b / a - 1) for a, b in zip(left[1], right[1], strict=True)]
        for left, right in pairwise(prices)
    ]
    if not state:
        state = _replay(prices, data)
    elif state["pending"]["week"] == last:
        settle(state, last, data[-1], "live")
    else:
        interrupt(state, last)
    if state["trial"] is None:
        train(state, _samples(data))
    issue(
        state,
        _features(data, False),
        str(date.fromisoformat(last) + WEEK),
        clock.isoformat(),
    )
    state.update(asof=last, prefix=dict(length=len(prices), hash=synth.digest(prices)))
    return state


def audit(clock=None):
    """Rebuild the entire public chain from closes plus actual issue times. No writes."""
    stamp = _clock(clock)
    state = _read(MARKET)
    if not state:
        raise ValueError("no journal")
    prices = _prices(model._market_date(stamp))
    _check_source(state, prices)
    indices = {row[0]: i + 1 for i, row in enumerate(prices)}
    issued = []
    for event in state["history"]:
        if event["kind"] == "live":
            issued.extend(event["rows"])
            if event.get("pending"):
                issued.append(event["pending"])
    issued.extend(state["rows"])
    issued.append(state["pending"])
    rebuilt = None
    previous = None
    for row in issued:
        t = model._timestamp(row["issued"])
        signal = str(model._expected(model._market_date(t)))
        if (
            t > stamp
            or t.weekday() < 5
            or t.date() != model._market_date(t)
            or (previous and signal <= previous)
            or str(date.fromisoformat(signal) + WEEK) != row["week"]
        ):
            raise ValueError("invalid issue")
        rebuilt = _research_step(rebuilt, t, prices[: indices[signal]])
        previous = signal
    if synth.digest(state) != synth.digest(rebuilt):
        raise ValueError("replay mismatch")
    return dict(
        verified=True,
        issues=len(issued),
        history=len(state["history"]),
        settled=state["live"],
        fingerprint=synth.digest(rebuilt),
    )


def market(clock=None):
    with _lock():
        try:
            return _advance_market(_clock(clock))
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            return summary(None, "blocked", "行情缺周、修订或版本核验失败，保留原记录")


def public(clock=None):
    # Independent journals. Portfolio evidence never alters the market forecast.
    return _public_market(clock) | {"shadow": shadow.public(clock)}


def _public_market(clock=None):
    try:
        stamp = _clock(clock)
        state = _read(MARKET)
        if not state:
            return summary(None, "waiting", "等待周末收盘和共同样本")
        day = model._market_date(stamp)
        _check_source(state, _prices(day))
        if (
            state["asof"] != str(model._expected(day))
            or model._timestamp(state["pending"]["issued"]) > stamp
        ):
            return summary(state, "blocked", "当周尚未按时登记，暂停使用该轮输出")
        return summary(state)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError):
        return summary(None, "blocked", "来源或版本核验失败，暂停使用")


def _family_data(cases, monday, clock, pending):
    # The current calendar week cannot be its own outcome. Only typed flags
    # are used. The last submission in each week supersedes its earlier ones.
    weeks = {}
    previous = None
    for c in cases:
        d = date.fromisoformat(c["day"])
        start = d - timedelta(days=d.weekday())
        created = model._timestamp(c["created"])
        if (
            created > clock
            or (previous and created < previous)
            or (
                pending
                and str(start) == pending["week"]
                and created <= model._timestamp(pending["issued"])
            )
        ):
            raise ValueError("out of order or late issue")
        previous = created
        if (
            type(c["current"]) is not bool
            or str(start + WEEK) != c["anchor"]
            or model._timestamp(c["created"]).date() != d
        ):
            raise ValueError("invalid case")
        weeks[start] = [int(not c["current"])]
    past = {str(k): v for k, v in weeks.items() if k < monday}
    return past, monday in weeks


def _advance_family(clock, cases):
    monday = clock.date() - timedelta(days=clock.weekday())
    state = _read(FAMILY)
    past, already = _family_data(cases, monday, clock, state and state["pending"])
    if state:
        frozen = {k: v for k, v in past.items() if k < state["asof"]}
        if state["prefix"] != synth.digest(frozen) or state["asof"] > str(monday):
            raise ValueError("revised outcomes")
        if state["asof"] == str(monday):
            return (
                summary(state)
                if state["pending"]
                else summary(state, "waiting", "等待连续审议记录")
            )
        if state["pending"]:
            target = state["pending"]["week"]
            if target in past and date.fromisoformat(target) + WEEK == monday:
                settle(state, target, past[target], "live")
            else:
                interrupt(state, str(monday))
    else:
        state = initial(FAMILY)
    history = []
    week = monday - WEEK
    while str(week) in past:
        history.append(past[str(week)])
        week -= WEEK
    history.reverse()
    # No retrospective household promotions, even on the first installation.
    if already or clock.weekday() >= 5:
        if state["trial"]:
            interrupt(state, str(monday))
    elif len(history) >= MIN_HISTORY:
        if state["trial"] is None:
            train(state, _samples(history, True))
        issue(state, _features(history, True), str(monday), clock.isoformat())
    state.update(asof=str(monday), prefix=synth.digest(past), available=len(history))
    _save(state)
    return (
        summary(state)
        if state["pending"]
        else summary(state, "waiting", "等待连续审议记录或下个签发窗口")
    )


def household(clock, cases):
    """Called with the committee lock held, before the weekly review."""
    with _lock():
        return _advance_family(_clock(clock), cases)


def private(clock=None, cases=None):
    stamp = _clock(clock)
    monday = stamp.date() - timedelta(days=stamp.weekday())
    try:
        state = _read(FAMILY)
        if state and cases is not None:
            past, _ = _family_data(cases, monday, stamp, state["pending"])
            frozen = {k: v for k, v in past.items() if k < state["asof"]}
            if state["prefix"] != synth.digest(frozen) or state["asof"] > str(monday):
                raise ValueError("changed evidence")
    except (ValueError, KeyError, TypeError, OSError):
        return summary(initial(FAMILY), "blocked", "预警记录未通过核验")
    if (
        state
        and state["pending"]
        and state["asof"] == str(monday)
        and model._timestamp(state["pending"]["issued"]) <= stamp
    ):
        return summary(state)
    n = state.get("available", 0) if state else 0
    return summary(
        state or initial(FAMILY),
        "waiting",
        f"连续完整审议 {n} 周，至少需要 {MIN_HISTORY} 周。仅在本周首份审议前登记。",
    )


def agenda(report):
    """Only a review prompt may cross the committee boundary."""
    if report["status"] != "ready":
        return dict(status=report["status"])
    return dict(
        status="ready",
        version=report["active"]["id"],
        jury=report["meta"]["active"],
        asof=report["asof"],
        focus=report["advice"],
    )


def advice(state):
    issued = state["pending"]
    outputs = issued["outputs"]["parent"]
    if state["track"] == FAMILY:
        return (
            "优先准备对账材料。" if outputs[0] >= 0.5 else "按常规核对证据。"
        ) + "预警只安排复核顺序，不替代原件。"
    ratio = [v / s for v, s in zip(outputs, issued["scales"], strict=True)]
    top = [k for k, v in zip(LABELS, ratio) if math.isclose(v, max(ratio))]
    focus = (
        "三项相对幅度并列，按常规顺序复核。"
        if len(top) == 3
        else f"本周优先复核{'、'.join(top)}。"
    )
    return (
        focus
        + "、".join(f"{k} {v:.2%}" for k, v in zip(LABELS, outputs, strict=True))
        + "。估计下周绝对价格变动，以相对各自长期均值的倍数排序。"
    )


def retention(state):
    """Score each winner on its immediate next block. Never used for selection."""
    report = []
    for win, test in pairwise(state["history"]):
        if (
            win["event"] != "promote"
            or test["kind"] != win["kind"]
            or test["event"] == "gap"
            or test["parent"] != win["candidate"]
            or synth.version(state["track"], test["trial"]["fallback"]) != win["parent"]
            or len(test["rows"]) != synth.WINDOW
        ):
            continue
        start = date.fromisoformat(win["week"])
        rows = test["rows"]
        if (
            any(
                row["week"] != str(start + i * WEEK)
                or bool(row["issued"]) != (win["kind"] == "live")
                for i, row in enumerate(rows, 1)
            )
            or rows[-1]["week"] != test["week"]
        ):
            continue

        def error(role):
            return statistics.fmean(statistics.fmean(r["loss"][role]) for r in rows)

        # At the next freeze, parent is the winner, fallback its predecessor.
        new = error("parent")

        def improvement(role):
            old = error(role)
            return round(synth.change(old, new), 3) if old else None

        report.append(
            dict(
                generation=win["generation"],
                kind=win["kind"],
                week=test["week"],
                previous=improvement("fallback"),
                baseline=improvement("base"),
            )
        )
    return report


def summary(state, status="ready", reason=""):
    s = state or initial(MARKET)
    history = s["history"]
    trial = s["trial"]
    jury = s["jury"]

    def card(tree):
        return dict(id=synth.version(s["track"], tree), formula=synth.formula(tree))

    contender = None
    if trial:
        contender = dict(
            **card(trial["nominees"][trial["operator"]]),
            operator=trial["operator"],
            why=trial["why"],
            explored=trial["explored"],
        )
    visible = (
        "generation",
        "event",
        "week",
        "parent",
        "candidate",
        "delta",
        "reasons",
        "kind",
        "operator",
    )

    def evidence(event):
        record = {k: event[k] for k in visible}
        if event["event"] in ("promote", "reject"):
            stress = [row for row in event["rows"] if row["stress"]]
            record["stressWeeks"] = len(stress)
            if stress:

                def cost(role):
                    return statistics.fmean(
                        statistics.fmean(r["loss"][role]) for r in stress
                    )

                record["stressDelta"] = round(
                    synth.change(cost("parent"), cost("candidate")), 3
                )
            record["wins"] = event["check"]["wins"]
        return record

    def counts(record):
        def n(event, kind):
            return sum(
                h["event"] == event and h["kind"] == kind for h in record["history"]
            )

        return dict(
            promotions=n("promote", "live"),
            rollbacks=n("rollback", "live"),
            replayPromotions=n("promote", "replay"),
            replayRollbacks=n("rollback", "replay"),
            replayWinner=record.get("replayWinner"),
        )

    return dict(
        status=status,
        reason=reason,
        asof=s["asof"],
        active=card(s["active"]),
        trial=contender,
        done=len(s["rows"]),
        need=synth.WINDOW,
        history=[evidence(e) for e in history],
        retention=retention(s),
        **counts(s),
        live=s["live"],
        replay=s["replay"],
        liveStart=s["liveStart"],
        advice=advice(s) if status == "ready" and s["pending"] else "",
        priorities=[
            dict(name=k, credit=v)
            for k, v in (trial["allocation"] if trial else {}).items()
        ],
        meta=dict(
            active=synth.judge_id(jury["active"]),
            challenger=synth.judge_id(jury["shadow"]) if jury["shadow"] else None,
            done=len(jury["rounds"]),
            need=synth.JURY_WINDOW,
            rule=synth.explain(jury["active"]),
            proposal=synth.explain(jury["shadow"]) if jury["shadow"] else None,
            contests=[
                dict(
                    event=h["event"],
                    week=h["week"],
                    kind=h["kind"],
                    rule=synth.explain(h["formula"]),
                    differing=sum(
                        not math.isclose(r["active"], r["shadow"])
                        for r in h["observations"]
                    ),
                    delta=round(
                        synth.change(h["totals"]["active"], h["totals"]["shadow"]), 3
                    ),
                )
                for h in jury["history"]
            ],
            **counts(jury),
        ),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["audit"]:
        print(json.dumps(audit()))
        sys.exit(0)
    if sys.argv[1:] == ["run"]:
        report = market()
    elif sys.argv[1:] == ["status"]:
        report = public()
    else:
        sys.exit("evolution.py run | status | audit")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "blocked":
        sys.exit(1)
