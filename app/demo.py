"""DEMO=1: two invented people with a week of history for every account, kept in a separate database."""
import random
import time
from datetime import datetime

HOME = (47.9925, 7.8210, "Eschholzstraße 40, Freiburg")
SCHOOL = (48.0085, 7.8475, "Habsburgerstraße 100, Freiburg")
SPORT = (47.9885, 7.8930, "Schwarzwaldstraße 190, Freiburg")
OFFICE = (48.0170, 7.8060, "Mooswaldallee 5, Freiburg")
SHOP = (47.9990, 7.8130, "Breisacher Straße 60, Freiburg")
VIA = [(47.9962, 7.8390), (47.9942, 7.8570)]
# (leave at, arrive at, where to, waypoints), hours of the day; everybody starts at home.
MIA = [(7.6, 8.0, SCHOOL, VIA[:1]), (15.0, 15.6, HOME, VIA[:1]), (17.5, 17.9, SPORT, VIA), (20.0, 20.4, HOME, VIA[::-1])]
ALEX = [(8.2, 8.5, OFFICE, []), (17.0, 17.2, SHOP, []), (17.7, 17.9, HOME, [])]
WEEKEND = [(10.5, 10.8, SPORT, VIA), (13.0, 13.4, HOME, VIA[::-1])]
STEP, MOVING_STEP = 300, 180


def position(plan, ts):
    t = datetime.fromtimestamp(ts)
    hour = t.hour + t.minute / 60 + t.second / 3600
    r = random.Random(ts)
    here = HOME
    for leave, arrive, target, via in (WEEKEND if t.weekday() > 4 else plan):
        if hour < leave:
            break
        if hour < arrive:
            path = [here, *via, target]
            f = (hour - leave) / (arrive - leave) * (len(path) - 1)
            a, b = path[int(f)], path[int(f) + 1]
            f -= int(f)
            return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, ""
        here = target
    return here[0] + r.gauss(0, .00015), here[1] + r.gauss(0, .0002), here[2]


def fill(con, user_id):
    """Adds what happened since the last call; the first call adds a week."""
    now = int(time.time())
    for key, name, plan in (("demo-1", "Mia", MIA), ("demo-2", "Alex", ALEX)):
        if con.execute("INSERT OR IGNORE INTO people(user_id,google_id,name,battery) VALUES(?,?,?,?)",
                       (user_id, key, name, 76)).rowcount and key == "demo-1":
            for place, p in (("Home", HOME), ("School", SCHOOL), ("Sport", SPORT)):
                con.execute("INSERT INTO places(user_id,name,lat,lon,address,radius) VALUES(?,?,?,?,?,150)", (user_id, place, *p))
        pid = con.execute("SELECT id FROM people WHERE user_id=? AND google_id=?", (user_id, key)).fetchone()[0]
        last = con.execute("SELECT max(ts) FROM points WHERE person_id=?", (pid,)).fetchone()[0]
        ts = max(last // 1000 if last else 0, now - 7 * 86400) + STEP
        while ts <= now:
            lat, lon, address = position(plan, ts)
            con.execute("INSERT OR IGNORE INTO points VALUES(?,?,?,?,?,?)", (pid, ts * 1000, lat, lon, 15, address))
            ts += STEP if address else MOVING_STEP
