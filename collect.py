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

BLUESKY = {
    "Bluesky · 纽约联储": ("newyorkfed.org", "xh3dnes3hzkeq5i5m5issbrm"),
    "Bluesky · 欧洲央行": ("ecb.europa.eu", "vi4avkjbr6ja6eyuhhaj5cx5"),
    "Bluesky · 加拿大央行": ("bankofcanada.ca", "z7q42l6gjjoejly4me7k24uf"),
}
FEEDS = {
    "美联储 · 政策": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "美联储 · 演讲": "https://www.federalreserve.gov/feeds/speeches.xml",
    "欧洲央行": "https://www.ecb.europa.eu/rss/press.html",
    "英国央行": "https://www.bankofengland.co.uk/rss/news",
    "国际清算银行": "https://www.bis.org/doclist/cbspeeches.rss",
    "美国证监会": "https://www.sec.gov/news/pressreleases.rss",
    "纽约联储 · 研究": "https://libertystreeteconomics.newyorkfed.org/feed/",
    "欧洲央行 · 专栏": "https://www.ecb.europa.eu/rss/blog.html",
    "英国央行 · 演讲": "https://www.bankofengland.co.uk/rss/speeches",
    "专栏 · A Wealth of Common Sense": "https://awealthofcommonsense.com/feed/",
    "专栏 · Of Dollars And Data": "https://ofdollarsanddata.com/feed/",
    **{
        k: f"https://bsky.app/profile/did:plc:{did}/rss"
        for k, (_, did) in BLUESKY.items()
    },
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


def dealing_status(t, kind):
    values = set(re.findall(kind + r"状态\s*[:：]?\s*([^\s，。]+)", t))
    allowed = {
        "开放",
        "暂停",
        "关闭",
        "暂停申购",
        "暂停赎回",
        "暂停大额申购",
        "限制大额申购",
    }
    if len(values) != 1 or not values <= allowed:
        return None
    return values.pop()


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
        "dealing": [dealing_status(t, key) for key in ("申购", "赎回")],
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
                record_bank(b, x)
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


def record_bank(b, x):
    # A trading restriction can change without any change in the quoted NAV.
    if b["history"] and x["asof"] < b["history"][-1]["asof"]:
        b["error"] = "来源日期回退"
        return
    dealing = b.setdefault("dealingHistory", [])
    if not dealing or dealing[-1]["dealing"] != x["dealing"]:
        dealing.append({k: x[k] for k in ("dealing", "fetched", "sha256", "asof")})
    if not b["history"] or any(
        b["history"][-1][k] != x[k] for k in ("asof", "price", "labels")
    ):
        b["history"].append(x)
    b["error"] = None


def one_feed(name, url):
    f = feedparser.parse(fetch(url))
    account = BLUESKY[name][0] if name in BLUESKY else None
    if account and f.feed.get("title", "").split()[:1] != ["@" + account]:
        raise ValueError("profile mismatch")
    rows = []
    for x in f.entries:
        link = x.get("link", "")
        tm = x.get("published_parsed") or x.get("updated_parsed")
        if (
            not tm
            or urlsplit(link).scheme != "https"
            or urlsplit(link).netloc != urlsplit(url).netloc
            or (
                account
                and not re.fullmatch(
                    f"https://bsky[.]app/profile/{re.escape(account)}/post/[a-z0-9]+",
                    link,
                )
            )
        ):
            continue
        dt = (
            datetime.fromtimestamp(calendar.timegm(tm), timezone.utc)
            .astimezone()
            .date()
        )
        if dt > date.today():
            continue
        raw = x.get("title") or (x.get("summary", "") if account else "")
        title = " ".join(html.unescape(re.sub("<[^>]+>", " ", raw)).split())[:300]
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
    status = {}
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
