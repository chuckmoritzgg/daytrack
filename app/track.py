"""Turns raw location points into a day anyone can read: stays, and the trips between them."""
from math import asin, cos, radians, sin, sqrt

MINUTE = 60_000
STAY_RADIUS = 150          # metres; points this close together are one location
MIN_STAY = 10 * MINUTE     # shorter stops are part of the trip
BLIP = 15 * MINUTE         # one stray reading inside a stay does not end it
SILENCE = 30 * MINUTE      # a trip with a longer hole has no meaningful speed
STAY_SILENCE = 120 * MINUTE
MAX_ACCURACY = 500         # metres; vaguer readings are ignored
STOPPED = 1.5              # km/h; slower than this on a trip is standing still
MIN_LEG = 45_000            # readings closer together than this say little about speed
MOVED = 100                # metres between two readings, beyond their accuracy, that count as moving
MAX_SPEED = 70             # m/s, for spotting readings that jump away and back


def distance(a, b):
    """Metres between two (lat, lon, ...) dicts."""
    la, lb = radians(a["lat"]), radians(b["lat"])
    h = sin((lb - la) / 2) ** 2 + cos(la) * cos(lb) * sin(radians(b["lon"] - a["lon"]) / 2) ** 2
    return 12_742_000 * asin(min(1, sqrt(h)))


def usable(points):
    points = [p for p in points if (p["accuracy"] or 0) <= MAX_ACCURACY]
    kept = []
    for i, p in enumerate(points):
        if kept and i + 1 < len(points):
            prev, nxt = kept[-1], points[i + 1]
            out, back = distance(prev, p), distance(p, nxt)
            fast = out > MAX_SPEED * (p["ts"] - prev["ts"]) / 1000 and back > MAX_SPEED * (nxt["ts"] - p["ts"]) / 1000
            if fast and distance(prev, nxt) < min(out, back) / 2:
                continue
        kept.append(p)
    return kept


class Centre:
    """Running average position, where precise readings count for more."""

    def __init__(self, p):
        self.lat = self.lon = self.weight = 0
        self.add(p)

    def add(self, p):
        w = 1 / max(p["accuracy"] or 50, 10) ** 2
        self.weight += w
        self.lat += (p["lat"] - self.lat) * w / self.weight
        self.lon += (p["lon"] - self.lon) * w / self.weight

    def pos(self):
        return {"lat": self.lat, "lon": self.lon}


def find_stays(points):
    stays, i = [], 0
    while i < len(points):
        centre, last, j, size = Centre(points[i]), i, i + 1, 1

        def near(p):
            return distance(centre.pos(), p) <= STAY_RADIUS + min(p["accuracy"] or 0, 150) / 2

        while j < len(points):
            if near(points[j]):
                centre.add(points[j])
                last = j
                size += 1
            elif not (size > 2 and j + 1 < len(points) and near(points[j + 1])
                      and points[j + 1]["ts"] - points[last]["ts"] <= BLIP):
                break
            j += 1
        if points[last]["ts"] - points[i]["ts"] >= MIN_STAY:
            stays.append({"first": i, "last": last, **centre.pos()})
            i = last + 1
        else:
            i += 1
    return stays


def place_at(pos, places):
    near = [(distance(pos, p), p) for p in places]
    near = [(d, p) for d, p in near if d <= p["radius"]]
    return min(near, key=lambda x: x[0])[1] if near else None


def merge(stays, points, places):
    """Joins stays that are really one, such as two ends of a school yard."""
    out = []
    for stay in stays:
        stay = {**stay, "place": place_at(stay, places)}
        if out:
            prev = out[-1]
            between = points[prev["last"] + 1:stay["first"]]
            if prev["place"] and stay["place"] and prev["place"]["id"] == stay["place"]["id"]:
                anchor, reach = stay["place"], stay["place"]["radius"] + 100
            elif not (prev["place"] and stay["place"]) and distance(prev, stay) <= STAY_RADIUS:
                anchor, reach = prev, 2 * STAY_RADIUS
            else:
                anchor = None
            if anchor and all(distance(anchor, p) <= reach for p in between):
                prev["last"], prev["place"] = stay["last"], prev["place"] or stay["place"]
                continue
        out.append(stay)
    return out


def longest_hole(points):
    pairs = [(b["ts"] - a["ts"], a["ts"], b["ts"]) for a, b in zip(points, points[1:])]
    return max(pairs, default=(0, 0, 0))


def make_stay(stay, points):
    own = points[stay["first"]:stay["last"] + 1]
    closest = min((p for p in own if p["address"]), key=lambda p: distance(stay, p), default=None)
    hole = longest_hole(own)
    return {
        "type": "stay", "start": own[0]["ts"], "end": own[-1]["ts"], "lat": stay["lat"], "lon": stay["lon"],
        "place": stay["place"], "address": closest["address"] if closest else "",
        "silence": hole[1:] if hole[0] > STAY_SILENCE else None,
    }


def speeds(path):
    """km/h at each waypoint, measured from an earlier waypoint; None where that cannot be said."""
    out = []
    for i, p in enumerate(path):
        prev = next((q for q in reversed(path[:i]) if p["ts"] - q["ts"] >= MIN_LEG), None)
        known = prev and p["ts"] - prev["ts"] <= SILENCE
        out.append(round(distance(prev, p) / (p["ts"] - prev["ts"]) * 3600, 1) if known else None)
    return out


def moving(points, now):
    """Is somebody on the way, judging by their last two readings?"""
    if len(points) < 2 or now - points[-1]["ts"] > BLIP or points[-1]["ts"] - points[-2]["ts"] > SILENCE:
        return False
    a, b = points[-2:]
    return distance(a, b) > MOVED + min(max(a["accuracy"] or 0, b["accuracy"] or 0), MAX_ACCURACY)


def make_trip(points, origin=None, target=None):
    path = ([{**points[0], **origin}] if origin else [points[0]]) + points[1:-1] + \
           ([{**points[-1], **target}] if target else [points[-1]])
    metres = sum(distance(a, b) for a, b in zip(path, path[1:]))
    start, end = points[0]["ts"], points[-1]["ts"]
    hole = longest_hole(points)
    vague = hole[0] > SILENCE
    average = None if vague or end <= start else round(metres / (end - start) * 3600, 1)
    at = speeds(path)
    sure = [(v, p["ts"]) for v, p, q in zip(at[1:], path[1:], path)   # A vague position fakes a high speed.
            if v is not None and max(p["accuracy"] or 0, q["accuracy"] or 0) <= 100]
    top, top_at = max(sure, default=(None, None))
    return {
        "type": "trip", "start": start, "end": end, "distance": round(metres), "speed": average,
        "top": None if vague or top is None else max(top, average or 0), "top_at": top_at,
        "stopped": sum(b["ts"] - a["ts"] for a, b, v in zip(path, path[1:], at[1:]) if v is not None and v < STOPPED),
        "silence": hole[1:] if vague else None,
        "path": [[round(p["lat"], 6), round(p["lon"], 6), p["ts"], v] for p, v in zip(path, at)],
    }


def segments(points, places=()):
    """`points` are dicts with ts (ms), lat, lon, accuracy, address, oldest first."""
    points = usable(points)
    if not points:
        return []
    stays = merge(find_stays(points), points, places)
    out = []

    def pos(stay):
        return {"lat": stay["lat"], "lon": stay["lon"]}

    if not stays:
        loose = make_trip(points)
        return [loose] if loose["distance"] > STAY_RADIUS else []
    if stays[0]["first"] > 0:
        lead = make_trip(points[:stays[0]["first"] + 1], target=pos(stays[0]))
        if lead["distance"] > STAY_RADIUS:
            out.append(lead)
    for i, stay in enumerate(stays):
        out.append(make_stay(stay, points))
        if i + 1 < len(stays):
            nxt = stays[i + 1]
            out.append(make_trip(points[stay["last"]:nxt["first"] + 1], pos(stay), pos(nxt)))
    tail = points[stays[-1]["last"]:]
    if len(tail) > 1 and max(distance(stays[-1], p) for p in tail) > 2 * STAY_RADIUS:
        out.append(make_trip(tail, origin=pos(stays[-1])))
    return out


def summary(segs, start, end):
    """Time per place and distance travelled between start and end."""
    at, metres, on_way, trips, top = {}, 0, 0, 0, (0, None)
    for s in segs:
        ms = min(s["end"], end) - max(s["start"], start)
        if ms <= 0:
            continue
        if s["type"] == "stay":
            name = s["place"]["name"] if s["place"] else None
            at[name] = at.get(name, 0) + ms
        else:
            on_way += ms
            trips += 1
            if s["top"] and start <= s["top_at"] < end:
                top = max(top, (s["top"], s["top_at"]))
            metres += s["distance"] * ms / max(1, s["end"] - s["start"])
    return {"places": [{"name": k, "ms": v} for k, v in sorted(at.items(), key=lambda x: -x[1])],
            "distance": round(metres), "moving": on_way, "trips": trips, "top": top[0] or None, "top_at": top[1]}
