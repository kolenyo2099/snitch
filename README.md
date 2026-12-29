# Snitch

Draw an area on a map and say what kind of change you care about. Snitch looks at every new
satellite image of it and sends you a message when the ground has changed. It also tells you when
it could not see anything for a while, so that you never mistake silence for "all is well".

<img src="docs/event.jpg" width="330" align="right" alt="An event in Snitch: a clearing of 446 hectares in a forest in Bolivia, before and after">

It runs on your own computer or server, and uses the free images of the European satellites
Sentinel-1 (radar, sees through cloud) and Sentinel-2 (photographs).

| What to watch for | |
|---|---|
| Vegetation loss | Has vegetation been cleared or damaged here? |
| Construction | Is something being built here? |
| Fire and burnt ground | Has this area burned, and how badly? |
| Water extent | Is this lake, reservoir, river, or pond changing size? |
| Flooding | Is this area flooded? Radar |
| Forest disturbance | Has forest been cut or disturbed, even under cloud? Radar |
| Site activity | Has anything changed at this facility, whatever it is? Radar |
| Battle damage | Which buildings have been destroyed? Radar, needs Google Earth Engine |
| General change | Has anything at all changed here? |

**What it cannot do.** One pixel is 10 metres wide: a new road or a large building shows, a car or a
fence does not. There is a new photograph every two to five days, clouds permitting, and a new radar
image every six to twelve days, each published some hours to a day later. So this is for things that
last, not for watching live. An alert means "somebody should look at this", and every one of them
comes with the pictures to do that.

## Start

With [Docker](https://docs.docker.com/get-docker/) (Compose 2.24 or newer):

```bash
cp .env.example .env          # then set SNITCH_UI__PASSWORD in it
docker compose up -d --build
```

Open <http://localhost:8000> and sign in with that password. Without one nobody gets in.
Everything Snitch learns and stores is in the folder `data`.

Without Docker you need Python 3.12 and Node 22, and no password: as long as none is set, only the
computer it runs on gets in.

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
(cd frontend && npm ci && npm run build)
.venv/bin/uvicorn snitch.api:app            # the page, on http://localhost:8000
.venv/bin/python -m snitch.worker           # in a second terminal: does the actual work
```

Both have to run. If one of them stops, the other one tells you.

## First steps

1. **New site**: draw the area or load a GeoJSON or KML file, choose what to watch for, give it a
   name. The page shows how often the satellites really see this place.
2. **Settings, Messages**: turn on email, Slack, Matrix, a webhook or desktop notifications, and
   press "Send test message". Without a channel, alerts only show up on the page, and wait for the first
   channel you turn on.
3. Snitch reads one to two years of past images to learn what is normal at this place. How long that
   takes depends on the size of the area; the page shows how far it is. Then it looks at the last
   month, and from there on it checks every night.

You hear about a change when further images confirm it, or at first sight if it is large or strong
for this site. Each one gets one page: before and after, where, since when, and the question whether
it is real. Your answer silences it, unless it grows. Too many alerts, or too few? In the settings of
the site you can move the threshold and see at once what it would have reported so far.

Once a week a short message says that the watch goes on. If it stays away, look after Snitch: it
cannot tell you that its own computer is off.

## On a server

- **Encryption.** Snitch speaks plain HTTP on `127.0.0.1:8000`. Put a reverse proxy with TLS in front
  (Caddy, nginx, Traefik). Read [SECURITY.md](SECURITY.md) first.
- **Address.** Set `SNITCH_UI__BASE_URL=https://snitch.example.org` in `.env`, so that the links in
  messages lead somewhere.
- **More work at once.** `docker compose up -d --scale worker=3`. Never run more than one `api`.
- **Backup.** `scripts/backup.sh /path/to/backups` while it runs. How to restore is explained at the
  top of that file.
- **Upgrade.** `git pull && docker compose up -d --build`. The database adapts itself. When a method
  gets a new version, the sites that use it learn again what is normal, and say so. Snitch used to
  write settings into `config.yaml`; if git stops because of that, run `git stash`, pull and start,
  and enter on the Settings page what `git stash show -p` lists.

## Accounts, all optional

They go into `.env` (or the environment), never into `config.yaml`.

| Variable | For |
|---|---|
| `CDSE_S3_ACCESS_KEY`, `CDSE_S3_SECRET_KEY` | Photographs straight from Copernicus, with [keys](https://documentation.dataspace.copernicus.eu/APIs/S3.html) you make in a free account. Without them they come from Earth Search on AWS, without an account |
| `SMTP_PASSWORD` | Email |
| `MATRIX_TOKEN` | Matrix |
| `GEE_SERVICE_ACCOUNT_JSON` | Google Earth Engine, for battle damage |
| `SNITCH_VLM_API_KEY` | Descriptions by a vision model, off by default and always marked as unverified |

**Battle damage** is worked out by Google Earth Engine, because the published method is defined there.
You need a Google Cloud project that is
[registered for Earth Engine](https://developers.google.com/earth-engine/guides/access), a
[service account](https://developers.google.com/earth-engine/guides/service_account) in it, and the
key file of that account. Put the file into the folder `data`, set
`GEE_SERVICE_ACCOUNT_JSON=/data/key.json` (without Docker: `data/key.json`) and start Snitch again.
Without Docker two more packages are needed: `.venv/bin/pip install pwtt==0.1.0 earthengine-api`.
Under Settings you can limit the computing time per day and month.

Everything else is on the Settings page. What you enter there is kept in `data/settings.yaml` and wins
over `config.yaml`, which holds the defaults. Any setting can also be an environment variable or a
line in `.env`, which wins over both: `ui: base_url` is `SNITCH_UI__BASE_URL`.

## Develop

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q         # no network needed
.venv/bin/python -m snitch.recipes          # do all citations resolve? Needs the network
(cd frontend && npm run dev)                # the page with live reload, next to a running API
```

[BUILD.md](BUILD.md) is the specification: how it decides, and why. [AUDIT.md](AUDIT.md) is the last
critical review, with what is still open.

| Path | What |
|---|---|
| `snitch/pipeline.py` | From a new image to a result, and the jobs around it |
| `snitch/adapters.py`, `cdse.py`, `gee.py`, `fetch.py` | Where images come from, and asking again when they do not |
| `snitch/masks.py`, `clearsky.py`, `dem.py` | What could not be seen, and ground that cannot be judged |
| `snitch/detectors.py`, `seasons.py`, `baseline.py`, `pwtt.py`, `recipes/*.yaml` | The methods and what they know as normal |
| `snitch/alerting.py` | When a change is news |
| `snitch/notify.py`, `watchdog.py`, `scheduler.py` | Telling people, watching the monitor itself, the clock |
| `snitch/chips.py`, `photographs.py`, `explain.py`, `export.py` | Pictures, sentences, evidence |
| `snitch/api.py`, `status.py`, `auth.py` | What the page asks for, and who may ask |
| `snitch/db.py`, `artifacts.py`, `config.py`, `worker.py` | Database and queue, files, settings, the worker |
| `frontend/src` | The page |

---

Contains modified Copernicus Sentinel data. Terrain is worked out from Copernicus WorldDEM-30 © DLR
e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under COPERNICUS by the European
Union and ESA; all rights reserved. Maps by [OpenStreetMap](https://www.openstreetmap.org/copyright)
contributors. MIT licence.
