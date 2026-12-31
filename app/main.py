import os
import secrets
import sqlite3
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import demo, poller, store, track
from .google import GoogleClient, GoogleError

DAY = 86_400_000
WEB = Path(__file__).parent.parent / "web"
SIGNUP = os.environ.get("SIGNUP", "1") not in ("0", "false", "no")
SIGNUP_CODE = os.environ.get("SIGNUP_CODE", "").strip()
TILE_URL = os.environ.get("TILE_URL") or "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_CREDIT = os.environ.get("TILE_ATTRIBUTION") or \
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
TILE_HOST = urlsplit(TILE_URL.replace("{s}", "*"))
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: "
       f"{TILE_HOST.scheme}://{TILE_HOST.netloc}; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


@asynccontextmanager
async def lifespan(_):
    store.init()
    poller.start()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    # Browsers never add this header to a request from another site, so it stops forged ones.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-daytrack") != "1":
        return JSONResponse({"detail": "Missing X-Daytrack header."}, 403)
    response = await call_next(request)
    response.headers.update({
        "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Cache-Control": "no-store" if request.url.path.startswith("/api/") else "no-cache"})
    return response


def con():
    with store.db() as c:
        yield c


def user(request: Request, c=Depends(con, scope="function")):
    found = store.session_user(c, request.cookies.get("session"))
    if not found:
        raise HTTPException(401, "Log in first.")
    return found


def own_person(c, u, person_id):
    person = c.execute("SELECT * FROM people WHERE id=? AND user_id=?", (person_id, u["id"])).fetchone()
    if not person:
        raise HTTPException(404, "No such person.")
    return person


def places_for(c, u, person_id):
    return [dict(r) for r in c.execute(
        "SELECT * FROM places WHERE user_id=? AND (person_id IS NULL OR person_id=?) ORDER BY name", (u["id"], person_id))]


# Login -----------------------------------------------------------------------------------------

attempts = defaultdict(list)


def limit(*keys):
    """Slows down guessing. Each key is (name, attempts allowed in 15 minutes)."""
    now = time.time()
    if len(attempts) > 5000:
        attempts.clear()
    for key, most in keys:
        attempts[key] = [t for t in attempts[key] if now - t < 900]
        if len(attempts[key]) >= most:
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        attempts[key].append(now)


def client_address(request):
    return request.client.host if request.client else ""


def open_session(c, user_id, request, response):
    response.set_cookie("session", store.new_session(c, user_id), max_age=store.SESSION_DAYS * 86400,
                        httponly=True, samesite="lax", secure=request.url.scheme == "https")


class Login(BaseModel):
    name: str = Field(max_length=100)
    password: str = Field(max_length=200)


class SignUp(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=8, max_length=200)
    code: str = Field("", max_length=200)


@app.get("/api/signup")
def signup_state():
    return {"open": SIGNUP, "code": bool(SIGNUP_CODE), "demo": store.DEMO}


@app.post("/api/signup")
def signup(body: SignUp, request: Request, response: Response, c=Depends(con, scope="function")):
    if not SIGNUP:
        raise HTTPException(403, "New accounts are switched off on this server.")
    limit(("s:" + client_address(request), 20))
    if SIGNUP_CODE and not secrets.compare_digest(body.code.strip().encode(), SIGNUP_CODE.encode()):
        raise HTTPException(400, "That invitation code is wrong.")
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Enter a name.")
    try:
        user_id = store.add_user(c, name, body.password)
    except sqlite3.IntegrityError:
        raise HTTPException(400, "That name is already taken.") from None
    if store.DEMO:
        demo.fill(c, user_id)
    open_session(c, user_id, request, response)
    return {}


@app.post("/api/login")
def login(body: Login, request: Request, response: Response, c=Depends(con, scope="function")):
    keys = ("n:" + body.name.lower(), 10), ("a:" + client_address(request), 30)
    limit(*keys)
    found = store.check_password(c, body.name, body.password)
    if not found:
        raise HTTPException(401, "Wrong name or password.")
    for key, _ in keys:
        attempts.pop(key, None)
    open_session(c, found["id"], request, response)
    return {}


@app.post("/api/logout")
def logout(request: Request, response: Response, c=Depends(con, scope="function")):
    c.execute("DELETE FROM sessions WHERE token=?", (store.digest(request.cookies.get("session", "")),))
    response.delete_cookie("session")
    return {}


class Password(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=8, max_length=200)


@app.post("/api/password")
def password(body: Password, request: Request, u=Depends(user), c=Depends(con, scope="function")):
    if not store.check_password(c, u["name"], body.current):
        raise HTTPException(400, "The current password is wrong.")
    c.execute("UPDATE users SET password=? WHERE id=?", (store.hasher.hash(body.new), u["id"]))
    c.execute("DELETE FROM sessions WHERE user_id=? AND token<>?",
              (u["id"], store.digest(request.cookies.get("session", ""))))
    return {}


# History ---------------------------------------------------------------------------------------

@app.get("/api/me")
def me(u=Depends(user), c=Depends(con, scope="function")):
    people = []
    for p in c.execute("SELECT * FROM people WHERE user_id=? ORDER BY google_id='me', id", (u["id"],)).fetchall():
        first, last = c.execute("SELECT min(ts), max(ts) FROM points WHERE person_id=?", (p["id"],)).fetchone()
        people.append({"id": p["id"], "name": p["nickname"] or p["name"], "google_name": p["name"],
                       "nickname": p["nickname"], "battery": p["battery"], "sharing": bool(p["sharing"]),
                       "recording": bool(p["recording"]), "first": first, "last": last})
    state, status = store.google(c, u["id"])
    return {"name": u["name"], "people": people, "demo": store.DEMO, "status": status,
            "google": {"email": state.get("email", "")} if state else None,
            "settings": {"retention_days": u["retention_days"]},
            "tiles": {"url": TILE_URL, "credit": TILE_CREDIT}}


@app.get("/api/people/{person_id}/timeline")
def timeline(person_id: int, start: int, end: int, u=Depends(user), c=Depends(con, scope="function")):
    if not 0 < end - start <= 32 * DAY:
        raise HTTPException(400, "Ask for at most a month.")
    own_person(c, u, person_id)
    # A day and a half on both sides, plus the nearest point beyond, so stays over midnight are seen whole.
    low, high = start - 3 * DAY // 2, end + 3 * DAY // 2
    before = c.execute("SELECT max(ts) FROM points WHERE person_id=? AND ts<?", (person_id, low)).fetchone()[0]
    after = c.execute("SELECT min(ts) FROM points WHERE person_id=? AND ts>?", (person_id, high)).fetchone()[0]
    points = [dict(r) for r in c.execute("SELECT * FROM points WHERE person_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
                                         (person_id, before or low, after or high))]
    segs = [s for s in track.segments(points, places_for(c, u, person_id)) if s["end"] > start and s["start"] < end]
    return {"segments": segs, "summary": track.summary(segs, start, end),
            "last": points[-1]["ts"] if points and points[-1]["ts"] < end else None}


# Places ----------------------------------------------------------------------------------------

class Place(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    address: str = Field("", max_length=200)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius: int = Field(ge=30, le=2000)
    person_id: int | None = None   # None: the name counts for everyone the user follows.


def place_values(c, u, body):
    if body.person_id is not None:
        own_person(c, u, body.person_id)
    return (body.name.strip() or "Place", body.address.strip(), body.lat, body.lon, body.radius, body.person_id)


@app.get("/api/places")
def places(u=Depends(user), c=Depends(con, scope="function")):
    return [dict(r) for r in c.execute("SELECT * FROM places WHERE user_id=? ORDER BY name COLLATE NOCASE", (u["id"],))]


@app.post("/api/places")
def add_place(body: Place, u=Depends(user), c=Depends(con, scope="function")):
    c.execute("INSERT INTO places(name,address,lat,lon,radius,person_id,user_id) VALUES(?,?,?,?,?,?,?)",
              (*place_values(c, u, body), u["id"]))
    return {}


@app.put("/api/places/{place_id}")
def edit_place(place_id: int, body: Place, u=Depends(user), c=Depends(con, scope="function")):
    if not c.execute("UPDATE places SET name=?, address=?, lat=?, lon=?, radius=?, person_id=? WHERE id=? AND user_id=?",
                     (*place_values(c, u, body), place_id, u["id"])).rowcount:
        raise HTTPException(404, "No such place.")
    return {}


@app.delete("/api/places/{place_id}")
def delete_place(place_id: int, u=Depends(user), c=Depends(con, scope="function")):
    if not c.execute("DELETE FROM places WHERE id=? AND user_id=?", (place_id, u["id"])).rowcount:
        raise HTTPException(404, "No such place.")
    return {}


@app.get("/api/address")
def address(lat: float, lon: float, u=Depends(user), c=Depends(con, scope="function")):
    return {"address": store.address_near(c, u["id"], lat, lon)}


# Google account and settings -------------------------------------------------------------------

class Connect(BaseModel):
    oauth_token: str = Field("", max_length=5000)
    cookies: str = Field("", max_length=200_000)


@app.post("/api/google")
def google_connect(body: Connect, u=Depends(user)):
    if store.DEMO:
        raise HTTPException(400, "This is the demo. Set DEMO=0 and restart to connect Google.")
    limit((f"g:{u['id']}", 20))
    try:
        poller.connect(u["id"], GoogleClient.from_oauth_token(body.oauth_token) if body.oauth_token
                       else GoogleClient.from_cookies(body.cookies))
    except GoogleError as e:
        raise HTTPException(400, str(e)) from None
    return {}


@app.delete("/api/google")
def google_disconnect(u=Depends(user)):
    poller.disconnect(u["id"])
    return {}


@app.post("/api/google/read")
def read_now(u=Depends(user)):
    limit((f"r:{u['id']}", 20))
    poller.poll(u["id"])
    return {}


class Settings(BaseModel):
    retention_days: int = Field(ge=0, le=36500)


@app.put("/api/settings")
def save_settings(body: Settings, u=Depends(user), c=Depends(con, scope="function")):
    c.execute("UPDATE users SET retention_days=? WHERE id=?",
              (body.retention_days, u["id"]))
    poller.prune(c)
    return {}


class PersonEdit(BaseModel):
    nickname: str = Field("", max_length=60)
    recording: bool


@app.put("/api/people/{person_id}")
def edit_person(person_id: int, body: PersonEdit, u=Depends(user), c=Depends(con, scope="function")):
    own_person(c, u, person_id)
    c.execute("UPDATE people SET nickname=?, recording=? WHERE id=?",
              (body.nickname.strip(), int(body.recording), person_id))
    return {}


@app.delete("/api/people/{person_id}/history")
def delete_history(person_id: int, u=Depends(user), c=Depends(con, scope="function")):
    own_person(c, u, person_id)
    c.execute("DELETE FROM points WHERE person_id=?", (person_id,))
    return {}


class Confirm(BaseModel):
    password: str = Field(max_length=200)


@app.post("/api/account/delete")
def delete_account(body: Confirm, response: Response, u=Depends(user), c=Depends(con, scope="function")):
    limit((f"d:{u['id']}", 10))
    if not store.check_password(c, u["name"], body.password):
        raise HTTPException(400, "The password is wrong.")
    c.execute("DELETE FROM users WHERE id=?", (u["id"],))
    response.delete_cookie("session")
    return {}


@app.get("/api/health")
def health(c=Depends(con, scope="function")):
    c.execute("SELECT 1")
    return {"ok": True}


app.mount("/", StaticFiles(directory=WEB, html=True))
