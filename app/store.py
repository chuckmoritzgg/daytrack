import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from math import cos, radians
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

from .track import distance

DEMO = os.environ.get("DEMO", "") in ("1", "true", "yes")
DATA = Path(os.environ.get("DATA_DIR", "/data"))
DB = DATA / ("demo.db" if DEMO else "history.db")
SESSION_DAYS = 90
hasher = PasswordHasher()
NOBODY = hasher.hash(secrets.token_hex(16))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, password TEXT NOT NULL,
  interval_minutes INTEGER NOT NULL DEFAULT 5, retention_days INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS google(
  user_id INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE, state TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS people(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, google_id TEXT NOT NULL,
  name TEXT NOT NULL, nickname TEXT NOT NULL DEFAULT '', recording INTEGER NOT NULL DEFAULT 1, battery INTEGER,
  sharing INTEGER NOT NULL DEFAULT 1, UNIQUE(user_id, google_id));
CREATE TABLE IF NOT EXISTS points(
  person_id INTEGER NOT NULL REFERENCES people ON DELETE CASCADE, ts INTEGER NOT NULL,
  lat REAL NOT NULL, lon REAL NOT NULL, accuracy REAL, address TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(person_id, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS places(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  person_id INTEGER REFERENCES people ON DELETE CASCADE, name TEXT NOT NULL,
  lat REAL NOT NULL, lon REAL NOT NULL, radius INTEGER NOT NULL, address TEXT NOT NULL DEFAULT '');
"""


@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=20, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    DATA.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)  # The database holds the Google sign-in.
    with db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        upgrade(con)
    os.chmod(DB, 0o600)


def upgrade(con):
    """Brings a database from an earlier version up to date."""
    if "address" not in [r["name"] for r in con.execute("PRAGMA table_info(places)")]:
        con.execute("ALTER TABLE places ADD COLUMN address TEXT NOT NULL DEFAULT ''")
        for p in con.execute("SELECT * FROM places").fetchall():
            con.execute("UPDATE places SET address=? WHERE id=?", (address_near(con, p["user_id"], p["lat"], p["lon"]), p["id"]))


def address_near(con, user_id, lat, lon):
    """The address Google gave for the closest recorded point within 100 m, if any."""
    here = {"lat": lat, "lon": lon}
    dlat = 100 / 111_000
    dlon = dlat / max(cos(radians(lat)), 0.01)
    rows = con.execute("""SELECT DISTINCT o.address, o.lat, o.lon FROM points o JOIN people p ON p.id=o.person_id
                          WHERE p.user_id=? AND o.address<>'' AND o.lat BETWEEN ? AND ? AND o.lon BETWEEN ? AND ?""",
                       (user_id, lat - dlat, lat + dlat, lon - dlon, lon + dlon))
    found = min(((distance(here, r), r["address"]) for r in rows), default=(None, ""))
    return found[1] if found[0] is not None and found[0] <= 100 else ""


def google(con, user_id):
    """(sign-in, status) of a user's Google account, or (None, {})."""
    row = con.execute("SELECT * FROM google WHERE user_id=?", (user_id,)).fetchone()
    return (json.loads(row["state"]), json.loads(row["status"])) if row else (None, {})


def put_google(con, user_id, state, status):
    con.execute("INSERT OR REPLACE INTO google VALUES(?,?,?)", (user_id, json.dumps(state), json.dumps(status)))


def add_user(con, name, password):
    return con.execute("INSERT INTO users(name,password) VALUES(?,?)", (name, hasher.hash(password))).lastrowid


def check_password(con, name, password):
    user = con.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
    try:
        hasher.verify(user["password"] if user else NOBODY, password)
        return user
    except (Argon2Error, InvalidHashError):
        return None


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(con, user_id):
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessions WHERE expires<?", (int(time.time()),))
    con.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), user_id, int(time.time()) + SESSION_DAYS * 86400))
    return token


def session_user(con, token):
    return con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?",
                       (digest(token or ""), int(time.time()))).fetchone()
