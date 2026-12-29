# Security

## Reporting a problem

Please open a private advisory on GitHub ("Security", then "Report a vulnerability") and not a
public issue. Say what somebody could reach that way, and the shortest way to show it.

## Who gets in

Snitch is for one person or a team that trusts each other. There is **one password and there are no
accounts**. Whoever gets in can see every site and every alert, change every setting, delete sites,
and choose where messages are sent. Nobody can be told apart afterwards. If that is not enough, put
something in front of it that has accounts.

| | |
|---|---|
| No password set | Only a page opened on the computer that Snitch runs on gets in. The address it came from, the address it asked for and the page that asked all have to be this computer, so another website that you happen to visit cannot use your Snitch |
| Password set | Everybody needs it, on this computer too: on the sign-in page, or in the header `x-snitch-password` |
| `ui.trust_local: true` | This computer gets in without the password although one is set. Never do this behind a proxy: every visitor would look as if they came from here |
| `ui.trust_local: false` | Without a password nobody gets in at all. `docker-compose.yml` sets this |

**Set a password before you put a proxy in front.** Snitch turns away what visibly came through one,
but a proxy that says nothing about its visitors (nginx with a bare `proxy_pass`) cannot always be
told from this computer.

- Signing in gives a cookie for 30 days (`HttpOnly`, `SameSite=Lax`, `Secure` behind TLS). It is made
  from the password and a secret of this installation (`data/session.key`). So a new password signs
  everybody out, and nobody can try out passwords on a cookie at home.
- After five wrong attempts from one address there is a pause that grows from one to ten minutes, for
  the page and the header alike. After a hundred within ten minutes from anywhere, nobody can sign in
  for a while. Whoever is signed in notices neither.
- No setting can lock everybody out: the page refuses to save it and says why.
- No other website can show Snitch inside itself and collect the clicks.
- Without the password `/api/v1/health` answers `{"ok": true}` and nothing else, for uptime
  monitors. The page itself, `/docs` and `/openapi.json` are open and hold no data.

## On a server

- `docker-compose.yml` opens port 8000 on `127.0.0.1` only. Put a reverse proxy with TLS in front.
  Snitch itself speaks plain HTTP, so without one the password crosses the network readable.
- Compose lets Snitch believe what the proxy says about its visitors, which is safe as long as
  nothing else can reach that port. If you open the port to the network, take
  `--forwarded-allow-ips="*"` out of `docker-compose.yml`.
- The containers start as root only to hand `data/` to an ordinary user (1000), and run as that user,
  without any privileges. They write to `data/` and nowhere else.

## Passwords and data

- Passwords and tokens for other services come from the environment or from `.env`, never from
  the Settings page. They are not stored in the database, and neither the API nor the logs contain
  them; the page shows only whether one is there. The password for Snitch itself and the address of a
  webhook can be entered on that page. They are then in `data/settings.yaml`, which only Snitch's own
  user can read.
- What leaves the computer: the outline of a site goes to the image archives when they are searched;
  alerts with place and pictures go to the channels you turn on; a place you look up by name goes to
  OpenStreetMap, and so do the map tiles you look at. With the vision model switched on, pictures of
  changes go to the address you entered for it. Outlines go to Google for sites that are watched for
  battle damage or have Earth Engine switched on.
- Channels and the vision model have to use `https`, unless they are on this computer.
- Backups contain the database, the pictures, `settings.yaml` and `config.yaml`, but not `.env`. Keep
  them where only you can read them.
