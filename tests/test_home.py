import datetime as dt
import math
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
                self.assertNotIn(b"PRIVATE_NOTE", urlopen(host + "research").read())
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


if __name__ == "__main__":
    unittest.main()
