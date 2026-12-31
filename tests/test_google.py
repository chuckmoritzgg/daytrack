"""Runs the client against a local stand-in for Google that behaves like the real endpoints."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from app import google

COOKIES = "# Netscape HTTP Cookie File\n" + "\n".join(
    f"{p}.google.com\tTRUE\t/\tTRUE\t0\t{n}\tv" for p, n in (("", "SID"), ("#HttpOnly_", "HSID"), ("#HttpOnly_", "__Secure-1PSID")))


def person(pid="7", name="Ann"):
    e = [None] * 14
    e[0], e[6] = [pid, None, None, name], [pid, None, name, name]
    e[1] = [None, [None, 7.8, 48.0], int(time.time() * 1000), 12, "Street 1"]
    e[13] = [False, 80]
    return e


class Fake(BaseHTTPRequestHandler):
    log, valid, token, people, seen = [], "v", 0, [], ""

    def log_message(self, *a): pass

    def answer(self, body="", code=200, headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        path = urlsplit(self.path).path.removeprefix("/accounts")
        Fake.log.append(path)
        if path == "/OAuthLogin":
            return self.answer("uber" if self.headers["Authorization"] == "Bearer good" else "", 200)
        if path == "/MergeSession":
            Fake.valid = "minted"
            return self.answer("", 302, [("Set-Cookie", "SID=minted; Path=/"), ("Location", "https://example.com/elsewhere")])
        if "SID=" + Fake.valid not in (self.headers["Cookie"] or ""):
            return self.answer("signed out")
        Fake.token += 1
        self.answer(f'{{"SNlM0e":"x{Fake.token}"}} kEI="k"')

    def do_POST(self):
        path = urlsplit(self.path).path.removeprefix("/accounts")
        Fake.log.append(path)
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if path == "/RotateCookies":
            return self.answer("", 200, [("Set-Cookie", "__Secure-1PSIDTS=new; Path=/")])
        Fake.seen = self.headers["Cookie"]
        ok = "SID=" + Fake.valid in Fake.seen
        people = [p for p in Fake.people if form["at"] == [f"x{Fake.token}"]]
        row = [["wrb.fr", google.RPC_METHOD, json.dumps([people if ok else None]), None]]
        self.answer(")]}'\n\n123\n" + json.dumps(row, separators=(",", ":")) + "\n25\n[[\"e\",4]]\n")


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://localhost:{server.server_port}"
    monkeypatch.setattr(google, "MAPS", base)
    monkeypatch.setattr(google, "ACCOUNTS", base + "/accounts")
    monkeypatch.setenv("NO_PROXY", "localhost")
    Fake.log, Fake.valid, Fake.token, Fake.people = [], "v", 0, [person()]
    yield
    server.shutdown()


def cookie_client():
    c = google.GoogleClient.from_cookies(COOKIES)
    for x in c.http.cookies:          # the stand-in is on localhost and plain http
        x.domain = "localhost.local"
    return c


def test_cookies_read_rotate_and_reuse_the_page():
    c = cookie_client()
    p = c.fetch()[0]
    assert (p["name"], p["lat"], p["lon"], p["battery"], p["address"]) == ("Ann", 48.0, 7.8, 80, "Street 1")
    assert "__Secure-1PSIDTS=new" in Fake.seen
    Fake.log.clear()
    again = google.GoogleClient(json.loads(json.dumps(c.state)))   # as after a restart
    assert len(again.fetch()) == 1 and Fake.log == ["/maps/_/MapsWizUi/data/batchexecute"]


def test_stale_page_token_is_replaced():
    c = cookie_client()
    c.fetch()
    Fake.token = 50
    assert len(c.fetch()) == 1


def test_ended_cookie_session_needs_sign_in():
    c = cookie_client()
    Fake.valid = "other"
    with pytest.raises(google.SignInNeeded):
        c.fetch()


def test_master_token_opens_new_sessions(monkeypatch):
    monkeypatch.setattr(google.gpsoauth, "exchange_token", lambda *a: {"Token": "master", "Email": "t@gmail.com"})
    monkeypatch.setattr(google.gpsoauth, "perform_oauth", lambda *a: {"Auth": "good"})
    c = google.GoogleClient.from_oauth_token("oauth2_4/abc")
    assert len(c.fetch()) == 1 and "/MergeSession" in Fake.log
    Fake.valid, Fake.log = "expired", []
    assert len(c.fetch()) == 1 and "/MergeSession" in Fake.log
    monkeypatch.setattr(google.gpsoauth, "perform_oauth", lambda *a: {"Error": "BadAuthentication"})
    Fake.valid = "expired"
    with pytest.raises(google.SignInNeeded):
        c.fetch()


def test_cookie_formats():
    assert google.parse_cookies(COOKIES).keys() == {"SID", "HSID", "__Secure-1PSID"}
    assert google.parse_cookies("Cookie: SID=a; HSID=b")["SID"] == "a"
    js = [{"name": "SID", "value": "a", "domain": ".google.com"}, {"name": "HSID", "value": "b", "domain": ".google.com"},
          {"name": "SID", "value": "no", "domain": ".youtube.com"}]
    assert google.parse_cookies(json.dumps(js))["SID"] == "a"
    for bad in ("", "hello", "[1", "NID=1"):
        with pytest.raises(google.GoogleError):
            google.parse_cookies(bad)


def test_unknown_answer():
    with pytest.raises(google.GoogleError):
        google.parse_people("<html>")


def test_own_position_when_present():
    data = [[], None, None, None, None, None, None, None, None, [None, [None, [None, 7.8, 48.0], 1700000000000, 9, "Street 1"]]]
    line = lambda d: json.dumps([["wrb.fr", google.RPC_METHOD, json.dumps(d), None]], separators=(",", ":"))
    assert [(p["id"], p["lat"]) for p in google.parse_people(line(data))] == [("me", 48.0)]
    data[9] = [None, "something else"]
    assert google.parse_people(line(data)) == []
