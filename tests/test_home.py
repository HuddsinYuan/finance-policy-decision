import datetime as dt
import math
import shutil
import subprocess
import sys
import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ledger
import collect
import model
import storage
import server
import routine
from cryptography.fernet import Fernet, InvalidToken
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from threading import Thread
from http.server import ThreadingHTTPServer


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
            patch.object(routine, "save"),
        ):
            clock.today.return_value = dt.date(2026, 12, 27)
            routine.daily()
            news.assert_called_once_with()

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
                for page in ("replay", "exposure"):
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


if __name__ == "__main__":
    unittest.main()
