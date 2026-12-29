import datetime as dt
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet, InvalidToken

import collect
import committee
import evolution
import ledger
import model
import portfolios
import routine
import server
import shadow
import storage
import synthesis


def series(n=400):
    d = dt.date(2014, 1, 6)
    return [
        (str(d + dt.timedelta(weeks=i)), 100 + math.sin(i / 8) * 16 + i * 0.1)
        for i in range(n)
    ]


def profile():
    return dict(
        cash=40,
        monthly=2,
        due=5,
        debt=10,
        assets=100,
        direct=4,
        indirect=2,
        cap=10,
        months=6,
        target=65,
        equity=45,
        band=5,
        date=storage.today(),
        checked=True,
    )


class ForecastTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(storage, "HOME", Path(root)))
        self.clock = self.enterContext(patch.object(model, "now"))
        self.rows = series()

    def at(self, index, days=5, hour=8):
        d = dt.date.fromisoformat(self.rows[index][0]) + dt.timedelta(days=days)
        self.clock.return_value = f"{d}T{hour:02}:00:00+08:00"
        return self.clock.return_value

    def saved(self):
        return storage.read("forecasts", [], False)

    def tick(self, index):
        self.at(index)
        return model.experiment(self.rows[: index + 1], record=True)

    def test_legacy_issue_is_frozen_and_retired_versions_settle(self):
        _, old = model.predict(self.rows[:-1])
        old["issued"] = self.at(-2)
        retired = dict(old, version="retired")
        storage.save("forecasts", [old, retired], False)
        self.at(-2, days=6)
        lab = model.experiment(self.rows[:-1], record=True)
        self.assertEqual(lab["gate"]["issued"], 2)
        first = self.saved()
        self.assertEqual(first[:2], [old, retired])
        self.assertEqual(first[2]["version"], model.SHADOW)
        self.assertEqual(first[2]["p"], (old["p"] + old["b"]) / 2)
        with patch.object(model, "save") as save:
            model.experiment(self.rows[:-1], record=True)
            self.at(-1)
            self.assertEqual(model.experiment(self.rows)["gate"]["overdue"], 3)
            save.assert_not_called()
        self.assertEqual(self.saved(), first)
        lab = self.tick(399)
        self.assertEqual(lab["live"]["n"], 1)
        self.assertEqual(lab["gate"]["common_n"], 1)
        self.assertEqual(lab["gate"]["pending"], 2)
        self.assertEqual(lab["gate"]["reasons"], [])
        for i, original in enumerate(first):
            self.assertEqual(
                self.saved()[i],
                original
                | dict(
                    y=int(self.rows[-1][1] > self.rows[-2][1]),
                    settled=self.clock.return_value,
                ),
            )

    def test_bad_signals_do_not_count_or_get_overwritten(self):
        self.tick(398)
        self.tick(399)
        original, shadow, *current = self.saved()
        early = dict(
            original,
            week=self.rows[100][0],
            issued=self.at(100),
            settled=self.at(101),
            y=int(self.rows[101][1] > self.rows[100][1]),
        )
        for invalid in (
            [original] * 52,
            [early],
            [dict(original, issued=self.at(-2, days=7))],
            [dict(original, issued=self.at(-2, days=4))],
            [dict(original, issued=self.at(-2, hour=5))],
            [dict(original, settled=self.at(-2, days=6))],
            [dict(original, settled=self.at(-1, days=6))],
            [dict(original, y=1 - original["y"])],
            [dict(original, p=1)],
            [dict(original, samples=original["samples"] + 1)],
            [dict(original, b=-1)],
            [dict(original, version=[])],
            [dict(original, week="wrong")],
            [None],
        ):
            book = invalid + [shadow] + current
            storage.save("forecasts", book, False)
            lab = self.tick(399)
            self.assertEqual(lab["gate"]["invalid"], len(invalid))
            self.assertEqual(lab["live"]["n"], 0)
            self.assertEqual(lab["gate"]["common_n"], 0)
            self.assertEqual(lab["state"], "暂停评审")
            self.assertEqual(self.saved(), book)
        storage.save("forecasts", current + [original, shadow], False)
        self.assertEqual(self.tick(399)["gate"]["invalid"], 2)

    def test_incomplete_replay_cannot_score_even_valid_settlements(self):
        self.tick(398)
        self.tick(399)
        before = self.saved()
        for rows in (self.rows[-100:], self.rows[:10] + self.rows[11:]):
            lab = model.experiment(rows, record=True)
            self.assertTrue(lab["gate"]["reasons"])
            self.assertEqual(lab["live"]["n"], 0)
            self.assertEqual(lab["gate"]["common_n"], 0)
            self.assertEqual(self.saved(), before)
        self.assertEqual(model.experiment(self.rows)["live"]["n"], 1)

    def test_no_backdating_and_gaps_block_review(self):
        self.at(-1, days=7)
        late = model.experiment(self.rows, record=True)
        self.assertEqual(late["gate"]["issued"], 0)
        self.assertEqual(self.saved(), [])
        self.at(-1)
        for bad in (
            self.rows[:30] + self.rows[31:],
            self.rows[:34] + self.rows[33:],
            self.rows[::-1],
        ):
            lab = model.experiment(bad, record=True)
            self.assertFalse(lab["gate"]["continuous"])
            self.assertEqual(lab["state"], "暂停评审")
            self.assertFalse(self.saved())
        self.tick(397)
        lab = self.tick(399)
        self.assertFalse(lab["gate"]["live_continuous"])
        self.assertEqual(lab["gate"]["issued"], 2)
        self.assertEqual(lab["state"], "暂停评审")
        self.assertNotIn(self.rows[-2][0], [r["week"] for r in self.saved()])
        self.at(-1, days=12)
        stale = model.experiment(self.rows, record=True)
        self.assertFalse(stale["gate"]["fresh"])
        self.assertEqual(stale["gate"]["overdue"], 2)
        self.assertEqual(stale["state"], "暂停评审")

    def test_history_and_common_live_weeks_are_disjoint(self):
        _, old = model.predict(self.rows[:347])
        storage.save("forecasts", [dict(old, issued=self.at(346))], False)
        first = self.tick(347)
        for i in range(348, 399):
            lab = self.tick(i)
        a, b = lab["candidates"]
        self.assertEqual(a["live"]["n"], 52)
        self.assertEqual(b["live"]["n"], 51)
        self.assertEqual(a["common"]["n"], 51)
        self.assertEqual(b["state"], "等待前瞻检验")
        lab = self.tick(399)
        a, b = lab["candidates"]
        self.assertEqual(lab["history"], first["history"])
        self.assertEqual(lab["blocks"], first["blocks"])
        self.assertEqual(a["cutoff"], self.rows[346][0])
        self.assertEqual(b["cutoff"], self.rows[347][0])
        self.assertEqual(a["common"]["n"], 52)
        self.assertEqual(a["common"]["base"], b["common"]["base"])
        self.assertGreater(b["common"]["edge"], 0)
        self.assertLess(a["common"]["model"], b["common"]["model"])
        self.assertEqual(b["state"], "未通过前瞻检验")
        self.assertEqual(lab["state"], "进入人工复核")
        self.at(-1, days=12)
        self.assertEqual(model.experiment(self.rows)["state"], "暂停评审")

    def test_shadow_win_never_switches_the_primary(self):
        self.rows[348:] = [
            (day, 135 + 2 * math.sin(i / 3) + i * 0.1)
            for i, (day, _) in enumerate(self.rows[348:])
        ]
        for i in range(347, 400):
            lab = self.tick(i)
        a, b = lab["candidates"]
        self.assertLess(b["common"]["model"], a["common"]["model"])
        self.assertEqual(b["state"], "进入人工复核")
        self.assertEqual(lab["forecast"], a["forecast"])
        self.assertEqual(lab["version"], model.VERSION)

    def test_closed_week_cutoff_and_exact_revision_guard(self):
        rows = [
            [int(dt.datetime.fromisoformat(s + "T12:00:00+00:00").timestamp()), p]
            for s, p in self.rows
        ]
        self.at(-1, hour=5)
        self.assertEqual(model.closed(rows), self.rows[:-1])
        self.at(-1, hour=6)
        self.assertEqual(model.closed(rows), self.rows)
        model.ingest({model.ANCHOR: rows})
        with self.assertRaises(ValueError):
            model.ingest({model.ANCHOR: [[rows[-1][0], rows[-1][1] + 1e-8]]})
        self.assertEqual(storage.read("markets", {}, False)[model.ANCHOR], rows)
        lab = model.markets(record=True)["lab"]
        self.assertEqual(lab["gate"]["issued"], 2)


class Test(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node required for the price chart")
    def test_chart_uses_common_calendar_weeks(self):
        source = (storage.ROOT / "web/app.js").read_text()
        core = source[source.index("const weekMs =") : source.index("function spark(")]
        checks = """
const assert = require("node:assert/strict");
const a = {code:"A",data:[["2026-01-05",5],["2026-01-12",10],["2026-01-19",13],
                          ["2026-01-26",14],["2026-02-02",15]]};
const b = {code:"B",data:[["2026-01-05",30],["2026-01-12",40],["2026-01-26",20]]};
const paired = plotSeries([a,b],"A","B",3);
assert.deepEqual(paired.points,[["2026-01-12",10],["2026-01-26",14]]);
assert.equal(paired.elapsed,2);
assert.ok(Math.abs(paired.series[0].change-40)<1e-10);
assert.deepEqual(paired.series[1].values,[0,-50]);
assert.deepEqual(linePath([[0,0],[2,2]],paired.points).match(/[ML]/g),["M","M"]);
const single = plotSeries([a,b],"A","A",1);
assert.deepEqual(linePath([[0,0],[2,2]],single.points).match(/[ML]/g),["M","L"]);
assert.deepEqual(single.series.map(s=>s.values),[[14,15]]);
assert.equal(plotSeries([], "A", "", 52),null);
assert.equal(plotSeries([a,{code:"C",data:[]}],"A","C",3).points.length,0);
"""
        subprocess.run(
            ["node", "-"], input=core + checks, text=True, check=True, timeout=10
        )

    @unittest.skipUnless(shutil.which("node"), "Node required for the browser model")
    def test_interactive_scenarios(self):
        source = (storage.ROOT / "web/app.js").read_text()
        core = source[
            source.index("function runPath(") : source.index(
                "// End of deterministic examples."
            )
        ]
        checks = """
const assert = require("node:assert/strict");
const near = (x,y) => assert(Math.abs(x-y) < 1e-9);
const flat = Array(260).fill(1);
const varying = flat.slice();
varying[0] = 0.6;
varying[259] = 1/0.6;
for (const f of [flat, varying, varying.slice().reverse()]) {
  for (const reserve of [0,0.5,2,3]) {
    const min = startingNeed(f,reserve);
    const path = runPath(f,min,reserve,-1);
    near(path.end,0);
    assert.equal(path.missed,null);
    assert(runPath(f,min-0.1,reserve,-1).missed);
    near(runPath(f,18,reserve,0).end,18);
  }
}
near(startingNeed(flat,1),5);
near(runPath(flat,10,2,-1).end,5);
assert.equal(runPath(flat,3,3,-1).missed,157);
const gap = flow => runPath(varying,20,0,flow).end-runPath(varying.slice().reverse(),20,0,flow).end;
near(gap(0),0);
assert(gap(-1)<0);
near(gap(1),-gap(-1));
const rows = Array.from({length:261},(_,i)=>[new Date(i*604800000).toISOString().slice(0,10),10]);
assert.deepEqual(weekFactors(rows),flat);
assert.equal(weekFactors(rows.slice(1)),null);
rows[15][1]=0;
assert.equal(weekFactors(rows),null);
rows[15]=rows[16];
assert.equal(weekFactors(rows),null);
const funds = overlap=>compareFunding({direct:30,fund:20,overlap,move:10});
const [base,cash,newMoney,sell] = funds(5);
near(base.share,31);
near(cash.share,31.5);
near(cash.total,100);
near(newMoney.share,31.5/110*100);
near(sell.share,21.5);
near(funds(0)[1].share,30);
"""
        subprocess.run(
            ["node", "-"], input=core + checks, text=True, check=True, timeout=10
        )

    def test_bank_review(self):
        old = {
            "asof": "2025-12-10",
            "labels": ["人民币"],
            "verified": True,
            "price": "2",
        }
        b = {"history": [old], "checked": "2025-12-12"}
        initial = routine.bank_review(dt.date(2025, 12, 12), {"fund": b}, {})
        self.assertIsNone(initial["rows"]["fund"]["change"])
        b["checked"] = "2026-01-12"
        nav = old | {"asof": "2026-01-09", "price": "2.2"}
        b["history"].append(nav)

        def delta(previous):
            return routine.bank_review(dt.date(2026, 1, 12), {"fund": b}, previous)[
                "rows"
            ]["fund"]["change"]

        self.assertEqual(delta(initial), 10)
        self.assertIsNone(delta(initial | {"month": "2025-11"}))
        for change in [
            dict(verified=False),
            dict(asof="2026-01-01"),
            dict(labels=["美元"]),
        ]:
            b["history"][-1] = nav | change
            self.assertIsNone(delta(initial))
        b["history"][-1] = nav
        b["history"].append(nav | {"price": "2.1"})
        self.assertIsNone(delta(initial))

    def test_public_posts(self):
        name, (account, _) = next(iter(collect.BLUESKY.items()))
        url = collect.FEEDS[name]
        rss = f"""<rss version="2.0"><channel><title>@{account} - Example</title>
        <item><link>https://bsky.app/profile/{account}/post/abc</link>
        <description>Interest rate announcement</description>
        <pubDate>Mon, 06 Jan 2025 10:00:00 GMT</pubDate></item>
        <item><link>https://bsky.app/profile/unrelated/post/abc</link>
        <description>Ignore</description>
        <pubDate>Mon, 06 Jan 2025 10:00:00 GMT</pubDate></item></channel></rss>"""
        with patch.object(collect, "fetch", return_value=rss.encode()) as request:
            rows = collect.one_feed(name, url)
            self.assertEqual([x["title"] for x in rows], ["Interest rate announcement"])
            request.return_value = rss.replace("@" + account, "@unrelated").encode()
            with self.assertRaisesRegex(ValueError, "profile mismatch"):
                collect.one_feed(name, url)
        greetings = [{"title": "Happy holidays"}]
        self.assertIsNone(routine.select_item(greetings, True))
        self.assertEqual(routine.select_item(greetings + rows, True), rows[0])

    def test_sunday_free_sources(self):
        with (
            patch.object(routine, "date") as clock,
            patch.object(ledger, "refresh"),
            patch.object(collect, "collect_bank"),
            patch.object(collect, "news") as news,
            patch.object(routine, "review"),
            patch.object(portfolios, "update") as paper,
            patch.object(evolution.shadow, "update") as track,
            patch.object(routine.committee, "recheck") as recheck,
            patch.object(routine, "save"),
        ):
            clock.today.return_value = dt.date(2026, 12, 27)
            routine.daily()
            news.assert_called_once_with()
            recheck.assert_called_once_with()
            paper.assert_called_once_with()
            track.assert_called_once_with()

    def test_daily_summary(self):
        data = {
            "bank": {
                "private-name": {"history": [{"price": "sensitive", "verified": False}]}
            },
            "ledger": {"asof": "2025-02-01", "rows": ["sensitive"]},
        }
        with patch.object(
            routine,
            "read",
            side_effect=lambda key, default, *args: data.get(key, default),
        ):
            summary = routine.status_summary()
        self.assertEqual(summary["currency_pending"], 1)
        self.assertEqual(summary["bank_unavailable"], 0)
        self.assertEqual(len(summary["feeds_unavailable"]), len(collect.FEEDS))
        self.assertNotIn("sensitive", json.dumps(summary))
        self.assertNotIn("private-name", json.dumps(summary))

    def test_no_ledger_cache(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ledger, "book", return_value=Path(tmp)),
            patch.object(ledger, "read", return_value={}),
        ):
            path = Path(tmp)
            (path / "demo.bean").write_text(
                '2020-01-01 open Assets:Cash CNY\n2020-01-01 open Equity:Opening CNY\n2020-01-02 * "sample"\n  Assets:Cash  1 CNY\n  Equity:Opening -1 CNY\n'
            )
            cache = path / ".demo.bean.picklecache"
            cache.write_bytes(b"preserve")
            self.assertEqual(ledger.snapshot()["transactions"], 1)
            self.assertEqual(cache.read_bytes(), b"preserve")
            cache.unlink()
            self.assertEqual(ledger.snapshot()["transactions"], 1)
            self.assertFalse(cache.exists())

    def test_limits(self):
        p = profile()
        self.assertEqual(model.budget(p)["gap"], 20)
        self.assertEqual(model.budget(p)["limit"], 0)
        self.assertEqual(model.budget(p)["stress"], 75.3)
        for change in [
            dict(cash=3),
            dict(checked=False),
            dict(cap=4),
            dict(date="2001-01-01"),
            dict(target=40),
        ]:
            self.assertEqual(model.budget(p | change)["limit"], 0)
        self.assertEqual(model.budget(p | dict(cap=4))["action"], "冻结集中标的新增")

    def test_validation(self):
        for v in [
            dict(cash=-2),
            dict(cash=70),
            dict(cash=float("nan")),
            dict(indirect=44),
            dict(checked=1),
            dict(monthly=0),
            dict(target=110),
        ]:
            with self.assertRaises(ValueError):
                model.validate(profile() | v)

    def test_nav(self):
        t = "产品代码:AAAAAA 净值 3.1 美元 净值日期：2025-01-02 产品单位参考价格（人民币) 产品份额净值: 3.1"
        self.assertFalse(collect.parse_nav("AAAAAA", t)["verified"])
        self.assertTrue(
            collect.parse_nav("AAAAAA", t.replace("美元", "人民币"))["verified"]
        )
        for raw in [
            t.replace("AAAAAA", "BBBBBB"),
            t.replace("2025", "2999"),
            t + " 净值日期:2025-02-01",
            t.replace("3.1", "0"),
        ]:
            with self.assertRaises(ValueError):
                collect.parse_nav("AAAAAA", raw)

    def test_dealing_changes_without_repricing(self):
        raw = "产品代码:AAAAAA 净值 3.1 人民币 净值日期：2025-01-02 产品份额净值: 3.1"
        row = collect.parse_nav("AAAAAA", raw + " 申购状态 开放 赎回状态 开放")
        row.update(fetched="2025-01-03", sha256="original")
        book = {"history": []}
        collect.record_bank(book, row)
        self.assertEqual(row["dealing"], ["开放", "开放"])
        collect.record_bank(book, row)
        blocked = row | dict(fetched="2025-01-04", dealing=["暂停", "开放"])
        collect.record_bank(book, blocked)
        self.assertEqual(len(book["history"]), 1)
        self.assertEqual(len(book["dealingHistory"]), 2)
        collect.record_bank(book, row | dict(asof="2025-01-01"))
        self.assertTrue(book["error"])
        self.assertEqual(book["dealingHistory"][-1]["dealing"], ["暂停", "开放"])
        for extra in (" 赎回费 0.00%", " 申购状态 开放 申购状态 暂停"):
            self.assertEqual(
                collect.parse_nav("AAAAAA", raw + extra)["dealing"], [None, None]
            )

    def test_wilder(self):
        for x, want in [(range(20), 100), ([2] * 20, 50), (range(20, 0, -1), 0)]:
            self.assertEqual(model.wilder(x)[-1], want)
            self.assertEqual(model.wilder(x)[:14], [None] * 14)

    def test_point_in_time(self):
        rows = series()
        prev, forecast = model.predict(rows[:-1])
        changed = rows[:-1] + [(rows[-1][0], 100000)]
        acts, _ = model.predict(changed)
        self.assertEqual(prev, acts[:-1])
        self.assertEqual(forecast["p"], acts[-1]["p"])
        self.assertEqual(model.score([dict(y=1, p=0.6, b=0.5)])["edge"], 0.09)

    def test_week_end(self):
        rows = [[1736121600, 1.0]]
        self.assertEqual(model.closed(rows, dt.date(2025, 1, 10)), [])
        self.assertEqual(len(model.closed(rows, dt.date(2025, 1, 11))), 1)
        with self.assertRaises(ValueError):
            model.closed(rows * 2)
        with self.assertRaises(ValueError):
            model.closed([[1736121600, -1]])

    def test_storage(self):
        with (
            tempfile.TemporaryDirectory() as dest,
            patch.object(storage, "HOME", Path(dest)),
            patch.object(storage, "box", return_value=Fernet(Fernet.generate_key())),
        ):
            storage.save("test", {"v": "secret-test-value"})
            raw = (Path(dest) / "test.enc").read_bytes()
            self.assertNotIn(b"secret-test-value", raw)
            self.assertEqual(storage.read("test")["v"], "secret-test-value")
            with self.assertRaises(InvalidToken):
                Fernet(Fernet.generate_key()).decrypt(raw)
            self.assertEqual((Path(dest) / "test.enc").stat().st_mode & 0o777, 0o600)
            model.ingest({"AMEX:VT": [[1736121600, 5]]})
            with self.assertRaises(ValueError):
                model.ingest({"AMEX:VT": [[1736121600, 6]]})

    def test_network_is_read_only(self):
        from email.message import Message
        from unittest.mock import Mock

        h = server.Handler.__new__(server.Handler)
        h.headers = Message()
        h.headers["Host"] = "192.0.2.10:8787"
        h.headers["X-Forwarded-For"] = "127.0.0.1"
        h.connection = Mock()
        h.connection.getsockname.return_value = ("192.0.2.10", 8787)
        h.client_address = ("192.0.2.25", 52001)
        h.auth = Mock(
            side_effect=AssertionError("LAN must never read local credentials")
        )
        h.send = Mock()
        h.path = "/api/health"
        h.do_GET()
        h.send.assert_called_with({"ok": True})
        h.path = "/api/private"
        h.do_GET()
        h.send.assert_called_with({}, 403)
        h.path = "/api/profile"
        h.do_POST()
        h.send.assert_called_with({}, 403)
        h.client_address = ("127.0.0.1", 54000)
        self.assertFalse(h.loopback())
        h.headers.replace_header("Host", "127.0.0.1:8787")
        self.assertFalse(h.allowed())
        h.client_address = ("192.0.2.25", 52001)
        h.connection.getsockname.return_value = ("127.0.0.1", 8787)
        self.assertFalse(h.loopback())
        h.headers["Host"] = "127.0.0.1:8787"
        self.assertFalse(h.allowed())

    def test_study_rotation_and_source_boundaries(self):
        with (
            tempfile.TemporaryDirectory() as dest,
            patch.object(storage, "HOME", Path(dest)),
        ):
            book = routine.studies()
            self.assertEqual(
                list(book),
                [
                    "world",
                    "khoo",
                    "gpfg",
                    "outlook",
                    "profit",
                    "review",
                    "governance",
                    "constraints",
                ],
            )
            self.assertIn("DEC-CONSTRAINT-001", book["constraints"])
            self.assertIn("ADR-FX-001", book["constraints"])
            self.assertNotIn("<!--", str(book))
            first = dt.date(2026, 12, 21)
            cards = [
                routine.study_question(first + i * model.WEEK, book) for i in range(9)
            ]
            self.assertEqual(len({item["code"] for item in cards}), 8)
            self.assertEqual(cards[0]["code"], cards[-1]["code"])
            self.assertEqual(
                cards[0], routine.study_question(first + dt.timedelta(days=6), book)
            )
            self.assertNotEqual(cards[0]["week"], cards[-1]["week"])
            self.assertIsNone(routine.study_question(first, {}))
            self.assertIsNone(
                routine.study_question(
                    first, {"review": book["review"].replace("K01", "K02")}
                )
            )
            storage.save(
                "publish-policy",
                {"files": {"reference/README.md": "unapproved"}},
                False,
            )
            self.assertEqual(routine.studies(), {})

    def test_isolation(self):
        with (
            tempfile.TemporaryDirectory() as dest,
            patch.object(storage, "HOME", Path(dest)),
            patch.object(server, "HOME", Path(dest)),
            patch.object(storage, "box", return_value=Fernet(Fernet.generate_key())),
        ):
            base = Path(dest)
            (base / "access").write_text("Z" * 40)
            storage.save("notes", [["PRIVATE_NOTE", "test"]])
            storage.save("review-register", {"title": "LOCAL_REVIEW_ONLY"})
            storage.save(
                "issuer-policy", {"body": "LOCAL_POLICY_ONLY", "extra": "RAW_ISSUER"}
            )
            storage.save(
                "knowledge-20261227",
                {"body": "PRIVATE_HISTORY", "prices": "RAW_QUOTES"},
            )
            storage.save("imports/demo", {"text": "NEVER_RETURN_DOCUMENT"})
            srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            with patch.object(server, "PORT", srv.server_port):
                host = "http://127.0.0.1:" + str(srv.server_port) + "/api/"
                headers = {
                    "Authorization": "Bearer " + "Z" * 40,
                    "Content-Type": "application/json",
                }
                storage.save("ledger-review", {"body": "AUDIT_PRIVATE_ONLY"})
                public = urlopen(host + "research").read()
                self.assertNotIn(b"AUDIT_PRIVATE_ONLY", public)
                self.assertNotIn(b"PRIVATE_NOTE", public)
                self.assertNotIn(b"LOCAL_REVIEW_ONLY", public)
                self.assertNotIn(b"NEVER_RETURN_DOCUMENT", public)
                self.assertNotIn(b"PRIVATE_HISTORY", public)
                self.assertNotIn(b"LOCAL_POLICY_ONLY", public)
                self.assertNotIn(b"issuerPolicy", public)
                for page in (
                    "replay",
                    "exposure",
                    "portfolios",
                    "lab",
                    "library",
                    "market",
                    "weekly",
                ):
                    self.assertIn(
                        b"/app.js", urlopen(host.removesuffix("api/") + page).read()
                    )
                for h in [
                    {},
                    headers | {"Host": "evil.test"},
                    headers | {"Origin": "https://wrong.example"},
                ]:
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(Request(host + "private", headers=h))
                    denied.exception.close()
                for endpoint, body in [
                    ("profile", profile()),
                    (
                        "journal",
                        dict(
                            action="test",
                            why="reason",
                            kill="exit",
                            review=storage.today(),
                        ),
                    ),
                ]:
                    self.assertEqual(
                        urlopen(
                            Request(
                                host + endpoint,
                                data=json.dumps(body).encode(),
                                headers=headers,
                            )
                        ).status,
                        200,
                    )
                p = json.load(urlopen(Request(host + "private", headers=headers)))
                self.assertEqual(len(p["journal"]), 1)
                self.assertEqual(p["decision"]["limit"], 0)
                self.assertEqual(p["decision"]["gap"], 20)
                self.assertEqual(len(p["history"]), 1)
                self.assertEqual(p["review"]["title"], "LOCAL_REVIEW_ONLY")
                self.assertEqual(p["retrospective"], "PRIVATE_HISTORY")
                self.assertEqual(p["issuerPolicy"], "LOCAL_POLICY_ONLY")
                self.assertNotIn("RAW_ISSUER", json.dumps(p))
                self.assertNotIn("RAW_QUOTES", json.dumps(p))
                self.assertEqual(p["receipts"], 1)
                self.assertNotIn("NEVER_RETURN_DOCUMENT", json.dumps(p))


class CommitteeTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.object(
                storage, "HOME", Path(self.enterContext(tempfile.TemporaryDirectory()))
            )
        )
        self.enterContext(
            patch.object(storage, "box", return_value=Fernet(Fernet.generate_key()))
        )
        self.day = dt.date.today()
        self.p = profile()
        self.q = dict(
            verified=True,
            independent=True,
            netSurplus=True,
            boundedFees=True,
            instrument="510300",
            quoteSource="Example / share A",
            fundingDate=str(self.day),
            eligible=True,
            currency="CNY",
            venue="onshore",
            valuationFX=7,
            optionFree=True,
            assetType="index",
            pockets=[
                dict(
                    venue=v,
                    currency=k,
                    settled=40 if i == 0 else 0,
                    reserve=17 if i == 0 else 0,
                    pending=0,
                    authorized=i == 0,
                )
                for i, (v, k) in enumerate(
                    [
                        ("onshore", "CNY"),
                        ("offshore", "USD"),
                        ("onshore", "USD"),
                        ("offshore", "CNY"),
                    ]
                )
            ],
            surplus=30,
            peak=0,
            auto=0,
            autoExposure=0,
            autoCost=0,
            overlap=10,
            fixed=0,
            rate=0,
            lot=1,
        )
        self.r = dict(
            action="review",
            proposal="First proposal",
            verdict="veto",
            challenge="PRIVATE_OBJECTION",
            cost="opportunity cost",
            reopen="evidence",
        )

    def limit(self, p=None, **changes):
        return float(committee.screen(p or self.p, self.q | changes, self.day)["limit"])

    def test_rounding_and_constraints(self):
        self.assertEqual(self.limit(), 20)
        self.assertEqual(self.limit(lot=3), 18)
        self.assertEqual(self.limit(overlap=50), 8)
        self.assertEqual(self.limit(peak=35), 0)
        self.assertEqual(
            self.limit(
                peak=35,
                pockets=[
                    dict(self.q["pockets"][0], reserve=35),
                    *self.q["pockets"][1:],
                ],
            ),
            5,
        )
        self.assertEqual(self.limit(peak=45), 0)
        self.assertEqual(self.limit(surplus=2, rate=0.001, lot=0.01), 1.99)
        self.assertEqual(
            self.limit(
                auto=5,
                autoExposure=3,
                autoCost=1,
                overlap=10,
                pockets=[dict(self.q["pockets"][0], pending=6), *self.q["pockets"][1:]],
            ),
            9,
        )
        self.assertEqual(self.limit(auto=5, autoExposure=4.01), 0)
        self.assertEqual(self.limit(self.p | dict(cap=6), overlap=0), 20)
        self.assertEqual(self.limit(self.p | dict(cap=6), overlap=0, fixed=0.01), 0)
        self.assertEqual(self.limit(self.p | dict(debt=85), overlap=0), 0)
        self.assertEqual(self.limit(self.p | dict(debt=84), overlap=0), 4)
        self.assertEqual(model.budget(self.p | dict(debt=110))["limit"], 0)
        self.assertEqual(self.limit(self.p | dict(target=50)), 0)

    def test_offshore_native_limit_and_cash_reconciliation(self):
        pockets = [dict(x) for x in self.q["pockets"]]
        pockets[0].update(settled=19)
        pockets[1].update(settled=3, reserve=1, authorized=True)
        args = dict(
            pockets=pockets, venue="offshore", instrument="TEST", currency="USD"
        )
        self.assertEqual(self.limit(**args), 2)
        self.assertEqual(self.limit(**args, fixed=0.01), 1)
        self.assertEqual(self.limit(**args, valuationFX=8), 0)
        pockets[0].update(reserve=20)
        self.assertEqual(self.limit(**args), 0)
        pockets[0].update(reserve=17)
        pockets[1].update(authorized=False)
        self.assertEqual(self.limit(**args), 0)
        self.assertEqual(self.limit(instrument="OCC:XYZ270115C00100000"), 0)
        self.assertEqual(self.limit(quoteSource="保护性期权"), 0)
        self.assertEqual(self.limit(optionFree=False), 0)
        self.assertEqual(self.limit(assetType="unknown"), 0)

    def test_gaps_deny_and_form_rejects(self):
        for key in self.q:
            broken = self.q.copy()
            del broken[key]
            self.assertFalse(committee.screen(self.p, broken, self.day)["limit"])
            with self.assertRaises(ValueError):
                committee.numbers(broken)
        for k in ["verified", "netSurplus", "boundedFees", "independent"]:
            self.assertEqual(self.limit(**{k: False}), 0)
            self.assertEqual(self.limit(**{k: 1}), 0)
        for v in [0.001, 0, -1, math.nan, math.inf, "", True]:
            self.assertEqual(self.limit(lot=v), 0)
        self.assertFalse(committee.screen(None, self.q, self.day)["limit"])
        self.assertEqual(self.limit(autoExposure=1), 0)
        self.assertEqual(self.limit(auto=1, surplus=40), 0)
        old = self.p | dict(date=str(self.day - dt.timedelta(days=1)))
        self.assertEqual(self.limit(old), 0)
        self.assertEqual(model.budget(old)["limit"], 0)

    def ticket(self):
        return committee.brief(
            self.day, committee.context(self.day), storage.read("committee", [])
        )

    def test_method_observations_use_only_prior_week_and_reviewed_steps(self):
        start = self.day
        missing = {"current": False}

        def week(index, history, ready=False):
            return committee.improvement(
                start + index * model.WEEK, {"current": ready}, history
            )

        first = dict(missing, anchor=committee.anchor_week(start))
        self.assertEqual(week(0, [first])["step"], "baseline")
        self.assertEqual(week(1, [first])["step"], "checklist")
        self.assertEqual(
            week(1, [first, first | {"current": True}])["step"], "baseline"
        )
        self.assertEqual(week(2, [first])["step"], "baseline")
        second = dict(
            missing,
            anchor=committee.anchor_week(start + model.WEEK),
            method=week(1, [first]),
            methodReview={"step": "checklist", "verdict": "accept"},
        )
        self.assertEqual(week(2, [second])["step"], "trace")
        improved = week(2, [second], True)
        self.assertEqual(
            (improved["step"], improved["evaluated"]), ("baseline", "checklist")
        )
        self.assertIsNone(week(3, [second])["evaluated"])
        self.assertIsNone(
            week(2, [second | {"method": {"version": "old", "step": "checklist"}}])[
                "evaluated"
            ]
        )
        for verdict in ("veto", None):
            unconfirmed = second | {
                "methodReview": {"step": "checklist", "verdict": verdict}
            }
            self.assertEqual(week(2, [unconfirmed])["step"], "manual")
            self.assertIsNone(week(2, [unconfirmed])["evaluated"])

    def test_review_trials_require_separate_evidence_and_never_grant_authority(self):
        decisions = []
        for i, step in enumerate(("baseline", "checklist", "trace", "manual")):
            now = committee.clock() + i * model.WEEK
            with patch.object(committee, "clock", return_value=now):
                b = committee.brief(
                    now.date(), committee.context(now.date()), decisions
                )
                self.assertEqual(b["method"]["step"], step)
                self.assertFalse(b["eligible"])
                data = dict(
                    ticket=b["ticket"],
                    reviewer="Astra",
                    rounds=[self.r | dict(action="hold", verdict="accept")],
                )
                if step in ("checklist", "trace"):
                    with self.assertRaises(ValueError):
                        committee.record(data)
                data["methodReview"] = dict(
                    step=step,
                    change="PRIVATE_METHOD",
                    challenge="test",
                    verdict="accept",
                )
                self.assertEqual(committee.record(data), "hold")
                decisions = storage.read("committee")
                self.assertEqual(decisions[-1]["method"], b["method"])
                self.assertNotIn(
                    "PRIVATE_METHOD",
                    json.dumps(
                        committee.brief(
                            now.date(), committee.context(now.date()), decisions
                        )
                    ),
                )
        self.assertNotIn("PRIVATE_METHOD", json.dumps(server.public()))

    def test_cosmetic_changes_do_not_resolve_a_veto(self):
        for text in [
            "First proposal！",
            " FIRST   Proposal  ",
            "Ｆｉｒｓｔ proposal。",
        ]:
            with self.assertRaises(ValueError):
                committee.validate_rounds(
                    [self.r, self.r | dict(proposal=text, verdict="accept")], True
                )

    def test_project_and_market_vocabulary_stay_distinct(self):
        root = storage.ROOT
        for name in ("README.md", "docs/递归自我改进.md", "web/app.js"):
            text = (root / name).read_text()
            self.assertIn("Recursive Self-Improvement", text)
            self.assertIn("递归自我改进", text)
        text = (root / "docs/模型验证.md").read_text()
        self.assertIn("相对强弱指标", text)
        self.assertIn("Wilder RSI(14)", text)
        self.assertNotIn("RSI 能改善下一周", (root / "web/app.js").read_text())

    def test_reject_stale_ticket_and_unreviewed_record(self):
        data = dict(
            ticket=self.ticket()["ticket"],
            reviewer="Astra",
            rounds=[self.r | dict(verdict="accept")],
        )
        with self.assertRaises(ValueError):
            committee.record(data)
        for other in [
            self.r,
            self.r | dict(proposal=" ", verdict="accept"),
            self.r | dict(challenge=""),
        ]:
            with self.assertRaises(ValueError):
                committee.validate_rounds([self.r, other], True)
        self.assertEqual(committee.validate_rounds([self.r], True), "unresolved")
        data["rounds"] = [
            self.r,
            self.r | dict(proposal="Revised", action="hold", verdict="accept"),
        ]
        self.assertEqual(committee.record(data), "hold")
        with self.assertRaises(ValueError):
            committee.record(data)
        committee.recheck()
        self.assertTrue(committee.panel()["same"])
        self.assertNotIn("PRIVATE_OBJECTION", json.dumps(self.ticket()))
        self.assertNotIn("PRIVATE_OBJECTION", json.dumps(server.public()))
        self.assertNotIn(
            b"PRIVATE_OBJECTION", (storage.HOME / "committee.enc").read_bytes()
        )
        storage.save("ledger", dict(transactions=1))
        self.assertFalse(committee.panel()["same"])
        with self.assertRaises(ValueError):
            committee.record(data)

    def test_backfill_and_pending_terms(self):
        old = self.p | dict(date="2000-01-01")
        storage.save(
            "snapshots", [dict(time="a", data=self.p), dict(time="b", data=old)]
        )
        state = committee.context(self.day)
        self.assertTrue(state["current"])
        order = dict(self.q, basis=state["basis"])
        committee.set_terms(order)
        b = self.ticket()
        self.assertTrue(b["eligible"])
        self.assertNotIn("Example", json.dumps(b))
        self.assertNotIn("pockets", json.dumps(b))
        with self.assertRaises(ValueError):
            committee.record(
                dict(
                    ticket=b["ticket"],
                    reviewer="Astra",
                    rounds=[self.r | dict(proposal="换为其他标的", verdict="accept")],
                )
            )
        self.assertEqual(
            committee.record(
                dict(
                    ticket=b["ticket"],
                    reviewer="Astra",
                    rounds=[
                        self.r | dict(proposal=b["reviewProposal"], verdict="accept")
                    ],
                )
            ),
            "review",
        )
        archive = storage.read("committee")[0]["inputs"]
        self.assertEqual(archive, {"profile": self.p, "order": self.q})
        self.assertNotIn("inputs", committee.panel()["cases"][0])
        storage.save("snapshots", [dict(time="c", data=self.p)])
        with self.assertRaises(ValueError):
            committee.set_terms(order)
        self.assertFalse(self.ticket()["eligible"])
        self.assertFalse(committee.panel()["same"])

    def test_future_windows_and_idempotence(self):
        start = dt.datetime(2024, 1, 1, 14, tzinfo=dt.timezone.utc)
        case = dict(
            ticket="a",
            proxy="AMEX:SPY",
            anchor="2024-01-01",
            horizons=[1, 4, 13],
            result="hold",
            current=False,
        )

        def market(rows):
            return {
                case["proxy"]: [
                    [int((start + dt.timedelta(weeks=i)).timestamp()), v]
                    for i, v in rows
                ]
            }

        out = {}
        future = start + dt.timedelta(weeks=15)
        committee.settle([case], out, market([(1, 200)]), future)
        self.assertEqual(out, {})
        quotes = market([(-1, 1), (0, 100), (1, 110), (3, 103), (13, 95)])
        committee.settle([case], out, quotes, start + dt.timedelta(days=10))
        self.assertFalse(out["a"])
        committee.settle([case], out, quotes, future)
        self.assertEqual(set(out["a"]), {"1", "13"})
        self.assertEqual(out["a"]["1"]["change"], 10)
        committee.settle([case], out, market([(0, 100), (1, 300)]), future)
        self.assertEqual(out["a"]["1"]["change"], 10)
        other = dict(case, anchor="2024-01-08", ticket="b")
        f = committee.feedback([case, case, other], out)
        self.assertEqual(f["missing"], 2)
        self.assertEqual(f["holds"]["13"], dict(total=1, ahead=0, behind=1))
        self.assertEqual(f["holds"]["4"]["total"], 0)


class EvolutionIntegrationTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(storage, "HOME", Path(root)))
        self.enterContext(
            patch.object(storage, "box", return_value=Fernet(Fernet.generate_key()))
        )
        self.saturday = dt.datetime.fromisoformat("2026-12-19T06:00:00+08:00")
        monday = dt.datetime.fromisoformat("2026-12-14T12:00:00+00:00")
        self.rows = {
            symbol: [
                [
                    int((monday + dt.timedelta(weeks=i - 399)).timestamp()),
                    100 + i * 0.08 + 14 * math.sin(i / (6 + j) + j),
                ]
                for i in range(505)
            ]
            for j, symbol in enumerate(("AMEX:VT", "NASDAQ:IEF", "AMEX:GLD"))
        }

    def prices(self, week=0):
        return {s: rows[: 400 + week] for s, rows in self.rows.items()}

    def tick(self, week=0, days=0):
        storage.save("markets", self.prices(week), False)
        return evolution.market(self.saturday + dt.timedelta(weeks=week, days=days))

    def assert_frozen(self, before, after):
        keys = "status active trial done need live replay history".split()
        for key in keys:
            self.assertEqual(before[key], after[key], key)

    def test_replay_freezes_and_live_settles_once(self):
        first = self.tick()
        self.assertEqual(first["status"], "ready")
        self.assertEqual((first["need"], first["live"]), (26, 0))
        self.assertGreater(first["replay"], 0)
        self.assertTrue(first["history"])
        self.assertEqual(first["promotions"], 0)
        self.assertEqual(first["meta"]["active"], synthesis.judge_id(synthesis.ORIGIN))
        self.assertEqual(first["active"]["id"], synthesis.version("research", "stable"))
        self.assertIn("并列", first["advice"])
        self.assertTrue(all(e["kind"] == "replay" for e in first["history"]))
        self.assertTrue({"id", "formula"} <= first["active"].keys())
        required = {"id", "formula", "operator", "explored"}
        self.assertTrue(required <= first["trial"].keys())
        self.assert_frozen(first, self.tick())
        self.assert_frozen(first, self.tick(days=1))
        second = self.tick(1)
        self.assertEqual(second["live"], 1)
        self.assertEqual(second["replay"], first["replay"])
        self.assert_frozen(second, self.tick(1))

    def test_no_early_or_backdated_registration(self):
        storage.save("markets", self.prices(), False)
        early = evolution.market(self.saturday - dt.timedelta(seconds=1))
        self.assertEqual(early["status"], "waiting")
        late = self.tick(days=2)
        self.assertEqual(late["status"], "waiting")
        sunday = self.tick(1, days=1)
        self.assertEqual((sunday["status"], sunday["live"]), ("ready", 0))
        self.assertEqual(self.tick(2)["live"], 1)

    def test_full_prospective_cycle_from_synthetic_closes_only(self):
        # New process state on every tick. No injected nominees, scores or verdicts.
        report = self.tick()
        for i in range(1, 105):
            previous = report
            report = self.tick(i)
            self.assertEqual(report["status"], "ready")
            self.assertEqual((report["live"], report["done"]), (i, i % 26))
            self.assertEqual(report["meta"]["done"], (i // 26) % 4)
            if i % 26:
                self.assertEqual(report["active"], previous["active"])
                self.assertEqual(report["trial"], previous["trial"])
            else:
                event = report["history"][-1]
                self.assertEqual(event["kind"], "live")
                self.assertEqual(event["parent"], previous["active"]["id"])
                if event["event"] == "promote":
                    self.assertEqual(report["active"]["id"], previous["trial"]["id"])
                elif event["event"] == "reject":
                    self.assertEqual(report["active"], previous["active"])
            active = evolution._read("research")
            self.assertEqual(active["trial"]["parent"], active["active"])
            self.assertEqual(active["trial"]["jury"], report["meta"]["active"])
        self.assertGreater(report["promotions"], 0)
        votes = [r for r in report["meta"]["contests"] if r["kind"] == "live"]
        self.assertEqual(len(votes), 1)
        audit = evolution.audit(self.saturday + 104 * model.WEEK)
        self.assertTrue(audit["verified"])
        self.assertEqual((audit["issues"], audit["settled"]), (105, 104))

    def test_revision_and_missing_week_cannot_change_frozen_state(self):
        first = self.tick()
        revised = self.prices()
        stamp, price = revised["NASDAQ:IEF"][-8]
        revised["NASDAQ:IEF"][-8] = [stamp, price + 0.01]
        missing = self.prices()
        del missing["AMEX:GLD"][-9]
        for name, rows in (("revision", revised), ("missing", missing)):
            with self.subTest(case=name):
                storage.save("markets", rows, False)
                blocked = evolution.market(self.saturday)
                self.assertEqual(blocked["status"], "blocked")
                self.assertTrue(blocked["reason"])
                self.assert_frozen(first, self.tick())
        self.assertEqual(self.tick(1)["live"], 1)

    def test_missed_registration_resets_round_once(self):
        self.tick()
        self.tick(1)
        gap = self.tick(3)
        self.assertEqual(gap["done"], 0)
        events = [e for e in gap["history"] if e["event"] == "gap"]
        self.assertEqual([e["kind"] for e in events], ["live"])
        self.assert_frozen(gap, self.tick(3))
        self.assertEqual(self.tick(4)["done"], 1)
        self.assertTrue(evolution.audit(self.saturday + 4 * model.WEEK)["verified"])

    def test_audit_rebuilds_even_if_outer_checksum_is_recomputed(self):
        self.tick()
        self.tick(1)
        stamp = self.saturday + model.WEEK
        with patch.object(storage, "atomic") as write:
            self.assertTrue(evolution.audit(stamp)["verified"])
            write.assert_not_called()
        state = evolution._read("research")
        state["history"][0]["delta"] = -100
        evolution._save(state)
        with self.assertRaises(ValueError):
            evolution.audit(stamp)

    def test_household_cannot_score_case_earlier_than_issue(self):
        monday = self.saturday - dt.timedelta(days=5)
        early = monday.replace(hour=1)
        row = dict(
            created=early.isoformat(),
            day=str(early.date()),
            current=True,
            anchor=committee.anchor_week(early.date()),
        )
        prediction = dict(issued=monday.isoformat(), week=str(monday.date()))
        with self.assertRaises(ValueError):
            evolution._family_data(
                [row], monday.date() + model.WEEK, monday + model.WEEK, prediction
            )
        with self.assertRaises(ValueError):
            evolution._family_data([row], monday.date(), monday - model.WEEK, None)

    def test_public_neither_initializes_nor_settles_on_get(self):
        storage.save("markets", self.prices(), False)
        with patch.object(storage, "atomic") as write:
            evolution.public(self.saturday)
            write.assert_not_called()
        first = self.tick()
        storage.save("markets", self.prices(1), False)
        with patch.object(storage, "atomic") as write:
            view = evolution.public(self.saturday + dt.timedelta(weeks=1))
            write.assert_not_called()
        self.assertEqual(view["live"], first["live"])
        self.assertEqual(self.tick(1)["live"], 1)


class SynthesisTest(unittest.TestCase):
    def test_only_numeric_expressions_with_both_branches_valid(self):
        for item in [
            "limit",
            "cash",
            "eval",
            1,
            {},
            ["exec", "core", "fast"],
            ["mix", True, "fast", "slow"],
            ["if", "spread", float("nan"), "fast", "slow"],
            ["if", "spread", 10, "fast", "cash"],
        ]:
            with self.assertRaises(ValueError):
                synthesis.size(item)
        tree = "fast"
        for i in range(5):
            tree = ["mix", 1, "slow", tree]
        with self.assertRaises(ValueError):
            synthesis.size(tree)
        x = synthesis.frame([0, 0, 1] * 7, True)
        self.assertLessEqual(synthesis.estimate(["mix", 2, "slow", "fast"], x), 1)

    def test_synthesis_does_not_observe_future(self):
        data = [[0.01 + 0.007 * math.sin(j / 3)] for j in range(234)]
        dates = [
            [str(dt.date(2019, 1, 7) + i * model.WEEK), []]
            for i in range(len(data) + 1)
        ]
        one = evolution._replay(dates, data)
        two = evolution._replay(dates, data[:182] + [[0.4]] * 52)
        self.assertEqual(one["history"][0], two["history"][0])
        self.assertEqual(one["history"][1]["trial"], two["history"][1]["trial"])
        self.assertEqual(
            one["history"][1]["rows"][0]["outputs"],
            two["history"][1]["rows"][0]["outputs"],
        )
        self.assertTrue(all(e["trial"]["explored"] > 1 for e in one["history"]))
        self.assertEqual(one["jury"]["rounds"], [])
        self.assertEqual(one["live"], 0)
        self.assertEqual(sum(synthesis.allocation(one["credits"]).values()), 48)
        self.assertNotEqual(
            synthesis.allocation({"组合": 0.4}), synthesis.allocation({})
        )

    def test_promotion_consumed_and_regression_rolls_back(self):
        state = evolution.initial("research")
        training = evolution._samples([[i % 7 * 0.02] for i in range(170)])

        def run(round_no):
            evolution.train(state, training)
            trial = state["trial"]
            # Controlled nominee, with actual frozen outputs and matched targets.
            op = trial["operator"]
            challenger = "fast" if not round_no else "last"
            trial["nominees"][op] = challenger
            trial["id"] = synthesis.version("research", challenger)
            for i in range(26):
                target = str(dt.date(2024, 1, 1) + (26 * round_no + i) * model.WEEK)
                x = synthesis.frame([0.05] * 52)
                x.update(stable=0.03, fast=0.10, last=0.01)
                if round_no:
                    x["scale"] = 0.01
                evolution.issue(state, [x], target, None)
                if round_no:
                    self.assertEqual(state["pending"]["outputs"]["parent"], [0.10])
                evolution.settle(
                    state, target, [0.10 if not round_no else 0.03], "replay"
                )
                if i < 25:
                    self.assertEqual(len(state["history"]), round_no)

        run(0)
        self.assertEqual(state["active"], "fast")
        self.assertEqual(evolution.retention(state), [])
        run(1)
        self.assertEqual(state["active"], "stable")
        self.assertEqual(
            [e["event"] for e in state["history"]], ["promote", "rollback"]
        )
        self.assertEqual(evolution.summary(state, "waiting")["replayRollbacks"], 1)
        after = evolution.retention(state)
        self.assertEqual(len(after), 1)
        self.assertIsNone(after[0]["previous"])  # zero denominator
        self.assertIsNone(after[0]["baseline"])
        win, test = state["history"]
        for row in test["rows"]:
            row["loss"].update(
                parent=[0.3], fallback=[0.4], base=[0.2], candidate=[0.01]
            )
        after = evolution.retention(state)[0]
        self.assertEqual((after["previous"], after["baseline"]), (25, -50))
        for target, key, value in [
            (test, "kind", "live"),
            (win, "kind", "live"),
            (test, "event", "gap"),
            (test, "parent", "other"),
            (test["trial"], "fallback", "last"),
            (test["rows"][1], "week", win["week"]),
            (test["rows"][1], "issued", "unexpected"),
            (test, "rows", test["rows"][:-1]),
        ]:
            with self.subTest(key=key), patch.dict(target, {key: value}):
                self.assertEqual(evolution.retention(state), [])

    def test_automatic_jury_evolution_and_rollback(self):
        jury = synthesis.new_jury()
        alternative = [0, 20, 0, 0, 0, 0]

        def check(first):
            jury["shadow"] = alternative if first else [0, 0, 20, 0, 0, 0]
            m = {"a": [0, 1, 0, 0, 0, 0], "b": [1, 0, 1, 0, 0, 0]}
            ballot = {
                role: synthesis.choose(jury[role], m)
                for role in ("active", "shadow", "fallback")
            }
            ballot["base"] = "a"
            trial = dict(metrics=m, ballot=ballot)
            self.assertEqual(ballot["active"], "a" if first else "b")
            for i in range(4):
                synthesis.grade_jury(
                    jury, trial, {"a": 1, "b": 0.8 if first else 1.2}, str(i), "live"
                )
                if i < 3:
                    self.assertEqual(len(jury["history"]), int(not first))

        check(True)
        self.assertEqual(jury["active"], alternative)
        check(False)
        self.assertEqual(jury["active"], synthesis.ORIGIN)
        self.assertEqual([h["event"] for h in jury["history"]], ["promote", "rollback"])
        self.assertEqual(sum(synthesis.invent(jury)), 20)

    def test_tie_one_sided_and_stress_fail(self):
        def row(v, s):
            return dict(
                stress=s,
                loss=dict(parent=[0.2], base=[0.2], candidate=[v], fallback=[0.2]),
            )

        for rows in [
            [row(0.2, i % 2) for i in range(26)],
            [row(0.1, True)] * 26,
            [row(0.3, True)] * 5 + [row(0.01, False)] * 21,
        ]:
            self.assertTrue(synthesis.judge(rows, True)["reasons"])
        with self.assertRaises(ValueError):
            synthesis.judge(rows[:-1], True)

    def test_average_gain_cannot_hide_missing_all_alerts_or_reward_jury(self):
        rows = []
        for i in range(26):
            missing = i < 4
            parent = 0.25 if missing else 0.48**2
            failure = 0.51**2 if missing else 0.40**2
            unsafe = 0.90**2 if missing else 0.20**2
            rows.append(
                dict(
                    stress=missing,
                    loss={
                        "parent": [parent],
                        "candidate": [failure],
                        "base": [parent],
                        "fallback": [unsafe],
                        "纠错": [unsafe],
                    },
                )
            )
        verdict = synthesis.judge(rows, True)
        self.assertGreater(verdict["delta"], 2)
        self.assertIn("漏报次数增加", verdict["reasons"])
        self.assertIsNone(verdict["restore"])
        self.assertAlmostEqual(verdict["applied"]["纠错"], verdict["scores"]["parent"])
        self.assertEqual(verdict["feedback"]["纠错"], 0)

    def test_frozen_candidate_cannot_change_before_settlement(self):
        s = evolution.initial("family")
        vals = [[i % 2] for i in range(14)]
        evolution.train(s, evolution._samples(vals, True))
        evolution.issue(s, evolution._features(vals, True), "2026-12-07", None)
        s["trial"]["operator"] = "other"
        with self.assertRaises(ValueError):
            evolution.settle(s, "2026-12-07", [1], "replay")
        self.assertEqual(s["replay"], 0)

    def test_household_separate_live_only_and_no_backfill(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(storage, "HOME", Path(root)))
        self.enterContext(
            patch.object(storage, "box", return_value=Fernet(Fernet.generate_key()))
        )
        monday = dt.datetime.fromisoformat("2025-01-06T08:15:00+08:00")

        def case(i):
            stamp = monday + i * model.WEEK + dt.timedelta(days=5)
            return dict(
                day=str(stamp.date()),
                created=stamp.isoformat(),
                anchor=committee.anchor_week(stamp.date()),
                current=bool(i % 2),
                proposal="PRIVATE_TEST",
            )

        cases = [case(i) for i in range(12)]
        tick = lambda i: evolution.household(monday + i * model.WEEK, cases)
        first = tick(12)
        self.assertEqual(first["status"], "ready")
        self.assertEqual(first["replay"], 0)
        self.assertEqual(tick(12), first)
        for i in range(12, 38):
            cases.append(case(i))
            if i == 37:
                result = evolution.household(
                    monday + 38 * model.WEEK + dt.timedelta(days=5), cases
                )
                self.assertEqual(tick(38)["live"], 26)
            else:
                result = tick(i + 1)
        self.assertEqual(result["live"], 26)
        self.assertEqual(result["history"][0]["kind"], "live")
        self.assertIn(result["history"][0]["event"], ("promote", "reject"))
        self.assertNotIn("PRIVATE_TEST", json.dumps(result))
        self.assertNotIn("F-", json.dumps(server.public()))
        self.assertTrue((storage.HOME / "evolution-family.enc").exists())
        self.assertFalse((storage.HOME / "evolution-family.json").exists())
        self.assertEqual(tick(39)["status"], "waiting")
        cases.append(case(39))
        with self.assertRaises(ValueError):
            tick(38)
        self.assertEqual(tick(40)["status"], "waiting")
        cases[0]["current"] = not cases[0]["current"]
        with self.assertRaises(ValueError):
            tick(41)


class LedgerAuditTest(unittest.TestCase):
    def posting(self, name, quantity, unit="USD", price=None, ccy="USD"):
        from beancount.core.amount import Amount
        from decimal import Decimal

        other = Amount(Decimal(str(price)), ccy) if price is not None else None
        return ledger.data.Posting(
            "Assets:Invest:US:Example:" + name,
            Amount(Decimal(str(quantity)), unit),
            None,
            other,
            None,
            None,
        )

    def event(
        self,
        i,
        *postings,
        account="one",
        kind="broker_trade",
        description="",
        ident=None,
    ):
        meta = dict(
            filename="example.bean",
            lineno=i,
            source_kind=kind,
            source_account=account,
            import_id=ident or str(i),
        )
        return ledger.data.Transaction(
            meta,
            dt.date(2024, 1, i),
            "*",
            None,
            description,
            frozenset(),
            frozenset(),
            list(postings),
        )

    def trade(self, i, num, price, symbol="US_STOCK_SAMPLE", gap=0, fee=0, **kw):
        return self.event(
            i,
            self.posting("Positions", num, symbol, price),
            self.posting("Fees", fee),
            self.posting("Cash", -price * num - fee + gap),
            **kw,
        )

    def income(self, i, text, amount, **kw):
        return self.event(
            i,
            self.posting("Cash", amount),
            self.posting("Returns", -amount),
            kind="broker_adjustment",
            description=text,
            **kw,
        )

    def test_round_trip_cash_distribution_and_tax_refund(self):
        entries = [
            self.trade(1, 3, 12, fee=1),
            self.trade(2, -3, 11, fee=1),
            self.income(3, "SAMPLE DIVIDENDS", 7),
            self.income(4, "SAMPLE WITHHOLDING TAX", -2),
            self.income(5, "#SAMPLE Tax Reversal", 2),
        ]
        a = ledger.attribution(entries, [])
        row = a["closed"][0]
        self.assertEqual(
            (row["price"], row["tax"], row["fee"], row["value"]),
            ("-5.00", "0.00", "2.00", "2.00"),
        )
        self.assertEqual(a["summary"][0]["withoutBest"], None)

    def test_broken_inventory_or_price_never_earns_return(self):
        buy = self.trade(1, 1, 12)
        for bad in [
            self.trade(2, -1, 20, account="two"),
            self.trade(2, -1, 20, ident="1"),
            self.trade(2, -1, 20, gap=2),
            self.trade(2, -1, 20, kind="broker_asset_flow"),
            self.trade(2, -2, 20),
            self.event(
                2,
                self.posting("Positions", -1, "US_STOCK_SAMPLE", 20, "HKD"),
                self.posting("Cash", 20),
            ),
        ]:
            a = ledger.attribution([buy, bad], [])
            self.assertFalse(a["closed"])
            self.assertTrue(a["excluded"])

    def test_conflicting_cash_and_ticker_substrings(self):
        trades = [self.trade(1, 1, 12), self.trade(2, -1, 13)]
        for e in [
            self.income(3, "SAMPLES DIVIDENDS", 4),
            self.income(3, "SAMPLE TAX", 2, account="different"),
            self.income(3, "SAMPLE TAX", 1, ident="1"),
        ]:
            result = ledger.attribution(trades + [e], [])
            self.assertFalse(result["closed"])
            self.assertEqual(len(result["missing"]), 1)

    def test_identical_rows_never_auto_deleted(self):
        a = ledger.attribution(
            [
                self.trade(1, 1, 12),
                self.trade(1, 1, 12, ident="other"),
                self.trade(2, -2, 13),
            ],
            [],
        )
        self.assertFalse(a["closed"])
        self.assertEqual(a["flagged"][0]["trades"], 3)

    def test_booked_cash_and_stated_amount_are_separate(self):
        buy = self.trade(1, 1, 12, gap=0.04)
        a = ledger.attribution([buy, self.trade(2, -1, 10)], [])
        self.assertEqual(a["summary"][0]["net"], "-2.00")
        self.assertIsNone(a["summary"][0]["strict"])
        p = self.event(
            1,
            self.posting("Positions", 1, "CN_FUND_SAMPLE", 120, "CNY"),
            self.posting("Fees", 2, "CNY"),
            self.posting("External", -12, "CNY"),
            kind="fund_transaction",
        )
        audit = ledger.attribution([p], [])
        self.assertFalse(audit["closed"])
        self.assertEqual(audit["bank"][0]["gap"], "110")

    def test_marks_and_cash_must_respect_cutoff(self):
        tx = [self.trade(2, 1, 12)]
        r = dict(
            symbol="US_STOCK_SAMPLE",
            currency="USD",
            priceDate="2024-01-04",
            price="14",
            units="1",
        )
        self.assertEqual(ledger.attribution(tx, [r])["marked"][0]["value"], "2.00")
        for bad in [
            dict(r, units="2"),
            dict(r, priceDate="2024-01-01"),
            dict(r, currency="HKD"),
        ]:
            self.assertFalse(ledger.attribution(tx, [bad])["marked"])
        self.assertFalse(
            ledger.attribution(tx + [self.income(6, "SAMPLE DIVIDENDS", 4)], [r])[
                "marked"
            ]
        )

    def test_decision_cohorts(self):
        rows = [
            dict(
                anchor="2024-01-01",
                result="hold",
                ticket="a",
                current=True,
                limit=0,
                instrument="x",
            )
        ]
        rows += [
            dict(rows[0], ticket="b", limit="1"),
            dict(rows[0], anchor="2024-01-08", ticket="c"),
            dict(rows[0], anchor="2024-01-15", current=False, ticket="d"),
            dict(rows[0], anchor="2024-01-22", result="unresolved", ticket="e"),
        ]
        self.assertEqual(
            committee.feedback(rows, {})["reasons"],
            dict(noEvidence=1, blocked=1, optional=1, unresolved=1),
        )


class FundingConstraintsTest(unittest.TestCase):
    """Synthetic balances only, no broker, ledger, quote or system clock."""

    day = dt.date(2026, 12, 28)

    def order(self, **updates):
        data = dict(
            instrument="SAMPLE",
            assetType="equity",
            optionFree=True,
            currency="USD",
            venue="offshore",
            fundingDate=self.day.isoformat(),
            eligible=True,
            pockets=[
                dict(
                    currency="USD",
                    venue="offshore",
                    settled=101.11,
                    reserve=30.02,
                    pending=1.03,
                    authorized=True,
                ),
                dict(
                    currency="CNY",
                    venue="onshore",
                    settled=5000,
                    reserve=400,
                    pending=25,
                    authorized=True,
                ),
            ],
        )
        data.update(updates)
        return data

    def check_funding(self, order, expected="0"):
        from decimal import Decimal

        amount, reason = committee.funding(order, self.day)
        self.assertIsInstance(amount, Decimal)
        self.assertEqual(amount, Decimal(expected))
        self.assertIsInstance(reason, str)
        if amount == 0:
            self.assertTrue(reason.strip())

    def test_funding_local_balances_only(self):
        self.check_funding(self.order(), "70.06")
        cny = self.order(
            currency="CNY", venue="onshore", assetType="index", instrument="510300"
        )
        cny["pockets"].reverse()
        self.check_funding(cny, "4575")
        usd = self.order()
        usd["pockets"][1].update(settled=999999, authorized=False)
        self.check_funding(usd, "70.06")

    def test_funding_rejects_options_even_if_mislabeled(self):
        for changes in [
            dict(assetType="option"),
            dict(assetType="unknown"),
            dict(optionFree=False),
            dict(instrument="OPTION"),
            dict(instrument="protective put option"),
            dict(instrument="保护性期权"),
            dict(instrument="SAMPLE@期权"),
            dict(instrument="ＯＰＴＩＯＮ"),
            dict(instrument="XYZ270115C00100000"),
            dict(instrument="XYZ   270115P00100000", assetType="index"),
            dict(instrument="OCC:XYZ270115P00100000"),
        ]:
            with self.subTest(changes=changes):
                self.check_funding(self.order(**changes))

    def test_funding_no_implicit_conversion_or_transfer(self):
        for ccy, site in [("USD", "onshore"), ("CNY", "offshore"), ("HKD", "offshore")]:
            with self.subTest(currency=ccy, venue=site):
                order = self.order(currency=ccy, venue=site)
                order["pockets"][0].update(currency=ccy, venue=site)
                self.check_funding(order)
        for changes in [
            dict(currency="CNY"),
            dict(venue="onshore"),
            dict(authorized=False),
            dict(settled=31.05),
            dict(settled=30),
            dict(pending=101.11),
        ]:
            with self.subTest(changes=changes):
                order = self.order()
                order["pockets"][0].update(changes)
                self.check_funding(order)
        self.check_funding(self.order(pockets=self.order()["pockets"][1:]))

    def test_funding_fails_closed_with_incomplete_or_stale_evidence(self):
        for key in self.order():
            with self.subTest(missing=key):
                order = self.order()
                del order[key]
                self.check_funding(order)
        for changes in [
            dict(eligible=False),
            dict(eligible=1),
            dict(optionFree="true"),
            dict(optionFree=1),
            dict(instrument="   "),
            dict(instrument=123),
            dict(pockets=[]),
            dict(pockets={}),
            dict(fundingDate="2026-12-27"),
            dict(fundingDate="2026-12-29"),
        ]:
            with self.subTest(changes=changes):
                self.check_funding(self.order(**changes))

    def test_funding_rejects_duplicate_or_invalid_amounts(self):
        duplicate = self.order()
        duplicate["pockets"].append(dict(duplicate["pockets"][0], settled=1000))
        self.check_funding(duplicate)
        for key in ("settled", "reserve", "pending"):
            for value in (-1, True, "30", None, float("inf"), float("nan")):
                with self.subTest(key=key, value=value):
                    order = self.order()
                    order["pockets"][0][key] = value
                    self.check_funding(order)
        for auth in (1, "true"):
            with self.subTest(authorized=auth):
                order = self.order()
                order["pockets"][0]["authorized"] = auth
                self.check_funding(order)


class PortfolioCases(unittest.TestCase):
    tape = [
        ["2026-11-01", 7, 5, 100, 20],
        ["2026-11-02", 7, 4, 99, 19],
        ["2026-11-03", 7, 5, 101, 12],
    ]

    def test_six_paths_same_budget_delayed_replacement(self):
        runs = portfolios.report(self.tape)
        self.assertEqual(set(runs), set(portfolios.SCENARIOS))
        r = runs["base"]
        a, b, c, d, e, f = r["paths"]
        self.assertEqual("".join(x["code"] for x in r["paths"]), "ABCDEF")
        self.assertEqual([len(x["trades"]) for x in r["paths"]], [2, 1, 0, 2, 2, 1])
        self.assertEqual(c["diff"], 0)
        self.assertEqual(c["cashUSD"], 4500)
        self.assertEqual(c["directDeltaUSD"], -160)
        self.assertEqual(e["trades"][1][0], self.tape[1][0])
        self.assertIsNone(e["insideUSD"])
        one = portfolios.simulate(self.tape[:1])["paths"][4]
        self.assertEqual(one["pendingUSD"], 399.6)
        self.assertEqual(one["cashUSD"], 4500)
        self.assertEqual(one["directUSD"], 0)
        self.assertEqual(one["nav"], r["initial"] - 2.8)
        self.assertTrue(
            all(x["cashCNY"] >= 40000 and x["cashUSD"] >= 2500 for x in r["paths"])
        )

    def test_blocked_funding_is_not_opportunity(self):
        payments = portfolios.simulate(self.tape, "payment")
        self.assertGreater(payments["consolidated"], 0)
        self.assertEqual(payments["shortUSD"], 1000)
        self.assertTrue(
            all(not x["trades"] and x["diff"] is None for x in payments["paths"])
        )
        frozen = portfolios.simulate(self.tape, "locked")["paths"]
        self.assertIsNone(frozen[-1]["diff"])
        self.assertEqual(frozen[3]["nav"], frozen[1]["nav"])
        self.assertEqual(frozen[4]["nav"], frozen[2]["nav"])
        self.assertTrue(all(x["cashUSD"] == 4500 for x in frozen))
        restricted = portfolios.simulate(self.tape, "restricted")["paths"]
        self.assertIsNone(restricted[4]["diff"])
        self.assertTrue(restricted[5]["eligible"])

    def test_valuation_does_not_create_cash(self):
        c = portfolios.simulate(self.tape)["paths"][2]
        for mode in ["stronger", "weaker"]:
            d = portfolios.simulate(self.tape, mode)["paths"][2]
            self.assertAlmostEqual(d["nav"] - c["nav"], d["fxEffect"])
            self.assertEqual((d["cashUSD"], d["cashCNY"]), (c["cashUSD"], c["cashCNY"]))
        for config in [
            dict(usdAuthorized=1),
            dict(option=True),
            dict(usd=-1),
            dict(lookThrough=105),
            dict(feeBps=float("nan")),
        ]:
            with self.assertRaises(ValueError):
                portfolios.simulate(self.tape, config=portfolios.EXAMPLE | config)
        with self.assertRaises(ValueError):
            portfolios.simulate(self.tape[::-1])

    def test_forward_issues_once_then_freezes_revisions(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(storage, "HOME", Path(root)),
            patch.object(storage, "now") as when,
            patch.object(portfolios, "weekly") as data,
        ):
            data.return_value = [["2026-12-21", 7, 10, 10, 10]]
            when.return_value = "2026-12-28T00:40:00+08:00"
            self.assertEqual(portfolios.update(), 0)
            self.assertEqual(portfolios.public()["forward"]["first"], "2026-12-28")
            when.return_value = "2027-01-09T09:00:00+08:00"
            data.return_value.append(["2027-01-04", 7, 1, 1, 1])
            self.assertEqual(portfolios.update(), 0)
            self.assertEqual(portfolios.public()["forward"]["gap"], "2026-12-28")
            data.return_value.insert(1, ["2026-12-28", 7, 5, 10, 15])
            self.assertEqual(portfolios.update(), 2)
            before = storage.read("paper-forward", {}, False)
            self.assertEqual(portfolios.update(), 2)
            self.assertEqual(storage.read("paper-forward", {}, False), before)
            data.return_value[1][2] = 9
            with self.assertRaises(ValueError):
                portfolios.update()
            self.assertEqual(storage.read("paper-forward", {}, False), before)
            self.assertTrue(portfolios.public()["forward"]["invalid"])

    def test_forbidden_review_and_currency_caps(self):
        base = dict(
            action="review", challenge="x", verdict="accept", cost="x", reopen="x"
        )
        for proposal in [
            "保护性期权",
            "OCC:XYZ270115C00100000",
            "covered call",
            "买入 JEPI",
            "jepq",
            "QYLD",
            "期 權",
            "长期认沽",
        ]:
            with self.assertRaises(ValueError):
                committee.validate_rounds([dict(base, proposal=proposal)], True)


class ShadowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.clock = dt.datetime(2026, 12, 29, 9, tzinfo=model.SHANGHAI)
        self.first = dt.date(2027, 1, 4)
        self.tape = [["2026-12-21", 7, 4, 500, 100]]
        for change in (
            patch.object(storage, "HOME", self.home),
            patch.object(
                portfolios,
                "weekly",
                side_effect=lambda day: [
                    r for r in self.tape if r[0] <= str(model._expected(day))
                ],
            ),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.file = self.home / (shadow.NAME + ".json")

    def block(self, sign=1, offset=0):
        return [
            [
                str(self.first + (i + offset) * model.WEEK),
                7,
                4 + sign * 0.1 * i,
                500 + sign * 10 * i,
                100 - sign * i,
            ]
            for i in range(27)
        ]

    def settle(self):
        self.clock = dt.datetime.combine(
            dt.date.fromisoformat(self.tape[-1][0]) + dt.timedelta(days=5),
            dt.time(6),
            model.SHANGHAI,
        )
        return shadow.update(self.clock)

    def test_frozen_before_open_and_repeated_reads(self):
        self.assertEqual(shadow.update(self.clock), 0)
        before = self.file.read_bytes()
        self.assertEqual(shadow.update(self.clock), 0)
        self.assertEqual(shadow.public(self.clock)["first"], str(self.first))
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(len(shadow.public(self.clock)["tracks"]), 6)
        self.assertEqual(
            set(self.home.iterdir()), {self.file, self.home / "shadow.lock"}
        )
        self.tape.extend(self.block()[:26])
        self.assertEqual(self.settle(), 0)
        self.assertEqual(shadow.public(self.clock)["done"], 25)
        self.tape.extend(self.block()[26:])
        self.assertEqual(
            shadow.update(self.clock + model.WEEK - dt.timedelta(seconds=1)), 0
        )
        self.assertEqual(self.settle(), 1)
        self.assertTrue(shadow.audit(self.clock)["verified"])
        self.assertEqual(shadow.read()["pending"]["active"], shadow.SEED)
        self.assertEqual(shadow.read()["pending"]["first"], "2027-07-12")

    def test_automatic_rollback_and_no_future_leakage(self):
        shadow.update(self.clock)
        self.tape.extend(self.block())
        self.settle()
        original = shadow.read()
        self.assertNotEqual(original["pending"]["trial"], shadow.SEED)
        self.tape.extend(self.block(-1, 27)[:5])
        self.settle()
        partial = shadow.public(self.clock)
        # Only F has not crossed the 50 bp relative drawdown stop yet.
        self.assertEqual(
            [t["code"] for t in partial["tracks"] if t["effective"]], ["F"]
        )
        self.assertEqual(
            shadow.read()["pending"]["ticket"], original["pending"]["ticket"]
        )
        self.tape.extend(self.block(-1, 27)[5:])
        self.assertEqual(self.settle(), 2)
        journal = shadow.read()
        self.assertEqual(original["archive"][0], journal["archive"][0])
        self.assertEqual(journal["pending"]["active"], shadow.ZERO)
        for record in journal["history"][-1]["followup"].values():
            self.assertEqual(record["event"], "promote")
            self.assertLess(record["avoidedBP"], 0)
        self.assertEqual(len(journal["history"][-1]["followup"]), 5)
        self.assertEqual(
            {r["event"] for r in journal["history"][-1]["reviews"].values()},
            {"rollback"},
        )
        self.assertTrue(shadow.audit(self.clock)["verified"])
        self.tape.extend(self.block(1, 54))
        self.settle()
        # A rebound makes the opportunity cost of the previous rollback visible.
        later = shadow.read()["history"][-1]["followup"]
        self.assertLess(later["B"]["avoidedBP"], 0)
        self.assertEqual(later["B"]["event"], "rollback")

    def test_veto_keeps_good_parent_and_no_promotion_by_tie(self):
        trial = shadow.decide(self.block(), shadow.SEED, shadow.SEED)
        self.assertEqual(trial["selected"], shadow.SEED)
        self.assertTrue(
            all(row["event"] == "reject" for row in trial["reviews"].values())
        )
        self.assertTrue(
            all(
                "未胜当前版本" in row["performance"]
                for row in trial["reviews"].values()
            )
        )

    def test_synchronous_drawdowns_and_no_revival(self):
        def loss(a, b):
            return shadow.adverse({"points": a}, {"points": b})

        self.assertEqual(loss([0, 0, -1.4, 0], [-1, 0, 0, 0]), 140)
        self.assertEqual(loss([-0.6, 0, 0], [0, 0, -3]), 60)
        self.assertEqual(loss([-1, -1.4], [-1, -1.4]), 0)
        self.assertEqual(loss([0, -0.5], [0, 0]), 50)

    def test_sale_required_before_settlement_grace(self):
        tape = self.block()[:1]
        for case in ("base", "restricted", "locked", "payment"):
            e = portfolios.simulate(tape, case, sizes=shadow.SEED)["paths"][4]
            self.assertEqual(shadow.incomplete(e, tape), case != "base")

    def test_invalid_parent_is_not_an_eligible_comparator(self):
        block = self.block()
        block[1][2] = 3.5
        result = shadow.decide(block, shadow.SEED, dict.fromkeys(shadow.CODES, 25))
        b = result["reviews"]["B"]
        self.assertTrue(b["priorVeto"])
        self.assertGreater(b["priorEdgeBP"], b["edgeBP"])
        self.assertFalse(b["performance"] or b["risk"])
        self.assertEqual(b["event"], "rollback")
        scores, missing = shadow.follow_previous(
            result, self.block(offset=27), result["selected"]
        )
        self.assertEqual((scores["B"]["other"], scores["B*"]["other"]), (100, 25))
        self.assertEqual(scores["B*"]["event"], "defer")
        self.assertEqual(
            missing["A*"] if "A*" in missing else missing["A"], "成交不完整"
        )
        scores, missing = shadow.follow_previous(
            result, self.block(offset=28), shadow.ZERO
        )
        self.assertFalse(scores)
        self.assertEqual(set(missing.values()), {"下一轮不连续"})
        self.assertIn("B*", missing)

    def test_risk_veto_can_overrule_profit(self):
        tape = self.block()
        tape[5][2] = 1.5
        result = shadow.decide(tape, shadow.ZERO, shadow.SEED)["reviews"]["B"]
        self.assertEqual(result["performance"], [])
        self.assertTrue(result["risk"])
        self.assertEqual(result["event"], "reject")
        self.assertEqual(result["selected"], 0)

    def test_failed_parent_vetoes_even_a_winning_challenger(self):
        block = self.block()
        for i, row in enumerate(block):
            row[2] = 4 + 0.005 * i
        verdict = shadow.decide(block, shadow.ZERO | {"B": 25}, shadow.SEED)["reviews"][
            "B"
        ]
        self.assertLess(verdict["priorEdgeBP"], shadow.EDGE_BP)
        self.assertGreater(verdict["edgeBP"], shadow.EDGE_BP)
        self.assertFalse(verdict["risk"] or verdict["performance"])
        self.assertTrue(verdict["priorVeto"])
        self.assertEqual((verdict["event"], verdict["selected"]), ("rollback", 0))

    def test_data_gap_never_spliced(self):
        shadow.update(self.clock)
        block = self.block()
        self.tape += block[:1]
        self.settle()
        self.clock += model.WEEK
        shadow.update(self.clock)
        self.assertEqual(shadow.public(self.clock)["status"], "paused")
        self.tape += block[2:3]
        self.settle()
        view = shadow.public(self.clock)
        self.assertEqual(view["gaps"], [block[1][0]])
        self.assertEqual(view["live"], [])
        self.assertEqual(view["first"], block[3][0])
        self.assertTrue(shadow.audit(self.clock)["verified"])
        self.assertEqual(
            shadow.replay(block[:1] + block[2:] + self.block(1, 27)[:1])["history"], []
        )
        with self.assertRaises(ValueError):
            shadow.decide(
                block[:1] + block[2:] + self.block(1, 27)[:1], shadow.ZERO, shadow.SEED
            )

    def test_revisions_freeze_and_no_mutation(self):
        shadow.update(self.clock)
        self.tape += self.block()[:2]
        self.settle()
        before = self.file.read_bytes()
        self.tape[-1][2] += 1
        with self.assertRaises(ValueError):
            shadow.update(self.clock)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(shadow.public(self.clock)["status"], "blocked")
        self.tape[-1][2] -= 1
        with patch.object(shadow, "EDGE_BP", 99):
            self.assertEqual(shadow.public(self.clock)["status"], "blocked")
        envelope = json.loads(before)
        envelope["state"]["pending"]["trial"]["D"] = 25
        envelope["digest"] = portfolios.digest(envelope["state"])
        self.file.write_text(json.dumps(envelope))
        self.assertEqual(shadow.public(self.clock)["status"], "blocked")

    def test_legacy_book_and_scope_preserved(self):
        for case in portfolios.SCENARIOS:
            old = portfolios.simulate(self.block(), case)
            new = portfolios.simulate(self.block(), case, sizes=shadow.SEED)
            for a, b in zip(old["paths"], new["paths"]):
                self.assertEqual((a["nav"], a["trades"]), (b["nav"], b["trades"]))
        for invalid in ({"C": 25}, {"A": 101}, {"F": True}, {"D": -25}, {"E": 25.0}):
            with self.assertRaises(ValueError):
                portfolios.simulate(self.block(), sizes=shadow.SEED | invalid)
        with self.assertRaises(ValueError):
            portfolios.simulate(
                self.block(), config=portfolios.EXAMPLE, sizes=shadow.SEED
            )
        self.assertNotIn("C", shadow.propose([], shadow.ZERO))
        self.assertEqual(
            shadow.replay(self.block() + self.block(1, 27))["history"][0],
            shadow.replay(self.block() + self.block(-1, 27))["history"][0],
        )

    def test_no_credit_for_unfilled_dollar_leg(self):
        sizes = dict.fromkeys(shadow.CODES, 25)
        block = self.block()
        trial = shadow.decide(block, shadow.ZERO, sizes)
        for code in "ADF":
            self.assertEqual(trial["selected"][code], 0)
            self.assertIn("模拟成交不完整", trial["reviews"][code]["performance"])
        self.assertEqual(trial["selected"]["B"], 25)
        late = shadow.decide(
            self.block(offset=27), trial["selected"], shadow.SEED, trial
        )
        self.assertTrue(set("ADF").isdisjoint(late["followup"]))

    def test_recheck_results_even_when_checksum_is_rebuilt(self):
        shadow.update(self.clock)
        self.tape.extend(self.block())
        self.settle()
        snapshot = shadow.read()
        for group in (snapshot["archive"][0]["result"], snapshot["history"][0]):
            group["reviews"]["B"]["edgeBP"] += 1
        storage.save(
            shadow.NAME,
            {"state": snapshot, "digest": portfolios.digest(snapshot)},
            False,
        )
        self.assertEqual(evolution.public(self.clock)["shadow"]["status"], "blocked")
        with self.assertRaises(ValueError):
            shadow.update(self.clock)

    def test_duplicate_counterfactuals_do_not_add_votes_or_rewrite_history(self):
        rows = self.block()
        first = shadow.decide(rows, shadow.ZERO, dict.fromkeys(shadow.CODES, 100))
        nxt = self.block(offset=27)
        result = shadow.decide(nxt, first["selected"], shadow.SEED, first)
        audit = shadow.comparisons([result])[0]["followup"]
        self.assertEqual(audit["D"]["duplicateOf"], "A")
        self.assertIsNone(audit["B"]["duplicateOf"])
        self.assertNotIn("duplicateOf", result["followup"]["D"])
        # Same rounded outcome alone is insufficient to call two orders identical.
        result["followup"]["B"]["avoidedBP"] = result["followup"]["A"]["avoidedBP"]
        self.assertIsNone(
            shadow.comparisons([result])[0]["followup"]["B"]["duplicateOf"]
        )

    def test_issue_cutoff_and_weekly_summary(self):
        monday = self.clock + dt.timedelta(days=6)
        self.assertEqual(shadow.issue(monday, [], shadow.ZERO)["first"], "2027-01-11")
        self.assertEqual(
            shadow.issue(monday - dt.timedelta(seconds=1), [], shadow.ZERO)["first"],
            "2027-01-04",
        )
        shadow.update(self.clock)
        self.tape += self.block()[:1]
        self.settle()
        self.clock += model.WEEK
        shadow.update(self.clock)
        self.assertEqual(shadow.agenda(shadow.public(self.clock))["gap"], "2027-01-11")
        self.tape += self.block()[1:2]
        self.settle()
        status = shadow.agenda(evolution.public(self.clock)["shadow"])
        self.assertEqual(
            (status["status"], status["done"], status["rounds"]), ("ready", 1, 0)
        )
        self.assertEqual(status["effective"], shadow.ZERO | {"C": 0})


if __name__ == "__main__":
    unittest.main()
