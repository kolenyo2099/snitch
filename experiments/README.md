# Experiments

What was tried on real images, what came out, and what followed from it, including what did not
work. [BUILD.md](../BUILD.md) says how the methods work. This says why they work that way.

All images come from archives that anybody can read without an account. The numbers are in
[`results/`](results), and where a script can repeat them it is named. The images themselves are not
in the repository; `fetch.py` and `forest.py fetch` read them again.

| | Question | Answer | What followed |
|---|---|---|---|
| [1](#1-does-forest-radar-find-clearings) | Does forest radar find clearings, and is it any better than the published method? | It used to report 120 to 145 places a year on 10 km² of forest that still stands. Rewritten, it finds as many clearings as the published method, most of them sooner, and reports 2 to 5 places a year for nothing instead of 11 to 21 | R2, version 2.0. The comparison changed nothing more |
| [2](#2-does-battle-damage-see-a-shelled-town) | Does battle damage see a shelled town? | Hardly, as long as each image is judged by itself: 3 to 11 % of the ground | Averages of several images as well (R9, version 3.0): 37 to 95 % |
| [3](#3-which-average-and-which-limit) | Which average, and which limit? | The last 3, 5 and 8 images of each orbit, over 150 m | In 3.0 |
| [4](#4-on-which-day-did-it-happen) | On which day did it happen? | The result maps lag by weeks. The images themselves tell it to within about 6 weeks. Not for forest: a third of the clearings had been bare on photographs before the last radar image that clearly did not show them | In 3.0. For forest radar, photographs say until when the trees stood |
| [5](#5-do-the-radar-images-lie-on-top-of-each-other) | Do the radar images of the archive lie on top of each other? | No. They are up to 50 m apart, for months, and then jump | Every image is moved into place first, in all radar methods |
| [6](#6-a-damaged-image) | Can one damaged file raise a false alarm? | Yes, over a whole city | Echoes weaker than radar can measure count as no data |
| [7](#7-how-much-of-a-large-flood-is-marked) | How much of a large flood is marked? | The larger it was, the less: a third where it covered a quarter of the site, nothing where it covered most of it | The land around tells the weather (R4, version 2.1): about three quarters |
| [8](#8-what-do-battle-damage-and-site-activity-mark-in-a-quiet-town) | What do battle damage and site activity mark in a quiet town? | Site activity: nearly always a building site. Battle damage: at about half of the places something new was built or cleared, at the others photographs show nothing | Nothing was changed. The methods say so |
| [9](#9-does-an-image-show-the-site-at-all) | Does an image show the site at all? | Those of one satellite from three days in 2026 show ground 1.2 km away. In a quiet town that alone brought eight alerts for battle damage | They are left out, and Snitch recognises such an image by its picture |

They were made in the last days of December 2026. What is not settled says so.

## The places

The forests are in section 1. All others are squares of 4 km (Uzhhorod in 2020 and 2026: 5 km, the two
floods: 8 km), read with `python experiments/fetch.py NAME LON LAT CHANGE END`. The methods learn from the
year before the change.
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
| `oleshky8` | 32.7100, 46.6300 | flood, 2023-06-06 | 2023-07-10 | 134 | 14, 65, 87, 138 |
| `platte` | −95.8900, 41.0600 | flood in March 2019, 2018-12-01 | 2019-06-30 | 83 | 63, 136 |

`uzh6` and `uzhnow` are the same town while two satellites flew, so that every orbit came by every
six days. In 2022 and 2023 it was every twelve. The American cities (Denver, Louisville,
Minneapolis, Phoenix) and the two towns that burnt down (Santa Rosa 2017, Talent 2020) come from
another free archive, Indigo's on AWS, because the Planetary Computer was out of reach at first.

What was destroyed in the five towns, and when, is not known house by house here. So these trials
show how much of a town that is known to lie in ruins gets marked, and how much of a quiet one. They
do not show whether a single house was judged right.

## 1. Does forest radar find clearings?

**Why.** The first version had only ever seen invented images. On real ones from Pará in Brazil it
reported 120 to 145 places a year for nothing on 10 km² of standing forest, nearly all of them
"confirmed". It was rewritten (version 2.0) with nine squares in Brazil and Bolivia at hand. Two
questions stayed open. Does that hold in other forests? And is it any better than the published
method, which at first could only be read in part from here?

**Data.** 19 squares of 5 km on three continents. The radar images of one orbit each, moved into place
(experiment 5). When each spot stopped being forest is dated from all photographs (Sentinel-2) of these
years, and for every square a sheet of photographs was looked at to see that the dating is right
(`forest.py fetch` and `look`). A clearing is ground side by side that went within the same 40 days. It
counts as reported once a fifth of it is, or half a hectare. Learned until April 2023, watched from June
2023 to December 2026. That makes 2,491 radar images, 4,092 photographs and 11,697 ha of forest
that went. Centres, orbits and numbers of images are in
[results/forest-squares.json](results/forest-squares.json).

| Square | Where | What happened | Forest gone |
|---|---|---|---|
| P1 to P6 | Pará, Brazil | rain forest, felled. The rule was chosen here | 3,986 ha |
| L1 | Amazonas, Brazil | rain forest, felled for pasture | 219 ha |
| M1 | Mato Grosso, Brazil | rain forest between fields, hardly touched: a test of false alarms | 15 ha |
| C1 | near Kisangani, Congo | small fields, then a plantation in blocks from December 2024 | 1,627 ha |
| K1 | Cambodia | forest, felled for irrigated fields | 877 ha |
| U1, U2 | Ucayali, Peru | swamp and floodplain forest that burnt in 2024 | 2,003 ha |
| G1, D2 | Santa Cruz, Bolivia | dry forest, felled | 810 ha |
| V0 to V2 | Velasco, Bolivia | dry forest, hardly touched but for a patch that burnt: a test of false alarms | 245 ha |
| K2 | Cambodia | rubber that sheds its leaves in February, felled in blocks | 419 ha |
| R1 | Riau, Sumatra | a plantation, cut and planted again in blocks | 1,496 ha |

Left out, and why: a square in Amazonas and three in the Chaco of Argentina and Paraguay, because the
archive has too few radar images there to learn from. Three in which hardly anything of what was cleared
had been forest. A savanna in Madagascar and a swamp in Bolivia, where fire and floods come and go, so
that the photographs could not tell what stands.

**The published method.** The alerts called RADD, by Reiche and others in
[2018](https://doi.org/10.3390/rs10050777) and [2021](https://doi.org/10.1088/1748-9326/abd0a8). For
each pixel they learn the median and the spread of its echo while it is forest. Each new image gives the
odds that it is forest no more, and images add up after Bayes. What moved the echo of the whole forest
is taken out first. An alert starts at a probability of 0.75, is shown from 0.85, and is confirmed
above 0.975 or dropped after 90 days. Snitch has all of that from them. Other steps it does in its own way:

| | Published | Snitch |
|---|---|---|
| Against speckle | a filter over many dates, how far it reaches is not said | the average over 150 m |
| VV and VH | the clearer one counts | both add up |
| Felled forest | returns four usual spreads less | returns 2 dB less |
| One image | starts an alert, how far it can count is not said (here: for any odds) | counts at most a hundred to one |
| Until it is confirmed | 90 days | no limit, but half of the evidence fades in 60 days |
| Smallest place | 0.2 ha | 0.5 ha |
| Reported | from 0.85 | from 0.75 |

`forest.py` follows both, step by step, through the same images. For the published one an average over
70 m stands in for the filter. It seems a fair copy: in the ten squares of rain forest 97 % of the
hectares it confirmed had really been cleared. The paper says 97.6 ± 4.8 %, checked by hand in the Congo
Basin.

**Result** ([results/forest.json](results/forest.json), `forest.py table`). Of the clearings in 100:
reported on the first image after the trees went / ever reported / ever confirmed. Snitch's rule had been
chosen on P1 to P6 and V0 to V2. The other squares had no part in it.

| | Clearings of | how many | Snitch | Published | with 150 m and 0.5 ha |
|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6) | over 10 ha | 40 | 88 / 98 / 82 | 80 / 92 / 78 | 85 / 95 / 92 |
|  | 2 to 10 ha | 134 | 55 / 76 / 57 | 32 / 66 / 52 | 51 / 76 / 63 |
|  | 0.5 to 2 ha | 388 | 34 / 58 / 42 | 17 / 49 / 40 | 29 / 57 / 47 |
| Felled elsewhere (L1, M1, C1, K1) | over 10 ha | 34 | 97 / 100 / 100 | 94 / 100 / 100 | 97 / 97 / 97 |
|  | 2 to 10 ha | 63 | 81 / 90 / 92 | 59 / 95 / 94 | 76 / 90 / 94 |
|  | 0.5 to 2 ha | 167 | 62 / 80 / 82 | 51 / 81 / 80 | 58 / 77 / 79 |
| Burnt, Peru (U1, U2) | over 10 ha | 15 | 67 / 100 / 100 | 53 / 100 / 100 | 87 / 100 / 100 |
|  | 2 to 10 ha | 55 | 35 / 98 / 85 | 16 / 95 / 78 | 33 / 98 / 96 |
|  | 0.5 to 2 ha | 264 | 24 / 82 / 71 | 12 / 77 / 57 | 27 / 86 / 80 |
| Dry forest, Bolivia (G1, D2, V0 to V2) | over 10 ha | 22 | 91 / 95 / 95 | 82 / 100 / 95 | 91 / 100 / 95 |
|  | 2 to 10 ha | 55 | 80 / 95 / 91 | 58 / 93 / 85 | 71 / 93 / 93 |
|  | 0.5 to 2 ha | 124 | 40 / 77 / 69 | 31 / 73 / 67 | 39 / 75 / 73 |
| Rubber, Cambodia (K2) | over 10 ha | 12 | 58 / 58 / 75 | 75 / 75 / 75 | 75 / 75 / 75 |
|  | 2 to 10 ha | 20 | 60 / 60 / 70 | 60 / 65 / 65 | 55 / 60 / 65 |
|  | 0.5 to 2 ha | 35 | 57 / 69 / 89 | 60 / 89 / 86 | 51 / 74 / 86 |
| Plantation, Sumatra (R1) | over 10 ha | 16 | 25 / 25 / 25 | 25 / 25 / 25 | 25 / 25 / 25 |
|  | 2 to 10 ha | 21 | 5 / 5 / 5 | 5 / 5 / 5 | 5 / 5 / 5 |
|  | 0.5 to 2 ha | 27 | 7 / 11 / 11 | 11 / 15 / 15 | 7 / 11 / 15 |

(A mark from before the trees went does not count as a report of the clearing. If it is confirmed after they
went, the clearing counts as confirmed. So more can be confirmed than were "ever reported".)

What was reported where forest still stands: places a year on 10 km², reported and confirmed. Places
that turned out to have changed after all, such as small fields that were green again within weeks, are
not among them. Behind it, how much of the confirmed area had really been cleared, and how much of the
inside of the clearings was confirmed.

| | Snitch | Published | with 150 m and 0.5 ha | Right / inside: Snitch | Published | with 150 m and 0.5 ha |
|---|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6) | 2.1 and 0.1 | 11.4 and 1.6 | 9.8 and 1.8 | 100 % / 65 % | 99 % / 45 % | 98 % / 65 % |
| Felled elsewhere (L1, M1, C1, K1) | 2.8 and 1.4 | 12.5 and 5.9 | 10.2 and 1.7 | 95 % / 99 % | 96 % / 85 % | 94 % / 99 % |
| Burnt, Peru (U1, U2) | 4.8 and 2.2 | 21.3 and 6.0 | 16.2 and 4.5 | 96 % / 79 % | 98 % / 59 % | 95 % / 83 % |
| Dry forest, Bolivia (G1, D2, V0 to V2) | 3.4 and 0.4 | 18.8 and 1.1 | 17.2 and 1.4 | 97 % / 78 % | 98 % / 68 % | 94 % / 79 % |
| Rubber, Cambodia (K2) | 4.0 and 0.0 | 17.6 and 1.6 | 10.4 and 2.4 | 98 % / 91 % | 98 % / 90 % | 89 % / 91 % |
| Plantation, Sumatra (R1) | 0.0 and 0.0 | 3.8 and 3.8 | 3.8 and 3.8 | 99 % / 10 % | 99 % / 8 % | 99 % / 14 % |

**What it shows.**

- Snitch finds as many clearings as the published method, most of them sooner, and reports about a fifth as
  many places for nothing. In the rubber plantation it is not sooner, and it had marked some of the clearings
  before the trees went.
- With the average over 150 m and at least half a hectare (last column), the published method is about as
  soon, and misses no more. It still reports two and a half to five times as many places for nothing.
- Forest that burnt is found as well, but later: the echo of the swamp forest in Peru fell only over months.
- *A plantation can be invisible.* The land cover map takes five sixths of what was cut in Sumatra for
  fields, and Snitch watches only forest. With the forest of the photographs instead of the map it reports
  16 of 16 large ones on the first image, 20 of 21 medium and 23 of 27 small ones, and no place in standing forest.
  So it is the map that fails there, not the method. The site says how much of it is not watched, and
  suggests other methods.

**Which step does what.** One of Snitch's steps at a time replaced by another, on the eight squares that had
no part in choosing them (without the plantations):
68 clearings over 10 ha, 167 of 2 to 10 and 533 of 0.5 to 2. Places for nothing a year
on 10 km², reported and confirmed. Of 100 clearings, how many were reported on the first image / ever.

| | Places for nothing | confirmed | Large: first image / ever | Medium | Small |
|---|---|---|---|---|---|
| **Snitch as it is** | 3.8 | 1.7 | 90 / 100 | 66 / 94 | 39 / 80 |
| *Average* over 110 m | 8.5 | 2.0 | 94 / 100 | 68 / 94 | 42 / 83 |
| over 210 m | 1.4 | 0.6 | 87 / 100 | 62 / 89 | 35 / 68 |
| *Weather:* from the whole forest, felled or not | 3.7 | 1.5 | 90 / 99 | 65 / 92 | 38 / 77 |
| from all ground | 7.6 | 2.2 | 84 / 99 | 56 / 92 | 34 / 76 |
| from the forest 2 km around each spot, as a map | 2.1 | 1.6 | 90 / 99 | 59 / 90 | 35 / 68 |
| *VV and VH:* the clearer one counts | 12.7 | 2.2 | 93 / 100 | 68 / 91 | 42 / 81 |
| only VH | 10.3 | 1.5 | 90 / 100 | 65 / 95 | 36 / 80 |
| only VV | 6.3 | 2.0 | 88 / 100 | 59 / 92 | 35 / 79 |
| *Felled forest* returns four spreads less | 2.5 | 1.8 | 87 / 100 | 56 / 93 | 31 / 76 |
| 2 dB less, or three spreads where that is more | 3.9 | 1.7 | 90 / 100 | 67 / 94 | 39 / 80 |
| *One image* counts at most ten to one | 1.8 | 1.4 | 65 / 100 | 29 / 90 | 20 / 73 |
| counts without limit | 3.7 | 2.1 | 91 / 100 | 67 / 93 | 40 / 80 |
| *Evidence* does not fade | 3.8 | 1.9 | 90 / 100 | 66 / 93 | 40 / 80 |
| does not fade, but is dropped after 90 days | 11.6 | 5.1 | 94 / 100 | 67 / 89 | 43 / 79 |
| *Reported* only from 0.85 | 1.9 | 1.7 | 69 / 100 | 34 / 93 | 21 / 77 |
| *The past* as a median | 4.0 | 1.6 | 90 / 100 | 66 / 93 | 40 / 80 |
| as a yearly wave | 7.2 | 2.2 | 94 / 100 | 65 / 92 | 41 / 79 |
| **Published method** | 16.0 | 5.8 | 84 / 100 | 46 / 94 | 29 / 77 |
| with 150 m and 0.5 ha | 13.0 | 2.6 | 94 / 99 | 62 / 93 | 39 / 81 |

- What is quieter is later, or misses more. What is sooner reports more for nothing. Nothing is better in
  everything.
- Most of it comes from three steps: that both polarisations add up instead of the clearer one deciding,
  that evidence fades instead of being dropped after 90 days, and the average over 150 m.
- The limit on what one image can count makes no difference to what is reported. It keeps single images from
  confirming a place: without it, 3.6 places a year were confirmed for nothing in the rubber plantation
  instead of none.
- Fading by itself changes little in three and a half years. It is there so that ground on which trees have
  grown again can be watched again.

**Where the places for nothing come from.** Often from single images: 9 of the 12 in L1 (Amazonas) on 15 January 2025.
On that one the forest in the west of the square was 0.9 dB darker than in the east, and twelve days later the
difference was gone. That looks like a shower. A second image is needed to confirm a place, so what a single
one marks is hardly ever confirmed.

**Other questions:**

- *Is one number for the weather enough for a large site?* P1, P2 and P4 lie close together. Watched as one
  site of 17 by 20 km they give 10 places for nothing instead of 13, and as many clearings on the first
  image. So yes.
- *Does it matter which satellite took an image?* Over standing forest 1C and 1D scatter as little as 1A
  (0.43 to 0.48 dB over 150 m). Their echo as a whole differs by up to 0.7 dB. That is taken out with the
  weather.
- *How many images to learn from?* Tried from 6 to 24, on the first nine squares ([raw
  output](results/forest_trial.txt)). From twelve on, more made no difference.
- *How far to look around a small site?* That matters more than anything else. Of a clearing that covers most
  of a site, 13 % was reported on the first image when the method saw 500 m around the site, and 89 %
  when it saw 2 km: the forest next to it had been felled as well, and that passed for weather.

**Decision.** The method stays as it is (version 2.1). Its description now tells apart which steps come from
the papers and which are Snitch's own.

**Not settled.**

- *Plantations* that the map takes for fields. The radar images themselves show where trees stand all year.
  Whether that can stand in for the map has not been tried.
- *Felled trees that are left lying.* In a live site in Velasco 410 ha were cleared in November and December
  2026. Radar had reported 14 ha of that by the end of December, photographs all. The papers name stems left on
  the ground, and soil soaked by rain, as reasons for such a delay.
- *How right the photographs are.* A place in standing forest counts as false unless a quarter of it lost
  its green within weeks. For places put down at random that happens in 1 to 7 % of cases, so few false ones
  are excused by chance.
- *Gaps in the archive.* In Pará there are up to four months without an image in 2023 to 2025, and nothing can
  be reported in a gap. That is why less is found there on the first image than elsewhere.

## 2. Does battle damage see a shelled town?

**Why.** The method had been tried on wildfires, which raze whole streets in a night. The live check in
Bakhmut showed only a few small patches in a town that lies in ruins.

**Method.** `python experiments/replay.py NAME 2022-03-01 550` lets Snitch itself watch the past: its own
worker and database, real images, a check every second night, only the clock is moved. For Gaza and
Amman it was 445 days from 2023-10-10, for `uzh6` 555 days from 2020-06-05. Every number below is what
somebody would have seen ([results/replays.json](results/replays.json)).

**Result.** Version 2.0 judges every image by itself. Version 3.0 also judges the average of the last
images (experiment 3), and moves them into place first (experiment 5). Ground that was ever part of a
confirmed alert:

| Destroyed | 2.0 | 3.0 | Quiet | 2.0 | 3.0 |
|---|---|---|---|---|---|
| Gaza City | 2.7 % | 94.6 % | Uzhhorod 2022–23 | 0.3 % | 2.6 % |
| Bakhmut | 5.3 % | 65.6 % | Uzhhorod 2020–21 | 3.1 % | 6.4 % |
| Marinka | 11.0 % | 63.8 % | Uzhhorod 2026 | 0.6 % | 7.4 % |
| Popasna | 2.9 % | 36.8 % | Ternopil | 0.6 % | 1.7 % |
| Rubizhne | 3.1 % | 38.3 % | Chernivtsi | 0.2 % | 1.4 % |
| | | | Suceava | 0.3 % | 3.9 % |
| | | | Amman | 0.4 % | 3.0 % |

What is found has its price in the quiet towns. The confirmed places there went from 2.7–8.2 to
3.8–14.9 a year on 10 km², and the dates with a message from 14–25 % to 22–34 % of all.

The share that is marked follows the fighting, some weeks behind:

| | |
|---|---|
| Rubizhne, taken in May 2022 | April 2022 2 %, June 20 %, August 34 %, a year later 38 % |
| Popasna, taken in May 2022 | April 2022 0 %, June 9 %, August 23 %, December 32 % |
| Marinka, fought over since March 2022 | May 2022 1 %, July 12 %, September 25 %, January 2023 46 %, March 59 % |
| Bakhmut, taken in May 2023 | January 2023 2 %, March 8 %, May 37 %, July 63 % |
| Gaza City, war since October 2023 | December 2023 21 %, February 2024 57 %, April 80 %, June 94 % |

**A correction that came later.** The first trial of 3.0 left the images where the archive had put them.
It marked 73 % of Bakhmut, but part of that was not damage: one orbit had jumped by 14 m in May 2022.
In January 2023 the trial had 11 % marked, and it is 2 % with the images in place. The town with an
image of each orbit every six days, `uzh6`, had 13 % of its ground in a confirmed alert instead of 6 %.
That led to experiment 5.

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

### Felled forest

**Why.** Trees that were felled and still lie there can return as much radar as standing ones, for weeks or
months. All the same the page said "between A, when a clear image did not show it, and B", beside a photograph
from "before" on which the ground was already bare.

**Method.** All 425 clearings that Snitch reports on the squares of section 1 and that photographs can date, as
the page dated them. The photographs show when each spot was last seen with trees and when it was first
seen bare. (`forest.py when`, [results/forest-dates.json](results/forest-dates.json))

**Result.** Of 100 clearings each:

| | Clearings | The last radar image without it is named, but half of it was bare before that | A photograph from before shows the trees | They really stood on it | Half of it was bare on it | Days from there to the radar image (median) |
|---|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6) | 174 | 22 | 93 | 94 | 4 | 81 |
| Felled elsewhere (L1, M1, C1, K1) | 55 | 9 | 98 | 98 | 0 | 64 |
| Burnt, Peru (U1, U2) | 120 | 72 | 94 | 98 | 0 | 127 |
| Dry forest, Bolivia (G1, D2, V0 to V2) | 56 | 25 | 91 | 98 | 2 | 66 |
| Rubber, Cambodia (K2) | 4 | 0 | 100 | 100 | 0 | 62 |
| Plantation, Sumatra (R1) | 16 | 0 | 100 | 100 | 0 | 78 |
| All | 425 | 34 | 94 | 97 | 2 | 86 |

**Decision.** For forest radar the date no longer starts at a radar image but at the last photograph on which
the trees still stand: "between A, when a photograph still showed the trees, and B, when radar first showed them
gone". They stand if the middle of the outline has a burn ratio of at least 0.3, and at most 0.05 less than the
greenest tenth of what surrounds it. That photograph is shown as "before". Where the year before has none
(6 of 100), the page says "before B" and no more. It then shows the oldest clear photograph and says that the
trees may have been gone: on those they stood in 56 of 100 cases.

**What did not work.**

- *Less strict:* up to 0.1 behind the greenest tenth. That finds a photograph for 97 of 100 instead of 94, but the
  trees really stood on 88 of 100 instead of 96. Held against the middle of the trees around instead of the
  greenest tenth of everything, it is 63.
- *A photograph for the other end as well,* the first on which the ground is bare. A limit that is right in 97 of
  100 cases (0.4 behind the greenest quarter) finds one for a quarter of the clearings only, and the time
  between the two dates shrinks from 78 to 75 days on one half of the squares, and from 88 to 80 on the other.
  Not worth another rule.

**Not settled.** The limits were picked with all squares in view, so nothing was held back to confirm them. None of
the squares has conifers or a winter. Where nothing is green, no photograph counts as one with trees.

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
  1.3 dB once the images are moved into place.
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

Averaging neighbours smooths the image as well, which raises every mark, false ones too. A spline hardly
smooths it.

**Decision.** Every radar image is moved into place before Snitch learns from it or judges it, in all five
radar methods (`snitch/registration.py`). What that took to get right:

- *One shift for the whole image is not enough.* Along the strip the error usually drifts by 2.5 m per km,
  in one forest in Bolivia by 14 m. So Snitch fits a smooth surface of shifts, with a point every 2.5 km
  at most.
- *Chance finds a shift too.* On ground with nothing but speckle some shift always fits a little better.
  An image is only moved if its shift fits clearly better than the same shift the other way round. Of 60
  invented images without any pattern none was moved (`in_place.py speckle`).
- *What is new on the ground must not have a vote.* In one corner of a forest in Bolivia, rows of felled
  trees looked like a shift of 48 to 59 m for three months, to every satellite alike. Ground that
  differs by more than three times the usual spread is left out, which leaves 6 m of it.
- *It takes ground to go by.* The table shows how often a known shift of 40 to 60 m is found to within
  7 m, on pieces of real images (`in_place.py known`). So at least two kilometres are read, even for a
  site of a few hundred metres.

  | Ground | Uzhhorod | Bakhmut | Gaza City | Suceava |
  |---|---|---|---|---|
  | 400 m | 54 % | 21 % | 6 % | 42 % |
  | 800 m | 99 % | 60 % | 36 % | 82 % |
  | 1.3 km | 100 % | 96 % | 100 % | 94 % |
  | 2 km | 100 % | 100 % | 100 % | 93 % |

- *Gaps in an image.* Leaving out a rim around them cost everything where there were many small ones: with
  every twelfth row missing, nothing could be moved. Only the gaps themselves are left out now.
- *How far.* Up to 65 m. What lies further off cannot be put right. Mostly that is noticed, and the alert
  carries a caveat, but not always.

How exact it is: VV and VH, asked one without the other, lie 1.0 to 1.7 m apart in the middle, and less
than 3 to 4 m in nine of ten cases (`in_place.py bands`). What it is worth shows at walls and river
banks. This is the usual difference from the average there, for each orbit (`in_place.py edges`,
[results/in_place.json](results/in_place.json)):

| Orbit | 29 | 80 | 102 | 153 |
|---|---|---|---|---|
| Uzhhorod 2020–21, as they lie | 2.6 dB | 4.6 dB | 2.4 dB | 4.2 dB |
| in place | 1.6 dB | 1.7 dB | 1.7 dB | 1.5 dB |
| Uzhhorod 2022–23, as they lie | 3.8 dB | 1.9 dB | 3.3 dB | 1.7 dB |
| in place | 1.6 dB | 1.6 dB | 1.6 dB | 1.5 dB |
| Uzhhorod 2026, as they lie | 1.9 dB | 4.6 dB | 4.2 dB | 2.5 dB |
| in place | 1.6 dB | 1.6 dB | 1.7 dB | 1.5 dB |

**What it changes for the methods.**

- *Battle damage.* The whole of Snitch once with every image where the archive put it, and once with
  images in place (`replay.py`):

  | | Ground ever in a confirmed alert, as they lie | in place | Confirmed places a year on 10 km², as they lie | in place |
  |---|---|---|---|---|
  | Gaza City | 97.8 % | 94.6 % | | |
  | Bakhmut | 71.0 % | 65.6 % | | |
  | Marinka | 62.4 % | 63.8 % | | |
  | Popasna | 39.9 % | 36.8 % | | |
  | Rubizhne | 36.0 % | 38.3 % | | |
  | Uzhhorod 2020–21 (quiet) | 14.3 % | 6.4 % | 8.7 | 10.0 |
  | Uzhhorod 2022–23 (quiet) | 1.9 % | 2.6 % | 7.5 | 8.5 |
  | Uzhhorod 2026 (quiet) | 4.7 % | 7.4 % | 14.9 | 14.9 |
  | Suceava (quiet) | 2.7 % | 3.9 % | 4.5 | 9.1 |
  | Ternopil (quiet) | 1.4 % | 1.7 % | 6.0 | 7.1 |
  | Chernivtsi (quiet) | 1.5 % | 1.4 % | 4.3 | 4.3 |
  | Amman (quiet) | 2.9 % | 3.0 % | 3.8 | 3.8 |

  It takes away what the jumps had put there: more than half of the wrong ground in Uzhhorod 2020–21, and
  in Bakhmut in January 2023, before most of the fighting in the town, 11.0 % became 1.7 %. Otherwise it
  does not make quiet towns quieter: in five of the seven a little more ground is marked, or a few more
  places.

- *Why a few more?* The first suspicion was that moving itself passes for a change. An image that is moved
  by half a pixel is smoothed a little, one that stays is not. If that mattered, images that were
  smoothed less than those of the year before would seem to have changed more. They do not: in twelve
  orbits of three quiet towns the two have nothing to do with each other (correlations from −0.21 to
  0.28, 0.01 on average, `in_place.py scatter`). What does change is the measure. Once its images lie in
  place, the year before varies less, in the worst orbit by 1.4 instead of 1.8 dB, so the same frost
  or the same new hall stands out more.

- *Site activity.* One town, one year and a half, two orbits (`activity-as-they-lie` and
  `activity-in-place` in [results/replays.json](results/replays.json)). In Uzhhorod 2020–21 orbit 80 jumps
  and orbit 102 hardly does:

  | | Ground ever in a confirmed alert, as they lie | in place | Confirmed places, as they lie | in place |
  |---|---|---|---|---|
  | orbit 80 | 9.4 % | 1.6 % | 18 | 37 |
  | orbit 102 | 1.2 % | 1.2 % | 29 | 34 |

  Only in place do the two orbits agree about the same town. That there are more places on orbit 80 then
  is no loss: the marks of a jump had run together into a few huge ones. In 2026, when images of orbit 80
  lie scattered both while the method learns and afterwards, moving them changes nothing (36 and 38
  places).
- *Forest disturbance* hardly changes, because it averages over 150 m: slightly fewer false places, and in
  seven of nine squares about as many clearings found. In the other two it is up to 6 in 100 fewer.
- *Floods:* no difference at Oleshky, on any of four orbits (`flood-as-they-lie` and `flood-in-place` in
  [results/replays.json](results/replays.json), the middle 4 km of `oleshky8`).

**Not settled.** Which of the positions is right. An outline on the map can lie some tens of metres beside
the place. Indigo's archive on AWS does not seem to have the fault: in six American towns between 2017
and 2020 no image had to be moved by more than 10 m.

## 6. A damaged image

One of about 3,100 images is broken:
`S1A_IW_GRDH_1SDV_20241217T154058_20241217T154123_057034_070249_rtc` (Gaza, 17 December 2024). Its VV echo
over the city is −51 dB instead of −6.5 dB. Averaged with others it marked the entire city as destroyed.
Radar cannot measure an echo of −51 dB. Snitch now treats everything below −40 dB as no data.

## 7. How much of a large flood is marked?

**Why.** The Kakhovka dam broke on 6 June 2023. This began as a check whether moving the images
(experiment 5) changes what the flood method finds below it. It does not. But three days after the
break the echo had fallen by more than 5 dB on 25 % of a square of 4 km, and only 17 % were marked.

**The cause.** The method takes what darkens all ground for frost or drought, and took the median change
of the site for that. A flood moves the median too. So the more ground it covered, the more of it was
taken for the weather, up to 4 dB. And the method was shown nothing but the flood plain: slopes and
high ground had been left out before.

**Method.** `flood.py` judges every image in overlapping squares of 2 km, each as if it were a site. For
the days of a flood it sorts them by how much of the square is under water, which is what the
published rule marks if nothing is taken for weather. On the other days nothing should be marked. No
photograph shows the height of the flood below the dam: on 8 June there is nothing but cloud, and by
the 18th most of the water had gone.

**Result.** The share of the water that is marked ([results/floods.json](results/floods.json)):

| Of the square under water | Squares | Kakhovka, 2.0 | 2.1 | Squares | Platte, 2.0 | 2.1 |
|---|---|---|---|---|---|---|
| 2 to 20 % | 43 | 66 % | 82 % | 127 | 74 % | 81 % |
| 20 to 35 % | 35 | 31 % | 70 % | 30 | 31 % | 77 % |
| 35 to 50 % | 18 | 13 % | 63 % | | | |
| over 50 % | 15 | 1 % | 27 % | | | |

On 12,484 squares without a flood, from eight towns and from the time before the two floods, something
was marked on 208 with 2.0 and on 197 with 2.1, more than 1 % on 61 and 64. Two thirds of them are at
Suceava, the worst in March 2022.

**What was tried:**

- *Leaving what is under water out of the median,* and again with what is found then, until nothing
  changes. Of the square of 4 km, 28 % is marked then instead of 17 %.
- *How much to take for weather at most.* With 4 dB, 2 % is found where a third to a half of a square is
  under water, with 2.5 dB 29 %, with 1.5 dB 65 %. But then frost becomes a flood: in the frozen
  January of the Platte River something is marked in 45 of 48 squares with 1.5 dB, in 30 with 2 dB, in
  16 with 2.5 dB and in 10 with 4 dB.
- *How far to look around the square.* 500 m help little, 2 km help much: 84, 70, 66 and 33 % instead of
  72, 44, 38 and 19 % in the four rows of the table.
- *Telling ice from water by the echo.* It cannot be done in one image. Frozen fields at Marinka
  returned 4.0 dB less than usual in VH and 4.0 to 4.6 in VV, a square with 68 % of it under water 5.4
  and 4.0.
- *Only in the cold months.* From April to October no town of nine ever got darker than 1.1 dB as a
  whole, except by wet snow and bare fields in April. But winter is another time elsewhere, and there
  are floods in winter as well.
- *Taking the brightest quarter of the site for dry.* Ends at the same value.

**Against photographs.** On the Platte River the water of three dates in April and May 2019 can be seen.
With the flooded ground left out of the median, 44, 61 and 61 % of the new water is marked, instead of
42, 54 and 58 %. Of what is marked, 13, 25 and 23 % looks dry there, instead of 12, 22 and 22 %.

**Snitch as a whole.** `replay.py oleshky8 2023-05-20 50 --recipe flood_radar --orbit N` watches the middle
4 km. Ground in a confirmed alert (`flood-as-they-lie` and `flood-2.1` in
[results/replays.json](results/replays.json)):

| Orbit | First image after the dam broke | 2.0 | 2.1 |
|---|---|---|---|
| 14 | 9 June, three days after | 15.6 % | 24.3 % |
| 65 | 13 June | 11.2 % | 11.6 % |
| 87 | 14 June | 10.6 % | 10.9 % |
| 138 | 6 June, the morning it broke, then the 18th, when most of the water had gone | 0 | 0 |

The more ground was under water, the more the new version finds. On the first three orbits one message
was sent, about that image, and none about the 24 others that were judged.

**Decision.** Version 2.1 of the flood method: the median of the site and 2 km around it, without what is
under water, and at most 2.5 dB.

**Not settled.** Where more than half of a site is under water, three quarters of it are still missed.
The result says so when much was taken for the weather.

## 8. What do battle damage and site activity mark in a quiet town?

**Why.** Battle damage confirms 4 to 15 places a year on 10 km² in towns where nobody fights, site activity
9 to 16. Whoever gets such a message wants to know whether anything is there.

**Method.** `photographs.py` takes two clear photographs (Sentinel-2) of the same season, one from before
Snitch began to watch and one from the end, and asks how much every spot changed in five bands. Every
confirmed place is compared with 300 patches of the same town, of the same shape and put down at
random. If the marks were chance, one in five would have changed more than 80 % of such patches. Radar
marks tend to lie on large buildings and yards, though, which may change more than gardens in any
year. So the same places were also compared between two photographs from before anything was marked.

**Battle damage** ([results/photographs.json](results/photographs.json)). Places that changed more than
80 % of like patches, and more than 95 %:

| | Confirmed places | by chance | in the years before | in the time watched |
|---|---|---|---|---|
| Uzhhorod 2022–23 | 17 | 3 and 1 | 6 and 3 | 12 and 9 |
| Suceava 2022–23 | 14 | 3 and 1 | 5 and 3 | 8 and 4 |
| Uzhhorod 2026 | 31 | 6 and 2 | 15 and 6 | 23 and 12 |
| together | 62 | 12 and 3 | 26 and 12 | 43 and 25 |

- At about half of the places something had really changed. That is what it takes to get from 26 to 43,
  if such a change always comes out above the 80 %.
- What it was can be seen in the pictures that the script writes: new blocks of flats, halls, a sports
  ground, a yard cleared next to a shopping centre.
- The doubt was right. Held against chance alone, six in ten would have passed for real.
- At the others nothing stands out in the photographs. Eight of the places in Uzhhorod in 2026 were first
  seen between 6 and 19 January. Four of those cover 6 to 36 ha each, in patches scattered over the whole
  town, which is what winter weather does.
- With the images where the archive put them (experiment 5), Suceava had 7 confirmed places and 6 of them
  above 80 %. The 7 that came with moving them add only 2.

**Site activity.** The same comparison for its confirmed places in Uzhhorod, watched from orbit 80:

| | Confirmed places | by chance | in the years before | in the time watched |
|---|---|---|---|---|
| Uzhhorod 2022–23 | 21 | 4 and 1 | 10 and 6 | 13 and 9 |
| Uzhhorod 2026 | 38 | 8 and 2 | 27 and 15 | 37 and 26 |

In 2026 something is to be seen at nearly every place: a sports field on which a building stands now, a
large building site at the airfield, new halls. That there was already much to see there the year before
fits: where people build, they build for years. In 2022–23 it is less clear. Its photographs are two
years apart, and in two years every town changes a little everywhere.

**Decision.** Both methods stay as they are. They say that they see change and not why, and what is behind
their marks in a quiet town.

**Not settled.** A photograph has pixels of 10 m and does not show everything that radar does, such as a
roof that was taken off and put on again between the two days.

## 9. Does an image show the site at all?

**Why.** In three forests far apart, the images with the most places for nothing were taken within three
days: on 30 May 2026 in Peru, on 31 May in Bolivia and on 1 June in Cambodia, all by Sentinel-1D. Such an
image is as sharp as any, but laid next to its neighbours it shows other ground. ESA has
described the fault (technical note ESA-EOPG-EOPGMQ-TN-2026-91, of which only excerpts could be read from
here): from 29 May, 16:03 UTC, the clock of the satellite was wrong. After a fifth of a second it is
1.2 km further on.

**How many are there?** Experiment 5 had looked for images that lie up to 80 m off. `other_ground.py
search` looks up to 1.5 km around. Of 6,919 images of 33 places, only the seven with this fault lie more
than 70 m off ([results/far_search.json](results/far_search.json)). (One of the Platte, frozen in January
2018, fits as well 130 m away as in its place. That is chance.) When the fault ended was looked up in 46
cities all over the world: the last image with it was taken at 16:19 UTC on 1 June, and the first one that is
right again at 21:45. The ground lies 1.21 to 1.23 km too
far south on the way south, as far north on the way north, and 170 to 350 m too far east. Nothing in the
file says so. In mountains the image can look as if it were in place, because the archive has worked the
slopes of the right place into it.

**What it does.** Quiet Uzhhorod for 40 days around 1 June, with that image and without it (`replay.py
uzhnow 2026-05-22 40`, `clock-fault-used-…` and `clock-fault-left-out-…` in
[results/replays.json](results/replays.json)). On that day:

| | with it | without it |
|---|---|---|
| Battle damage | 8 alerts, 1,369 ha | nothing |
| Site activity | 2 alerts, 609 ha | nothing |
| Flooding | nothing | nothing |

None of it was confirmed, because the next image showed the town again.

**A rule for the next time.** A list of known faults only helps after the fact. So Snitch compares
pictures, as somebody would who lays two photographs on top of each other: what stands out from the 200 m
around it, in the new image and in the average of the last three. An image is refused if it fits clearly
better (by 0.15, as a correlation) in one other place than in its own, and than in any third.

**Result.** `other_ground.py try` cuts windows out of the images of 27 places and shows each to Snitch
three times: as it is; with the ground that lies 1.2 km further along the flight; and as if everything on
the ground were new since the last image, for which it is held against another place. Only the second may
be refused. The rule was chosen by windows in the middle. What it is worth shows in the corners
([results/other_ground.json](results/other_ground.json)):

| Window | as it is: refused | all new: refused | 1.2 km further: recognised | images with the fault: recognised |
|---|---|---|---|---|
| 2 km, corners | 0 of 7,784 | 2 of 6,226 | 96.9 % | 24 of 28 |
| 2 km, middle | 0 of 1,946 | 1 of 1,636 | 94.6 % | 6 of 7 |
| 3.5 km | 0 of 1,066 | 0 of 642 | 98.2 % | 7 of 7 |
| 5 km | 0 of 1,946 | 0 of 1,212 |  | 7 of 7 |

**What was tried:**

- *Comparing with what was learned* instead of the last images. After some years much has been felled or
  built, and 1 to 2 % of the good images of 2 km fit better elsewhere. So that only raises the suspicion.
- *Better elsewhere than in place, and nothing else.* Right for all 4,372 real windows. But where everything
  on the ground is new, an image fits nowhere, and by chance a little better in some places than in others.
  Up to 62 in 100 such images of 2 km were refused. After a flood or a battle that would be the one image
  that matters. Asking for one place that stands out ended it.
- *Searching only along the flight.* No safer, and near the poles the satellites do not fly north to south.

**Decision.** The known fault is in `snitch/constellation_events.json`, the rule is `displaced` in
`snitch/registration.py`. Such an image is neither judged nor learned from. It stays on record with its
picture and the reason.

**Not settled.** On 2 km of forest without fields, roads or rivers there is little to go by, and on frozen
fields half of the displaced images were not recognised. Nor would one be that lies more than 1.7 km off.

## Running them

```bash
.venv/bin/python experiments/fetch.py marinka 37.5050 47.9420 2022-02-24 2023-08-31
.venv/bin/pip install time-machine
.venv/bin/python experiments/replay.py marinka 2022-03-01 550          # about 3 minutes
.venv/bin/python experiments/replay.py --table now 2.0
.venv/bin/python experiments/misplaced.py place marinka
.venv/bin/python experiments/in_place.py known marinka
.venv/bin/python experiments/replay.py suceava 2022-03-01 550 --tag look --keep
.venv/bin/python experiments/photographs.py look suceava 2021-09-07 2023-09-12
.venv/bin/python experiments/fetch.py platte -95.8900 41.0600 2018-12-01 2019-06-30 --km 8
.venv/bin/python experiments/flood.py platte --wet 2019-03-14 2019-06-30
.venv/bin/python experiments/flood.py oleshky8 --wet 2023-06-06 2023-06-20
.venv/bin/python experiments/other_ground.py search marinka
.venv/bin/python experiments/other_ground.py try marinka               # needs bakhmut, K1 and platte
.venv/bin/python experiments/other_ground.py table
.venv/bin/python experiments/forest.py fetch L1 -65.3450 -9.1080       # about 3 minutes
.venv/bin/python experiments/forest.py look L1                         # the photographs, to check the dates
.venv/bin/python experiments/forest.py try L1 --rule snitch paper snitch,polar=max
.venv/bin/python experiments/forest.py table
```

`--code PATH` lets `replay.py` and `flood.py` run another copy of Snitch, for example an older version
from `git worktree`. `replay.py` takes any of the methods (`--recipe`), and for those that keep to one
radar orbit also `--orbit`.

The trials of experiments 3 and 4 were quick scripts that are not kept, and so were the "other questions" of
experiment 1. What they settled is in the methods themselves, and `replay.py` and `forest.py` test those.
