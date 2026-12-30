# Snitch: specification

What Snitch does, how it does it, and why it is done that way. If this document and the code
disagree, one of them has a bug.

Section numbers are referred to from the code (`spec §10`), so they stay as they are. The
original brief, with its delivery plan and the list of what was built when, is in the git
history: `git show 042e1f0:BUILD.md`.

| | |
|---|---|
| 1 [Purpose and principles](#1-purpose-and-principles) | 11 [Where it is calculated](#11-where-it-is-calculated) |
| 2 [What it is not](#2-what-it-is-not) | 12 [Explanations](#12-explanations) |
| 3 [Architecture](#3-architecture) | 13 [Screens and messages](#13-screens-and-messages) |
| 4 [Image sources](#4-image-sources) | 14 [API](#14-api) |
| 5 [Domain model](#5-domain-model) | 15 [Evidence bundles](#15-evidence-bundles) |
| 6 [From a new image to a message](#6-from-a-new-image-to-a-message) | 16 [Configuration](#16-configuration) |
| 7 [The detector contract](#7-the-detector-contract) | 17 [Who watches the monitor](#17-who-watches-the-monitor) |
| 8 [The methods](#8-the-methods) | 18 [Tests](#18-tests) |
| 9 [Knowing whether anything could be seen](#9-knowing-whether-anything-could-be-seen) | 19 [Rules for changing it](#19-rules-for-changing-it) |
| 10 [Alerting](#10-alerting) | 20 [Open](#20-open) |

---

## 1. Purpose and principles

Somebody draws an area on a map and says what kind of change they care about. From then on
Snitch looks at every new Sentinel-1 or Sentinel-2 image of that area. It tells them **once, at
the right moment,** that the ground has changed, and it tells them when a change **could have
gone unnoticed**. Everything else serves these two.

When a decision is not obvious, settle it with this list.

1. **Honest before helpful.** A wrong alert is worse than none, and a silent failure is worse
   than a loud one. "Nothing changed", "we could not see" and "we could not run" are three
   different answers and never look the same.
2. **Every number is traceable.** An alert names the images, dates, method version, settings and
   masks behind it, and can be exported as a bundle that stands on its own.
3. **History is append-only.** Results are never overwritten or deleted. Scoring an image again
   writes a new result that points to the one it replaces.
4. **Methods are citable.** Every method carries a reference that resolves, shown in the
   interface. Defaults that Snitch made up say so.
5. **The expert knobs exist and are closed by default.** Someone who knows nothing about remote
   sensing gets a working monitor in two minutes; someone who does can reach every setting.
6. **Local first, and without an account.** Everything runs on one computer, against archives that
   answer anybody. An account can expire or run out of budget, and it ties the places somebody
   watches to that person. So nothing that finds a change may need one, and there is always a way
   of hearing about it that needs none either.
7. **A change is a place.** People care that something happened *there*, not that a raster crossed
   a threshold on a Tuesday. One change is one event, however many images show it.
8. **Silence has to mean something.** A monitor that has gone blind looks like a quiet site. So
   Snitch says when it cannot see, and says regularly that it still can.

## 2. What it is not

- No user accounts or roles. One optional shared password.
- No commercial or very-high-resolution imagery, and no InSAR coherence.
- No app for phones. The web page works on them.
- It never says who did something, or why. It reports what changed.

---

## 3. Architecture

### 3.1 Processes

| Process | What it does | How many |
|---|---|---|
| `api` (`uvicorn snitch.api:app`) | REST API and the web page | exactly one |
| `worker` (`python -m snitch.worker`) | reads images, scores them, sends messages | one or more |

Both queue the checks that are due and keep an eye on each other (§17). The worker watches the
sites and sends alerts even while the server is down.

There is no broker and no database server. The queue is a table in SQLite:

- A job is claimed in one atomic statement, holds a lease of five minutes and renews it while it
  works. If the worker dies, the lease runs out and somebody else takes the job.
- **One job per site at a time, in order.** A date is judged by what the date before it showed.
- Checks, new images and messages go first, then photographs for what radar found (§13.3), then
  looks at the past. A long look at the past lets the others through between two images. If it is a
  look back, which opens no events, that includes the new images of its own site. If it scores past
  images again, they wait: the events of the site are being built anew.
- A job that fails is tried again after 30 seconds, 1, 15 and 40 minutes (`db.PAUSES`), and then
  given up and reported. A look at the past is given up after three tries, because somebody is
  waiting for the answer. A check is never given up: it is made again every four hours until it
  works, as the next one on the schedule may be a week away.
- One that takes its worker down with it each time is given up and reported.
- Whoever pauses or deletes a site means the work that is under way as well. Learning goes on to its
  end while a site is paused, but no new image is looked at. Nothing goes on for a deleted one.
- A worker that is told to stop puts its job back in the queue.

A check is due when the schedule has come round since the last one (`scheduler.queue_due`). Once a
minute both processes compare the two and queue what is due. Nothing else is remembered, so a check
that was missed because the computer was off is simply still due. Schedules are cron expressions in
UTC, by default every night. The default does not follow the
satellites, because asking the catalogue is one small request, while a check that waits for the
next expected pass finds a late image a week later.

### 3.2 Storage

```
data/
  snitch.db              SQLite in WAL mode
  settings.yaml          what was entered on the Settings page (§16); readable by its owner only
  session.key            the secret behind the sign-in cookies; the same
  artifacts/ab/cd/…      files named after their SHA-256: rasters, baselines, pictures
  projects/<id>/chips/   the same pictures by site, as hard links; also pictures/, photographs/
  logs/snitch-<process>.jsonl
```

Rasters never go into the database. An artifact never changes once it is written. Cleaning up
runs only when somebody asks for it, and deletes only what no record refers to.

This folder is the only thing Snitch writes to. A container starts as root, hands the folder to
the ordinary user `snitch` (1000) if that one cannot write there, and becomes that user. Docker
creates a missing folder as root, so without this a first start on Linux would fail.

### 3.3 Libraries

Python 3.12: FastAPI, APScheduler, httpx, numpy, scipy, scikit-image, rasterio, xarray, shapely,
pyproj, Pillow. SQLite is used directly, without an ORM. `requirements-frozen.txt` pins every
version for the Docker image.

Frontend: React 18, TypeScript, Vite, MapLibre GL, terra-draw. Charts are plain SVG. No other
runtime dependency.

---

## 4. Image sources

### 4.1 Adapters

A source answers `search` (catalogue entries, no pixels), `load` (the needed bands of one image,
cut to the site and put on its grid, never whole scenes) and `health`. Each site keeps an ordered
list of sources; the next one is asked when the first does not answer. Every image records who
served it. The same photograph differs a little from source to source. So if learning used another
one than the image at hand, the result carries a caveat, and once the usual source is back Snitch
learns again from that.

A server that is busy, or a connection that breaks, is no reason to lose an image (`snitch/fetch.py`).
A catalogue request gets four attempts, a file two, and the job three. An image that fails all the
same is tried again at the next checks, less and less often, for as long as they reach back to it.
GDAL by itself keeps what it got for the life of the process, half a file or "not found"
included, so that no second attempt would ever ask again; `CPL_VSIL_CURL_NON_CACHED` stops that.

### 4.2 The sources

| Name | What |
|---|---|
| `earthsearch` | Earth Search on AWS: Sentinel-2 L2A |
| `planetary` | Planetary Computer by Microsoft: Sentinel-1 RTC, and Sentinel-2 L2A while Earth Search does not answer |

Both answer anybody. For the Planetary Computer an address has to be signed, and it hands out the
signature without asking who wants it. The page about its radar images says that they need an account;
since May 2024 [they do not](https://github.com/microsoft/PlanetaryComputer/discussions/167). Radar
has no second source: what Earth Search lists is not corrected for terrain (§4.3), and lies in a
store that sends the bill to whoever reads it. Elevation and land cover are plain files on AWS (§8.1).

What the archives do, and Snitch has to undo:

- An overpass is cut into tiles, which are joined again. If the tile with the rest of the site is
  missing, Snitch waits up to twelve hours for it.
- An overpass that was published again under a new name counts once.
- Since January 2022 Sentinel-2 reflectance has an offset of 1000. Earth Search takes it off and
  notes that it did; the Planetary Computer passes it on. The note "not taken off" is wrong on a
  million images, most of them from 2022 and from November 2024 to March 2025. It is right only for
  some of the first five weeks, and there Snitch looks at how dark the darkest ground of the tile is
  (`adapters._boa_offset`). Taken off twice, nearly all of a site has "changed".
- Two in a thousand images of Earth Search lead to files that bill whoever reads them, near the date
  line one in six. Another copy of the overpass, or the other archive, stands in.
- **The two archives name and date an overpass differently.** Earth Search gives the moment at which
  the tile was recorded, the Planetary Computer the one at which the satellite began to record, and
  near Cape Town that is 34 minutes earlier. Images within 45 minutes are one overpass
  (`adapters.SAME_PASS`); the next one is 50 minutes away near the poles, and days elsewhere. An
  overpass keeps the name and time under which it was seen first (`pipeline._by_known_name`), or
  everything would be scored and reported again on the day the other archive steps in.
- Until December 2026 Snitch could also read from Copernicus (`cdse`) and Google Earth Engine
  (`gee`), with keys. What came from there stays on record. When such an image has to be read
  again, it is looked up in an open archive (`adapters.elsewhere`).

### 4.3 Sentinel-1

1. Only terrain-corrected gamma0 (RTC) is used. Raw GRD would need a calibration chain in the
   app, and an approximate one next to a correct product would be a worse second path. If no
   such image can be had, the site says so.
2. **Radar images are only compared with images from the same relative orbit and pass direction.**
   Backscatter depends on the viewing angle, and mixing orbits is the commonest source of radar
   changes that never happened. One predicate (`pipeline._orbit_reason`) guards every path. The
   orbit is chosen when the site is set up; when the satellites stop using it, that is reported.
   If somebody chooses another one, everything is learned anew, also if a job was just learning or
   an image waiting. Results from the old orbit stay as they are when past images are scored again.
   Battle damage (R9) uses every orbit it knows from before the fighting, each compared with
   itself.
3. **Every radar image is put in its place before anything is learned from it or compared with it**
   (`snitch/registration.py`). The archive works out each image from a strip of some 170 km, with an
   error of up to 40 m that depends on where in the strip a place lies. While the strips are cut alike,
   nobody notices. When they are cut elsewhere everything jumps by up to 60 m, mostly to stay there for
   months: at every wall and every river bank a change that lasts. So each image is compared with the
   average of those before it and moved to where they lie, by a shift that may differ within the site.
   What is new on the ground has no vote in that, nor has chance: an image stays where it is unless
   moving it fits clearly better than moving it the other way would. This takes some ground to go by, so
   around a site of less than 2 km more is read. An image more than 65 m off may not be put right; where
   that is noticed, its alerts carry a caveat. Nobody knows which of the images lies right, so an
   outline can lie some tens of metres beside the place.
   [experiments/](experiments/README.md#5-do-the-radar-images-lie-on-top-of-each-other) has the
   measurements.
4. **An image of other ground is left out.** For three days in 2026 the clock of Sentinel-1D was wrong
   by a fifth of a second, and by then the satellite is 1.2 km further on. Nothing in those images says
   so. Known faults are on a list (§4.4). Any other shows in the picture (`registration.displaced`): the
   image fits the last three of its orbit clearly better 200 m to 1.7 km away than in its place, and
   better there than anywhere else. Fitting badly alone proves nothing, because after a flood or a
   battle no image fits those before it. The image is neither judged nor learned from, and is kept with
   the reason and its picture
   ([measurements](experiments/README.md#9-does-an-image-show-the-site-at-all)).
5. No speckle filter is applied on loading. The activity test (R7) is only valid without one.
   Flooding (R4), battle damage (R9) and forest (R2) average for themselves.
6. An echo below −40 dB is no data. The radar cannot measure that little, and one damaged file is
   enough to mark a whole city.
7. Steep ground is left out (§8.1).

### 4.4 When the satellites change

`snitch/constellation_events.json` lists known changes of platforms and orbits, and can be
edited. A monitor that learned from images on both sides of such an event says so, and its alerts
carry a caveat. An event with `leave_out` is a fault: no image that this satellite took between its
start and its end is used.

---

## 5. Domain model

### 5.1 Terms

| On screen | In the code | |
|---|---|---|
| Site | `project` | An area, a schedule, and one or more methods |
| Method, "what to watch for" | `project_methodology` | A recipe with this site's settings and its own baseline |
| | recipe | A YAML file: sensor, detector, masks, defaults, reference, limitations (§8) |
| | detector | The code that turns an image into a score per pixel (§7) |
| Image | `observation` | One overpass of a site, with how much of it could be seen |
| Result | `run` | What one method made of one image. Never changed once finished |
| Event | `incident` | A place where the ground changed |
| | `sighting` | What one image showed at the place of an open event |
| Alert | `alert` | A moment at which there was news about an event |
| Problem | `diagnostic` | Something that keeps a site from being watched, or makes a result less sure |

A site may run several methods over the same ground. They share the images and nothing else: a
threshold or a baseline for one means nothing to another. The same clearing seen by two methods
is two events.

`kind` of a run: `forward` (a new image), `backtest` (a rehearsal on past images, never alerts),
`reanalysis` (past images scored again; verdicts carry over and nobody is told).

### 5.2 Tables

The schema is at the top of `snitch/db.py`. Times are UTC in ISO 8601, shapes are GeoJSON in
EPSG:4326, and everything people can link to has a `uuid`. A database from an older version is
brought up to date when it is opened.

Which result counts, when an image was scored more than once, is decided in one place:
`db.live_run` and `db.live_alert`. It is the newest, but a look back never takes the place of what
monitoring found. Whoever compares scores with each other asks for results whose numbers mean the
same: those by the same detector whose version begins with the same number (`db.comparable`).

---

## 6. From a new image to a message

| | Stage | What can come of it |
|---|---|---|
| 1 | **Ask** the catalogue for the last 30 days, or further back after an outage (at most 90; that the time before was not watched is said). Images are published days late | No image lately, or source not reachable |
| 2 | **Admit** what this method has not scored yet: right orbit, enough of the site covered. If only part of it is, the neighbouring tile has ten hours from the listing of the first to follow | Turned away with a reason |
| 3 | **Load** the needed bands on the site's grid. A radar image is put in its place at once (§4.3) | Tried again, also at the next checks (§4.1). Left out, if it shows other ground |
| 4 | **Mask** what could not be seen (§8.1). A picture of the whole site is kept either way | |
| 5 | **Gate**: is enough of the site visible? | "Could not see". A normal result, on record |
| 6 | **Align** a photograph with the baseline, if moving it really improves the match | A shift, noted |
| 7 | **Score** every pixel | |
| 8 | **Judge** the scores against the open events (§10) | Nothing, or news about an event |
| 9 | **Illustrate** it: before, after, outline (§13.3), explanation (§12) | |
| 10 | **Store** result, event and alert in one transaction | All of it or none of it |
| 11 | **Tell** whoever should know (§13.4) | |
| 12 | **Look for photographs** of what radar found (§13.3) | None yet. Asked again at the next check |

If a stage fails, the image is tried again. If it fails for good, a failed result says so: a gap in
the history would read as a quiet day.

**Learning what is normal** comes first. A method that needs a baseline reads the one to two years
that end a month before the start (that month is left out, so that whatever is going on right now
is compared with normal instead of becoming part of it). If too few images were clear it goes up to
two more years back. If that is still too few, the site says so and Snitch tries again every week.
If it had been tried once more, with other settings or later years, watching goes on with what was
learned before, and the site says that. After every learning new images are looked for.

**Settings.** `threshold`, `min_mapping_unit_m2`, `consecutive_confirmations` and `exit_ratio`
decide what is reported from the scores; the interface can play other values over the stored
scores at once. All other settings change the scores, so past images have to be scored again. A few
shape what is learned: until Snitch has learned again with them, new images are still scored with the
old ones, and each result says which it was.

---

## 7. The detector contract

### 7.1 Interface

```python
class Detector:
    spec: DetectorSpec          # id, version, bands, units, polarity, reference, settings
    def fit_baseline(self, stack, params) -> dict: ...
    def score(self, target, baseline, params) -> DetectorResult: ...
        # score (float, NaN where nothing can be said), valid, direction, aux, notes,
        # assumptions
```

A baseline is stored as a GeoTIFF with one band per quantity, next to a JSON file that names the
images it was learned from. Fitting works strip by strip, and the images wait on the disk, so that
their number makes no difference to the memory it takes.

### 7.2 Rules

- Pure functions: no network, no database, no files.
- Return a quantity per pixel in the declared units, not a mask.
- NaN in, NaN out. Never fill gaps.
- `score_polarity` says which way means more change. For a probability of "no change", lower does.
- A detector that averages, or that compares with the ground around the site, says how many pixels
  beyond the site it needs (`kernel_radius_px`, `surroundings_px`). It is given them, and nothing out
  there is ever reported.
- One that adds up what several images show, instead of counting them, says in `proof` what makes a
  change certain. The sentences about confirmation are built from it.
- What weakens *this* result goes into `assumptions` and becomes a caveat of the alert. What holds
  on every date goes into `notes`: a caveat printed on every alert is a caveat nobody reads.
- Results change, so the `version` changes. Existing monitors then learn again by themselves.

### 7.3 Summary

Every result keeps in `summary_json` what a list or a chart needs without opening the raster:
percentiles of the score, the score and size of the strongest patch, what was new on this date,
how much was visible and what hid the rest, the direction of change, and the notes.

---

## 8. The methods

A method is a YAML file in `recipes/`. It holds the sensor, detector, bands, masks, baseline
strategy, defaults, where each default comes from (`literature`, `statistical` or `heuristic`), a
reference, and in plain words how the method works and what it cannot tell. A file with a setting
that has no explanation in `recipes.PARAMS`, or no provenance, is refused at start.

**Versions.** When the version of a recipe goes up, existing monitors follow. Settings that
somebody chose stay, except those whose numbers mean something else now. The recipe lists under
`upgrade` what is new in which version (`note`) and which settings start afresh (`reset`). A monitor
goes through the steps it has not seen, and its site says once what has changed.

What is on record stays as it was found, until somebody has past images scored again. The first number
of a version goes up when scores come to mean something else (`db.comparable`). From then on:

- The chart of a site shows the results from before in pale colours, and the small one on the overview
  leaves them out.
- One version alone says when a change happened: the latest that has judged the image of the first
  alert and sees the change on it. If it has never seen that ground without the change, the change
  happened "before" its first image.
- What the new version reports may have been there for years, and the one before it saw it less well
  or not at all. So its alerts say that, until it has confirmed the event. The same goes for what it
  says about an event of the version before in its first 90 days: "has grown" can mean that it sees
  more.
- An event on ground that the new version leaves out ends (§10).

Battle damage judges an image together with those of the last 100 days. Those that another version had
judged, or that the archive did not hand out at the time, are read once more, as company for the next
one, and raise no alerts.

All optical methods and most radar ones share one idea: **compare a pixel with what this very
pixel normally looks like at this time of year, in units of how much it normally varies.**
Comparing two dates mostly finds the season. The seasonal curve is in `snitch/seasons.py`.

| | Recipe | Question | Images to confirm |
|---|---|---|---|
| R1 | `vegetation_loss_optical` | Has vegetation been cleared or damaged here? | 2 |
| R2 | `forest_disturbance_radar` | Has forest been cut or disturbed, even under cloud? | by probability, 2 at least |
| R3 | `burn_severity_optical` | Has this area burned, and how badly? | 1 |
| R4 | `flood_radar` | Is this area flooded? | 1 |
| R5 | `water_extent_optical` | Is this lake, reservoir, river or pond changing size? | 1 |
| R6 | `construction_optical` | Is something being built here? | 3, or 1 if radar agrees |
| R7 | `site_activity_radar` | Has anything changed at this facility, whatever it is? | 2 |
| R8 | `general_change_optical` | Has anything at all changed here? | 2 |
| R9 | `battle_damage_radar` | Which parts of this town have been destroyed since the fighting started? | 2 |

**R1. Vegetation loss** (`harmonic_residual`). How much of its green the ground has lost, against what grows
there on that day of the year. From about two years of photographs (up to four where they show too little)
every pixel gets a yearly wave for NDVI and one for NBR. A new photograph is held against it in two ways,
and both indices have to show the loss: how many times further below the wave it lies than the ground
normally strays, and what share of the green is gone. The score is 3 where three times the usual spread
*and* a quarter of the green are missing. What the middle of all green ground lost that day, up to 15 %, is
taken for drought or haze and left out. Ground with a usual NDVI below 0.25 has nothing to lose.

A seasonal curve for every pixel, and a change as what lies far below it on image after image, is the idea
of CCDC (Zhu & Woodcock 2014, [doi](https://doi.org/10.1016/j.rse.2014.01.011)). CCDC fits its curves again
with every image. Snitch fits once, so that nothing that is being watched can slowly become normal. Up to
version 1.1 the curve had a trend, and went on along it for years. The rest is Snitch's own, chosen on 36
places and then held against 15 others
([experiments](experiments/README.md#12-does-vegetation-loss-tell-a-felling-from-the-seasons)):

(version 1.1 → 2.0)

| | Ground marked on the average photograph | Confirmed places a year on 10 km² | Ground ever confirmed |
|---|---|---|---|
| 12 places on six continents, on ground where nothing is known to have gone | 15 → 1.0 % | 81 → 21 | 48 → 7.7 % |
| 16 squares of tropical forest, drawn at random, real losses included | 14 → 1.2 % | 89 → 19 | 44 → 6.0 % |
| 8 of forest elsewhere, real losses included | 14 → 0.1 % | 64 → 0.7 | 33 → 0.4 % |
| 6 of fields, real losses included | 10 → 0.2 % | 82 → 4.7 | 47 → 1.5 % |

Of the places that it confirmed in the random squares of forest 75 % (55 to 96 %) were real losses. That was
judged on photographs by two AI agents, one of whom had written the rule. Neither was told what any rule had
said about a place. In pasture, fields and orchards most of it is what farmers and seasons do. Of the
clearings in natural forest it finds 99 of 100 at some time, but the rule was chosen on those squares. Among the
twelve others only two plantations have clearings. There it finds 80 of 100, and version 1.1 found all. Where it
is weak:

- *Trees that shed their leaves on another day each year.* In a rubber plantation in Cambodia nearly half of
  the ground was confirmed as lost at some time. A spread by the time of the year would take three quarters
  of the wrong places away, and 19 % of the real ones with them ([one planned
  test](experiments/README.md#13-a-fair-test-does-it-help-to-know-the-season)). So it was left out.
- *A plantation in Sumatra.* Half of the clearings there were found, and a fifth of their ground was outlined.
  Why is not known. It had 22 photographs to learn from, fewer than any other place with clearings.
- *Dry forest in a dry year.* In one of five squares in Bolivia 38 % of the forest that stood was confirmed as
  lost at some time, nearly all of it between July and October 2024.
- *The outline.* Where the usual spread is large, the threshold can cut through the middle of a clearing. In
  14 squares of forest nine tenths of the hectares cleared were outlined, in a dry forest in Bolivia half.
  Drawing the outline on to 0.7 of the threshold took in more that was wrong than right ([another planned
  test](experiments/README.md#15-how-much-of-a-clearing-does-vegetation-loss-outline)). Instead the alert
  says how much ground right beside the outline reached that level.

**R2. Forest disturbance** (`radd_probabilistic`). After the RADD alerts by Reiche et al.
([2018](https://doi.org/10.3390/rs10050777), [2021](https://doi.org/10.1088/1748-9326/abd0a8)). Each pixel
is compared with its own past in both polarisations. What moved the echo of the whole forest that day is
taken out as weather. Every image gives odds that the trees are gone, and images add up by Bayes' rule. In
the papers a pixel is flagged from 0.75, shown as unconfirmed from 0.85 and as confirmed from 0.975, or
dropped after 90 days. Snitch confirms from 0.975 too, but reports from 0.75, or nothing could be reported
on the first image (see "one image proves little").

These steps are Snitch's own. Each was held against the published one on the same clearings
([experiments/](experiments/README.md#1-does-forest-radar-find-clearings)):

- *Averaged over 150 m.* The echo of a clearing falls by some 1.7 dB in the middle. Standing forest scatters
  by 0.9 dB over 50 m and by 0.4 over 130 m.
- *Both polarisations add up.* In the paper the clearer one counts. That finds hardly more, and reports four
  times as many places for nothing.
- *A clearing sends 2 dB less back,* where the paper expects four times the usual spread. Where the spread
  is large, that would ask for more than a clearing gives.
- *One image proves little, and what it showed fades.* However low the echo, a single image makes it no
  likelier than 0.84. What was seen loses half of its weight in 60 days, instead of being dropped after 90,
  because grass, trunks and young trees bring the echo back.
- *What tells the weather* is the median of all ground that is forest on the land cover map of the year
  before, here and two kilometres around, except where the trees are certain to be gone.
- *A second look.* What was just felled would pull that median down and hide itself. So what lies 1.5 dB
  below the rest is left out, with the 70 m around it, and the median is taken again, three times. For the
  same reason the method remembers what was felled around the site, and not only on it. If all of the forest
  went at once, it could not be told from a drought or frost. The site then shows a warning (`WHOLE_FOREST`)
  as soon as its forest returned 1.5 dB less than usual on three images in a row. In 1,958 images of
  standing forest that happened once, in the Congo, and there it had in fact been felled.
- *A large site has more than one weather.* A shower over one part of it looked like felling there. On a
  site of more than some 5 km the median is taken once in every kilometre, of the forest within 2.5 km, and
  may lie 0.4 dB from that of the whole at most: else forest that is felled as a whole would hide itself
  again.
- *Nothing under half a hectare* is reported, in the paper 0.2.

Ground that is no forest on that map is left out, and a site without any forest says that it cannot be
watched this way. Twelve images of the past are enough; 24 were not better.

It was tried on 19 squares of 5 km, in which Sentinel-2 photographs show when each spot was cleared. Learned
from images until April 2023, watched from June 2023 to December 2026. A clearing counts as reported once a
fifth of it is, or half a hectare.

| | Clearings | on the first image | within three | ever | confirmed |
|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6), over 10 ha | 28 | 100 % | 100 % | 100 % | 96 % |
| 2 to 10 ha | 87 | 86 % | 93 % | 97 % | 89 % |
| 0.5 to 2 ha | 292 | 57 % | 68 % | 78 % | 69 % |
| Felled elsewhere (L1, M1, C1, K1), over 10 ha | 35 | 94 % | 97 % | 97 % | 97 % |
| 2 to 10 ha | 59 | 85 % | 90 % | 90 % | 95 % |
| 0.5 to 2 ha | 167 | 64 % | 74 % | 77 % | 84 % |
| Burnt, Peru (U1, U2), over 10 ha | 18 | 78 % | 83 % | 100 % | 100 % |
| 2 to 10 ha | 57 | 46 % | 61 % | 100 % | 100 % |
| 0.5 to 2 ha | 279 | 34 % | 42 % | 90 % | 90 % |
| Dry forest, Bolivia (G1, D2, V0 to V2), over 10 ha | 22 | 95 % | 95 % | 95 % | 95 % |
| 2 to 10 ha | 55 | 80 % | 84 % | 91 % | 93 % |
| 0.5 to 2 ha | 124 | 44 % | 59 % | 77 % | 70 % |
| Rubber, Cambodia (K2), over 10 ha | 12 | 58 % | 58 % | 58 % | 75 % |
| 2 to 10 ha | 20 | 50 % | 55 % | 55 % | 65 % |
| 0.5 to 2 ha | 35 | 54 % | 66 % | 66 % | 86 % |
| Plantation, Sumatra (R1), over 10 ha | 13 | 23 % | 23 % | 23 % | 23 % |
| 2 to 10 ha | 23 | 9 % | 9 % | 9 % | 9 % |
| 0.5 to 2 ha | 35 | 11 % | 11 % | 11 % | 11 % |

On 10 km² of forest that still stands it reported two to six places a year for nothing, of which up to 2.5
were confirmed, most of them where forest burnt in Peru. The published method, followed through the same
images, found no more clearings in all (a few more, though later, in rain forest that was felled outside
Pará). On the squares that had no part in choosing the rule it reported two and a half to three times as many
places for nothing. What still stands is known from photographs, and not surely: a blind look at some of the
places showed that forest in the Congo had been felled after all, and that some places are excused which had
not changed. The version before 2.0 had never seen real images, and came to about 130. On two squares of 15
km it came to 2 and 4 places a year on 10 km², and the published method to 16 and 15. In Pará the archive has
gaps of up to four months in 2023 to 2025, and nothing can be reported in a gap. In Sumatra the map takes
most of the plantation for fields, and Snitch does not watch those.

**R3. Fire** (`dnbr`). The drop of the Normalized Burn Ratio below its seasonal curve, times 1000;
100 is the lower limit of "low severity" (Key & Benson 2006). The ratio alone cannot tell fire from
a vineyard drying out in August or a lake filling up, so burnt ground must also have lost a fifth
of its near-infrared. The seven severity classes can be edited.

**R4. Flooding** (`s1_ratio_flood`). Backscatter after and before, both in decibels and averaged
over 50 m; 1.25 as recommended by UN-SPIDER. The ground must also lie two of its own normal
spreads below its history (DeVries et al. 2020,
[doi](https://doi.org/10.1016/j.rse.2020.111664)). Ground steeper than 5° or more than 15 m above the
nearest stream is left out. `otsu` derives the threshold from each image instead (Otsu 1979).

Frost and drought darken all ground, and a flood over a good part of a site moves its median as well.
Told apart badly, the larger a flood is, the smaller it looks. So the weather is the median change of
the site and two kilometres around it, with the hills that no flood reaches and without what is under
water, and at most 2.5 dB are taken off for it. The median is taken twice, with open water and without
(see below), and what takes off less counts. Tried on squares of 2 km below the Kakhovka dam that
broke in June 2023, and on the Platte River in Nebraska in spring 2019
([experiments/](experiments/README.md#7-how-much-of-a-large-flood-is-marked)). Of the ground that the
published limits take for water if nothing counts as weather, so much is marked in version 2.0 and now:

| Of the square, water by those limits | Kakhovka, 2.0 | now | Platte, 2.0 | now |
|---|---|---|---|---|
| 2 to 20 % | 66 % | 85 % | 74 % | 80 % |
| 20 to 35 % | 31 % | 69 % | 31 % | 76 % |
| 35 to 50 % | 13 % | 63 % | | |
| over 50 % | 1 % | 27 % | | |

*Those limits do not see all water.* Held against photographs, 61, 43, 22 and 18 % of the new water was
marked in four floods that had no part in making the method, and 11 to 37 % on six dates at the Platte
([measurements](experiments/README.md#16-how-much-of-a-flood-is-marked-elsewhere-and-what-if-it-covers-everything)).
Where 5 to 20 % of the ground is newly under water it was 18 %. So no mark is no proof of dry ground, and the
description says so.

*Too dark to tell.* A flood over nearly all of the land in sight looks like frost. So the method remembers how
far the darkest of the images from which it learned lay below the usual, asked of the land alone and of all
ground, whichever fell less. If a new image lies 2.5 dB or more below, and lower than any of those, a message
says that this is frost, a drought or a large flood, and that radar cannot tell which (`TOO_DARK_TO_TELL`).
It would have come in two of those four floods, and without a flood at one of 22 places.

*Open water tells nothing about the weather.* The wind roughens it, and its echo rises and falls by
several decibels. By the sea a flood on a calm day could stay unseen, a wood could seem to be felled in a
storm, and a harbour did look busy. So R2, R4 and R7, and the radar of R6, take the weather from the land. Open
water is ground whose usual echo in VH lies below −20 dB and whose echo in VV has varied by more than 1 dB:
dry sand is as dark, but no wind moves it. At seven places where water covers 50 to 70 % of the ground, what
was taken for weather had been wrong by 1 to 2 dB in VV and by 0.1 to 1.3 in VH. Now it is less than 0.4 and
0.3 ([measurements](experiments/README.md#10-does-the-wind-on-open-water-pass-for-the-weather)). Fields that
are under water for a part of every year are hard for this method all the same: near Valencia, in the last
months of 2024, it marked a quarter of the new water.

**R5. Water extent** (`mndwi_extent`). Water is where MNDWI is positive (Xu 2006,
[doi](https://doi.org/10.1080/01431160600589179)). The score is water gained minus water lost, as a
share of what is normal on that day of the year; 10% by default. Shores that always move do not
count.

**R6. Construction** (`builtup_dual`). Built-up index together with visible brightness (Zha et al.
2003, [doi](https://doi.org/10.1080/01431160304987)), and same-orbit radar within six days, scored
apart. If both agree, one image is enough. At 10 m this finds building sites, not buildings.

**R7. Site activity** (`wishart_omnibus`). The omnibus likelihood-ratio test for equal covariance
on unfiltered dual-pol radar (Conradsen et al. 2016,
[doi](https://doi.org/10.1109/TGRS.2015.2510160)). The threshold is a false-alarm rate per pixel,
0.01 by default, and every result states how many pixels should cross it by chance. Two corrections
make this hold on real ground: the shift of the scene as a whole (frost, wet soil) is taken out
first, that of open water apart from that of the land, and the statistic is divided by how much more than
speckle a pixel varied during the baseline. In a town at peace (Uzhhorod, three periods) it confirmed 9 to
16 places a year on 10 km², in five ports 6 to 13.
Held against photographs, 37 of the 38 places of 2026 had changed more than four in five like patches
of the town, but 27 of them had done so the year before too. In 2022 and 2023 it was 13 of 21, and 10
([experiments/](experiments/README.md#8-what-do-battle-damage-and-site-activity-mark-in-a-quiet-town)).

**R8. General change** (`seasonal_distance`). The distance from the seasonal curve in six bands
together, each in units of its own spread, as in COLD (Zhu et al. 2020,
[doi](https://doi.org/10.1016/j.rse.2019.03.009)). One band alone cannot raise an alert, and
neither can a shadow, which darkens all bands alike. This replaced IR-MAD between two dates, which
marked most of a site as changed on every image.

**R9. Battle damage** (`pwtt_damage`). The Pixel-Wise T-Test (Ballinger 2025,
[doi](https://doi.org/10.1016/j.rse.2025.115025)): how far the echo of a pixel lies from its mean in
the twelve months before the fighting, measured by how much it varied then, and averaged with its
surroundings of 50, 100 and 150 m, on ground that was built up. The steps are those of the published
program, which only runs in Google Earth Engine; `snitch/pwtt.py` lists them. Three things differ:

- **There are two tests, and the larger result counts.** The program averages the images of two
  months, to map all damage up to a day. As a monitor that is slow and restless: destruction showed
  after 30 to 60 days, and because the average goes on wandering, there was news on 43 of 44 dates in
  a city where nothing had happened (Denver).
  - *The newest image by itself* goes through the published steps. A street that burnt down
    yesterday stands out at once.
  - *What lasts* is the mean of the last 3, 5 and 8 images from every orbit, and then of all orbits.
    Shelling moves the echo of a neighbourhood by no more than the weather does, but it stays there,
    and the weather does not. What the town as a whole has in common is taken off, up to one usual
    spread, one image counts for three spreads at most, and images older than 100 days do not count.
    This part is Snitch's own. The numbers in it were tried on the towns below
    ([experiments/](experiments/README.md#3-which-average-and-which-limit)).
- **Every orbit is compared with its own past, and one confirms the other.** The program does the
  first too, but then takes the largest value of all. Two orbits can pass within hours, with the same
  rain on both images, so only images at least three days apart count. And one side may not show what
  the other does: of the burnt ground in Talent that stood out reliably, less than half did from both
  (2.9 of 7.4 ha). So the third image from one side confirms as well, whatever the others show (§10).
- **The images and the map of built-up ground are others:** gamma0 corrected for terrain instead of
  sigma0, and one land cover map for the year before (§8.1) instead of the mean of Dynamic World.

An orbit is used if it has shown at least 70% of the ground twelve times before the fighting. With so
few images chance marks about twice as much, and below 20 the result says so. Ground that it has not
shown that often does not count as visible on its images, or "no change" would be said about ground
that nothing is known of. If images from before cannot be read, Snitch watches with the orbits it
knows, says which one is missing, and tries again every week. The day on which the fighting began is a
day at the place, by the sun: in the far east it begins when it is still the afternoon before in
Greenwich, and an image of the first ruins must not end up among those from before.

What it finds was tried on real images, night by night through the whole of §6. Five towns that were
shelled, each a square of some 4 km, and how much of the built-up ground was ever part of a confirmed
alert:

| | Fought over | The newest image alone (version 2.0) | Both tests (3.0) |
|---|---|---|---|
| Gaza City | since October 2023 | 3% | 95% |
| Bakhmut | until May 2023 | 5% | 66% |
| Marinka | since March 2022 | 11% | 64% |
| Rubizhne | until May 2022 | 3% | 38% |
| Popasna | until May 2022 | 3% | 37% |

The averages need weeks to months: half of what is marked in Rubizhne in the end was marked a month after
the fighting was over there, and in Popasna two to three months after.

Which house was hit when is not known there, only that these towns lie in ruins. In Santa Rosa
(October 2017) and Talent (September 2020) wildfires burnt down parts of a town, and photographs of
before and after show which:

| Destroyed area | How many | Seen on the first image, 2 to 4 days later | Confirmed in the end | After |
|---|---|---|---|---|
| over 10 ha | 7 | 6 | 6 | 10 to 14 days |
| 2 to 10 ha | 8 | 5 | 7 | 10 to 38 days |
| 0.5 to 2 ha | 22 | 3 | 9 | 10 to 52 days |

Of all the ground that burnt, 64% was part of a confirmed alert in the end in Santa Rosa and 81% in
Talent (version 2.0: 18% and 28%). Of the ground that was marked, 70% and 42% had burnt. The rest
lies around it, because the averages are taken over circles of 150 m.

And what it marks where nothing was destroyed:

| | Built up | Confirmed places a year, per 10 km² | Dates on which somebody is told something |
|---|---|---|---|
| Amman 2024 | 15 km² | 4 | 26 of 95 |
| Chernivtsi 2022–23 | 14 km² | 4 | 39 of 177 |
| Ternopil 2022–23 | 12 km² | 7 | 41 of 131 |
| Uzhhorod 2022–23 | 13 km² | 8 | 60 of 179 |
| Suceava 2022–23 | 10 km² | 9 | 54 of 177 |
| Uzhhorod 2020–21 | 21 km² | 10 | 113 of 359 |
| Uzhhorod 2026 | 21 km² | 15 | 68 of 232 |
| Louisville 2019 | 15 km² | 8 | 19 of 25 |
| Denver 2019 | 16 km² | 10 | 20 of 44 |
| Minneapolis 2019 | 16 km² | 10 | 17 of 27 |
| Phoenix 2020 | 16 km² | 15 | 23 of 27 |

The newest image alone comes to 3 to 10 places, 6 on average. Both tests together come to 9.

In two of these towns the places were held against photographs. At roughly half of them, a quarter by a
stricter measure, something had been built or cleared. At the others nothing stood out, and some look
like winter weather
([experiments/](experiments/README.md#8-what-do-battle-damage-and-site-activity-mark-in-a-quiet-town)).
The test sees that something changed, and not what. And what changes in a town adds up over the years.
So this is a method for a town where there is fighting, not for one that might see some.

All of these towns had a part in choosing the averages. So the method was shown seventeen others
afterwards: seven destroyed ones, named beforehand, and ten quiet ones of 30,000 to 500,000 people,
drawn at random
([experiments/](experiments/README.md#14-does-battle-damage-do-elsewhere-what-it-did-in-its-own-towns)).
It does worse there:

- *Destroyed:* 94% of the ground in Khan Yunis and 62% in Mariupol, but 32% in Siverskodonetsk, 24% in
  Soledar, 21% in Volnovakha, 11% in Izium and 4% in Lysychansk. In the middle that is 24%. With the
  newest image alone it is 2%.
- *Quiet:* 2 to 19 confirmed places a year on 10 km². In seven of the nine that could be judged, 1 to 8%
  of the ground was marked at some time. In one in the west of China it was 21%, and in one in Senegal
  25%. Quiet only means that nobody fought there. On half or more of the marked ground in the first,
  photographs show a village pulled down, a new park and new buildings, and on a third of it in the second
  new houses. On the rest nothing is to be seen. Part of it comes and goes with frost or rain, because
  the method compares with the whole year before, and knows no seasons.

Whether a town was destroyed shows best in how much ground is marked: of the 63 pairs of a destroyed and
a quiet town it is more in the destroyed one in 55, and with the newest image alone in 42.5. The number
of confirmed places tells little, and how often there is news tells nothing. So the text of every alert
says that it is no proof.

Heavy rain, frost and wet snow move the echo of a whole town. In the test of the newest image, taking
such a shift out, as R4 and R7 do, would be a mistake, because mass destruction is one as well: where
the fire had razed three quarters of a neighbourhood, the share of it that is marked fell from 91% to
29%, and what still stood was marked instead. So a result only says when the town as a whole returned
1.5 dB more or less than before the fighting, and an image from some days later tells which it was.

### 8.1 Masks

Two questions are kept apart. *Could this date be seen?* (cloud, shadow, snow, missing data)
decides whether a date is scored. *Can this ground ever be scored?* (slope, height above the
river, permanent water, no buildings) is the same on every date; it makes the watched area smaller,
and never makes a clear day look cloudy.

| Mask | |
|---|---|
| `clear_sky` | Learned from the site: what each pixel looks like in clear weather. Cloud and smoke brighten blue at least as much as red, cleared ground turns red far more than blue. After Tmask (Zhu & Woodcock 2014) and Hagolle et al. 2010. It finds the thin cloud the classification misses, and gives back the bright roofs the classification takes for cloud. A drought turns a whole site pale and red, and the smoke of its fires with it, so what the site did as a whole is taken out first. Ground without any blue in the light of day was not seen either: under dense smoke, the correction for haze that comes with the images can take off more than there was. White ground is a cloud until an earlier image shows the same. The last three that showed 30 % of the site are asked, and besides them the last three from days with less than 40 % cloud on the whole tile, however little those showed: a white hall over most of a small site would hide it for good otherwise ([measurements](experiments/README.md#11-is-it-a-cloud-or-has-the-ground-turned-white)) |
| `scl_shadow` | Cloud, cirrus and shadow from the classification that comes with Sentinel-2 |
| `snow` | The snow class, or a snow index above 0.4 on ground that is bright |
| `slope`, `hand` | Steep ground, and ground high above the nearest stream |
| `water_permanent` | An optional layer |
| `built_up` | Ground that was not built up in the year before the fighting (R9) |
| `trees` | Ground that was no forest in the year before the images end that the method learned from (R2) |
| `reference` | Ground of which this radar orbit has shown too little before the fighting (R9) |

Terrain comes from the Copernicus elevation model (`snitch/dem.py`): public files on AWS of 30 m, of
90 m for the countries that are left out of those, and sea where there is neither. The model includes
trees and houses. Close up every edge of a wood is therefore a cliff, and a tenth of the flattest
flood plains would be "steep"; seen from afar, at the 90 m the published rule was made with, the
walls of a narrow valley reach down onto its floor. Only a hillside is steep in both views, so the
gentler of the two counts. If the elevation cannot be read, the site says so and asks again ten
minutes later; until then nothing is left out.

Built-up ground and forest come from the yearly land cover maps by Impact Observatory, Esri and
Microsoft (`snitch/landcover.py`): 10 m, since 2017, public files on AWS. Where a map for the year is
not out yet, the last one before it counts. A site without any built-up ground cannot be watched for
battle damage, nor one without trees for forest disturbance by radar, and both say so. The map takes
young growth for forest too, some plantations for forest and others for fields, and is slow to see that
a forest has gone. Of the ground cleared half a year before or longer it still called a third "trees" at
the middle one of seven of the places above, and all of it at the worst.

Every image keeps how much of the site each mask took away, and the interface shows it.

---

## 9. Knowing whether anything could be seen

### 9.1 The gate

A date on which less than `min_valid_fraction` of the site (70%) was visible is not scored. It
does not become a weak alert, it becomes a visible gap. What could be seen is always rounded down:
69.7% must not read as the 70% it falls short of.

Whether a site can still be seen is judged when the last of the waiting images has been looked at,
not after each of them. Otherwise every site would begin, and return from every outage, with
the news that nobody has seen it for weeks.

### 9.2 Problems

A problem is kept as one open record that says since when, not as one warning per cloudy day, and
is closed when it is no longer true, or when no method that is on is affected by it any more. An
`error` means that something is not being watched. A message goes out about it, and nobody can dismiss
it: it is over when it is over. Titles and remedies are in `explain.DIAGNOSTICS`.

| Code | |
|---|---|
| `NO_ACQUISITION` | The catalogue has no new image of this site |
| `NOT_WATCHED` | Snitch was off, or the site paused, for longer than it makes up for |
| `ACQUISITION_OVERDUE` | No image has shown enough of this site for three expected visits (at least 15 days, at most 30). How often radar comes by is read from the images so far |
| `LOW_VALID_FRACTION`, `PERSISTENT_OCCLUSION` | The last image, or three and more in a row, were too cloudy. An image that ends inside the site is not counted |
| `ORBIT_MISMATCH` | No radar image from the chosen orbit |
| `BASELINE_TOO_SHORT` | Few images to learn from: a warning, or an error if they were not enough to learn at all. Also that a site has no forest or no buildings for the method to watch |
| `RADAR_MISSING` | "Construction" has no radar images to check its finds against |
| `SOURCE_UNREACHABLE`, `ADAPTER_FALLBACK` | No source answered, or only the second one |
| `RUN_FAILED` | A job failed for good. An error only if the site is not watched without it, so not for a look at past years, nor for one image when a newer one was scored |
| `NOTIFICATION_FAILED` | A channel does not deliver |
| `VISION_MODEL` | The vision model does not describe changes (§12.2) |
| `WORKER_DOWN`, `WORKER_STUCK`, `DISK_LOW` | Nothing is watched any more (§17) |
| `SERVER_DOWN` | The pages cannot be opened; the sites are still watched (§17) |
| `SCHEDULE_INVALID` | The schedule cannot be read |
| `AREA_EXCLUDED` | The method's terrain rule leaves part of the site out |
| `WHOLE_FOREST` | On three images in a row the forest of a site as a whole returned 1.5 dB less than usual. That is a drought or frost, or all of it has been felled at once, and radar cannot tell which (R2) |
| `TOO_DARK_TO_TELL` | An error, though the site is being watched: it is darker, as a whole, than on any image that "Flooding" learned from. That is frost, a drought or a flood over most of the land, and no alert may come of it (R4) |
| `METHOD_UPDATED`, `MASK_UNAVAILABLE` | Good to know |
| `MISREGISTRATION`, `SATURATION`, `DETECTOR_ASSUMPTION`, `PROVENANCE_DISCONTINUITY`, `BASELINE_SPANS_CONSTELLATION_EVENT` | A result is less sure |

### 9.3 Caveats

What makes one alert less sure stands on that alert, in a list too and never behind a click. In
addition to the last row above: cloud within 200 m of the change on that date, a site that was
hidden before, a source that stepped in.

### 9.4 The state of a site

Each site has one state, worked out and not assumed: being watched, learning, blind, not being
watched, not started, paused. In the list of sites those that are not being watched or cannot see
come first, whatever has changed at the others. A site also counts as learning while a new version of
its only method learns anew, because its new images wait for that.

---

## 10. Alerting

A threshold crossing is not an alert. The unit is the event: a place where the ground changed.
Each scored date is compared with every open event, and that event was, on that date,

- **seen**: a patch above the threshold stands on its ground,
- **faint**: below the threshold, but above the lower bar for calling it over,
- **hidden**: too much of its ground was masked to say anything,
- **gone**: its ground was visible and looked normal,
- **not judged**: the method leaves this ground out for good.

1. **Size.** Connected patches smaller than `min_mapping_unit_m2` do not count. A date is judged by
   the highest level at which a patch of that size still stands, not by its most extreme pixel.
2. **Hysteresis.** An event opens at `threshold` and goes on down to `threshold × exit_ratio`
   (upside down for probabilities), so that it does not flicker.
3. **Confirmation.** An event is confirmed when *the same ground* stands on
   `consecutive_confirmations` clear dates in a row. Two different specks of noise do not confirm
   each other, and a cloudy date neither confirms nor breaks the row. Each piece of ground looks
   back for itself, over up to 40 images where clouds were in the way, whatever else goes on at the
   site. R2 and R6 have their own rules. In R2 only the ground that is certain is confirmed: a clearing
   whose first half is certain is a confirmed event, and what was cut last is not yet part of it.
   R9 uses the images from every radar orbit, and there two more things count. Two orbits can pass
   within hours, and then one night of rain is on both images: only images at least three days apart
   confirm each other (`alerting.SAME_WEATHER`). And radar sees a wall from one side and not from the
   other: one image more than usual, all from the same orbit, confirms as well, whatever the other
   orbits show in between.
4. **Places.** A patch belongs to the event it overlaps, or to one less than 250 m away; otherwise
   it opens a new one. More than eight new places on one date are one widespread event. An event
   ends when its ground has looked normal for `alerts.cooldown_days` (45). One that was never
   confirmed ends after as many normal dates as it would have taken to confirm it, two at least.
   Every part of an event ends in the same way, and what happens on that ground next is news.
   Otherwise a night of frost that marked a whole town would hide all that is destroyed there later,
   for as long as a single block of it lies in ruins. A radar orbit that never showed an event cannot
   say that it is over, unless none of those that did has come by for a month (`alerting.LOST`).
   An event also ends, and at once, when the method does not judge its ground any more, because a new
   version or another setting leaves it out: a field that a new map does not call forest, say. No
   image would ever show it there again, and it would stay open for good.
5. **News.** An alert is raised when an event opens, is confirmed, grows, or rises to high severity
   or past a bar that somebody has set for messages. Growth is new ground that has been seen often
   enough and is at least a tenth of what was known, or new ground seen once that is at least as
   large as all of it. Everything else is recorded and stays quiet. Whether anybody gets a message
   is decided in §13.4.
6. **Severity** is how unusual this is *for this site*, by strength or by size: above 90% of the
   dates before the event began is medium, above 99% high. With fewer than ten such dates, size
   alone decides, and what an earlier version of the method measured counts only if its numbers mean
   the same (§5.2). An event keeps the worst it has been, and one that stays as it is stays as severe
   as it is. New ground counts for it once it is confirmed. A look back adds dates to compare with, and
   the same change can be more unusual than it had seemed. That is no news: nobody is told that a change
   "is now high severity" when all that has changed is what is known about the site. Only somebody who
   was told nothing before, because it had seemed too small, is told now, and why.

The newest alert stands for the event, on screen and in messages. Growth that one image showed and
the next one did not is the exception: a cloud's shadow must not double a clearing for good
(`alerting.speaks_first`).

A verdict (real change, false alarm, not sure) is about the event and silences it. If the event
grows, there is new ground to look at, and it comes back for review. "Not sure" and "false alarm" also
come back when later images confirm the event: what was right about one image of wet snow is not right
about rubble. Every verdict can be undone.

A verdict is given for an alert, and counts for what that alert showed. If one of those two things
has happened since, it is refused, and the page shows the event as it is now. Otherwise a list that
was opened in the evening could silence what grew over night (`alerting.decide`).

A date that raised nothing says why: below the threshold, too small, waiting for confirmation, a
known event going on, or not visible.

Late images are judged by what was known, and past images can be scored again as a whole. One pass
uses one set of settings, those saved when it begins; what is saved while it runs is for the images
to come, or for the next pass. The events are then rebuilt. Verdicts, notes and what people were told
carry over by place and time, also a verdict given while the pass runs, or afterwards on a page that
still shows the old event. Growth that was there when somebody gave their verdict does not ask for
another one.

---

## 11. Where it is calculated

On the computer that Snitch runs on, and nowhere else. The network is most of the waiting, so long
jobs read three images at a time.

Until December 2026 Google Earth Engine could take over a part of it, and battle damage could not do
without. That never fitted. Snitch has one password and no users (§2), while an account there belongs
to one person. Everybody who opened the page, and the worker every night, calculated in the name and
at the expense of whoever had entered the key. When that key expired, or its budget was used up, sites
went unwatched. A result from that time still says where it was worked out.

---

## 12. Explanations

### 12.1 The sentence that is always there

Put together from the numbers, without a model. It says what is new, how much changed and in how
many patches, what that looks like and by which numbers, what was compared with what, how unusual
it is for this site, how much could be seen, and what makes it less sure. For example, from a real
clearing in Velasco, Bolivia:

> Seen on 2 clear images in a row, so this change is now confirmed. 199 hectares (22.2% of the site)
> changed, in 24 patches, the largest 185 hectares. Another 99.7 hectares right next to them lost nearly
> as much, so all of it may be larger than the outline. It looks like vegetation that was cut down, burnt
> or dried up: 60% of its usual green is gone, NDVI fell by 0.41, NBR fell by 0.52. Compared: the image of
> 22 Dec 2026 with what was normal here from 27 Dec 2024 to 22 Nov 2026. This is the strongest change on 3
> dates at this site. 98% of the site could be seen that day. There was cloud or cloud shadow within 200 m
> of this change on that date. A thin edge the cloud mask missed can look like a change.

The third sentence is there because "Vegetation loss" can leave out a part of a clearing: the threshold cuts
through it (§8, R1). It names ground that is connected with the outline and stays below the threshold, but above
the level at which an event ends, if there is at least a quarter as much of it.

### 12.2 A vision model, optional

If one runs on this computer or in its network, with Ollama for example, it gets the pictures and the
sentence above and may add a description. That is shown apart, labelled as unverified, left out of
exports, and cannot change severity, confidence or whether an alert is raised. Snitch has no key to
show, so services that want one do not answer it. When it does not answer, that is a problem on the
page, the alerts go out without it, and it is not asked again for half an hour.

---

## 13. Screens and messages

### 13.1 Screens

| Path | |
|---|---|
| `/` | Which sites are watched and which are not, and the events that need a decision, worst first |
| `/events` | All events with filters; verdicts for one or several, with undo |
| `/alerts/<uuid>` | One event: is it real? Before and after, where, when it happened, every image of that ground, who was told |
| `/projects/<uuid>` | One site: map with the picture of any date, a chart per method, `…/images`, `…/settings` |
| `/runs/<uuid>` | What one method made of one image, with all ground that differed on it, news or not |
| `/new` | A new site |
| `/settings` | Messages, access, sources, storage |

"To review" is what is worth a person's time, by the same rule that decides about messages (§13.4).
What only one image shows so far, and is small, is listed apart as "early".

**When it happened** is not the day of the first alert. It lies between the last image that clearly did
not show the change (less than a fifth of its ground above the threshold) and the first one since then
that did (more than half of it). For that, the page goes back through every result there is, so looking
back over past images can date ruins that are years older than the site in Snitch.

Battle damage needs another way (`snitch/dating.py`), because it is often found in the average of several
images, weeks later. The change is what all images since the first alert have in common. Each image
from before is asked how much of that it shows already, and only those from one orbit are asked, because
radar may see a wall from one side and not from the other. They are split where they divide best into
images without the change and images with it. It "most likely" happened between the last one that
clearly lacks it and the first that clearly has it, and the more the images scatter, the more it takes
to be clear.

Forest radar needs a third. Felled trees that lie there can return as much as standing ones, so an
image without a clearing proves nothing. Photographs had shown bare ground before the last such
image for 80 of 118 clearings in burnt forest, and for 33 of 247 others. So a photograph has to say
until when the trees stood (§13.3). If there is none, the page only says before which radar image it
happened.

Every screen says within half a minute when the server does not answer. A page that was left open
must not go on claiming that a site is being watched. Snitch answers in JSON, also about its own
faults, so anything else comes from a proxy or a page about maintenance and counts as no answer.

Lists refresh by themselves, except while somebody has selected something or opened further pages.
What was decided on a page keeps its place there. If the session ends, the page waits behind the
sign-in with everything that was typed.

### 13.2 A new site

Three steps on one page: *where* (draw, load a GeoJSON or KML file, or look up a place), *what to
watch for* (the questions of §8), *name*. Snitch shows how often the satellites really saw this
area and, for radar, from which orbits. Watching starts right away, with the published defaults.

All the ground that an outline encloses counts, on both sides of a point where its lines cross. One
with more than 10,000 corners is thinned out, by ten metres at most, which is one pixel.

Trying a method on past images and choosing another threshold comes later, in the settings of the
site. There the real alert rules are played over the stored scores: how many events there would
have been, how many confirmed, and on which dates somebody would have been told.

### 13.3 Pictures

- Before and after always have the same colours, from one range of values per site. Two pictures
  stretched one by one make change up.
- "Before" is the clearest recent image from before the change began, not simply the last one. Only
  images that this method has scored, or learned from, are known to be from before. One that another
  method could read and this one could not yet may show the change already, and two pictures that
  look the same make a real change look like a false alarm.
- The change is outlined, not covered. A gap that the line itself would fill is not drawn, and on the map
  one shows up when it is seen from near enough. All of them stay in the numbers and in what is exported.
- Every picture says which day it was taken.
- What radar found is shown on photographs as well (`photographs.py`): the last clear one from
  before the change and the first clear one from after the alert, but none from after the change was
  over. If the change is older than the alert (§13.1), the latest clear one from in between will do.
  Radar pictures take training to read, and the question on the page is whether the change is
  real. No alert waits for these photographs. While there is none from after, the one from before
  shows what kind of place it is.
- For **felled forest** (R2) "before" is the last clear photograph on which the trees still stand: the
  middle of the outline has a burn ratio of at least 0.3, and at most 0.05 less than the greenest tenth of
  what surrounds it. That was right for 99 of 100 clearings
  ([experiments/README.md](experiments/README.md#4-on-which-day-did-it-happen)). If none of the year
  before passes, the oldest clear one is shown, and the page says that the trees may have been gone.
  Nothing else is measured on these photographs.
- For everything else "before" goes by when the change happened (§13.1). If a look back shows that to
  be earlier than thought, another photograph is looked for: two pictures of the same ruins would
  make a real alert look like a false one.
- Photographs are listed late: at Earth Search half of them after 4.7 hours and the last after 18.6,
  at the Planetary Computer half after 38 and the last after 46.5 (eight places, November and December
  2026). So the last ten days are asked for again each time, also behind a photograph that has been
  looked at in vain.
- The whole site is kept as every image showed it, clouds included. "Nothing changed" and "too
  cloudy" are claims, and this is what they were made from.

### 13.4 Messages

Channels: phone, desktop and webhook, which need no account; email, Slack and Matrix, for those who
have one. Each can be tried with a test message.

**To a phone** messages go through [ntfy](https://docs.ntfy.sh/publish/): Snitch leaves them under a
topic on a server, and the app listens to that topic. Nobody signs in on either side, so the topic is
the only lock, and the page makes up one that cannot be guessed. The rest follows from what such a
server does:

- It turns a text of more than 4,096 bytes into a file, so a long one is cut at the end of a line.
- A message takes one file. So before and after of every event go into one picture, side by side.
- Many servers take no files, and ntfy.sh only so many a day. Then the text goes alone, under the same
  number, so that Android and browsers do not show both.
- ntfy.sh keeps a message for 12 hours and a picture for 3. A phone that was off for longer has missed
  it. That is one more reason for the weekly message, which says how much waits for review.
- Addresses end up in the records of a server, so nothing but the topic goes into one.

A severe event comes up over whatever the phone is showing, a sign of life waits in silence.

**Settings that belong together are saved together** (`config.whole`). Somebody enters a server of
their own because nobody else may read along. If only that were refused, and the switch and the topic
kept, the alerts would go to the public one. So the page refuses the whole channel and says why.

**What is sent** (`alerting.worth_telling`), decided for each channel when the message goes out
and not when the alert was raised:

- An event is announced when it is confirmed, or at first sight if it is at least medium
  (`alerts.notify_first_sighting`). About half of the small changes seen once are gone on the next
  image.
- Again when it is confirmed, grows, or becomes severe; at most once in 24 hours.
- Not below `alerts.notify_min_severity`, and never after somebody has given a verdict.
- One message per site and check, with pictures, whatever happened there that night. Who hears of an
  event for the first time is told how large it is, and not that it has grown.

**An alert is never given up.** A channel that fails is tried again after 1, 5, 30 and 120
minutes, and from then on every 12 hours. After three failures that is a problem of its own,
reported through the channels that work. While no channel is switched on, alerts wait for one. When
a channel works again, whatever has been waiting goes out at once, as one message per site about how
things are now. The event says who was told, when, and what is still on its way.

A mail server may take the message and refuse one of its readers. That one gets it again alone, five
times at most; an address that does not exist is reported at once. What has been reviewed in the
meantime is not sent.

Scoring past images again tells nobody anything twice, and does not forget what was still to be
told: the new event takes the place of the old one in the queue.

**About Snitch itself** (`alerts.notify_problems`): a message when a problem that stops the
watching has lasted an hour, again when it has lasted another week, and at once if it comes back
after a day without it. What comes and goes is said once a week.

**Sign of life** (`alerts.sign_of_life_days`, 7): that the watch goes on, which sites it leaves out
and how much waits for review. Snitch cannot report that its own computer is off. A message that
stays away can.

A webhook receives JSON with `id`, `type`, `title` and `url`, where `type` is one of

| `type` | Besides |
|---|---|
| `alert` | `project`, `project_uuid`, and `alerts`, each with `event_uuid`, `method`, `reason`, `sensed_at`, `first_seen_at`, `severity`, `confidence`, `score`, `threshold`, `changed_area_ha`, `new_area_ha`, `location`, `explanation`, `caveats`, `url` |
| `problem` | `problems` |
| `sign_of_life` | `to_review` and `sites`, each with its `state` |
| `test` | |

The same `id` means the same news, if it should arrive twice. An email carries it as its
`Message-ID`.

---

## 14. API

REST and JSON under `/api/v1`. Lists give `items`, `total` and `next_cursor`. Interactive
documentation is at `/docs`.

```
GET    /overview                                 everything the first screen shows
GET    /events                                   one entry per event; site, method, review, state,
                                                 severity, confidence, since, until, sort
GET    /alerts/{uuid}                            the whole story of its event
PATCH  /alerts/{uuid}                            verdict and note, for the event; 409 if there is
                                                 news since this alert
POST   /alerts/{uuid}/photographs                look for photographs of what radar found
POST   /alerts/triage                            one verdict for several events; `outdated` names
                                                 those with news

POST   /aoi/preview                              the area as Snitch reads it
POST   /aoi/supply                               how often satellites see it, from which orbits

GET    /projects            POST /projects
GET    /projects/{uuid}     PATCH …     DELETE …         delete keeps the data
POST   /projects/{uuid}/activate | pause | run-now
GET    /projects/{uuid}/history | images | alerts | runs | observations | jobs | health
GET    /projects/{uuid}/methodologies            POST adds one
PATCH  /projects/{uuid}/methodologies/{id}       settings, on or off, rescore
DELETE /projects/{uuid}/methodologies/{id}
POST   /projects/{uuid}/methodologies/{id}/rehearse    what other settings would have reported
POST   /projects/{uuid}/methodologies/{id}/relearn     learn afresh what is normal
POST   /projects/{uuid}/backtest                 look back: `years`, or since the start of the
                                                 fighting; GET says how far it is
POST   /projects/{uuid}/reanalyse                score past images again
POST   /projects/{uuid}/threshold

GET    /runs/{uuid} | /runs/{uuid}/changed       one result; all ground that differed on it
GET    /artifacts/{id}/raw | overlay | overlay.png
GET    /projects/{uuid}/export | /runs/{uuid}/export | /alerts/{uuid}/export

GET    /diagnostics | /diagnostics/summary       POST …/acknowledge
GET    /recipes | /detectors
GET    /notifications                            POST /notifications/{channel}/test
GET    /config              PUT /config
GET    /health                                   sources, worker, queue, storage
POST   /maintenance/gc                           what could be deleted; deletes with dry_run=false
POST   /auth/login | /auth/logout                GET /auth/status
```

Without credentials `/health` still answers `{"ok": true}`, for uptime probes. Who may use the
rest is described in [SECURITY.md](SECURITY.md).

---

## 15. Evidence bundles

An alert, a result or a whole site can be downloaded as a ZIP that somebody without Snitch can
check: `README.md`, `method.md` (the claim, the method, where the threshold came from, what the
method cannot tell), the records as JSON, catalogue entries and addresses of all images including
those that defined "normal", the rasters, the pictures (with the photographs of what radar found),
and `manifest.json` with a SHA-256 of every file. Text by a vision model is left out.

---

## 16. Configuration

`config.SETTINGS` is the one definition of every setting: default, type, limits, explanation. The
Settings page is generated from it. The later one of these wins:

1. the default,
2. `config.yaml`, which comes with the program and is only read,
3. `settings.yaml` in the data folder: what was entered on the Settings page, and nothing else,
4. the environment, or `.env`: `SNITCH_UI__BASE_URL` is `ui: base_url`.

Files are read again when they change, so a click reaches the worker without a restart. One with a
mistake in it is reported in the log and the last good version stays in force. At the start there is
none, and Snitch says what is wrong and stops. The page does not
write to `config.yaml`, because that is under version control: an update would collide with it, and
a commit would publish passwords. The data folder itself cannot be changed on the page. Nor can a
channel be switched on there that has nowhere to send to.

The password for email and the token for Matrix come from the environment or `.env` only. They do not
appear in logs, exports or answers of the API, which says whether one is present and no more.

---

## 17. Who watches the monitor

A dead worker and a quiet site look the same from outside. So `api` and `worker` watch each other.
Both do the rounds once a minute (`watchdog.tick`):

- Each leaves a heartbeat, and reports the other after ten minutes of silence.
- A job without progress for three hours, or less than 1 GB of free disk space, is reported. On a
  disk that is completely full nothing can be recorded. The page looks for itself, and the worker
  sends the message without a record.
- Messages about this are sent directly and not through the queue, because they may have to say
  that nobody works on the queue.
- Neither can report that the whole computer is off. That is what the sign of life is for.

After a laptop wakes up both have been silent for hours and neither is broken. Silence is
therefore measured up to the last time the process that asks was itself awake, not up to now.

---

## 18. Tests

`python -m pytest tests -q`. They need no network, and run in some minutes.

- **Methods**: synthetic scenes with known change, and the same scenes without it. The false-alarm
  rate of R7 is checked by simulation. R9 is compared with the formulas of the published program.
- **Rules**: §10 is played out date by date; the rehearsal is compared with live monitoring on
  random histories.
- **Pipeline**: whole nights against an archive made of paper: late, cloudy, half and broken
  images, dead sources, killed workers.
- **Messages**: every way a channel can fail, against a clock that can be moved.
- **Upgrades**: an installation of the first version, with its sites, verdicts and problems.

`SNITCH_LIVE=1` adds a few tests against the two real archives: that photographs and radar images are
found and read without an account, and that both show the same ground on the same day.

When a rule is added, break it on purpose and see a test fail. A rule that can be removed without
any test noticing is not tested.

Whether a method finds anything on real ground, and how often it reports nothing for something, no
test can say. [experiments/](experiments/README.md) has what was tried on real images and what
followed from it, with the script that lets Snitch watch a place through the past. A change to the
arithmetic of a method belongs in there with its numbers, before and after.

CI also installs Snitch with Docker the way the README says, on a machine that has never seen it,
and reads a real satellite image in the worker. No other test notices when a library is missing
from the image or when the data folder cannot be written to.

---

## 19. Rules for changing it

- Every reference must resolve: `python -m snitch.recipes` checks that, and CI runs it. Building
  the image does not: an installation must not fail because a publisher's web server does.
- Keep defaults from the literature and cite them. Mark the others `heuristic`.
- No blended "confidence score". Provisional or confirmed is as precise as this can honestly be.
- A new setting needs an entry in `recipes.PARAMS` or `config.SETTINGS`, or it is not accepted.
- A new problem needs a title and a remedy in `explain.DIAGNOSTICS`.
- Links in messages that were already sent (`/alerts/…`, `/projects/…`) keep working.
- Say things in the words of §5.1 on screen, and leave the code's words in the code.

**Settled questions**

- *Large areas* are slow, not wrong: above 500 km² the page says so, and how much memory it takes,
  about 5 GB for every 1,000 km². Refused is only what lies beyond `adapters.max_pixels`, about 5,000
  km². What counts is the rectangle around the site, because that is read of every image.
- *Sites across the 180° line*: no. Two sites, one on each side.
- *Several radar orbits for one site*: no. Two orbits are two sites. Only battle damage uses all of
  them, because the time before the fighting is known for each.
- *Merging or splitting events by hand*: no. It would need an editor and an audit trail for a rare
  need.
- *Accounts in Snitch*: no. Put it behind something that has them.
- *Services that need an account*: not for finding a change (§1). A better archive behind a key is no
  reason either: whoever opens Snitch would use the key of whoever entered it (§11).

---

## 20. Open

- **No real scenes in the repository.** The methods were tried on real images of places with a
  known history: clearings on three continents, the floods on the Platte River in 2019 and below the
  Kakhovka dam in 2023, the 2020 fires in Napa Valley, the building of a factory in Texas, and seven
  towns that burnt or were shelled. These are too large to ship, so the tests use synthetic
  scenes, and [experiments/](experiments/README.md) says how to fetch some of them again. The terrain
  rules were tried on the elevation of 13 places, from the Dutch lowland to the Matterhorn.
- **Radar depends on one archive.** If the Planetary Computer closed, or asked for an account after
  all, R2, R4, R7 and R9 would have no images, and R6 no second opinion. Every site would say so, but
  nothing could stand in.
- **R9 knows no seasons.** It compares with the whole year before the fighting. To compare with the same
  season of that year has not been tried.
- **Nobody has compared R9 with a list of damaged houses in a war.** Of the twelve destroyed towns it is
  known that they lie in ruins, not which house does, nor how much of each. House by house it was only
  tried on wildfires, with images from another archive, Sentinel-1 RTC by Indigo on AWS, which only covers
  the United States.
- **Where the radar images really belong** nobody knows. They are moved to where the first one lies (§4.3).
- **Narrow valleys.** Near Altenahr on the Ahr, 44% of the ground less than 10 m above the river is
  steeper than 5°, and floods are not looked for there.
- **R2 can miss a clearing for weeks.** Stems that are left lying, and soil soaked by rain, can return as
  much as the forest did (Reiche et al. 2021). Of 376 hectares in Velasco, Bolivia, that were bare on the
  photograph of 29 December 2026, it had reported 8 the day before, and R1 at best two thirds. Nor does
  it watch a plantation that the land cover map takes for fields.
- **A radar image that is listed after a newer one** is judged by what was known on its date, but R2 does not
  add it to the evidence of the newer ones any more.
- **Looking back with a radar method** still shows radar pictures only. Photographs (§13.3) are
  looked for when there is an event, and looking back opens none.
- **Sentinel-2 L1C and Sentinel-1 GRD** are not read.
