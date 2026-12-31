"""Asks Google for the locations each user can see, more often while someone moves, and stores what changed."""
import logging
import random
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import demo, store, track
from .google import GoogleClient, GoogleError, SignInNeeded

log = logging.getLogger("uvicorn.error")
locks = defaultdict(threading.Lock)   # Per user: held while a Google sign-in is read, used or replaced.
RESTING, MOVING = 5, 3                # Minutes between two reads.
due = {}                              # user id -> when to ask next


def save_people(con, user_id, people):
    """Returns how many new points were stored."""
    now, added = int(time.time() * 1000), 0
    con.execute("UPDATE people SET sharing=0 WHERE user_id=?", (user_id,))
    for p in people:
        con.execute("""INSERT INTO people(user_id,google_id,name,battery) VALUES(?,?,?,?)
                       ON CONFLICT(user_id,google_id) DO UPDATE SET name=excluded.name, battery=excluded.battery,
                       sharing=1""", (user_id, p["id"], p["name"], p["battery"]))
        person = con.execute("SELECT * FROM people WHERE user_id=? AND google_id=?", (user_id, p["id"])).fetchone()
        if person["recording"] and None not in (p["lat"], p["lon"], p["ts"]) and 0 < p["ts"] < now + 600_000:
            added += con.execute("INSERT OR IGNORE INTO points VALUES(?,?,?,?,?,?)", (
                person["id"], int(p["ts"]), p["lat"], p["lon"], p["accuracy"], p["address"])).rowcount
    return added


def anyone_moving(con, user_id):
    now = int(time.time() * 1000)
    for row in con.execute("SELECT id FROM people WHERE user_id=? AND recording=1 AND sharing=1", (user_id,)).fetchall():
        last = con.execute("SELECT * FROM points WHERE person_id=? ORDER BY ts DESC LIMIT 2", (row[0],)).fetchall()
        if track.moving(last[::-1], now):
            return True
    return False


def schedule(con, user_id, failures=0):
    minutes = MOVING if anyone_moving(con, user_id) else RESTING
    if failures:   # Back off when Google refuses, up to an hour, instead of knocking at the same pace.
        minutes = min(RESTING * 2 ** min(failures, 6), 60)
    due[user_id] = time.time() + minutes * 60 * random.uniform(0.97, 1.03)


def poll(user_id):
    with locks[user_id]:
        with store.db() as con:
            state, before = store.google(con, user_id)
        if not state:
            return
        status = {**before, "checked": int(time.time() * 1000), "error": None, "sign_in": False}
        people = None
        try:
            people = GoogleClient(state).fetch()
            status.update(ok=status["checked"], failures=0,
                          sharing=sum(p["id"] != "me" for p in people))
        except GoogleError as e:
            status.update(error=str(e), sign_in=isinstance(e, SignInNeeded), failures=before.get("failures", 0) + 1)
            log.warning("Google, user %s: %s", user_id, e)
        with store.db() as con:
            # The account may have been deleted while Google was answering.
            if con.execute("SELECT 1 FROM google WHERE user_id=?", (user_id,)).fetchone():
                if people is not None:
                    save_people(con, user_id, people)
                store.put_google(con, user_id, state, status)
            schedule(con, user_id, status.get("failures", 0))


def connect(user_id, client):
    """Tries a new sign-in, and keeps it only if it can read locations."""
    with locks[user_id]:
        people = client.fetch()
        now = int(time.time() * 1000)
        with store.db() as con:
            save_people(con, user_id, people)
            store.put_google(con, user_id, client.state, {
                "checked": now, "ok": now, "error": None, "sign_in": False, "failures": 0,
                "sharing": sum(p["id"] != "me" for p in people)})
            schedule(con, user_id)


def disconnect(user_id):
    with locks[user_id], store.db() as con:
        con.execute("DELETE FROM google WHERE user_id=?", (user_id,))
        con.execute("UPDATE people SET sharing=0 WHERE user_id=?", (user_id,))


def prune(con):
    con.execute("""DELETE FROM points WHERE EXISTS(SELECT 1 FROM people p JOIN users u ON u.id=p.user_id
                   WHERE p.id=points.person_id AND u.retention_days>0 AND points.ts<(?-u.retention_days*86400)*1000)""",
                (int(time.time()),))


def safely(user_id):
    try:
        poll(user_id)
    except Exception:
        log.exception("Location update failed for user %s", user_id)
        due[user_id] = time.time() + 300


def run():
    pruned = 0
    with ThreadPoolExecutor(4) as pool:   # So that one slow account does not hold up the others.
        while True:
            try:
                now = time.time()
                with store.db() as con:
                    if store.DEMO:
                        for row in con.execute("SELECT id FROM users").fetchall():
                            demo.fill(con, row[0])
                    users = [] if store.DEMO else [r[0] for r in con.execute("SELECT user_id FROM google")]
                    if now - pruned > 3600:
                        prune(con)
                        pruned = now
                for user_id in users:
                    if due.get(user_id, 0) <= now:
                        due[user_id] = now + 600   # Until the poll itself sets the real time.
                        pool.submit(safely, user_id)
            except Exception:
                log.exception("Poller failed")
            time.sleep(10)


def start():
    threading.Thread(target=run, daemon=True, name="poller").start()
