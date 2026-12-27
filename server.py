"""Read-only public research plus opt-in local access to private records."""

import json
import secrets
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import committee
import evolution
import model
import routine
import portfolios
from storage import HOME, ROOT, now, read, save

BIND = "0.0.0.0"
HOST = "127.0.0.1"  # Private shortcut always uses loopback.
PORT = 8787
MUTEX = threading.Lock()
STATIC = {
    "/": ("index.html", "text/html"),
    "/market": ("index.html", "text/html"),
    "/weekly": ("index.html", "text/html"),
    "/replay": ("index.html", "text/html"),
    "/portfolios": ("index.html", "text/html"),
    "/exposure": ("index.html", "text/html"),
    "/lab": ("index.html", "text/html"),
    "/library": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/app.css": ("app.css", "text/css"),
}


def refs():
    cards = []
    for f in sorted((ROOT / "reference").glob("[0-9]*.md")):
        a = f.read_text().strip().split("\n\n")
        cards.append(
            dict(
                name=a[0].strip("# "),
                idea=a[1],
                rule=a[2],
                limit=a[3],
                link=a[4].split("](")[-1].rstrip(")"),
            )
        )
    return cards


def public():
    feed = read("news", {}, False)
    chapters = routine.studies()
    return dict(
        portfolios=portfolios.public(),
        studies=chapters,
        study=routine.study_question(date.today(), chapters),
        market=model.markets(),
        evolution=evolution.public(),
        news=feed.get("rows", [])[:180],
        status=feed.get("status", {}),
        checked=feed.get("checked"),
        editions=read("editions", [], False),
        digest=read("digest", {}, False),
        references=refs(),
        now=now(),
    )


def private():
    hist = read("snapshots", [])
    row = committee.latest(hist)
    profile = row["data"] if row else None
    return dict(
        portfolios=portfolios.private(),
        ledger=read("ledger", {}),
        auditNote=read("ledger-review", {}).get("body"),
        bank=read("bank", {}),
        monthly=read("monthly", {}),
        topics=read("topics", []),
        notes=read("notes", []),
        review=read("review-register"),
        retrospective=read("knowledge-20261227", {}).get("body"),
        issuerPolicy=read("issuer-policy", {}).get("body"),
        receipts=sum(1 for p in (HOME / "imports").glob("*.enc") if p.is_file()),
        journal=read("journal", []),
        profile=profile,
        decision=model.budget(profile),
        council=committee.panel(),
        health=read("health", {}),
        history=[
            dict(
                date=x["data"]["date"],
                action=x["result"]["action"],
                net=x["result"]["net"],
            )
            for x in hist[-30:]
        ],
    )


class Handler(BaseHTTPRequestHandler):
    timeout = 12
    server_version = "HomeFinance"
    sys_version = ""

    def log_message(self, *args):
        pass

    def send(self, val, code=200, kind="application/json"):
        data = (
            val
            if isinstance(val, bytes)
            else json.dumps(val, ensure_ascii=False, allow_nan=False).encode()
        )
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        # Validate against the destination of this connection, not proxy headers.
        local, port = self.connection.getsockname()[:2]
        expected = f"{local}:{port}"
        if self.headers.get_all("Host") != [expected]:
            return False
        origins = self.headers.get_all("Origin")
        return not origins or origins == [f"http://{expected}"]

    def loopback(self):
        return (
            self.client_address[0] == HOST and self.connection.getsockname()[0] == HOST
        )

    def auth(self):
        try:
            tok = (HOME / "access").read_text().strip()
            return len(tok) >= 32 and secrets.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + tok
            )
        except (OSError, TypeError):
            return False

    def do_GET(self):
        if not self.allowed():
            return self.send({}, 403)
        if self.path in STATIC:
            name, kind = STATIC[self.path]
            return self.send((ROOT / "web" / name).read_bytes(), kind=kind)
        if self.path == "/api/health":
            return self.send({"ok": True})
        if self.path == "/api/research":
            return self.send(public())
        if self.path.startswith("/api/week/") and self.path[10:] in read(
            "editions", [], False
        ):
            return self.send(read("archive/" + self.path[10:], {}, False))
        if self.path == "/api/private":
            if not self.loopback():
                return self.send({}, 403)
            if not self.auth():
                return self.send({}, 401)
            try:
                return self.send(private())
            except Exception:
                return self.send({"error": "本机加密资料暂时不可用"}, 503)
        return self.send({}, 404)

    def do_POST(self):
        if not self.allowed() or not self.loopback() or not self.auth():
            return self.send({}, 403)
        if self.headers.get("Content-Type") != "application/json":
            return self.send({}, 415)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size > 10000 or size < 2:
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError()
            with MUTEX:
                if self.path == "/api/simulation":
                    # Authenticated what-if only. No journal, account or policy writes.
                    return self.send(portfolios.private(data))
                if self.path == "/api/profile":
                    result = model.budget(model.validate(data))
                    with committee.lock():
                        hist = read("snapshots", [])
                        hist.append(dict(time=now(), data=data, result=result))
                        save("snapshots", hist)
                elif self.path == "/api/terms":
                    committee.set_terms(data)
                elif self.path == "/api/journal":
                    if set(data) != {"action", "why", "kill", "review"} or any(
                        not isinstance(s, str) or not s.strip() or len(s) > 1000
                        for s in data.values()
                    ):
                        raise ValueError()
                    date.fromisoformat(data["review"])
                    rows = read("journal", [])
                    rows.append(dict(data, created=now(), id=len(rows) + 1))
                    save("journal", rows)
                else:
                    return self.send({}, 404)
            return self.send({"ok": True})
        except (ValueError, TypeError, KeyError, OverflowError) as e:
            return self.send({"error": str(e)[:70] or "请核对输入"}, 400)
        except Exception:
            return self.send({"error": "保存失败，未确认写入"}, 503)


if __name__ == "__main__":
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
