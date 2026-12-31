"""Reads the people who share their location with a Google account.

Google has no public API for this. The requests below are the ones Google Maps on the web makes,
as worked out in the Pebble location-sharing plugin
(https://github.com/coredevices/pebble-apps/tree/main/location-sharing).
"""
import json
import re
import secrets
import time
from urllib.parse import quote, urljoin, urlsplit

import gpsoauth
import requests

ACCOUNTS = "https://accounts.google.com"
MAPS = "https://www.google.com"
RPC_ID = "Qt4aBe"
RPC_METHOD = "/MapsLocationSharingService.GetState"
LOGIN_SERVICE = "oauth2:https://www.google.com/accounts/OAuthLogin"
LOGIN_APP = "com.google.android.apps.chromecast.app"
LOGIN_SIG = "24bb24c05e47e0aefa68a58a766179d9b613a600"
PAGE_TOKEN_AGE = 3600
ROTATE_EVERY = 600
MAX_BODY = 8 * 1024 * 1024
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
    "Accept-Language": "en-US,en;q=0.9",
}


class GoogleError(Exception):
    """A failed read. The message is shown to the account owner."""


class SignInNeeded(GoogleError):
    """Google no longer accepts the saved sign-in."""


def parse_cookies(text):
    """Accepts a cookies.txt file, a JSON cookie export, or a `Cookie:` header. Returns {name: value}."""
    text = (text or "").strip()
    found = {}

    def add(name, value, domain):
        domain = (domain or ".google.com").lstrip(".").lower()
        # Only cookies that www.google.com would receive; accounts.google.com has its own set.
        if domain in ("google.com", "www.google.com") and re.fullmatch(r"[\w-]+", name or "") \
                and re.fullmatch(r"[^;\s]+", value or ""):
            found[name] = value

    if text[:1] in "[{":
        try:
            data = json.loads(text)
        except ValueError:
            raise GoogleError("That looks like JSON but could not be read. Export the cookies again.") from None
        if isinstance(data, dict) and isinstance(data.get("cookies"), list):
            data = data["cookies"]
        if isinstance(data, dict):
            data = [{"name": k, "value": v} for k, v in data.items()]
        for item in data:
            if isinstance(item, dict):
                add(str(item.get("name", "")), str(item.get("value", "")), item.get("domain"))
    elif "\t" in text:
        for line in text.splitlines():
            line = line.removeprefix("#HttpOnly_")
            parts = line.split("\t")
            if len(parts) >= 7 and not line.startswith("#"):
                add(parts[5], parts[6].strip(), parts[0])
    else:
        for part in re.sub(r"^cookie:\s*", "", text, flags=re.I).split(";"):
            name, _, value = part.strip().partition("=")
            add(name, value, None)
    if "SID" not in found or not ({"__Secure-1PSID", "HSID"} & found.keys()):
        raise GoogleError("No Google sign-in found in those cookies. Export them for google.com while signed in.")
    return found


def at(value, *path):
    for index in path:
        if not isinstance(value, list) or index >= len(value):
            return None
        value = value[index]
    return value


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def string(value):
    return "" if value is None else str(value).strip()


def parse_people(body):
    data = None
    for line in body.splitlines():
        if not line.strip().startswith('[["wrb.fr"'):
            continue
        try:
            for item in json.loads(line):
                if at(item, 0) == "wrb.fr" and at(item, 1) in (RPC_METHOD, RPC_ID) and isinstance(at(item, 2), str):
                    data = json.loads(item[2])
        except ValueError:
            pass
        if data is not None:
            break
    if not isinstance(data, list) or not data:
        raise GoogleError("Google Maps answered in a format this app does not know. It may need an update.")
    if data[0] is None:
        raise SignInNeeded("Google Maps did not accept the saved sign-in.")
    people = []
    for entry in data[0] if isinstance(data[0], list) else []:
        name = string(at(entry, 6, 2)) or string(at(entry, 0, 3)) or string(at(entry, 6, 3)) or "Shared person"
        people.append({
            "id": string(at(entry, 6, 0)) or string(at(entry, 0, 0)) or name,
            "name": name,
            "lat": number(at(entry, 1, 1, 2)),
            "lon": number(at(entry, 1, 1, 1)),
            "ts": number(at(entry, 1, 2)),
            "accuracy": number(at(entry, 1, 3)),
            "address": string(at(entry, 1, 4)),
            "battery": number(at(entry, 13, 1)),
        })
    # The account's own position, when Google includes it, sits apart from the people sharing.
    own = at(data, 9, 1)
    lat, lon, ts = number(at(own, 1, 2)), number(at(own, 1, 1)), number(at(own, 2))
    if None not in (lat, lon, ts) and abs(lat) <= 90 and abs(lon) <= 180:
        people.append({"id": "me", "name": "Me", "lat": lat, "lon": lon, "ts": ts,
                       "accuracy": number(at(own, 3)), "address": string(at(own, 4)), "battery": None})
    return people


class GoogleClient:
    """`state` is a plain dict the caller saves after every call: it holds the sign-in."""

    def __init__(self, state):
        self.state = state
        self.http = requests.Session()
        self.http.headers.update(HEADERS)
        for c in state.get("jar", []):
            self.http.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"], expires=c["expires"])

    # Sign-in -----------------------------------------------------------------------------------

    @classmethod
    def from_cookies(cls, text):
        client = cls({"mode": "cookies", "email": ""})
        for name, value in parse_cookies(text).items():
            client.http.cookies.set(name, value, domain=".google.com", path="/")
        client.save()
        return client

    @classmethod
    def from_oauth_token(cls, token):
        token = token.strip().strip('"')
        if not token.startswith("oauth2_4/"):
            raise GoogleError("The oauth_token value starts with oauth2_4/. Copy the whole cookie value.")
        android_id = secrets.token_hex(8)
        reply = cls._auth(gpsoauth.exchange_token, "a@gmail.com", token, android_id)
        if not reply.get("Token"):
            raise GoogleError("Google refused that oauth_token. It works once and only for a few minutes, "
                              "so sign in again and copy a new one.")
        return cls({"mode": "token", "master": reply["Token"], "android_id": android_id,
                    "email": reply.get("Email", "")})

    @staticmethod
    def _auth(call, *args):
        try:
            return call(*args)
        except requests.RequestException:
            raise GoogleError("Could not reach Google.") from None

    def save(self):
        self.state["jar"] = [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path, "expires": c.expires}
            for c in self.http.cookies
        ]

    def request(self, method, url, **kw):
        """Follows redirects by hand so that the session only ever goes to Google."""
        for _ in range(10):
            try:
                with self.http.request(method, url, timeout=30, allow_redirects=False, stream=True, **kw) as reply:
                    body = b""
                    for chunk in reply.iter_content(65536):
                        body += chunk
                        if len(body) > MAX_BODY:
                            raise GoogleError("Google sent an unexpectedly large answer.")
            except requests.RequestException:
                raise GoogleError("Could not reach Google.") from None
            reply.body = body.decode("utf-8", "replace")
            reply.final_url = url
            location = reply.headers.get("Location")
            if not (300 <= reply.status_code < 400 and location):
                return reply
            url = urljoin(url, location)
            host = urlsplit(url).hostname or ""
            if host == "consent.google.com":
                raise SignInNeeded("Google wants cookie consent first. Open google.com/maps in the browser you "
                                   "export from, answer the consent question, then export again.")
            if not (url.startswith((ACCOUNTS + "/", MAPS + "/")) or
                    (url.startswith("https://") and (host == "google.com" or host.endswith(".google.com")))):
                return reply
            method, kw = "GET", {k: v for k, v in kw.items() if k == "headers" and method == "GET"}
        raise SignInNeeded("Google kept redirecting instead of opening a session.")

    def mint_session(self):
        """Turns the long-lived master token into a fresh web session."""
        s = self.state
        reply = self._auth(gpsoauth.perform_oauth, s.get("email") or "a@gmail.com", s["master"], s["android_id"],
                           LOGIN_SERVICE, LOGIN_APP, LOGIN_SIG)
        if not reply.get("Auth"):
            raise SignInNeeded("Google no longer accepts the saved sign-in.")
        bearer = {"Authorization": "Bearer " + reply["Auth"]}
        self.http.cookies.clear()
        s.pop("page", None)
        uber = self.request("GET", ACCOUNTS + "/OAuthLogin?source=ChromiumBrowser&issueuberauth=1", headers=bearer)
        if uber.status_code != 200 or not uber.body.strip():
            raise SignInNeeded(f"Google could not start a web session (HTTP {uber.status_code}).")
        self.request("GET", ACCOUNTS + "/MergeSession?service=mail&continue=" + quote("https://www.google.com/", "")
                     + "&uberauth=" + quote(uber.body.strip(), ""))
        if not any(c.name == "SID" for c in self.http.cookies):
            raise SignInNeeded("Google did not open a web session for this account.")
        self.rotate()

    def rotate(self):
        """Google expects the short-lived session cookies to be renewed while a session is in use."""
        self.state["rotated"] = time.time()
        try:
            self.request("POST", ACCOUNTS + "/RotateCookies", data='[000,"-0000000000000000000"]',
                         headers={"Content-Type": "application/json", "Origin": ACCOUNTS})
        except GoogleError:
            pass  # Reading may still work without it.

    # Reading -----------------------------------------------------------------------------------

    def fetch(self):
        try:
            if self.state["mode"] == "token" and not self.state.get("jar"):
                self.mint_session()
                return self._read()
            if time.time() - self.state.get("rotated", 0) > ROTATE_EVERY:
                self.rotate()
            try:
                return self._read()
            except SignInNeeded:
                if self.state["mode"] != "token":
                    raise
                self.mint_session()
                return self._read()
        finally:
            self.save()

    def _read(self):
        page = self.state.get("page")
        if page and 0 <= time.time() - page["at"] < PAGE_TOKEN_AGE:
            try:
                people = self._rpc(page)
            except GoogleError:
                people = []
            # Google can answer old page tokens with an error or with nobody, so check those again.
            if people:
                return people
        page = self.state["page"] = self._page_tokens()
        return self._rpc(page)

    def _query(self):
        return "authuser=" + quote(self.state.get("email") or "0", "")

    def _page_tokens(self):
        self.state.pop("page", None)
        for name, value in (("SOCS", "CAI"), ("CONSENT", "YES+")):
            if not any(c.name == name for c in self.http.cookies):
                self.http.cookies.set(name, value, domain=".google.com", path="/")
        reply = self.request("GET", f"{MAPS}/maps?hl=en&{self._query()}")
        if reply.status_code in (401, 403) or reply.final_url.startswith(ACCOUNTS):
            raise SignInNeeded("Google Maps did not accept the saved sign-in.")
        if reply.status_code != 200:
            raise GoogleError(f"Google Maps did not load (HTTP {reply.status_code}).")
        xsrf = re.search(r"""["']SNlM0e["']\s*:\s*["']([^"']+)["']""", reply.body)
        kei = re.search(r"""kEI\s*=\s*["']([^"']+)["']""", reply.body)
        if not xsrf or not kei:
            raise SignInNeeded("Google Maps opened without being signed in.")
        return {"xsrf": xsrf[1], "kei": kei[1], "at": time.time()}

    def _rpc(self, page):
        inner = json.dumps([1, [page["kei"]] + [None] * 5 + [81] + [None] * 7 + [312733]])
        reply = self.request(
            "POST", f"{MAPS}/maps/_/MapsWizUi/data/batchexecute?rpcids={RPC_ID}&hl=en&rt=c&{self._query()}",
            data={"f.req": json.dumps([[[RPC_METHOD, inner, None, "generic"]]]), "at": page["xsrf"]},
            headers={"X-Same-Domain": "1", "Origin": MAPS, "Referer": MAPS + "/maps/"})
        if reply.status_code in (401, 403):
            raise SignInNeeded("Google Maps did not accept the saved sign-in.")
        if reply.status_code != 200:
            raise GoogleError(f"Google Maps did not answer (HTTP {reply.status_code}).")
        return parse_people(reply.body)
