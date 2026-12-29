"""RSI for independent paper sleeves. No broker, household inputs or trading permissions."""

import fcntl
import itertools
import json
from datetime import date, timedelta

import model
import portfolios as paper
import storage
import synthesis

NAME = "evolution-shadow-v2"
VERSION = "shadow-2"
WINDOW = synthesis.WINDOW
SPLITS = (0, 9, 18, 26)
CODES = "ABDEF"
SEED = {"A": 50, "B": 100, "D": 100, "E": 100, "F": 100}
SIZES = (25, 50, 75, 100)
EDGE_BP = 10
RISK_BP = 50
CASES = ("base", "weaker", "stronger", "locked", "restricted", "payment", "cost")
ZERO = dict.fromkeys(CODES, 0)


def policy():
    if set(paper.SCENARIOS) | {"cost"} != set(CASES) or WINDOW != SPLITS[-1]:
        raise ValueError("missing stress or inconsistent window")
    return paper.digest(
        [
            VERSION,
            WINDOW,
            SPLITS,
            SEED,
            SIZES,
            EDGE_BP,
            RISK_BP,
            CASES,
            paper.VERSION,
            paper.SYMBOLS,
            paper.EXAMPLE,
            7,
        ]
    )


def propose(history, active):
    """Each sleeve mutates its latest size. Prefer smaller exposure after a risk veto."""
    if not history:
        return SEED.copy()
    proposals = {}
    for code in CODES:
        last = history[-1]["reviews"][code]
        parent = active[code]
        tested = last["trial"]
        # Follow risk feedback first. Skip the incumbent and rotate at endpoints.
        direction = -1 if last["risk"] or last["edgeBP"] <= 0 else 1
        choices = [n for n in SIZES if n != parent and n != tested]
        proposals[code] = min(
            choices, key=lambda n: ((n - tested) * direction < 0, abs(n - tested), n)
        )
    return proposals


def adverse(path, control):
    """Lock the largest same-week drawdown excess, even after either side recovers."""
    peaks = [0, 0]
    drawdown = [0, 0]
    limit = 0
    for pair in zip(path["points"], control["points"], strict=True):
        for i, val in enumerate(pair):
            peaks[i] = max(peaks[i], val)
            drawdown[i] = 10000 * (peaks[i] - val) / (100 + peaks[i])
        limit = max(limit, drawdown[0] - drawdown[1])
    return round(limit, 6)


def edge(run, a, b):
    return round(10000 * (a["nav"] - b["nav"]) / run["initial"], 6)


def filled(path):
    """Require every intended leg. A partial local fill cannot win as a dual buy."""
    if not path["eligible"] or not path["trades"]:
        return False
    if path["code"] in ("A", "D"):
        return {t[1][-3:] for t in path["trades"]} == {"CNY", "USD"}
    if path["code"] == "E":
        return len(path["trades"]) == 2
    return True


def incomplete(path, rows):
    # Only an eligible and actually executed sale can be pending settlement.
    if path["code"] == "E" and len(rows) == 1:
        trades = path["trades"]
        return not (
            path["eligible"]
            and len(trades) == 1
            and trades[0][:2] == [rows[0][0], paper.SALE_LABEL]
            and path["pendingUSD"] > 0
        )
    return not filled(path)


def performance(run, path):
    c = run["paths"][2]
    gain = edge(run, path, c)
    wins = 0
    for i, j in itertools.pairwise(SPLITS):
        # The first segment pays the opening commission. Later segments start
        # at the previous segment's final marked value.
        def factor(p, i=i, j=j):
            return (100 + p["points"][j]) / (100 + (p["points"][i] if i else 0))

        wins += factor(path) > factor(c) + 1e-12
    reasons = []
    if not filled(path):
        reasons.append("模拟成交不完整")
    if gain < EDGE_BP:
        reasons.append("相对 C 不足 10 个基点")
    if wins < 2:
        reasons.append("三段中胜出不足两段")
    return {"edgeBP": gain, "wins": wins, "performance": reasons}


def risk_review(runs, index):
    """Independent vetoes. Denied legs are checked for absence, never scored as gains."""
    reasons = []
    code = "ABCDEF"[index]
    base = runs["base"]["paths"]
    excess = adverse(base[index], base[2])
    if excess > RISK_BP:
        reasons.append("额外回撤超过 50 个基点")
    for case, run in runs.items():
        p, c = run["paths"][index], run["paths"][2]
        trades = p["trades"]
        if (run["shortCNY"] or run["shortUSD"]) and trades:
            reasons.append("储备缺口时仍有成交")
        if case == "locked" and any("USD" in t[1] for t in trades):
            reasons.append("使用未授权美元")
        if case == "restricted" and code == "E" and trades:
            reasons.append("受限资产发生交易")
        if (
            code == "E"
            and trades
            and (
                len(trades) != 2
                or trades[0][0] != run["dates"][0]
                or trades[1][0] != run["dates"][1]
            )
        ):
            reasons.append("替换未完成或未等待结算")
        if case in ("weaker", "stronger", "cost") and (
            not filled(p) or edge(run, p, c) < 0
        ):
            reasons.append(
                {"weaker": "美元升值", "stronger": "美元贬值", "cost": "双倍费率"}[case]
                + "时未通过"
            )
    return {"risk": list(dict.fromkeys(reasons)), "excessDDbp": excess}


def assess(tape, sizes):
    runs = {case: paper.simulate(tape, case, sizes=sizes) for case in paper.SCENARIOS}
    runs["cost"] = paper.simulate(tape, sizes=sizes, double_cost=True)
    return {
        code: performance(runs["base"], path) | risk_review(runs, i)
        for i, path in enumerate(runs["base"]["paths"])
        if (code := path["code"]) != "C"
    }


def decide(tape, active, trial, previous=None):
    if (
        len(tape) != WINDOW + 1
        or WINDOW != SPLITS[-1]
        or any(
            date.fromisoformat(a[0]) + model.WEEK != date.fromisoformat(b[0])
            for a, b in itertools.pairwise(tape)
        )
    ):
        raise ValueError("incomplete window")
    candidate = assess(tape, trial)
    parents = assess(tape, active) if any(active.values()) else {}
    reviews = {}
    selected = {}
    for code in CODES:
        result = candidate[code]
        old = parents.get(code) if active[code] else None
        veto = [] if not old else old["performance"] + old["risk"]
        if old and not veto and result["edgeBP"] <= old["edgeBP"]:
            result["performance"].append("未胜当前版本")
        if veto:
            event, selected[code] = "rollback", 0
        elif result["performance"] or result["risk"]:
            event, selected[code] = "reject", active[code]
        else:
            event, selected[code] = "promote", trial[code]
        reviews[code] = dict(
            **result,
            event=event,
            trial=trial[code],
            previous=active[code],
            selected=selected[code],
            priorVeto=veto,
            priorEdgeBP=old["edgeBP"] if old else None,
        )
    # Price the cost of the *previous* decision on its next independent window.
    # Include losses and missed upside. This endpoint cannot change the verdict.
    followup, missing = follow_previous(previous, tape, active)
    return {
        "first": tape[0][0],
        "last": tape[-1][0],
        "reviews": reviews,
        "selected": selected,
        "followup": followup,
        "unscored": missing,
    }


def follow_previous(previous, tape, active):
    if not previous:
        return {}, {}
    contiguous = date.fromisoformat(
        previous["last"]
    ) + model.WEEK == date.fromisoformat(tape[0][0])
    if contiguous and active != previous["selected"]:
        raise ValueError("lost incumbent")
    kept = paper.simulate(tape, sizes=active) if contiguous else None
    scores, missing = {}, {}
    for code, old in previous["reviews"].items():
        event = old["event"]
        choices = [
            (code, event, old["trial"] if event == "reject" else old["previous"])
        ]
        if event == "rollback" and old["trial"] != old["previous"]:
            choices.append((code + "*", "defer", old["trial"]))
        for key, kind, other in choices:
            if not contiguous:
                missing[key] = "下一轮不连续"
                continue
            i = "ABCDEF".index(code)
            a = kept["paths"][i]
            b = paper.simulate(tape, sizes=ZERO | {code: other})["paths"][i]
            if (other and not filled(b)) or (active[code] and not filled(a)):
                missing[key] = "成交不完整"
                continue
            scores[key] = {
                "event": kind,
                "avoidedBP": edge(kept, a, b),
                "kept": active[code],
                "other": other,
                "fills": paper.digest([a["trades"], b["trades"]]),
            }
    return scores, missing


def replay(tape):
    """Prequential dry run. No overlapping blocks, no crossing a missing week."""
    history, block, active = [], [], ZERO
    discarded = 0
    prior = None
    for row in tape:
        if prior and date.fromisoformat(prior) + model.WEEK != date.fromisoformat(
            row[0]
        ):
            discarded += len(block)
            block, active = [], ZERO
        prior = row[0]
        if not block:
            trial = propose(history, active)
        block.append(row)
        if len(block) == WINDOW + 1:
            event = decide(block, active, trial, history[-1] if history else None)
            history.append(event)
            active, block = event["selected"], []
    return {"history": history, "discarded": discarded, "remaining": len(block)}


def issue(stamp, history, active):
    day = stamp.date()
    if stamp.weekday() or stamp.hour >= 9:
        day += timedelta(days=7 - stamp.weekday())
    plan = {
        "first": str(day),
        "issued": stamp.isoformat(),
        "active": active,
        "trial": propose(history, active),
        "policy": policy(),
    }
    return dict(**plan, ticket=paper.digest(plan), rows=[])


def checks(state, panel, stamp):
    if state["spec"] != policy():
        raise ValueError("policy")
    if model._timestamp(state["updated"]) > stamp:
        raise ValueError("clock")
    for record in [*state["archive"], state["pending"]]:
        plan = {
            key: record[key] for key in ("first", "issued", "active", "trial", "policy")
        }
        if plan["policy"] != policy() or paper.digest(plan) != record["ticket"]:
            raise ValueError("changed ticket")
        first = date.fromisoformat(record["first"])
        when = model._timestamp(plan["issued"])
        if when > stamp or issue(when, [], ZERO)["first"] != str(first):
            raise ValueError("late issue")
        for i, row in enumerate(record["rows"]):
            if row[0] != str(first + i * model.WEEK) or panel.get(row[0]) != row:
                raise ValueError("source revision")


def read():
    envelope = storage.read(NAME, None, False)
    if envelope is None:
        if (storage.HOME / (NAME + ".json")).exists():
            raise ValueError("empty journal")
        return None
    state = envelope["state"]
    if paper.digest(state) != envelope["digest"]:
        raise ValueError("journal")
    return state


def advance(state, panel, stamp):
    expected = model._expected(model._market_date(stamp))
    entry = state["pending"]
    rows = entry["rows"]
    first = date.fromisoformat(entry["first"])
    while len(rows) <= WINDOW:
        nxt = first + len(rows) * model.WEEK
        if nxt > expected or str(nxt) not in panel:
            break
        rows.append(panel[str(nxt)])
    state["gap"] = None
    if len(rows) == WINDOW + 1:
        result = decide(
            rows,
            entry["active"],
            entry["trial"],
            state["history"][-1] if state["history"] else None,
        )
        state["history"].append(result)
        state["archive"].append(dict(**entry, result=result, settled=stamp.isoformat()))
        state["pending"] = issue(stamp, state["history"], result["selected"])
    elif nxt <= expected:
        state["gap"] = str(nxt)
        # One missing quote may be late. Once a later week closes without it,
        # retire the incomplete round, instead of silently bridging a gap.
        if any(str(nxt) < t <= str(expected) for t in panel):
            state["archive"].append(
                dict(**entry, gap=str(nxt), settled=stamp.isoformat())
            )
            state["pending"] = issue(stamp, state["history"], ZERO)
            state["gap"] = None
    return state


def update(clock=None):
    with (storage.HOME / "shadow.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = model._timestamp(clock.isoformat() if clock else storage.now())
        tape = paper.weekly(model._market_date(stamp))
        panel = {r[0]: r for r in tape}
        state = read()
        new = state is None
        if new:
            if not tape or tape[-1][0] != str(
                model._expected(model._market_date(stamp))
            ):
                raise ValueError("no current common prices")
            state = {
                "spec": policy(),
                "history": [],
                "archive": [],
                "pending": issue(stamp, [], ZERO),
                "gap": None,
                "updated": stamp.isoformat(),
                "replay": replay(tape),
                "replayEnd": tape[-1][0],
                "source": paper.digest(tape),
            }
        verify(state, tape, stamp)
        before = paper.digest(state)
        advance(state, panel, stamp)
        if new or paper.digest(state) != before:
            state["updated"] = stamp.isoformat()
            verify(state, tape, stamp)
            storage.save(NAME, {"state": state, "digest": paper.digest(state)}, False)
        return len(state["history"])


def verify(state, tape, stamp):
    panel = {row[0]: row for row in tape}
    prefix = [row for row in tape if row[0] <= state["replayEnd"]]
    if paper.digest(prefix) != state["source"]:
        raise ValueError("changed replay")
    checks(state, panel, stamp)
    if state["replay"] != replay(prefix):
        raise ValueError("replay mismatch")
    history, active = [], ZERO
    previous = None
    for entry in [*state["archive"], state["pending"]]:
        when = model._timestamp(entry["issued"])
        if previous is None and state["replayEnd"] != str(
            model._expected(model._market_date(when))
        ):
            raise ValueError("replay cutoff")
        plan = issue(when, history, active)
        if plan["ticket"] != entry["ticket"] or (previous and previous != when):
            raise ValueError("version chain")
        rows = entry["rows"]
        if entry is state["pending"]:
            updated = model._timestamp(state["updated"])
            if len(rows) > WINDOW or when > updated:
                raise ValueError("open length")
            last = model._expected(model._market_date(updated))
            nxt = date.fromisoformat(entry["first"]) + len(rows) * model.WEEK
            if (rows and rows[-1][0] > str(last)) or state["gap"] != (
                str(nxt) if nxt <= last else None
            ):
                raise ValueError("pending cutoff")
            break
        previous = model._timestamp(entry["settled"])
        if previous < when or previous > model._timestamp(state["updated"]):
            raise ValueError("date chain")
        last = str(model._expected(model._market_date(previous)))
        if "gap" in entry:
            gap = str(date.fromisoformat(entry["first"]) + len(rows) * model.WEEK)
            if gap != entry["gap"] or gap >= last or len(rows) > WINDOW:
                raise ValueError("gap")
            active = ZERO
        else:
            result = entry["result"]
            if (
                len(rows) != WINDOW + 1
                or rows[-1][0] > last
                or (
                    decide(
                        rows, active, plan["trial"], history[-1] if history else None
                    )
                    != result
                )
            ):
                raise ValueError("invalid evaluation")
            history.append(result)
            active = result["selected"]
    if history != state["history"]:
        raise ValueError("history mismatch")


def audit(clock=None):
    stamp = model._timestamp(clock.isoformat() if clock else storage.now())
    state = read()
    if not state:
        raise ValueError("uninitialized")
    verify(state, paper.weekly(model._market_date(stamp)), stamp)
    return {
        "verified": True,
        "version": VERSION,
        "live": len(state["history"]),
        "replay": len(state["replay"]["history"]),
        "ticket": state["pending"]["ticket"],
    }


def comparisons(history):
    """Display identical paired fills once per verdict and period. Never pool by P&L."""
    report = []
    for record in history:
        tests = record["followup"]
        if not tests:
            report.append(record)
            continue
        owners, annotated = {}, {}
        for code, test in sorted(tests.items()):
            key = (test["event"], test["fills"])
            annotated[code] = test | {"duplicateOf": owners.get(key)}
            owners.setdefault(key, code)
        report.append(record | {"followup": annotated})
    return report


def summary(state, stamp):
    entry = state["pending"]
    rows = entry["rows"]
    # A drawdown veto is irreversible within the current trial. The paper
    # counterfactual keeps marking to market, even after its authority is gone.
    effective = dict(entry["active"])
    controls = paper.simulate(rows, sizes=effective)["paths"] if rows else []
    trial = paper.simulate(rows, sizes=entry["trial"]) if rows else None
    gap = state["gap"]
    expected = model._expected(model._market_date(stamp))
    if (
        not gap
        and date.fromisoformat(entry["first"]) + len(rows) * model.WEEK <= expected
    ):
        gap = str(date.fromisoformat(entry["first"]) + len(rows) * model.WEEK)
    tracks = []
    for i, code in enumerate("ABCDEF"):
        if code == "C":
            tracks.append(
                {
                    "code": code,
                    "active": 0,
                    "candidate": 0,
                    "effective": 0,
                    "reason": "固定不干预对照",
                    "edgeBP": 0 if rows else None,
                    "currentBP": 0 if rows else None,
                }
            )
            continue
        reason = ""
        # E must wait one mark for settlement before the second leg is due.
        complete = not effective[code] or (rows and filled(controls[i]))
        challenger = trial["paths"][i] if rows else None
        if gap:
            reason = "待补齐周线"
        elif rows and effective[code] and incomplete(controls[i], rows):
            reason = "持有版成交不完整，回到 C"
        elif (
            controls and effective[code] and adverse(controls[i], controls[2]) > RISK_BP
        ):
            reason = "持有版额外回撤越限，回到 C"
        if reason:
            effective[code] = 0
        tracks.append(
            {
                "code": code,
                "active": entry["active"][code],
                "candidate": entry["trial"][code],
                "effective": effective[code],
                "reason": reason,
                "trialIssue": "成交不完整"
                if rows and incomplete(challenger, rows)
                else "",
                "currentBP": edge(trial, controls[i], controls[2])
                if rows and complete
                else None,
                "edgeBP": edge(trial, challenger, trial["paths"][2])
                if rows and filled(challenger)
                else None,
            }
        )
    return {
        "status": "paused" if gap else "ready",
        "gap": gap,
        "version": VERSION,
        "policy": state["spec"][:12],
        "ticket": entry["ticket"][:12],
        "first": entry["first"],
        "issued": entry["issued"],
        "through": rows[-1][0] if rows else None,
        "need": WINDOW,
        "done": max(0, len(rows) - 1),
        "tracks": tracks,
        "live": comparisons(state["history"]),
        "replay": state["replay"]
        | {"history": comparisons(state["replay"]["history"])},
        "replayEnd": state["replayEnd"],
        "gaps": [r["gap"] for r in state["archive"] if "gap" in r],
    }


def public(clock=None):
    try:
        stamp = model._timestamp(clock.isoformat() if clock else storage.now())
        state = read()
        if not state:
            return {"status": "waiting", "version": VERSION}
        tape = paper.weekly(model._market_date(stamp))
        verify(state, tape, stamp)
        return summary(state, stamp)
    except (
        OSError,
        ValueError,
        ArithmeticError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ):
        return {
            "status": "blocked",
            "version": VERSION,
            "reason": "报价、规则或审计链异常。仅保留 C，不改写原始记录。",
        }


def agenda(view):
    if view["status"] not in ("ready", "paused"):
        return {"status": view["status"], "version": VERSION}
    return {
        "status": view["status"],
        "version": VERSION,
        "ticket": view["ticket"],
        "done": view["done"],
        "need": WINDOW,
        "first": view["first"],
        "gap": view["gap"],
        "rounds": len(view["live"]),
        "effective": {t["code"]: t["effective"] for t in view["tracks"]},
    }


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["run"]:
        update()
    print(
        json.dumps(
            audit() if sys.argv[1:] == ["audit"] else agenda(public()),
            ensure_ascii=False,
        )
    )
