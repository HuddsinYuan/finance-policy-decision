"""Fetch only allowlisted first party endpoints. Never send positions or amounts."""

import calendar
import concurrent.futures
import hashlib
import html
import io
import json
import re
from datetime import date, datetime, timezone
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlsplit, urlencode
import feedparser
from pypdf import PdfReader
from storage import read, save, keychain, now
import ledger

FEEDS = {
    "美联储 · 政策": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "美联储 · 演讲": "https://www.federalreserve.gov/feeds/speeches.xml",
    "欧洲央行": "https://www.ecb.europa.eu/rss/press.html",
    "英国央行": "https://www.bankofengland.co.uk/rss/news",
    "国际清算银行": "https://www.bis.org/doclist/cbspeeches.rss",
    "美国证监会": "https://www.sec.gov/news/pressreleases.rss",
}


class Direct(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, token=None, timeout=30):
    headers = {"User-Agent": "Mozilla/5.0 (compatible; research reader/1.0)"}
    if token:
        if urlsplit(url).netloc != "api.x.com":
            raise ValueError("invalid origin")
        headers["Authorization"] = "Bearer " + token.decode().strip()
    with build_opener(Direct).open(Request(url, headers=headers), timeout=timeout) as f:
        raw = f.read(6_000_001)
        if len(raw) > 6_000_000:
            raise ValueError("oversized")
        return raw


def parse_nav(code, t):
    t = " ".join(t.split())
    if not re.search(r"(?:产品|基金)代码\s*[:：]\s*" + re.escape(code) + r"\b", t):
        raise ValueError("identity")
    price = re.search(r"(?:产品|基金)份额净值\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", t)
    dates = set(
        re.findall(
            r"(?:净值日期\s*[:：]|份额净值资料\s*[（(]\s*截至)\s*(\d{4}-\d{2}-\d{2})", t
        )
    )
    if len(dates) != 1 or not price or float(price[1]) <= 0:
        raise ValueError("fields")
    dt = dates.pop()
    if date.fromisoformat(dt) > date.today():
        raise ValueError("future")
    ccy = set(re.findall(r"单位参考价格\s*[（(]\s*(美元|人民币|港币)", t))
    ccy.update(re.findall(r"净值\s*[\d.]+\s*(美元|人民币|港币)\s*净值日期", t))
    return {
        "asof": dt,
        "price": price[1],
        "labels": sorted(ccy),
        "verified": ccy == {"人民币"},
    }


def bank_one(info):
    code = info["product_code"]
    if not re.fullmatch("[A-Z0-9]{6,12}", code):
        raise ValueError("bad code")
    base = "https://funds.hangseng.com.cn/"
    url = base + (
        "QDII/PDFOut/Default.aspx?Type=overview&id=" + code
        if code.startswith("QF")
        else "PDFOut/default.aspx?Code=" + code + "&SiteType=Public&Type=FR"
    )
    if url != info["source_url"]:
        raise ValueError("source")
    raw = fetch(url, timeout=45)
    if not raw.startswith(b"%PDF"):
        raise ValueError("document format")
    row = parse_nav(
        code, " ".join(p.extract_text() for p in PdfReader(io.BytesIO(raw)).pages)
    )
    row.update(fetched=now(), sha256=hashlib.sha256(raw).hexdigest(), url=url)
    return row


def collect_bank():
    book = read("bank", {})
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        jobs = {pool.submit(bank_one, p): p for p in ledger.products()}
        for future in concurrent.futures.as_completed(jobs):
            info = jobs[future]
            code = info["product_code"]
            b = book.setdefault(code, dict(history=[], name=info["name"]))
            b["checked"] = now()
            try:
                x = future.result()
                if not any(
                    (r["asof"], r["price"], r["labels"])
                    == (x["asof"], x["price"], x["labels"])
                    for r in b["history"]
                ):
                    b["history"].append(x)
                b["history"].sort(key=lambda r: r["asof"])
                b["error"] = (
                    None if x["asof"] == b["history"][-1]["asof"] else "来源日期回退"
                )
            except Exception as e:
                b["error"] = (
                    str(e)
                    if type(e) == ValueError
                    and str(e) in ("identity", "fields", "future", "source")
                    else type(e).__name__
                )
            save("bank", book)
    print(
        "bank",
        len(book),
        "unavailable",
        sum(bool(v.get("error")) for v in book.values()),
        flush=True,
    )


def one_feed(name, url):
    f = feedparser.parse(fetch(url))
    rows = []
    for x in f.entries:
        link = x.get("link", "")
        tm = x.get("published_parsed") or x.get("updated_parsed")
        if (
            not tm
            or urlsplit(link).scheme != "https"
            or urlsplit(link).hostname != urlsplit(url).hostname
        ):
            continue
        dt = (
            datetime.fromtimestamp(calendar.timegm(tm), timezone.utc)
            .astimezone()
            .date()
        )
        if dt > date.today():
            continue
        title = " ".join(
            html.unescape(re.sub("<[^>]+>", " ", x.get("title", ""))).split()
        )[:300]
        if title:
            rows.append(dict(source=name, link=link, title=title, date=str(dt)))
    if not rows:
        raise ValueError("no timestamped items")
    return rows


def x_posts():
    token = keychain("x.v1")
    if not token:
        raise PermissionError("X")
    rows = []
    for name in ["federalreserve", "ecb", "BIS_org"]:
        endpoint = "https://api.x.com/2/users/"
        account = json.loads(fetch(endpoint + "by/username/" + name, token))["data"]
        if account["username"].lower() != name.lower() or not account["id"].isdigit():
            raise ValueError("account")
        query = urlencode(
            {
                "max_results": 5,
                "tweet.fields": "created_at",
                "exclude": "retweets,replies",
            }
        )
        for p in json.loads(
            fetch(endpoint + account["id"] + "/tweets?" + query, token)
        ).get("data", []):
            if p["id"].isdigit():
                rows.append(
                    dict(
                        source="X · @" + name,
                        link="https://x.com/" + name + "/status/" + p["id"],
                        title=p["text"][:220],
                        date=p["created_at"][:10],
                    )
                )
    return rows


def news(social=False):
    old = read("news", {"rows": [], "status": {}}, False)
    rows = {x["link"]: x for x in old["rows"]}
    status = old["status"]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        work = {pool.submit(one_feed, k, u): k for k, u in FEEDS.items()}
        if social:
            work[pool.submit(x_posts)] = "X"
        for job in concurrent.futures.as_completed(work):
            name = work[job]
            try:
                items = job.result()
                rows.update({x["link"]: x for x in items})
                status[name] = {
                    "time": now(),
                    "count": len(items),
                    "error": None if items else "无可用帖文",
                }
            except Exception as e:
                status[name] = {
                    "time": now(),
                    "error": "等待授权"
                    if name == "X" and isinstance(e, PermissionError)
                    else type(e).__name__,
                }
    if not social and "X" not in status:
        status["X"] = {"error": "等待授权"}
    allrows = sorted(rows.values(), key=lambda x: x["date"], reverse=True)[:1800]
    save("news", dict(rows=allrows, status=status, checked=now()), False)
    print(
        "feeds",
        len(allrows),
        [(k, d.get("count", d.get("error"))) for k, d in status.items()],
        flush=True,
    )


if __name__ == "__main__":
    import sys

    if "bank" in sys.argv:
        collect_bank()
    if "news" in sys.argv:
        news("x" in sys.argv)
