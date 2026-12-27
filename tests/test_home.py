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
import ledger
import model
import routine
import server
import storage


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
            patch.object(routine.committee, "recheck") as recheck,
            patch.object(routine, "save"),
        ):
            clock.today.return_value = dt.date(2026, 12, 27)
            routine.daily()
            news.assert_called_once_with()
            recheck.assert_called_once_with()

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
        self.assertEqual(model.budget(p)["limit"], 20)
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
                public = urlopen(host + "research").read()
                self.assertNotIn(b"PRIVATE_NOTE", public)
                self.assertNotIn(b"LOCAL_REVIEW_ONLY", public)
                self.assertNotIn(b"NEVER_RETURN_DOCUMENT", public)
                for page in ("replay", "exposure", "lab"):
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
                self.assertEqual(p["decision"]["limit"], 20)
                self.assertEqual(len(p["history"]), 1)
                self.assertEqual(p["review"]["title"], "LOCAL_REVIEW_ONLY")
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
            instrument="Example / share A",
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
        self.assertEqual(self.limit(peak=35), 5)
        self.assertEqual(self.limit(peak=45), 0)
        self.assertEqual(self.limit(surplus=2, rate=0.001, lot=0.01), 1.99)
        self.assertEqual(self.limit(auto=5, autoExposure=3, autoCost=1, overlap=10), 9)
        self.assertEqual(self.limit(auto=5, autoExposure=4.01), 0)
        self.assertEqual(self.limit(self.p | dict(cap=6), overlap=0), 20)
        self.assertEqual(self.limit(self.p | dict(cap=6), overlap=0, fixed=0.01), 0)
        self.assertEqual(self.limit(self.p | dict(debt=85), overlap=0), 0)
        self.assertEqual(self.limit(self.p | dict(debt=84), overlap=0), 4)
        self.assertEqual(model.budget(self.p | dict(debt=110))["limit"], 0)
        self.assertEqual(self.limit(self.p | dict(target=50)), 0)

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
        self.assertEqual(
            committee.record(
                dict(
                    ticket=b["ticket"],
                    reviewer="Astra",
                    rounds=[self.r | dict(verdict="accept")],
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


if __name__ == "__main__":
    unittest.main()
