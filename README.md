# Daytrack

A self-hosted web app that turns Google Maps location sharing into a simple track of each person's day: Home until 07:35, 25 min on the way at 6.9 km/h, School from 08:00 to 15:00.

Everyone creates their own account in the app and connects their own Google account. They then see a separate history for each person who shares their location with them, and nobody else's.

<img src="docs/desktop.png" alt="A day on a computer: timeline on the left, map on the right" width="640"> <img src="docs/phone.png" alt="A day on a phone" width="195">

The screenshots show the invented demo people.

## Start

```sh
docker compose up -d --build
```

Open http://localhost:8080 and create an account. No configuration is needed; `.env.example` lists the options (copy it to `.env`). With `DEMO=1` new accounts are filled with two invented people, in a separate database, so you can look around first.

## Connect Google

Google offers no permission for reading shared locations, so the normal "Sign in with Google" button cannot be used. A website also cannot read what another site stores in your browser. The extension in `extension/` bridges that: it opens Google's sign-in page, waits for the one-time `oauth_token`, and hands it to your Daytrack page. You need it only for connecting, and you can remove it afterwards.

**Chrome or Edge on a computer.** Download the extension from Daytrack's connect page and unzip it. Open `chrome://extensions`, switch on Developer mode, press "Load unpacked" and choose the folder.

**Firefox, on a computer or an Android phone.** Firefox only installs extensions that Mozilla has signed. This is free and done once:

1. Log in at https://addons.mozilla.org/developers/, choose "Submit a New Add-on", then "On your own", and upload `daytrack-extension.zip`. If that says the ID is taken, change `id` in `manifest.json` first.
2. Download the signed `.xpi` file.
3. On a computer, open the file with Firefox. On Android, copy it to the phone, open Firefox's Settings, About Firefox, and tap the logo five times. Settings then has "Install extension from file".

**Other phone browsers.** Chrome on phones does not run extensions. Connect once from a computer instead; the phone then only needs your Daytrack login.

Then open Daytrack, log in, click the extension and press "Sign in with Google". Without the extension you can also copy the value by hand; the connect page explains how.

Everyone who shares their location with you in Google Maps then appears by themselves. Tell them that you keep a history. Your own position is recorded as "Me" if Google includes it.

Press "Save this place" on a stay to put it in your places book with a nickname, address and radius. The nickname applies to earlier days too. The Places page lists them all, and you can add places there by tapping the map.

Click a trip, in the list or on the map, to see its waypoints: every second one is labelled with the time and speed, and the other trips fade. Click it again, or an empty part of the map, to go back.

## Use it as an app on phones

Browsers only install web apps from HTTPS addresses, so put Daytrack behind your reverse proxy. For nginx on the same machine:

```nginx
server {
    listen 80;
    server_name daytrack.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name daytrack.example.com;

    ssl_certificate     /etc/letsencrypt/live/daytrack.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/daytrack.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_read_timeout 300s;
    }
}
```

Daytrack trusts these headers, so keep `X-Forwarded-For` set to `$remote_addr` and leave `BIND=127.0.0.1`. Connecting Google can take a while, which is why the timeout is raised. If nginx itself runs in a container, put both on one Docker network and use `proxy_pass http://daytrack:8000`. For an existing network called `daytracknet`, add this to `compose.yaml` and drop the `ports` section:

```yaml
services:
  daytrack:
    networks: [daytracknet]

networks:
  daytracknet:
    external: true
```

Then open the address on the phone and choose "Add to Home Screen" or "Install app".

## Update

Unpack a new version over the old folder, but keep your own `compose.yaml` and `.env`. Your history stays, and the database is brought up to date when the app starts:

```sh
unzip -o daytrack.zip -x daytrack/compose.yaml
cd daytrack && docker compose up -d --build
```

## How it decides

- Locations are read every 5 minutes, and every 3 minutes while anyone you follow is moving. Moving means the last two readings are more than about 100 m apart. A phone may send Google a new position less often than that.
- Speeds are averages between two readings, because Google does not report speed. The top speed is the fastest such stretch, so the real peak was higher.
- At least 10 minutes within about 150 m is a stay. Shorter stops belong to the trip.
- Distance is measured in straight lines between readings, so real trips are somewhat longer and faster than shown.
- If a phone was silent for over 30 minutes during a trip, no speed is shown, because it would be wrong.
- Start and end times are accurate to about one reading interval.

## Good to know

- Google has no official API for this. Daytrack makes the same requests as Google Maps on the web, following the [Pebble location-sharing plugin](https://github.com/coredevices/pebble-apps/tree/main/location-sharing). Google can change or block them at any time; the app then shows what went wrong.
- With browser cookies instead of the token, many people [report](https://github.com/pnbruckner/ha-google-maps/issues/47) being signed out within hours.
- History and each user's Google sign-in live unencrypted in the `data` volume. The sign-in gives wide access to that Google account, so whoever runs the server must be trusted by its users. Protect backups.
- When the app is reachable from the internet, set `SIGNUP_CODE`, or `SIGNUP=0` once everybody has an account.
- Forgotten password: `docker compose exec daytrack python -m app.passwd NAME`
- Map tiles come from OpenStreetMap, which therefore sees the map areas you look at. Set `TILE_URL` and `TILE_ATTRIBUTION` in `.env` for another source.

Back up:

```sh
docker compose exec daytrack python -c "import sqlite3; sqlite3.connect('/data/history.db').backup(sqlite3.connect('/data/backup.db'))"
docker compose cp daytrack:/data/backup.db .
```

## Tests

```sh
pip install -r requirements.txt pytest httpx
python -m pytest
```
