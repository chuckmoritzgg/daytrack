import time

import pytest
from fastapi.testclient import TestClient

from app import demo, main, poller, store
from app.google import SignInNeeded


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(store, "DB", tmp_path / "t.db")
    monkeypatch.setattr(poller, "start", lambda: None)
    poller.due.clear()
    main.attempts.clear()
    with TestClient(main.app, headers={"X-Daytrack": "1"}) as c:
        yield c


def enter(c, name, how="signup", password="password1", **extra):
    c.cookies.clear()
    return c.post("/api/" + how, json={"name": name, "password": password, **extra}).status_code


def person(ts, pid="a"):
    return {"id": pid, "name": pid.upper(), "lat": 48, "lon": 7.8, "ts": ts, "accuracy": 10, "address": "", "battery": 5}


HOME = {"name": "Home", "address": "Street 1", "lat": 48, "lon": 7.8, "radius": 100}


class FakeGoogle:
    """Stands in for GoogleClient: `shares` maps an account to the people sharing with it."""
    shares = {}

    def __init__(self, state):
        self.state = state

    @classmethod
    def from_oauth_token(cls, token):
        return cls({"account": token, "email": token + "@gmail.com"})

    def fetch(self):
        found = self.shares[self.state["account"]]
        if isinstance(found, Exception):
            raise found
        return found


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(main, "GoogleClient", FakeGoogle)
    monkeypatch.setattr(poller, "GoogleClient", FakeGoogle)
    FakeGoogle.shares = {}
    return FakeGoogle.shares


def me(c):
    return c.get("/api/me").json()


def test_two_users_each_follow_their_own_google_account(client, google):
    now = int(time.time() * 1000)
    google["g1"] = [person(now - 1_200_000, "a"), person(now, "b")]
    google["g2"] = [person(now, "a")]
    assert client.get("/api/me").status_code == 401
    assert enter(client, "bob") == 200
    assert me(client)["google"] is None
    assert client.post("/api/google", json={"oauth_token": "g1"}).status_code == 200
    one = me(client)
    assert one["google"]["email"] == "g1@gmail.com" and [p["name"] for p in one["people"]] == ["A", "B"]
    google["g1"] = [person(now, "a"), person(now, "b")]
    assert client.post("/api/google/read").status_code == 200
    a = one["people"][0]["id"]
    url = f"/api/people/{a}/timeline?start={now - 3_600_000}&end={now + 1}"
    assert [s["type"] for s in client.get(url).json()["segments"]] == ["stay"]
    assert client.post("/api/places", json={**HOME, "person_id": a}).status_code == 200
    place = client.get("/api/places").json()[0]["id"]

    assert enter(client, "eve") == 200
    assert client.post("/api/google", json={"oauth_token": "g2"}).status_code == 200
    mine = me(client)["people"]
    assert [p["name"] for p in mine] == ["A"] and mine[0]["id"] != a
    assert client.get("/api/places").json() == []
    assert client.get(url).status_code == 404
    assert client.post("/api/places", json={**HOME, "person_id": a}).status_code == 404
    assert client.get("/api/address?lat=48&lon=7.8").json() == {"address": ""}
    assert client.put(f"/api/people/{a}", json={"recording": False}).status_code == 404
    assert client.delete(f"/api/people/{a}/history").status_code == 404
    assert client.put(f"/api/places/{place}", json=HOME).status_code == 404
    assert client.delete(f"/api/places/{place}").status_code == 404

    # Deleting one account leaves the other alone.
    assert client.post("/api/account/delete", json={"password": "nope"}).status_code == 400
    assert client.post("/api/account/delete", json={"password": "password1"}).status_code == 200
    assert client.get("/api/me").status_code == 401 and enter(client, "eve", "login") == 401
    assert enter(client, "bob", "login") == 200 and me(client)["people"][0]["last"] == now
    with store.db() as con:
        assert con.execute("SELECT count(*) FROM google").fetchone()[0] == 1


def test_expired_sign_in_is_shown_and_backed_off(client, google):
    now = int(time.time() * 1000)
    google["g"] = [person(now)]
    enter(client, "bob")
    client.post("/api/google", json={"oauth_token": "g"})
    google["g"] = SignInNeeded("Signed out.")
    for _ in range(3):
        client.post("/api/google/read")
    state = me(client)
    assert state["status"]["sign_in"] and state["status"]["error"] == "Signed out." and len(state["people"]) == 1
    assert list(poller.due.values())[0] > time.time() + 30 * 60
    client.delete("/api/google")
    assert me(client)["google"] is None and me(client)["people"][0]["last"] == now


def test_failed_connect_keeps_nothing(client):
    enter(client, "bob")
    r = client.post("/api/google", json={"cookies": "junk"})
    assert r.status_code == 400 and "Google sign-in" in r.json()["detail"]
    assert me(client)["google"] is None


def test_paused_people_and_retention(client, google):
    now = int(time.time() * 1000)
    google["g"] = [person(now - 5 * 86_400_000)]
    enter(client, "bob")
    client.post("/api/google", json={"oauth_token": "g"})
    p = me(client)["people"][0]["id"]
    client.put(f"/api/people/{p}", json={"nickname": "Kid", "recording": False})
    google["g"] = [person(now)]
    client.post("/api/google/read")
    assert me(client)["people"][0]["name"] == "Kid" and me(client)["people"][0]["last"] < now
    client.put("/api/settings", json={"retention_days": 3})
    assert me(client)["people"][0]["last"] is None


def test_signup_rules(client, monkeypatch):
    assert enter(client, "bob") == 200 and enter(client, "BOB") == 400
    assert enter(client, "x", password="short") == 422
    monkeypatch.setattr(main, "SIGNUP_CODE", "abc")
    assert enter(client, "eve", code="no") == 400 and enter(client, "eve", code="abc") == 200
    monkeypatch.setattr(main, "SIGNUP", False)
    assert enter(client, "kim", code="abc") == 403 and enter(client, "bob", "login") == 200


def test_forged_requests_and_guessing_are_refused(client):
    enter(client, "bob")
    assert client.post("/api/logout", headers={"X-Daytrack": ""}).status_code == 403
    assert [enter(client, "bob", "login", "wrong") for _ in range(11)][-1] == 429


def test_password_change_ends_other_sessions(client):
    enter(client, "bob")
    old = client.cookies["session"]
    enter(client, "bob", "login")
    assert client.post("/api/password", json={"current": "password1", "new": "password3"}).status_code == 200
    assert client.get("/api/me").status_code == 200
    client.cookies.clear()
    client.cookies["session"] = old
    assert client.get("/api/me").status_code == 401


def test_demo_fills_a_week(client):
    enter(client, "bob")
    with store.db() as con:
        demo.fill(con, 1)
        demo.fill(con, 1)
    p = me(client)["people"][0]
    segs = client.get(f"/api/people/{p['id']}/timeline?start={p['first']}&end={p['last']}").json()["segments"]
    assert p["name"] == "Mia" and {"School", "Home"} <= {s["place"]["name"] for s in segs if s.get("place")}


def test_reads_more_often_while_someone_moves(client, google):
    now = int(time.time() * 1000)

    def wait():
        client.post("/api/google/read")
        return round((poller.due[1] - time.time()) / 60)

    google["g"] = [person(now - 400_000)]
    enter(client, "bob")
    client.post("/api/google", json={"oauth_token": "g"})
    google["g"] = [{**person(now - 200_000), "lat": 48.01}, person(now, "b")]
    assert wait() == 3
    google["g"] = [{**person(now), "lat": 48.01}, person(now, "b")]
    assert wait() == 5


def test_places_book(client, google):
    now = int(time.time() * 1000)
    google["g"] = [{**person(now), "address": "Street 7"}]
    enter(client, "bob")
    client.post("/api/google", json={"oauth_token": "g"})
    assert client.get("/api/address?lat=48.0005&lon=7.8").json() == {"address": "Street 7"}
    assert client.get("/api/address?lat=48.002&lon=7.8").json() == {"address": ""}
    client.post("/api/places", json=HOME)
    place = client.get("/api/places").json()[0]
    assert place["address"] == "Street 1" and place["person_id"] is None
    changed = {**HOME, "name": "Oma", "address": "Street 2", "lat": 48.1, "radius": 200, "person_id": 1}
    assert client.put(f"/api/places/{place['id']}", json=changed).status_code == 200
    assert client.get("/api/places").json() == [{**changed, "id": place["id"], "user_id": 1}]
    assert client.delete(f"/api/places/{place['id']}").status_code == 200 and client.get("/api/places").json() == []


def test_database_of_the_earlier_version_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(store, "DB", tmp_path / "old.db")
    with store.db() as con:
        con.executescript(store.SCHEMA.replace(
            "radius INTEGER NOT NULL, address TEXT NOT NULL DEFAULT ''", "radius INTEGER NOT NULL"))
        assert len(con.execute("PRAGMA table_info(places)").fetchall()) == 7
        store.add_user(con, "bob", "password1")
        con.execute("INSERT INTO people(user_id,google_id,name) VALUES(1,'a','A')")
        con.execute("INSERT INTO points VALUES(1,5,48.0001,7.8,10,'Street 9')")
        con.execute("INSERT INTO places(user_id,name,lat,lon,radius) VALUES(1,'Home',48,7.8,150)")
    store.init()
    store.init()
    with store.db() as con:
        assert dict(con.execute("SELECT * FROM places").fetchone())["address"] == "Street 9"
        assert con.execute("SELECT count(*) FROM points").fetchone()[0] == 1
