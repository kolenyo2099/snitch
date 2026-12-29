# Experiments

What was tried on real images, what came out, and what followed from it, including what did not
work. [BUILD.md](../BUILD.md) says how the methods work. This says why they work that way.

All images come from archives that anybody can read without an account. The numbers are in
[`results/`](results), and where a script can repeat them it is named. The images themselves are not
in the repository; `fetch.py` reads them again.

| | Question | Answer | What followed |
|---|---|---|---|
| [1](#1-does-forest-radar-find-clearings) | Does forest radar find clearings? | It used to report 120 to 145 places a year on 10 km² of forest that still stands | Rewritten (R2, version 2.0): about 3 |
| [2](#2-does-battle-damage-see-a-shelled-town) | Does battle damage see a shelled town? | Hardly, as long as each image is judged by itself: 1 to 11 % of the ground | Averages of several images as well (R9, version 3.0): 35 to 98 % |
| [3](#3-which-average-and-which-limit) | Which average, and which limit? | The last 3, 5 and 8 images of each orbit, over 150 m | In 3.0 |
| [4](#4-on-which-day-did-it-happen) | On which day did it happen? | The result maps lag by weeks. The images themselves tell it to within about 6 weeks | In 3.0 |
| [5](#5-do-the-radar-images-lie-on-top-of-each-other) | Do the radar images of the archive lie on top of each other? | No. They are up to 36 m apart, for months, and then jump | Being built in: every image is moved into place first |
| [6](#6-a-damaged-image) | Can one damaged file raise a false alarm? | Yes, over a whole city | Echoes weaker than radar can measure count as no data |

Experiments 2 to 5 are from 29 December 2026 and still going on. What is not settled says so.

## The places

Radar images of squares of 4 km (Uzhhorod in 2020 and 2026: 5 km), read with
`python experiments/fetch.py NAME LON LAT CHANGE END`. "Learned from" is the year before the change.
In the quiet towns nothing was destroyed, and the change is only the day that is taken for it.

| Name | Centre | Change | Watched until | Images | Orbits |
|---|---|---|---|---|---|
| `bakhmut` | 38.0000, 48.5925 | 2022-02-24 | 2023-08-31 | 332 | 43, 94, 145 |
| `popasna` | 38.3770, 48.6320 | 2022-02-24 | 2023-08-31 | 378 | 21, 43, 94, 145 |
| `marinka` | 37.5050, 47.9420 | 2022-02-24 | 2023-08-31 | 201 | 43, 94 |
| `rubizhne` | 38.3800, 49.0150 | 2022-02-24 | 2023-08-31 | 378 | 21, 43, 94, 145 |
| `gaza` | 34.4500, 31.5200 | 2023-10-07 | 2024-12-31 | 196 | 87, 94, 160 |
| `uzhhorod` | 22.2850, 48.6200 | quiet, 2022-02-24 | 2023-08-31 | 398 | 29, 80, 102, 153 |
| `ternopil` | 25.5940, 49.5530 | quiet, 2022-02-24 | 2023-08-31 | 297 | 7, 58, 131 |
| `chernivtsi` | 25.9400, 48.2900 | quiet, 2022-02-24 | 2023-08-31 | 399 | 7, 58, 109, 131 |
| `suceava` | 26.2550, 47.6500 | quiet, 2022-02-24 | 2023-08-31 | 399 | 7, 58, 109, 131 |
| `amman` | 35.9300, 31.9550 | quiet, 2023-10-07 | 2024-12-31 | 184 | 14, 21, 87 |
| `uzh6` | 22.2900, 48.6200 | quiet, 2020-06-01 | 2021-12-15 | 606 | 29, 80, 102, 153 |
| `uzhnow` | 22.2900, 48.6200 | quiet, 2026-01-01 | 2026-12-28 | 446 | 29, 80, 102, 153 |

`uzh6` and `uzhnow` are the same town while two satellites flew, so that every orbit came by every
six days. In 2022 and 2023 it was every twelve. The American cities (Denver, Louisville,
Minneapolis, Phoenix) and the two towns that burnt down (Santa Rosa 2017, Talent 2020) come from
another free archive, Indigo's on AWS, because the Planetary Computer was out of reach at first.

What was destroyed in the five towns, and when, is not known house by house here. So these trials
show how much of a town that is known to lie in ruins gets marked, and how much of a quiet one. They
do not show whether a single house was judged right.

## 1. Does forest radar find clearings?

**Data.** Nine squares of 5 km, six in the rain forest of Pará, Brazil, and three in the dry forest of
Velasco, Bolivia. When each patch was cleared is known from Sentinel-2 photographs: 553 clearings in
the rain forest. Learned until April 2023, watched from June 2023 to December 2026.

**Result.** The first version had only ever seen invented images. On the real ones it reported 120 to
145 places a year for nothing on 10 km² of standing forest, nearly all of them "confirmed".

**What was tried** ([raw output](results/forest_trial.txt)):

- *Learning from 6 to 24 images.* From twelve on, more made no difference.
- *What tells the weather.* The median of the forest around. The median of all ground did as well in
  two of three squares, but in the third it found 28 instead of 37 in 100 small clearings within three
  images. The brightest part of the forest finds more, and two to five times as many false places.
- *How far to look around a small site.* It matters more than anything else. Of a clearing that
  covers most of a site, 13 % was reported on the first image when the method saw 500 m around the
  site, and 89 % when it saw 2 km: the forest next to it had been felled as well, and that passed
  for weather.

**Decision.** Version 2.0: 2.7 false places a year on 10 km² in the rain forest, 0.1 confirmed. The full
table, and what it still misses, is in BUILD.md §8 under R2.

**Not settled.** The original paper (Reiche et al. 2021) could only be read in part from here. What is
the paper's and what is Snitch's own may still have to be worded differently.

## 2. Does battle damage see a shelled town?

**Why.** The method had been tried on wildfires, which raze whole streets in a night. The live check in
Bakhmut showed only a few small patches in a town that lies in ruins.

**Method.** `python experiments/replay.py NAME 2022-03-01 550` lets Snitch itself watch the past: its own
worker and database, real images, a check every second night, only the clock is moved. For Gaza and
Amman it was 445 days from 2023-10-10, for `uzh6` 555 days from 2020-06-05. Every number below is what
somebody would have seen ([results/replays.json](results/replays.json)).

**Result.** Version 2.0 judges every image by itself. Version 3.0 also judges the average of the last
images (experiment 3). Ground that was ever part of a confirmed alert:

| Destroyed | 2.0 | 3.0, trial | Quiet | 2.0 | 3.0, trial |
|---|---|---|---|---|---|
| Gaza City | 2.7 % | 97.7 % | Uzhhorod | 0.3 % | 2.0 % |
| Bakhmut | 5.2 % | 73.0 % | Ternopil | 0.7 % | 1.3 % |
| Marinka | 10.9 % | 62.4 % | Chernivtsi | 0.3 % | 1.5 % |
| Popasna | 2.8 % | 35.9 % | Suceava | 0.3 % | 2.8 % |
| Rubizhne | 3.0 % | 35.1 % | Amman | 0.3 % | 2.7 % |

In the quiet towns the confirmed places went from 2.5–6.6 to 3.1–7.1 a year on 10 km², and the dates
with a message from 19–43 to 25–53 (of 95 to 179). The same town with an image of each orbit every six
days, `uzh6`, was far worse: 13 % of the ground in a confirmed alert. That led to experiment 5.

**A correction that came later.** Part of what the trial marked in Bakhmut was not damage. One orbit had
jumped by 14 m in May 2022 (experiment 5). With the images moved into place, the share marked in
January 2023 falls from 11 % to 2 %, and in March from 19 % to 9 %. After the fall of the town the two
come close: 69 and 62 % in July 2023.

## 3. Which average, and which limit?

**Why averages.** Shelling changes the echo of a neighbourhood by about one usual spread. That is lost
in a single image, but it stays, while speckle and weather do not.

**Method.** Each image is expressed in usual spreads from its own year before, averaged over the last
images of its orbit, over all orbits, and over a circle. Nine quiet towns, five destroyed ones. A place
counts when 2,000 m² are marked on two images in a row
([results/windows_trial.json](results/windows_trial.json)).

| Average of the last | Quiet: places a year on 10 km² | ground ever marked | Destroyed: marked on the median image |
|---|---|---|---|
| 1 image | 1.5 | 6.5 % | 1 to 9 % |
| 2 images | 2.6 | 6.6 % | 2 to 30 % |
| 3 images | 2.9 | 7.6 % | 7 to 53 % |
| 5 images | 2.8 | 8.4 % | 17 to 77 % |
| 8 images | 2.9 | 8.5 % | 22 to 86 % |

(One limit of 2.2 for all of them, a circle of 150 m.) Eight images show the most, three show it
soonest, so the largest of 3, 5 and 8 is used.

**What else was tried:**

- *A circle of 100 m* instead of 150 m: 4.4 instead of 2.7 false places, and no more found.
- *Taking out what the whole town has in common.* Without it, 19 % of the ground of the quiet towns was
  marked at some time, in Amman 35 %, with it 5 %. But mass destruction is something in common too. So
  at most one usual spread is taken out, and that costs nothing: the five destroyed towns show the
  same.
- *Capping a single image at three usual spreads.* One odd image can then never do it alone.
- *One orbit instead of all.* In Amman one of three orbits marked half of the town at some time, at a
  limit at which the other two marked next to nothing.
- *Longer windows* (6 to 16 images, or 36 to 96 days) for towns with an image every six days: more
  false marks, not fewer.

**Decision.** Averages of 3, 5 and 8 images, all orbits seen in the last 30 days, 150 m, a limit of 1.9,
scaled so that it equals the 3.3 of the test on single images. The arithmetic is in `snitch/pwtt.py`.

## 4. On which day did it happen?

**Why.** An average only crosses the limit weeks after the change, and the date of an event decides which
photographs are shown as "before" and "after".

**Method.** Changes of a known day were put into the real images of quiet towns: 80 to 300 m wide, one to
two and a half usual spreads strong, sudden or over 60 days. The method had to find them, then say when
they happened.

**Result.** Going by the map on which the change first showed, the date was too late in 91 to 100 % of
the cases. Asking each earlier image how much of the later change it shows is much better. With later
images at hand, for five towns: too late in 4 to 12 %, too early in 0 to 19 %, no answer in 0 to 22 %.
The interval is 35 to 48 days long (median). "Too late" is mostly the slow changes, which have no single
day. "Too early" is partly earlier building work on the same ground.

**Decision.** `snitch/dating.py`. The page says "most likely between A and B" where images disagree.

**Not settled.** Measured on changes that were put in by calculation, not on real strikes.

## 5. Do the radar images lie on top of each other?

**Why.** The false marks in `uzh6` did not come and go like weather. They stayed for months and followed
walls and roofs.

**Method.** `python experiments/misplaced.py place NAME` finds how far each image has to be moved to fit
the others of its orbit (least squares on the slopes of the picture, to about 1 m). `… whole ID_A ID_B`
compares two images all over the ground they share.

**Result.** The images of the Planetary Computer's `sentinel-1-rtc` do not lie in the same place, even
from the same satellite and orbit. In Uzhhorod, for example, orbit 80:

| Sentinel-1B | south | east |
|---|---|---|
| June to October 2019, May to November 2020, 25 May 2021 | 0 m | 0 m |
| November 2019 to May 2020 | 8 m | −10 m |
| November 2020 to May 2021 | 13 m | 30 to 36 m |
| June to December 2021 | 11 m | 24 to 35 m |

- Within the first three periods all images agree to 1 or 2 m. Then they jump.
- The jumps fall on the days on which the archive's strips are cut at other places. Two images that are
  cut alike agree to 1 m over 250 km. Two that are cut differently drift apart steadily along the track,
  from +40 m to −40 m over some 70 km ([results/misplaced-whole.json](results/misplaced-whole.json)).
  So the error depends on where a place lies within its strip.
- Within a town of 5 km the shift differs by up to 30 m from north to south.
- It is not over: in 2025 and 2026 the usual spread of two of Uzhhorod's four orbits is 1.6 dB, and
  1.25 dB once the images are moved into place.
- Which of the positions is right is not known here. A search found no report of it either.

**What it does.** A shifted image looks like a change that lasts, at every wall and every bank. Ground ever
marked in the trial, as the images are and moved into place
([results/in_place_trial.json](results/in_place_trial.json)):

| | as they are | whole pixels | average of neighbours | spline |
|---|---|---|---|---|
| `uzh6`, Sentinel-1B only | 31.5 % | | 3.6 % | |
| `uzh6`, Sentinel-1A only | 14.5 % | 4.1 % | 4.3 % | 3.6 % |
| Uzhhorod 2022–23 | 2.2 % | 2.4 % | 3.1 % | 2.7 % |
| Ternopil | 1.4 % | 1.3 % | 1.7 % | 1.4 % |
| Marinka (destroyed) | 68.3 % | 66.7 % | 73.7 % | 69.8 % |
| Bakhmut (destroyed) | 81.5 % | 73.0 % | 80.2 % | 76.8 % |

Averaging neighbours smooths the image as well, which raises every mark, false ones too. A spline moves
it without smoothing.

**Decision.** Snitch will move every radar image into place before it learns from it or judges it. This
concerns all five radar methods, not only battle damage.

**Not settled.** How it changes the other four methods, and whether one shift per image is enough for sites
of more than a few kilometres. It probably is not: a tilted plane is needed.

## 6. A damaged image

One of about 3,100 images is broken:
`S1A_IW_GRDH_1SDV_20241217T154058_20241217T154123_057034_070249_rtc` (Gaza, 17 December 2024). Its VV echo
over the city is −51 dB instead of −6.5 dB. Averaged with others it marked the entire city as destroyed.
Radar cannot measure an echo of −51 dB. Snitch now treats everything below −40 dB as no data.

## Running them

```bash
.venv/bin/python experiments/fetch.py marinka 37.5050 47.9420 2022-02-24 2023-08-31
.venv/bin/pip install time-machine
.venv/bin/python experiments/replay.py marinka 2022-03-01 550          # about 3 minutes
.venv/bin/python experiments/replay.py --table now 2.0
.venv/bin/python experiments/misplaced.py place marinka
```

The trials of experiments 1, 3 and 4 were quick scripts that are not kept. What they settled is in the
methods themselves, and `replay.py` tests those.
