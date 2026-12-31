import random

from app import track

M = track.MINUTE
HOME, SCHOOL, SPORT = (48.0, 7.80), (48.0, 7.85), (48.03, 7.80)


def walk(*legs, step=5, noise=0.0002):
    """legs: ("at", place, minutes) or ("to", place, minutes), starting at HOME."""
    r, t, here, out = random.Random(1), 0, HOME, []

    def add(lat, lon):
        out.append({"ts": t * M, "lat": lat + r.uniform(-noise, noise), "lon": lon + r.uniform(-noise, noise),
                    "accuracy": 20, "address": "Street 1"})

    for kind, place, minutes in legs:
        for i in range(0, minutes, step):
            f = i / minutes if kind == "to" else 0
            add(here[0] + (place[0] - here[0]) * f, here[1] + (place[1] - here[1]) * f)
            t += step
        here = place
    return out


def kinds(segs):
    return [s["type"] for s in segs]


def test_school_day():
    segs = track.segments(walk(("at", HOME, 60), ("to", SCHOOL, 20), ("at", SCHOOL, 420), ("to", HOME, 20),
                               ("at", HOME, 60), ("to", SPORT, 20), ("at", SPORT, 120)))
    assert kinds(segs) == ["stay", "trip"] * 3 + ["stay"]
    school = segs[2]
    assert abs(school["start"] - 80 * M) <= 5 * M and abs(school["end"] - 500 * M) <= 5 * M
    assert 3500 < segs[1]["distance"] < 4000          # 3.72 km as the crow flies
    assert 8 < segs[1]["speed"] < 14                  # about 11 km/h
    for a, b in zip(segs, segs[1:]):
        assert a["end"] == b["start"]


def test_stray_readings_do_not_split_a_stay():
    pts = walk(("at", HOME, 120))
    pts[10]["lat"] += 0.05                             # 5 km away and back in ten minutes
    pts[15].update(lat=49, accuracy=2000)
    assert kinds(track.segments(pts)) == ["stay"]


def test_flight_is_not_a_stray_reading():
    a, b = walk(("at", HOME, 30)), walk(("at", HOME, 30))
    for p in b:
        p["ts"] += 60 * M
        p["lat"] += 5
    segs = track.segments(a + b)
    assert kinds(segs) == ["stay", "trip", "stay"] and segs[1]["speed"] is None


def test_silence_hides_speed():
    pts = [p for p in walk(("at", HOME, 60), ("to", SCHOOL, 100), ("at", SCHOOL, 60)) if not 55 * M < p["ts"] < 165 * M]
    trip = track.segments(pts)[1]
    assert trip["type"] == "trip" and trip["speed"] is None and trip["silence"]


def test_named_place_joins_its_parts():
    pts = walk(("at", HOME, 60), ("to", (48.0, 7.804), 5), ("at", (48.0, 7.804), 60))   # 300 m apart
    assert len([s for s in track.segments(pts) if s["type"] == "stay"]) == 2
    segs = track.segments(pts, [{"id": 1, "name": "Campus", "lat": 48.0, "lon": 7.802, "radius": 300}])
    assert kinds(segs) == ["stay"] and segs[0]["place"]["name"] == "Campus"


def test_round_trip_and_still_travelling():
    segs = track.segments(walk(("at", HOME, 60), ("to", SCHOOL, 30), ("to", HOME, 30), ("at", HOME, 60)))
    assert kinds(segs) == ["stay", "trip", "stay"] and segs[1]["distance"] > 6000
    assert kinds(track.segments(walk(("at", HOME, 60), ("to", SCHOOL, 30)))) == ["stay", "trip"]


def test_empty_and_single():
    assert track.segments([]) == []
    assert track.segments(walk(("at", HOME, 5))) == []


def test_summary_clips_to_the_day():
    s = track.summary(track.segments(walk(("at", HOME, 120))), 60 * M, 90 * M)
    assert s["places"] == [{"name": None, "ms": 30 * M}]


def test_top_speed_and_waypoints():
    pts = walk(("at", HOME, 60), ("to", SCHOOL, 30), ("to", SPORT, 12), ("at", SPORT, 60), step=3)
    trip = track.segments(pts)[1]
    assert trip["speed"] < 15 and 22 < trip["top"] < 28          # 5 km in 12 minutes is 25 km/h
    assert trip["start"] < trip["top_at"] <= trip["end"]
    assert trip["path"][0][3] is None and all(p[3] >= 0 for p in trip["path"][1:])
    assert [p[2] for p in trip["path"]] == sorted(p[2] for p in trip["path"])
    day = track.summary([trip], 0, trip["end"] + 1)
    assert day["top"] == trip["top"] and day["trips"] == 1


def test_a_vague_reading_makes_no_top_speed():
    pts = walk(("at", HOME, 60), ("to", SCHOOL, 60), ("at", SCHOOL, 60), step=3)
    pts[30]["lat"] += 0.012
    pts[30]["accuracy"] = 450
    assert track.segments(pts)[1]["top"] < 10         # that one stretch alone would be 27 km/h


def test_standing_still_on_the_way():
    pts = walk(("at", HOME, 60), ("to", (48.0, 7.82), 15), ("at", (48.0, 7.82), 6), ("to", SCHOOL, 15), ("at", SCHOOL, 60), step=3, noise=0)
    trip = track.segments(pts)[1]
    assert 3 * M <= trip["stopped"] <= 9 * M


def test_moving():
    a, b = ({"ts": t * M, "lat": 48 + d, "lon": 7.8, "accuracy": 20} for t, d in ((0, 0), (3, 0.003)))
    assert track.moving([a, b], 4 * M)
    assert not track.moving([a, {**b, "lat": 48.0005}], 4 * M)
    assert not track.moving([a, b], 40 * M) and not track.moving([b], 4 * M)
