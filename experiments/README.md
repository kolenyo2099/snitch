# Experiments

What was tried on real images, what came out, and what followed from it, including what did not
work. [BUILD.md](../BUILD.md) says how the methods work. This says why they work that way.

All images come from archives that anybody can read without an account. The numbers are in
[`results/`](results), and where a script can repeat them it is named. The images themselves are not
in the repository; `fetch.py` and `forest.py fetch` read them again.

| | Question | Answer | What followed |
|---|---|---|---|
| [1](#1-does-forest-radar-find-clearings) | Does forest radar find clearings, and is it any better than the published method? | It used to report 120 to 145 places a year on 10 km² of forest that still stands. Rewritten, it finds as many clearings as the published method, most of them sooner, and reports 2 to 6 places a year for nothing instead of 9 to 21 | R2. What was just felled, and a shower over a part of a large site, no longer pass for the weather (version 2.1) |
| [2](#2-does-battle-damage-see-a-shelled-town) | Does battle damage see a shelled town? | Hardly, as long as each image is judged by itself: 3 to 11 % of the ground | Averages of several images as well (R9, version 3.0): 37 to 95 % in the towns on which they were chosen, 4 to 94 % in others ([14](#14-does-battle-damage-do-elsewhere-what-it-did-in-its-own-towns)) |
| [3](#3-which-average-and-which-limit) | Which average, and which limit? | The last 3, 5 and 8 images of each orbit, over 150 m | In 3.0 |
| [4](#4-on-which-day-did-it-happen) | On which day did it happen? | The result maps lag by weeks. The images themselves name an interval of some six weeks. For changes put in by calculation it comes too late for 4 to 12 %, too early for up to 19 %, and for up to 22 % there is none. Not for forest: photographs had shown bare ground before the last radar image that clearly did not show a clearing, for 68 % of the burnt ones and 13 % of all others | In 3.0. For forest radar, photographs say until when the trees stood |
| [5](#5-do-the-radar-images-lie-on-top-of-each-other) | Do the radar images of the archive lie on top of each other? | No. They are up to 60 m apart. Mostly they stay so for months and then jump. In 2026 they changed from image to image on one orbit | Every image is moved into place first, in all radar methods |
| [6](#6-a-damaged-image) | Can one damaged file raise a false alarm? | Yes, over a whole city | Echoes weaker than radar can measure count as no data |
| [7](#7-how-much-of-a-large-flood-is-marked) | How much of a large flood is marked? | The larger it was, the less. Of what the method's own limits take for water, a third where it covered a quarter of the site, nothing where it covered most of it | The land around tells the weather (R4, version 2.1): two thirds to four fifths of that, as long as less than half of the site is under water. But those limits do not see all water: on photographs it is less ([16](#16-how-much-of-a-flood-is-marked-elsewhere-and-what-if-it-covers-everything)) |
| [8](#8-what-do-battle-damage-and-site-activity-mark-in-a-quiet-town) | What do battle damage and site activity mark in a quiet town? | Roughly, at half of the places something had really changed, such as a new hall or a cleared yard. For site activity it was nearly all of them in one year, and a quarter in another. At the others photographs show nothing | Nothing was changed. The methods say so |
| [9](#9-does-an-image-show-the-site-at-all) | Does an image show the site at all? | Those of one satellite from three days in 2026 show ground 1.2 km away. In a quiet town that alone brought eight alerts for battle damage | They are left out, and Snitch recognises such an image by its picture |
| [10](#10-does-the-wind-on-open-water-pass-for-the-weather) | Does the wind on open water pass for the weather? | Yes. Where more than half of what is in sight is sea, what the radar methods took out as weather was wrong by 1 to 2 dB in VV and by 0.1 to 1.3 dB in VH. A flood on a calm day could stay unseen, and a storm looked like activity in a harbour | Open water is told by its echo and left out (all radar methods but battle damage): less than 0.4 and 0.3 dB |
| [11](#11-is-it-a-cloud-or-has-the-ground-turned-white) | Is it a cloud, or has the ground turned white? | Where white ground covered more than two thirds of a small site, it was a cloud for good, and the site was never judged again | Images from fair days may vouch for it, however little they showed: of 572 cases on 52 sites 38 stay unjudged instead of 556, most of them in Shanghai |
| [12](#12-does-vegetation-loss-tell-a-felling-from-the-seasons) | Does "Vegetation loss" tell a felling from the seasons? | Hardly: on places where nothing is known to have gone it marked 15 % of the ground on the average photograph. Rewritten, it marks 1.0 %, on places that had no part in it. The price: in two plantations there it finds 80 of 100 clearings instead of all of them. In the squares of forest on which the rule was chosen it is 99 | R1, version 2.0. Where it still fails is in its description |
| [13](#13-a-fair-test-does-it-help-to-know-the-season) | Would "Vegetation loss" be better if it knew how much the ground strays at this time of the year? | On squares drawn at random that takes away 73 % of what is wrong, but also 19 % of the real losses. 5 % had been allowed | Left out. A by-product: of what the method confirms in ordinary forest, about three quarters is real, as two AI agents saw it |
| [14](#14-does-battle-damage-do-elsewhere-what-it-did-in-its-own-towns) | Does battle damage do elsewhere what it did in its own towns? | No. Of seven other destroyed towns it marks 4 to 94 % of the ground, 24 % in the middle. Of nine towns without a war, drawn at random, it marks 1 to 25 %. In the two with the most some of that was real, such as a village pulled down | The app and the documents say so. The averages stay: without them it is 2 % in the middle |
| [15](#15-how-much-of-a-clearing-does-vegetation-loss-outline) | How much of a clearing does "Vegetation loss" outline? | 91 % in 14 squares, but a fifth or a third in some places. To draw the outline on over what nearly reaches the limit takes in 172 ha more of the clearings and 771 ha of something else | Left out. The alert says how much ground right next to the outline lost nearly as much |
| [16](#16-how-much-of-a-flood-is-marked-elsewhere-and-what-if-it-covers-everything) | How much of a flood is marked elsewhere, and what if it covers everything? | Of the new water on photographs 61, 43, 22 and 18 % in four floods. The largest share comes from a flood that stood for two months. If nearly all land in sight is under water, the method cannot tell it from frost | The app says how little it may mark, and sends a message when a site is darker than ever before (R4, version 2.2). In two of the four floods it would have come |

They were made in the last days of December 2026. What is not settled says so.

## How to read these numbers

A rule always does well on the places on which it was chosen. What it is worth shows on places that had no part
in that. Not every experiment had such places, and only for the last four (13 to 16) was anything about them fixed
beforehand. So this says for each what its numbers are worth:

| | The rule was chosen on | Tried | Checked on places without a part in it |
|---|---|---|---|
| 1 Forest radar | P1 to P6 and V0 to V2 | the published method, and some 20 variants of single steps on all squares, none of which was taken over afterwards | L1, M1, C1, K1, U1, U2, G1 and D2, and two plantations. The weather by parts: D15 and A15 |
| 2, 3 Battle damage | five destroyed and nine quiet towns | averages of 1 to 16 images, two circles, limits from 1.9 to 2.2, with and without what the town has in common | *none until section 14.* What section 2 reports comes from the towns that the rule was chosen on |
| 4 Dating | five towns, with changes put in by calculation; for felled forest all squares | several limits | *none* |
| 5 Images in place | two of the towns and two forests | four ways to move an image, several to find out how far | shifts of a known size, on other pieces of the same images |
| 6 A damaged image | that one image | | 1,280 images of seven places by the water |
| 7 Floods | the Dnipro and the Platte River | limits from 1.5 to 4 dB, three ways to tell what is dry | *none here.* Valencia came later (section 10), and four other floods (section 16) |
| 8 Quiet towns | nothing was chosen | | |
| 9 Displaced images | windows in the middle of 27 places | four rules | windows in the corners of the same images, which share up to 44 % of their ground with the middle, 22 % on average |
| 10 Open water | eight places | seven rules | Luleå and IJmuiden |
| 11 White ground | all six places | seven rules | *none* |
| 12 Vegetation loss | 36 places | a dozen variants | 15 places |
| 13 A spread by season | thirteen of those places | 33 variants | 30 squares drawn at random, one rule, a mark set beforehand: missed |
| 14 Battle damage elsewhere | nothing was chosen | | seven destroyed towns named beforehand, ten quiet ones drawn at random, marks set beforehand: it does worse there |
| 15 Outlines | D2, P3 and a live site | three ways | 14 squares, one rule, a mark set beforehand: missed |
| 16 Floods elsewhere | the Dnipro and the Platte River | one rule for the message. How floods are marked was left alone | four floods named beforehand and 22 places without one, two marks set beforehand: met, but one of them was badly set |

- *The places were picked by hand,* except in sections 13 and 14: because something is known to have happened
  there, or because they are of a kind that gives trouble. "Of 100 clearings" means of those in these squares.
- *How sure a number is* depends on how many places there are, and not on how many pixels or clearings. What
  happens in one square, such as a single shower, may fill half a column.
- *"For nothing"* means that nobody knows of anything there. Some of it is real, in a few places most of it,
  see sections 1, 8, 12 and 14.
- *Who did this.* An AI agent planned the experiments, ran them and wrote them up, and where "looked at" stands
  below, it looked at the photographs. Nobody trained in reading satellite images has checked it.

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

**Why.** The first version had only ever seen invented images. On real ones from Pará in Brazil it reported
120 to 145 places a year for nothing on 10 km² of standing forest, nearly all of them "confirmed". It was
rewritten (version 2.0) with nine squares in Brazil and Bolivia at hand. Two questions stayed open. Does
that hold in other forests? And is it any better than the published method, which at first could only be
read in part from here?

**Data.** 19 squares of 5 km on three continents. The radar images of one orbit each, moved into place
(experiment 5). When each spot stopped being forest is dated from all photographs (Sentinel-2) of these
years (`forest.py fetch`). `forest.py look` lays the photographs of a square side by side, to see whether
the dates are right. A clearing is ground side by side that went within the same 40 days. It counts as
reported once a fifth of it is, or half a hectare. Learned until April 2023, watched from June 2023 to
December 2026. That makes 2,491 radar images, 4,092 photographs and 10,600 ha of forest that went. Centres,
orbits and numbers of images are in [results/forest-squares.json](results/forest-squares.json).

| Square | Where | What happened | Forest gone |
|---|---|---|---|
| P1 to P6 | Pará, Brazil | rain forest, felled. The rule was chosen here | 3,065 ha |
| L1 | Amazonas, Brazil | rain forest, felled for pasture | 215 ha |
| M1 | Mato Grosso, Brazil | rain forest between fields, hardly touched: a test of false alarms | 15 ha |
| C1 | near Kisangani, Congo | small fields, then a plantation in blocks from December 2024 | 1,564 ha |
| K1 | Cambodia | forest, felled for irrigated fields | 862 ha |
| U1, U2 | Ucayali, Peru | swamp and floodplain forest that burnt in 2024 | 1,960 ha |
| G1, D2 | Santa Cruz, Bolivia | dry forest, felled | 810 ha |
| V0 to V2 | Velasco, Bolivia | dry forest, hardly touched but for a patch that burnt: a test of false alarms | 245 ha |
| K2 | Cambodia | rubber that sheds its leaves in February, felled in blocks | 419 ha |
| R1 | Riau, Sumatra | a plantation, cut and planted again in blocks | 1,445 ha |

Left out, and why: a square in Amazonas and three in the Chaco of Argentina and Paraguay, because the
archive has too few radar images there to learn from. Three in which hardly anything of what was cleared had
been forest. A savanna in Madagascar and a swamp in Bolivia, where fire and floods come and go, so that the
photographs could not tell what stands.

**A correction.** Until 30 December 2026 this section said that 11,697 ha had gone. It was 10,600. In rain
forest the burn ratio of each photograph was held against fixed limits, and between August and November 2024
smoke, drought and fires on the ground pushed it below them where the forest still stands: on 524 of 778 ha
in P5, on 242 of 368 in P2, on 331 ha in the eleven others together, and on 160 of 1,827 in A15 (below). It
came up when another method (section 12) seemed to miss those places. Now what the greenest tenth of the
forest lost on a photograph is given back to all of it, before anything is judged. Then 36 places were
looked at on photographs, without knowing which was which. Of 18 that the new dates drop, 14 were still
forest a year later, one was gone, and three could not be told. All 14 that they keep were gone. This
section also used to say that a sheet of photographs had been looked at for every square. For P1 to P6, on
which the rule had been chosen, nobody had done so. The rule was left as it was, and the tables were
measured again. With the wrong dates both methods had seemed to find fewer clearings than they do. Snitch:
over all 19 squares it reports 56 of 100 clearings on the first image and 81 at some time (it had been 53
and 77), and 4.1 places a year for nothing on 10 km², of which 0.6 are confirmed (it had been 4.0 and 0.5).
The published method: 36 and 77 (it had been 33 and 70), and 15.2 and 2.7 for nothing (it had been 15.5 and
2.5).

**A second doubt, and the plan to settle it.** Written and committed before the photographs were looked at. In
`C1` "Vegetation loss" (section 12) confirmed as lost most of what this section takes for standing forest.
Photographs of four days show why. The forest in the west of the square was felled between November 2025 and
January 2026. In April something green stood there again, so it was never seen bare three times in a row, which
is what the dates ask for. A place reported in such ground is excused if it fell behind the middle of the
standing forest on the photographs. But here the middle fell with it. So reports of a real felling counted as
reports for nothing: 36 of the 71 places that the published method confirmed for nothing on the eight squares
without a part. The mistake makes Snitch look better beside the published method than it is.

- *Question.* Should a place be held against the greenest tenth of the forest that is left, as the dates are
  since the correction above, and not against the middle? Known beforehand is what would follow: on those eight
  squares Snitch's detector would come to 4.6 places a year for nothing instead of 5.4, and to 0.9 confirmed
  instead of 1.4, the published method to 12.5 instead of 16.4, and to 2.9 instead of 6.5.
- *What is looked at* (`standing.py`). Places that Snitch or the published method reported in standing forest,
  drawn at random: 24 on which the two levels disagree, at most four from a square, eight that both call
  nothing, and eight that both excuse. And 15 pieces of standing forest in `G1`, `P5` and `V0` that "Vegetation
  loss" confirmed as lost, because the same mistake may lie there. Each is shown on four photographs: a year
  before, some weeks before, when it was least green, and some months after, in mixed order and without a word
  on what it is. It has *changed* if its trees were felled or burnt or stand in water. It *stands* if it looks
  like the forest around it, even if all of that is paler or barer than usual.
- *Rule.* If of the places on which the two disagree, and which can be told, at least 8 in 10 have changed, the
  greenest tenth becomes the level and the tables are made anew. If at most 2 in 10 have, the middle stays. In
  between, both numbers are given.

*What the photographs showed* ([results/standing-seen.json](results/standing-seen.json), `standing.py result`).
The answers were committed before they were held against the key.

| | Places | changed | stands | cannot be told |
|---|---|---|---|---|
| The two levels disagree | 24 | 6 | 14 | 4 |
| By both, nothing happened | 8 | 0 | 7 | 1 |
| By both, it changed | 8 | 3 | 4 | 1 |
| "Vegetation loss" confirmed it, in `G1`, `P5` and `V0` | 15 | 9 | 5 | 1 |

- *In between.* Where the levels disagree 6 of 20 places had changed, 3 in 10. So both numbers are given from
  here on, as the plan asks. (The plan names those of Snitch's own detector, 5.4 and 4.6. The tables follow a
  copy of its rule, as they do for every variant, and the copy comes to 5.8 and 5.0.)
- *The doubt was right about the Congo, and about little else.* All four of these places in `C1` had changed,
  but only 2 of 16 in the other squares. So the photographs speak for the greenest tenth in `C1` and for the
  middle everywhere else. Counted like that, which the plan had not foreseen, Snitch comes to 4.1 places a
  year for nothing on 10 km² over all 19 squares, of which 0.5 are confirmed, and the published method to
  14.5 and 1.9.
- *Either level excuses too much.* Of the eight places that both excuse, at most half had changed. Perhaps radar
  and photographs go astray in the same dry weeks. If nothing was excused at all it would be 5.5 and 1.2 for
  Snitch, 18.3 and 4.6 for the published method. More it cannot be.
- *Not quite blind.* The one who looked was the AI agent that had written the rule and drawn the squares. No
  sheet said which square a place was from, but the blocks of the plantation in `C1` can be told at sight.
  For 33 of the 55 places it looked at larger cuttings of the same photographs before it answered.

**The published method.** The alerts called RADD, by Reiche and others in
[2018](https://doi.org/10.3390/rs10050777) and [2021](https://doi.org/10.1088/1748-9326/abd0a8). For each
pixel they learn the median and the spread of its echo while it is forest. Each new image gives the odds
that it is forest no more, and images add up after Bayes. What moved the echo of the whole forest is taken
out first. An alert starts at a probability of 0.75, is shown from 0.85, and is confirmed above 0.975 or
dropped after 90 days. Snitch has all of that from them. Other steps it does in its own way:

| | Published | Snitch |
|---|---|---|
| Against speckle | a filter over many dates, how far it reaches is not said | the average over 150 m |
| VV and VH | the clearer one counts | both add up |
| Felled forest | returns four usual spreads less | returns 2 dB less |
| One image | starts an alert, how far it can count is not said (here: for any odds) | counts at most a hundred to one |
| Until it is confirmed | 90 days | no limit, but half of the evidence fades in 60 days |
| Smallest place | 0.2 ha | 0.5 ha |
| Reported | from 0.85 | from 0.75 |

`forest.py` follows both, step by step, through the same images. For the published one an average over 70 m
stands in for the filter. It seems a fair copy: in the ten squares of rain forest 96 % of the hectares it
confirmed had really been cleared, and 99 % if the "standing" forest of `C1` is left out. The paper says 97.6 ±
4.8 %, checked by hand in the Congo Basin.

**Result** ([results/forest.json](results/forest.json), `forest.py table`). Of the clearings in 100:
reported on the first image after the trees went / ever reported / ever confirmed. Snitch's rule had been
chosen on P1 to P6 and V0 to V2. The other squares had no part in it.

| | Clearings of | how many | Snitch | Published | with 150 m and 0.5 ha |
|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6) | over 10 ha | 28 | 100 / 100 / 96 | 93 / 100 / 89 | 96 / 100 / 100 |
|  | 2 to 10 ha | 87 | 86 / 97 / 89 | 48 / 85 / 70 | 72 / 95 / 85 |
|  | 0.5 to 2 ha | 292 | 57 / 78 / 69 | 26 / 67 / 58 | 43 / 74 / 64 |
| Felled elsewhere (L1, M1, C1, K1) | over 10 ha | 35 | 94 / 97 / 97 | 91 / 100 / 100 | 94 / 97 / 97 |
|  | 2 to 10 ha | 59 | 85 / 90 / 95 | 64 / 97 / 97 | 81 / 92 / 95 |
|  | 0.5 to 2 ha | 167 | 64 / 77 / 84 | 49 / 83 / 84 | 59 / 76 / 81 |
| Burnt, Peru (U1, U2) | over 10 ha | 18 | 78 / 100 / 100 | 50 / 100 / 100 | 83 / 100 / 100 |
|  | 2 to 10 ha | 57 | 46 / 100 / 100 | 19 / 96 / 86 | 44 / 100 / 100 |
|  | 0.5 to 2 ha | 279 | 34 / 90 / 90 | 15 / 82 / 62 | 30 / 87 / 82 |
| Dry forest, Bolivia (G1, D2, V0 to V2) | over 10 ha | 22 | 95 / 95 / 95 | 82 / 100 / 95 | 91 / 100 / 95 |
|  | 2 to 10 ha | 55 | 80 / 91 / 93 | 58 / 93 / 85 | 71 / 93 / 93 |
|  | 0.5 to 2 ha | 124 | 44 / 77 / 70 | 31 / 73 / 67 | 39 / 75 / 73 |
| Rubber, Cambodia (K2) | over 10 ha | 12 | 58 / 58 / 75 | 75 / 75 / 75 | 75 / 75 / 75 |
|  | 2 to 10 ha | 20 | 50 / 55 / 65 | 60 / 65 / 65 | 55 / 60 / 65 |
|  | 0.5 to 2 ha | 35 | 54 / 66 / 86 | 60 / 89 / 86 | 51 / 74 / 86 |
| Plantation, Sumatra (R1) | over 10 ha | 13 | 23 / 23 / 23 | 23 / 23 / 23 | 23 / 23 / 23 |
|  | 2 to 10 ha | 23 | 9 / 9 / 9 | 4 / 4 / 4 | 9 / 9 / 9 |
|  | 0.5 to 2 ha | 35 | 11 / 11 / 11 | 9 / 11 / 11 | 9 / 11 / 11 |

(A mark from before the trees went does not count as a report of the clearing. If it is confirmed after they
went, the clearing counts as confirmed. So more can be confirmed than were "ever reported".)

What was reported where forest still stands: places a year on 10 km², reported and confirmed. Places that
turned out to have changed after all, such as small fields that were green again within weeks, are not among
them. As the blind look has not settled what such a place is held against, both numbers are given: against the
middle of the forest, and against its greenest tenth.

| | Snitch: middle | greenest | Published: middle | greenest | with 150 m and 0.5 ha: middle | greenest |
|---|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6) | 3.5 and 0.3 | 2.1 and 0.2 | 11.2 and 1.8 | 9.8 and 1.7 | 9.3 and 1.5 | 7.6 and 1.1 |
| Felled elsewhere (L1, M1, C1, K1) | 4.2 and 0.6 | 4.1 and 0.2 | 13.2 and 7.1 | 8.7 and 2.0 | 10.2 and 2.0 | 9.0 and 0.6 |
| Burnt, Peru (U1, U2) | 5.6 and 2.5 | 5.6 and 2.5 | 21.3 and 6.0 | 20.4 and 5.0 | 16.3 and 4.4 | 16.3 and 4.4 |
| Dry forest, Bolivia (G1, D2, V0 to V2) | 4.3 and 0.5 | 3.1 and 0.1 | 18.8 and 1.1 | 16.1 and 0.7 | 17.2 and 1.4 | 14.4 and 1.0 |
| Rubber, Cambodia (K2) | 4.4 and 0.0 | 3.2 and 0.0 | 17.6 and 1.6 | 11.2 and 1.6 | 10.4 and 2.4 | 7.2 and 2.0 |
| Plantation, Sumatra (R1) | 0.0 and 0.0 | 0.0 and 0.0 | 3.1 and 3.1 | 3.1 and 3.1 | 3.1 and 3.1 | 6.2 and 3.1 |
| **All 19** | 4.1 and 0.6 | 3.1 and 0.3 | 15.2 and 2.7 | 12.6 and 1.7 | 12.6 and 1.8 | 10.8 and 1.3 |

How much of the area that was confirmed had really been cleared, and how much of the inside of the clearings
was confirmed:

| | Snitch | Published | with 150 m and 0.5 ha |
|---|---|---|---|
| Pará, Brazil (P1 to P6) | 98 % / 88 % | 99 % / 54 % | 97 % / 77 % |
| Felled elsewhere (L1, M1, C1, K1) | 93 % / 99 % | 95 % / 85 % | 92 % / 99 % |
| Burnt, Peru (U1, U2) | 95 % / 93 % | 98 % / 60 % | 95 % / 84 % |
| Dry forest, Bolivia (G1, D2, V0 to V2) | 96 % / 80 % | 98 % / 68 % | 94 % / 79 % |
| Rubber, Cambodia (K2) | 98 % / 91 % | 98 % / 90 % | 89 % / 91 % |
| Plantation, Sumatra (R1) | 98 % / 16 % | 94 % / 5 % | 96 % / 10 % |

(In `C1` 172 ha count as wrong for Snitch, 101 for the published method and 165 for the third. Most of that
had been felled after all. Without it 99, 99 and 98 % would be right of what was felled elsewhere.)

How sure is that? The number of squares decides, not the number of clearings. On the eight squares of forest
that had no part in choosing the rule, with the 90 % that remain in between when those are drawn again and
again:

| | Of 100 clearings on the first image | ever | For nothing: middle | confirmed | greenest | confirmed |
|---|---|---|---|---|---|---|
| Snitch | 55 (40 to 72) | 87 (82 to 90) | 5.8 (4.1 to 9.3) | 1.4 (0.6 to 2.5) | 5.0 (3.7 to 7.1) | 0.8 (0.1 to 1.7) |
| Published | 38 (22 to 56) | 85 (83 to 88) | 16.4 (10.8 to 23.3) | 6.5 (2.4 to 14.5) | 12.6 (7.0 to 17.1) | 2.9 (1.5 to 4.2) |
| with 150 m and 0.5 ha | 51 (38 to 67) | 86 (81 to 89) | 13.0 (8.7 to 16.4) | 2.7 (1.1 to 4.8) | 11.6 (6.5 to 14.6) | 1.7 (0.4 to 3.2) |

What is hard for one method is hard for the other too. So the difference between Snitch and the published
method is surer than that: on the first image Snitch reports 17 more of 100 clearings (14 to 22 more). For
nothing it reports 11 places a year less by the middle of the forest (4 to 17 less), and 8 less by its greenest
tenth (1 to 12). In the end both find about the same (4 less to 5 more).

**What it shows.**

- Over all 19 squares Snitch reports 56 of 100 clearings on the first image, 81 at some time, and confirms
  80. The published method comes to 36, 77 and 69. For nothing Snitch reports 4.1 places a year on 10 km²
  and confirms 0.6, the published method 15.2 and 2.7. Held against the greenest tenth of the forest it
  is 3.1 and 0.3, and 12.6 and 1.7.
- That does not hold everywhere. In rain forest that was felled outside Pará the published method finds a
  few more in the end (medium and small ones), though later. In the rubber plantation Snitch is not sooner,
  and it had marked some of the clearings before the trees went.
- With the average over 150 m and at least half a hectare (last column), the published method is sooner as
  well, and misses no more. It still reports more places for nothing: three times as many over all squares,
  and a little more than twice as many on the eight that had no part in Snitch's rule.
- Forest that burnt is found as well, but later: the echo of the swamp forest in Peru fell only over months.
- *A plantation can be invisible.* The land cover map takes five sixths of what was cut in Sumatra for
  fields, and Snitch watches only forest. With the forest of the photographs instead of the map it reports
  13 of 13 large ones on the first image, 21 of 23 medium and 32 of 35 small ones, and one place in standing
  forest, never confirmed. So it is the map that fails there, not the method. The site says how much of it
  is not watched, and suggests other methods.

**Which step does what.** One of Snitch's steps at a time replaced by another, on the eight squares that had
no part in choosing them (without the plantations): 72 clearings over 10 ha, 165 of 2 to 10 and 548 of 0.5
to 2. Places for nothing a year on 10 km², reported and confirmed, held against the middle of the forest and
against its greenest tenth. Of 100 clearings, how many were reported on the first image / ever.

| | For nothing: middle | greenest | Large: first image / ever | Medium | Small |
|---|---|---|---|---|---|
| **Snitch as it is** | 5.8 and 1.4 | 5.0 and 0.8 | 92 / 99 | 70 / 93 | 46 / 83 |
| *Average* over 110 m | 13.4 and 2.5 | 12.6 and 1.7 | 94 / 97 | 79 / 95 | 52 / 84 |
| over 210 m | 1.9 and 1.1 | 1.4 and 0.5 | 85 / 99 | 66 / 93 | 39 / 78 |
| *Weather:* from the whole forest, felled or not | 5.6 and 1.3 | 4.8 and 0.8 | 92 / 99 | 70 / 93 | 45 / 83 |
| from all ground | 11.5 and 4.7 | 11.3 and 4.1 | 86 / 93 | 68 / 91 | 43 / 80 |
| from the brightest fifth of the forest 2 km around each spot, as a map | 2.1 and 1.1 | 2.1 and 0.6 | 90 / 99 | 65 / 95 | 41 / 83 |
| *Second look* at it: none | 3.8 and 1.6 | 3.2 and 0.7 | 88 / 99 | 69 / 95 | 41 / 81 |
| leaves out what lies 1 dB below the rest | 11.0 and 1.9 | 10.4 and 1.4 | 94 / 97 | 76 / 90 | 53 / 83 |
| 2 dB below | 4.7 and 1.7 | 3.9 and 0.6 | 90 / 99 | 68 / 94 | 43 / 83 |
| *VV and VH:* the clearer one counts | 15.2 and 2.8 | 13.9 and 2.0 | 94 / 97 | 74 / 92 | 50 / 81 |
| only VH | 11.3 and 2.5 | 9.9 and 1.4 | 93 / 97 | 71 / 95 | 44 / 85 |
| only VV | 7.9 and 2.1 | 6.6 and 1.6 | 92 / 99 | 68 / 95 | 43 / 84 |
| *Felled forest* returns four spreads less | 2.6 and 1.7 | 1.5 and 1.0 | 86 / 99 | 64 / 96 | 37 / 85 |
| 2 dB less, or three spreads where that is more | 5.9 and 1.5 | 5.2 and 0.9 | 92 / 99 | 70 / 93 | 46 / 83 |
| *One image* counts at most ten to one | 1.4 and 1.9 | 0.9 and 1.1 | 65 / 99 | 35 / 96 | 24 / 85 |
| counts without limit | 5.7 and 3.2 | 4.8 and 2.9 | 94 / 99 | 70 / 93 | 46 / 83 |
| *Evidence* does not fade | 5.7 and 1.4 | 4.8 and 0.8 | 92 / 99 | 70 / 93 | 46 / 83 |
| does not fade, but is dropped after 90 days | 12.4 and 7.3 | 11.8 and 6.2 | 94 / 97 | 73 / 90 | 50 / 79 |
| *Reported* only from 0.85 | 1.5 and 1.4 | 0.9 and 0.8 | 69 / 99 | 39 / 96 | 26 / 86 |
| *The past* as a median | 5.4 and 1.5 | 4.7 and 0.7 | 93 / 99 | 69 / 93 | 46 / 83 |
| as a yearly wave | 6.6 and 2.4 | 6.3 and 2.3 | 96 / 99 | 72 / 92 | 46 / 82 |
| **Published method** | 16.4 and 6.5 | 12.6 and 2.9 | 81 / 100 | 48 / 95 | 29 / 81 |
| with 150 m and 0.5 ha | 13.0 and 2.7 | 11.6 and 1.7 | 92 / 99 | 67 / 95 | 41 / 81 |

- What is quieter is later, or misses more. What is sooner reports more for nothing. Nothing is better in
  everything.
- Most of it comes from three steps: that both polarisations add up instead of the clearer one deciding,
  that evidence fades instead of being dropped after 90 days, and the average over 150 m.
- Without the second look at the weather fewer places are reported for nothing, but fewer clearings are seen
  on the first image too. More about that below.
- The limit on what one image can count makes no difference to what is reported. It keeps single images from
  confirming a place: without it, 4.4 places a year were confirmed for nothing in the rubber plantation
  instead of none.
- Fading by itself changes little in three and a half years. It is there so that ground on which trees have
  grown again can be watched again.

**Where the places for nothing come from.** Often from single images: 13 of the 18 in L1 (Amazonas) on 15
January 2025. On that one the forest in the west of the square was 0.9 dB darker than in the east, and
twelve days later the difference was gone. That looks like a shower. A second image is needed to confirm a
place, so what a single one marks is hardly ever confirmed.

**What tells the weather?** The published method takes out what moved the echo of the whole forest. So does
Snitch. But a small site has little forest of its own, and a large one more than one weather.

*What was just felled hides itself.* It pulls the middle of the forest down, and against that everything
looks brighter than it is. Somebody who read the code felled the trees west and then east of a site of 80
ha, and of 15 ha that went on the site itself nothing was ever reported. Since then the method takes a
second look: what lies 1.5 dB below the rest is left out, with the 70 m around it, and the middle is taken
again, three times. And it remembers what was felled around the site as well as on it. That was tried by
cutting the squares into sites of 1 km², each of which sees two kilometres around it. All 19 squares, places
for nothing and confirmed a year on 10 km², held against the middle of the forest and against its greenest
tenth, and of 100 clearings reported on the first image / ever:

| Sites of 1 km² | For nothing: middle | greenest | Large: first image / ever | Medium | Small |
|---|---|---|---|---|---|
| As before | 2.4 and 0.5 | 1.6 and 0.3 | 81 / 89 | 60 / 85 | 37 / 73 |
| Remembering what was felled around | 2.5 and 0.5 | 1.6 and 0.2 | 82 / 88 | 63 / 85 | 39 / 74 |
| Taking a second look | 2.8 and 0.4 | 2.0 and 0.3 | 84 / 88 | 67 / 86 | 46 / 79 |
| **Both** | 2.9 and 0.4 | 2.0 and 0.2 | 84 / 88 | 68 / 86 | 46 / 79 |

- The second look finds a good deal more. Is it only bolder? No. With whole squares as sites it finds 47 of
  100 small clearings on the first image at 3.4 places a year for nothing, when places are reported from a
  probability of 0.84. Without it, reported from 0.65, it was 43 at 3.7. (By the greenest tenth: 2.4 and 2.9.)
- The memory adds nothing to it here. It is there for forest that goes bit by bit until little of it is left
  around the site: then the second look has nothing to go by either.
- 1.5 dB was chosen on P1 to P6 and V0 to V2. With 1 dB more is found, and much more reported for nothing,
  with 2 dB less of both (table above).

*A large site has more than one weather.* V0, V1 and V2 lie on the same images. Watched as one site of 19 by
22 km they gave 123 places for nothing in three and a half years (from here on held against the middle of the
forest only), 41 of them on a single day in October 2025. By themselves they give 43. A shower had passed
over some of that forest and not over the rest: parts of it lay up to 1 dB below the whole. So the weather of
a large site is asked for in parts now, once in every kilometre, of the forest two and a half kilometres
around. A square of 5 km is a single part, and nothing changes there.

| Watched as one site | Weather | Places for nothing | confirmed | on the worst day | Large clearings: first image / ever | Medium | Small |
|---|---|---|---|---|---|---|---|
| V0 to V2, dry forest in Bolivia, 19 by 22 km | one number | 123 | 6 | 41 | 2 / 3 of 3 | 4 / 6 of 6 | 7 / 20 of 22 |
|  | **part by part** | 32 | 2 | 5 | 2 / 2 of 3 | 4 / 6 of 6 | 6 / 19 of 22 |
|  | the brightest fifth | 10 | 0 | under 3 | 2 / 2 of 3 | 3 / 6 of 6 | 5 / 16 of 22 |
|  | *published method* | 307 | 14 | 21 | 2 / 3 of 3 | 1 / 5 of 6 | 4 / 18 of 22 |
| P2, P3, P4 and P6, rain forest in Pará, 43 by 50 km | one number | 44 | 6 | 4 | 15 / 16 of 16 | 37 / 42 of 43 | 89 / 126 of 152 |
|  | **part by part** | 25 | 1 | 3 | 16 / 16 of 16 | 38 / 43 of 43 | 82 / 123 of 152 |
|  | the brightest fifth | 10 | 0 | under 3 | 16 / 16 of 16 | 35 / 43 of 43 | 75 / 127 of 152 |
|  | *published method* | 80 | 12 | 5 | 16 / 16 of 16 | 28 / 42 of 43 | 50 / 122 of 152 |
| D15, dry forest in Bolivia, 15 by 15 km | one number | 96 | 5 | 11 | 25 / 25 of 25 | 95 / 103 of 116 | 123 / 177 of 283 |
|  | **part by part** | 53 | 2 | 7 | 25 / 25 of 25 | 94 / 103 of 116 | 130 / 182 of 283 |
|  | the brightest fifth | 27 | 2 | 3 | 25 / 25 of 25 | 92 / 103 of 116 | 124 / 183 of 283 |
|  | *published method* | 213 | 13 | 9 | 23 / 25 of 25 | 85 / 104 of 116 | 112 / 192 of 283 |
| A15, rain forest in Amazonas, 15 by 15 km | one number | 157 | 4 | 83 | 25 / 25 of 26 | 47 / 52 of 64 | 106 / 161 of 200 |
|  | **part by part** | 77 | 3 | 20 | 24 / 25 of 26 | 44 / 55 of 64 | 107 / 170 of 200 |
|  | the brightest fifth | 35 | 0 | 17 | 24 / 25 of 26 | 41 / 58 of 64 | 98 / 175 of 200 |
|  | *published method* | 643 | 132 | 73 | 24 / 25 of 26 | 34 / 61 of 64 | 78 / 190 of 200 |

- D15 and A15 are squares of 15 km that were read to test this when the rule was finished. A15 lies around
  L1. On both there are about half as many places for nothing as with one number. In A15 a few clearings are
  seen one or two images later, and in the end as many are found or more. In the four squares of Pará 3 of
  152 small ones are lost, and 7 are not seen on the first image any more.
- *A part may not be too far from the whole.* Else all of its forest could go at once and pass for its
  weather. To try that, the forest of P3 (1,581 ha) was made 1.7 dB darker from one image on. With one
  number for the site, 57 % of it was reported on the first image and 97 on the third, with parts 1 % and
  never more. With a limit of 0.4 dB it is 21 and 73 %. The showers over V0 to V2 bring no more places for
  nothing with a limit of 0.3 dB than without one, so 0.4 costs nothing.

*All of the forest at once* cannot be told from a drought or frost, and nothing is reported then. Weather
like that is rare: on 9 of 1,958 images the standing forest of a square returned 1.5 dB less than usual,
never on more than three in a row ([results/forest-weather.json](results/forest-weather.json)). Five of the
nine were no weather at all. They are images of `C1` from 30 December 2025 to 28 February 2026, and most of the
forest that is taken for standing there had just been felled. The other four are of `P5`. If it happens on three
images in a row, the page of the site shows a warning. In these 19 squares that would have been once, in the
Congo, and rightly.

*Tried and left out:*

- A map of the weather by the brightest fifth of the forest within 2 km, instead of the middle. It reports
  half as much for nothing, and sees fewer clearings on the first image. It was left out because, at the
  same number of places for nothing, it seemed worse: 42 of 100 small clearings on the first image instead
  of 44. With the right dates little is left of that on the 19 squares: 46 (at 3.2 a year) instead of 47 (at
  3.4). By the greenest tenth both are at 2.4. Which of the two is better is open again, see below.
- To go by the forest that lately looked as usual. No better at the same number of places for nothing.
- Never again to use ground that once looked felled. It finds as much, but one frost would shut out all
  conifers for good.

**Other questions.** (The last two were tried with the former dates, and not again.)

- *Does it matter which satellite took an image?* Over standing forest 1C and 1D scatter as little as 1A
  (0.43 to 0.48 dB over 150 m). Their echo as a whole differs by up to 0.7 dB. That is taken out with the
  weather.
- *How many images to learn from?* Tried from 6 to 24, on the first nine squares ([raw
  output](results/forest_trial.txt)). From twelve on, more made no difference.
- *How far to look around a small site?* Of a clearing that covers most of a site, 13 % was reported on the
  first image when the method saw 500 m around the site, and 89 % when it saw 2 km: the forest next to it
  had been felled as well, and that passed for weather. (With the rule before the second look.)

**Decision.** Version 2.1 keeps its steps, with a second look at the weather and, on large sites, a look at
each part. Its description tells apart which steps come from the papers and which are Snitch's own.

**Not settled.**

- *Plantations* that the map takes for fields. The radar images themselves show where trees stand all year.
  Whether that can stand in for the map has not been tried.
- *Felled trees that are left lying.* In a live site of 9 km² in Velasco 376 ha were bare on the photograph of 29
  December 2026. Radar had reported 8 ha the day before. "Vegetation loss" had outlined between a quarter and
  two thirds of what was bare on each of four photographs of that month (section 15). (This section used to say
  410 ha, "photographs all". That number came from an outline by the old version of "Vegetation loss".) The
  paper of 2021 names stems left after logging, and soil soaked by rain, as reasons for such a delay.
- *How right the photographs are.* A place in standing forest counts as false unless a quarter of it lost
  its green within weeks. For places put down at random that happens in 0 to 8 % of cases, in `C1` in 12 and
  in `R1` in 14 % ([results/forest-chance.json](results/forest-chance.json)). This section used to conclude that
  few false ones are excused. The blind look says otherwise: about half of those that both levels excuse still
  stand. So both methods report more for nothing than the tables say. The most that it can be stands above.
- *Which weather?* If places are reported from a probability of 0.5 already, the map by the brightest fifth
  finds about as much as the rule in use, on the 19 squares and on both of 15 km. It then reports 49 instead
  of 53 places for nothing in D15 and 49 instead of 77 in A15. By now all of these squares have been looked
  at too often to decide that. It takes a plan and squares that nobody has seen, as in section 13.
- *Frost.* None of the squares lies where winters are cold. Frozen conifers return several decibels less,
  and nobody has tried yet what is reported then.
- *The other radar methods* still take one number for the weather of a whole site.
- *Gaps in the archive.* In Pará there are up to four months without an image in 2023 to 2025, and nothing
  can be reported in a gap.

## 2. Does battle damage see a shelled town?

**Why.** The method had been tried on wildfires, which raze whole streets in a night. The live check in
Bakhmut showed only a few small patches in a town that lies in ruins.

**Method.** `python experiments/replay.py NAME 2022-03-01 550` lets Snitch itself watch the past: its own
worker and database, real images, a check every second night, only the clock is moved. For Gaza and
Amman it was 445 days from 2023-10-10, for `uzh6` 555 days from 2020-06-05. Every number below is what
somebody would have seen ([results/replays.json](results/replays.json)). But version 3.0 was chosen on these
very towns (section 3), so they flatter it. Section 14 has others.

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

The share that is marked follows the fighting, some weeks behind. (This is what is marked on the middle image
of a month. It is another measure than the ground ever confirmed, above. In Bakhmut it reached 70 % in August
2023, when 65.6 % had been confirmed.)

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

| Average of the last | Quiet: places a year on 10 km² | ground ever marked | the same without Amman | Destroyed: marked on the median image |
|---|---|---|---|---|
| 1 image | 1.5 | 6.5 % | 2.2 % | 1 to 9 % |
| 2 images | 2.6 | 6.6 % | 2.1 % | 2 to 30 % |
| 3 images | 2.9 | 7.6 % | 3.2 % | 7 to 53 % |
| 5 images | 2.8 | 8.4 % | 4.6 % | 17 to 77 % |
| 8 images | 2.9 | 8.5 % | 5.0 % | 22 to 86 % |

(One limit of 2.2 for all of them, a circle of 150 m. In Amman 37 to 43 % of the ground was marked at some
time in every row, which hides that longer averages mark twice as much elsewhere.) Eight images show the most
in destroyed towns. Fewer can show it sooner, but how much sooner was not kept. So the largest of 3, 5 and 8 is
used.

**What else was tried:**

- *A circle of 100 m* instead of 150 m: 4.4 instead of 2.7 false places, and no more found.
- *Taking out what the whole town has in common.* Without it, 19 % of the ground of the quiet towns was
  marked at some time, in Minneapolis 52 %, in Amman 35 and in Louisville 33 %. With it, it is 5 %. That has a
  price, which this log had left out. In four of the five destroyed towns less is marked: 75 instead of 84 % in
  Bakhmut, 51 instead of 60 in Marinka, 30 instead of 34 in Popasna and 27 instead of 30 in Rubizhne. And in
  the quiet ones there are more places for nothing, 3.7 instead of 2.5 a year. Because mass destruction is
  something in common too, at most one usual spread is taken out. Compared with taking out all of it, that
  changed nothing here.
- *Capping a single image at three usual spreads.* One odd image can then never do it alone.
- *One orbit instead of all.* In Amman one of three orbits marked half of the town at some time, at a
  limit at which the other two marked next to nothing.
- *Longer windows* (6 to 16 images, or 36 to 96 days) for towns with an image every six days: more
  false marks, not fewer.

**Decision.** Averages of 3, 5 and 8 images, all orbits seen in the last 30 days, 150 m, a limit of 1.9,
scaled so that it equals the 3.3 of the test on single images. The arithmetic is in `snitch/pwtt.py`. All of it
was chosen and measured on the same 14 towns.

## 4. On which day did it happen?

**Why.** An average only crosses the limit weeks after the change, and the date of an event decides which
photographs are shown as "before" and "after".

**Method.** Changes of a known day were put into the real images of quiet towns: 80 to 300 m wide, one to
two and a half usual spreads strong, sudden or over 60 days. The method had to find them, then say when
they happened.

**Result.** (None of these numbers was stored.) Going by the map on which the change first showed, the date
was too late in 91 to 100 % of the cases. Asking each earlier image how much of the later change it shows is
much better. With later images at hand, for five towns: too late in 4 to 12 %, too early in 0 to 19 %, no
answer in 0 to 22 %. The interval is 35 to 48 days long (median). "Too late" is mostly the slow changes, which
have no single day. "Too early" is partly earlier building work on the same ground.

**Decision.** `snitch/dating.py`. The page says "most likely between A and B" where images disagree.

**Not settled.** Measured on changes that were put in by calculation, not on real strikes.

### Felled forest

**Why.** Trees that were felled and still lie there can return as much radar as standing ones, for weeks or
months. (The paper of 2021 names stems left after logging, and soil soaked by rain, as reasons for a delay.) All
the same the page said "between A, when a clear image did not show it, and B", beside a photograph
from "before" on which the ground was already bare.

**Method.** All 365 clearings that Snitch reports on the squares of section 1 and that photographs can date, as
the page dated them. The photographs show when each spot was last seen with trees and when it was first
seen bare. (`forest.py when`, [results/forest-dates.json](results/forest-dates.json))

**Result.** Of 100 clearings each:

| | Clearings | The last radar image without it is named, but half of it was bare before that | A photograph from before shows the trees | They really stood on it | Half of it was bare on it | Days from there to the radar image (median) |
|---|---|---|---|---|---|---|
| Pará, Brazil (P1 to P6) | 123 | 12 | 92 | 98 | 1 | 81 |
| Felled elsewhere (L1, M1, C1, K1) | 48 | 8 | 98 | 100 | 0 | 64 |
| Burnt, Peru (U1, U2) | 118 | 68 | 94 | 99 | 0 | 127 |
| Dry forest, Bolivia (G1, D2, V0 to V2) | 56 | 25 | 91 | 98 | 2 | 66 |
| Rubber, Cambodia (K2) | 4 | 0 | 100 | 100 | 0 | 62 |
| Plantation, Sumatra (R1) | 16 | 0 | 100 | 100 | 0 | 78 |
| All | 365 | 31 | 94 | 99 | 1 | 87 |

So the 31 of 100 are mostly burnt forest in Peru, 80 of 118. Everywhere else it is 33 of 247, or 13 %. Why it
is so many where it burnt was not looked into.

**Decision.** For forest radar the date no longer starts at a radar image but at the last photograph on which
the trees still stand: "between A, when a photograph still showed the trees, and B, when radar first showed them
gone". They stand if the middle of the outline has a burn ratio of at least 0.3, and at most 0.05 less than the
greenest tenth of what surrounds it. That photograph is shown as "before". Where the year before has none
(6 of 100), the page says "before B" and no more. It then shows the oldest clear photograph and says that the
trees may have been gone: on those they stood in 17 of 23 cases.

**What did not work.** (Tried with the former dates of the clearings, see the correction in section 1.)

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
- They do not always stay for months. On orbit 102 images of Sentinel-1C and 1D took turns from June to
  December 2026, each satellite always in its own place, and 54 to 61 m from the other's.
- The jumps fall on the days on which the archive's strips are cut at other places. Two images that are
  cut alike agree to 1 m over 250 km. Two that are cut differently drift apart steadily along the track,
  from +40 m to −40 m over some 70 km ([results/misplaced-whole.json](results/misplaced-whole.json)).
  So the error depends on where a place lies within its strip. (One pair of each kind was compared, and only
  the second is stored.)
- Within a town of 5 km the shift differs by up to 30 m from north to south.
- It is not over: in 2025 and 2026 the usual spread of two of Uzhhorod's four orbits is 1.6 dB, and
  1.3 dB once the images are moved into place.
- Which of the positions is right is not known here. A search found no report of it either.

**What it does.** A shifted image looks like a change that lasts, at every wall and every bank. Ground ever
marked in the trial, as the images are and moved into place
([results/in_place_trial.json](results/in_place_trial.json)):

| | as they are | whole pixels | average of neighbours | spline |
|---|---|---|---|---|
| `uzh6`, Sentinel-1B only (not stored) | 31.5 % | | 3.6 % | |
| `uzh6`, Sentinel-1A only | 14.5 % | 4.1 % | 4.3 % | 3.6 % |
| `uzh6`, both | 10.5 % | | 5.9 % | |
| Uzhhorod 2022–23 | 2.2 % | 2.4 % | 3.1 % | 2.7 % |
| Ternopil | 1.4 % | 1.3 % | 1.7 % | 1.4 % |
| Chernivtsi | 1.5 % | | 3.0 % | |
| Suceava | 3.3 % | | 4.7 % | |
| Amman | 2.2 % | | 2.3 % | |
| Marinka (destroyed) | 68.3 % | 66.7 % | 73.7 % | 69.8 % |
| Bakhmut (destroyed) | 81.5 % | 73.0 % | 80.2 % | 76.8 % |
| Popasna (destroyed) | 41.9 % | | 46.3 % | |
| Rubizhne (destroyed) | 40.2 % | | 45.3 % | |
| Gaza City (destroyed) | 99.3 % | | 99.1 % | |

Averaging neighbours smooths the image as well. Held against whole pixels, which smooth nothing, that raises
every mark, false ones too. A spline hardly smooths it.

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

  Most others stay where they are. But on 400 m 12 to 18 % were moved to a wrong place, and in Suceava it is 7 %
  even on 2 km.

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
  does not make quiet towns quieter. In five of the seven more ground is marked, up to half as much again, and
  Suceava has twice as many places.

- *Why more?* The first suspicion was that moving itself passes for a change. An image that is moved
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

- *Where two slices meet.* A pass is stored in slices of 25 seconds, and Snitch lays them together before it
  looks where the image belongs. If the two lay apart, one smooth shift could not put both right. At five of
  21 places the edge of a slice runs through the square on some of the passes. 26 of them were read slice by
  slice: at Valencia and Luleå, where the edge always lies in the same place, the two fit exactly, on single
  images of Suceava, Popasna and Uzhhorod they lie 1.0 to 1.1 pixels apart. On invented images nothing was
  marked for nothing up to a gap of 2 pixels. At 4 it was one speck in five images, at 8 nine on each.

**Not settled.** Which of the positions is right. An outline on the map can lie some tens of metres beside
the place. Indigo's archive on AWS does not seem to have the fault: in six American towns between 2017
and 2020 no image had to be moved by more than 10 m (not stored).

## 6. A damaged image

One of about 3,100 images is broken:
`S1A_IW_GRDH_1SDV_20241217T154058_20241217T154123_057034_070249_rtc` (Gaza, 17 December 2024). Its VV echo
over the city is −51 dB instead of −6.5 dB. Averaged with others it marked the entire city as destroyed.
Radar cannot measure an echo of −51 dB. Snitch now treats everything below −40 dB as no data.

Calm water does not get that dark. In 1,280 images of seven places by the sea and by lagoons the darkest
hundredth of the water lay at −31 dB at the least, and hardly a pixel below −35.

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

**Result.** How much is marked of the ground that the published rule would take for water if nothing counted
as weather ([results/floods.json](results/floods.json)). That is no share of the flood itself, see "Against
photographs" below. Open water is told apart as in section 10 ("2.1 both"):

| Of the square, water by that rule | Squares | Kakhovka, 2.0 | 2.1 | Squares | Platte, 2.0 | 2.1 |
|---|---|---|---|---|---|---|
| 2 to 20 % | 42 | 66 % | 85 % | 116 | 74 % | 80 % |
| 20 to 35 % | 36 | 31 % | 69 % | 40 | 31 % | 76 % |
| 35 to 50 % | 18 | 13 % | 63 % | | | |
| over 50 % | 15 | 1 % | 27 % | | | |

On 12,484 squares without a flood, from eight towns, from the winter before the one flood and the weeks after
the other, something was marked on 208 with 2.0 and on 187 with 2.1, more than 1 % on 61 and 62. Two thirds
of them are at Suceava, in March 2022. The worst is one at Marinka on 21 April 2022: 10 %, with 2.0 it was 4.

What follows was tried before section 10. The numbers then were within 3 of those above.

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

**Against photographs.** On the Platte River six photographs show water within 60 hours of a radar image, over
the whole 8 km (`flood.py platte --wet 2019-03-14 2019-06-30 --photographs --edges`, "photographs platte"):

| Radar image of 2019 | 18 March | 30 March | 16 April | 23 April | 5 May | 27 June |
|---|---|---|---|---|---|---|
| Of the new water marked, 2.0 | 0 % | 12 % | 21 % | 15 % | 33 % | 30 % |
| 2.1 | 11 % | 30 % | 36 % | 16 % | 25 % | 37 % |
| Of what 2.1 marks, dry | 6 % | 1 % | 32 % | 2 % | 6 % | 15 % |

So the table above flatters the method. Most of what it misses here, the published limits do not see either.
On 18 March it marked 3 % of what those limits take for water in the three squares that were mostly under
water. (This paragraph used to say that 44, 61 and 61 % of the new water were marked on three dates. That came
from a quick script that is not kept, and could not be repeated.)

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
under water, and at most 2.5 dB. Since section 10 it is asked of the land and of all ground, and what takes
out less counts.

**Not settled.** Where more than half of a site is under water, most of it can be missed. Since version 2.2 a
message says when the site is darker than ever before (section 16).

## 8. What do battle damage and site activity mark in a quiet town?

**Why.** Battle damage confirms 4 to 15 places a year on 10 km² in towns where nobody fights, site activity
9 to 16. Whoever gets such a message wants to know whether anything is there.

**Method.** `photographs.py` takes two clear photographs (Sentinel-2) of the same season, one from before
Snitch began to watch and one from the end, and asks how much every spot changed in five bands. Every
confirmed place is compared with 300 patches of the same town, of the same shape and put down at
random. If the marks were chance, one in five would have changed more than 80 % of such patches. Radar
marks tend to lie on large buildings and yards, though, which may change more than gardens in any
year. So the same places were also compared between two photographs from before anything was marked.
The last photograph is of 30 September 2026. Six of the 31 places of battle damage in 2026, and five of
the 38 of site activity, were first reported after it.

**Battle damage** ([results/photographs.json](results/photographs.json)). Places that changed more than
80 % of like patches, and more than 95 %:

| | Confirmed places | by chance | in the years before | in the time watched |
|---|---|---|---|---|
| Uzhhorod 2022–23 | 17 | 3 and 1 | 6 and 3 | 12 and 9 |
| Suceava 2022–23 | 14 | 3 and 1 | 5 and 3 | 8 and 4 |
| Uzhhorod 2026 | 31 | 6 and 2 | 15 and 6 | 23 and 12 |
| together | 62 | 12 and 3 | 26 and 12 | 43 and 25 |

- At about half of the places something had really changed. That is what it takes to get from 26 to 43,
  if such a change always comes out above the 80 %. By the 95 % it is a quarter. Neither is an exact number.
  In section 14 a village of 40 ha was pulled down, and that came out at only 50 %.
- What it was can be seen in the pictures that the script writes: new blocks of flats, halls, a sports
  ground, a yard cleared next to a shopping centre.
- The doubt was right. Held against chance alone, six in ten would have passed for real.
- At the others nothing stands out in the photographs. Eight of the places in Uzhhorod in 2026 were first
  seen between 6 and 19 January. Four of those cover 6 to 36 ha each, in patches scattered over the whole
  town, which is what winter weather does. Yet five of the eight lie above the 80 %, where chance would have
  one or two.
- With the images where the archive put them (experiment 5), Suceava had 7 confirmed places and 6 of them
  above 80 %. The 7 that came with moving them add only 2.

**Site activity.** The same comparison for its confirmed places in Uzhhorod, watched from orbit 80:

| | Confirmed places | by chance | in the years before | in the time watched |
|---|---|---|---|---|
| Uzhhorod 2022–23 | 21 | 4 and 1 | 10 and 6 | 13 and 9 |
| Uzhhorod 2026 | 38 | 8 and 2 | 27 and 15 | 37 and 26 |

In 2026 something is to be seen at nearly every place: a sports field on which a building stands now, a
large building site at the airfield, new halls. That there was already much to see there the year before
fits: where people build, they build for years. By the same sum as above, nine in ten of those that had
not changed before changed then. In 2022–23 it was a quarter. Its photographs are two years apart, and in
two years every town changes a little everywhere. So how much of it is real is not settled by one town and
one orbit, and that "nearly always a building site" stands behind such a mark, as was said here before,
was never measured.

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

**How many are there?** Experiment 5 had looked for images that lie up to 80 m off. `other_ground.py search`
looks up to 1.5 km around. Of 6,919 images of 33 places, only the seven with this fault lie more than 70 m off
([results/far_search.json](results/far_search.json)). (One of the Platte, frozen in January 2018, fits as well
130 m away as in its place. That is chance.) When the fault ended was looked up in 46 cities all over the
world (not stored): the last image with it was taken at 16:19 UTC on 1 June, and the first one that is right
again at 21:45. In the seven images the ground lies 1.20 to 1.23 km too far along the flight: too far south on
the way south, too far north on the way north, and both times 230 to 300 m too far west. (Until 30 December
2026 this section said east.) Nothing in the file says so. In mountains the image can look as if it were in
place, because the archive has worked the slopes of the right place into it.

**What it does.** Quiet Uzhhorod for 40 days around 1 June, with that image and without it (`replay.py
uzhnow 2026-05-22 40`, `clock-fault-used-…` and `clock-fault-left-out-…` in
[results/replays.json](results/replays.json), `on_2026-06-01`). On that day:

| | with it | without it |
|---|---|---|
| Battle damage | 8 alerts, 1,369 ha | nothing |
| Site activity | 2 alerts, 609 ha | nothing |
| Flooding | nothing | nothing |

All ten are places that were known before and now had "grown". None of the new ground was confirmed, because
the next image showed the town again.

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
- *Better elsewhere than in place, and nothing else.* Right for all real windows of that trial, 4,372 (not
  stored). But where everything on the ground is new, an image fits nowhere, and by chance a little better in
  some places than in others. Up to 62 in 100 such images of 2 km were refused. After a flood or a battle that
  would be the one image that matters. Asking for one place that stands out ended it.
- *Searching only along the flight.* No safer, and near the poles the satellites do not fly north to south.

**Decision.** The known fault is in `snitch/constellation_events.json`, the rule is `displaced` in
`snitch/registration.py`. Such an image is neither judged nor learned from. It stays on record with its
picture and the reason.

**Not settled.** On 2 km of forest without fields, roads or rivers there is little to go by, and on frozen
fields half of the displaced images were not recognised. Nor would one be that lies more than 1.7 km off.

## 10. Does the wind on open water pass for the weather?

**Why.** The radar methods take out what the weather did to all of the ground, and that is the middle of
what changed in sight. By the sea, more than half of what is in sight can be water. The wind roughens it,
and its echo rises and falls by several decibels from one image to the next. That says nothing about the
land. A reviewer drew the consequences: on a calm day a flood by the sea is not seen, a wood by the sea
seems to be felled when the wind gets up, and in a harbour a storm looks like activity on every quay.

**Data.** 1,797 radar images of ten places. `ternopil`, `gaza`, `oleshky8` and `platte` are in the list
above. Six coasts were added, squares of 5 km, `valencia8` of 8 km:

| Name | Where | Centre | Learned until | Watched until | Images |
|---|---|---|---|---|---|
| `valencia8` | rice fields and a lagoon in Spain, flooded on 29 October 2024 | −0.330, 39.340 | 2024-10-29 | 2025-01-31 | 140 |
| `ream` | a harbour being built, Cambodia | 103.612, 10.503 | 2022-06-08 | 2024-06-01 | 180 |
| `odesa` | a port, Ukraine | 30.745, 46.487 | 2023-06-01 | 2024-06-01 | 234 |
| `duqm` | a port in the desert, Oman | 57.705, 19.665 | 2024-06-01 | 2025-06-01 | 52 |
| `lulea` | a port on a sea that freezes, Sweden | 22.200, 65.565 | 2024-06-01 | 2025-06-01 | 248 |
| `ijmuiden` | a port on the North Sea, Netherlands | 4.575, 52.462 | 2023-06-01 | 2024-06-01 | 233 |

The last two were read when the rule had been chosen.

**Method.** `water.py` asks what the weather did in overlapping squares of 2.5 km (Gaza and Ternopil: 1.5 km),
once of all ground and once of what a rule leaves of it. The truth is what the land alone did, which is
known from the yearly land cover map. So far off was the answer in VV, in decibels, from all ground → with
the rule that Snitch uses now ([results/water.json](results/water.json)). In VH, by which floods are told, it
was less: 0.4 to 1.3 where 50 to 60 % is water and 0.1 to 0.9 where 60 to 70 % is, now less than 0.3.

| Of the square, water | 2 to 20 % | 20 to 40 % | 40 to 50 % | 50 to 60 % | 60 to 70 % | 70 to 80 % | 80 to 98 % |
|---|---|---|---|---|---|---|---|
| `ternopil` |  | 0.3 → 0.0 | 0.6 → 0.0 |  | 1.2 → 0.1 | 1.5 → 0.1 |  |
| `gaza` | 0.0 → 0.0 | 0.3 → 0.1 |  |  | 1.0 → 0.1 |  |  |
| `oleshky8` | 0.5 → 0.3 | 2.0 → 0.5 |  |  |  |  |  |
| `platte` | 0.2 → 0.3 | 0.1 → 0.1 | 0.2 → 0.1 |  |  |  |  |
| `valencia8` | 0.6 → 0.3 | 1.2 → 0.6 | 0.8 → 0.1 | 2.0 → 0.2 | 1.8 → 0.3 | 5.2 → 1.2 | 3.1 → 1.2 |
| `ream` | 0.2 → 0.0 | 0.4 → 0.0 | 0.6 → 0.0 | 1.1 → 0.0 | 1.2 → 0.0 | 1.3 → 0.1 | 1.9 → 0.1 |
| `odesa` | 0.0 → 0.0 | 0.2 → 0.1 | 0.6 → 0.0 |  | 1.4 → 0.1 | 1.2 → 0.1 | 2.0 → 0.4 |
| `duqm` |  | 0.3 → 0.2 | 0.4 → 0.1 |  | 1.1 → 0.2 | 1.0 → 0.2 | 1.2 → 0.2 |
| `lulea` | 0.2 → 0.0 | 0.4 → 0.0 | 0.8 → 0.1 |  |  | 2.0 → 0.2 |  |
| `ijmuiden` | 0.1 → 0.0 | 0.3 → 0.1 | 0.7 → 0.1 | 1.4 → 0.1 | 1.6 → 0.1 | 2.1 → 0.2 | 2.6 → 0.4 |

**The rule.** Open water is ground whose usual echo in VH lies below −20 dB, and whose echo in VV has varied
by more than 1 dB. If less than 4 ha are left without it, all ground counts after all.

**What was tried**, as the mean of the places, in VV:

| What is left out as water | 2 to 20 % | 20 to 40 % | 40 to 50 % | 50 to 60 % | 60 to 70 % | 70 to 80 % | 80 to 98 % |
|---|---|---|---|---|---|---|---|
| All ground | 0.21 | 0.55 | 0.59 | 1.51 | 1.33 | 2.06 | 2.17 |
| **VH below −20 dB, VV varies by more than 1 dB** | 0.13 | 0.17 | 0.06 | 0.12 | 0.14 | 0.28 | 0.47 |
| VH below −20 dB, however little it varies | 0.13 | 0.20 | 0.07 | 0.12 | 0.28 | 0.28 | 0.47 |
| VH below −19 dB | 0.16 | 0.21 | 0.05 | 0.20 | 0.14 | 0.37 | 0.47 |
| VH below −21 dB | 0.13 | 0.20 | 0.11 | 0.12 | 0.29 | 0.42 | 0.62 |
| VV varies by more than 1.3 dB | 0.14 | 0.19 | 0.06 | 0.12 | 0.14 | 0.30 | 0.50 |
| and usually below −14 dB in VV | 0.12 | 0.18 | 0.09 | 0.14 | 0.24 | 0.38 | 0.70 |
| All ground, what is steady counts more | 0.76 | 0.66 | 0.18 | 0.78 | 0.51 | 1.18 | 1.72 |

- *How dark it is* does not suffice. Desert sand is as dark as the sea, but no wind moves it.
- *Dark in VV as well* misses water that is never quite calm.
- *What is steady counts more*, without asking whether it is water. Where there is little water that is
  worse than no rule at all: on the Dnipro and near Valencia, some water is steadier than the fields.
- *The land cover map itself* was not tried. It shows a whole calendar year, and not where a river or a
  lagoon lay while Snitch was learning.

**Floods** need more than that. The land is what a flood darkens, and what a large flood leaves of it says too
little about the weather. So the weather is asked for twice, of the land and of all ground, and the answer
that takes out less counts. Around Valencia, five radar images of November and December 2024 were held
against photographs of up to 60 hours before or after (`flood.py valencia8 --dry … --seen …`). So much of
the new water was marked, and of the ground that had stayed dry (the hectares are added up over all dates, and
over squares that overlap):

| Of what is in sight, always water | New water | from all ground | from the land alone | what takes out less | Dry ground marked as well |
|---|---|---|---|---|---|
| 20 to 40 % | 1,663 ha | 2 % | 0 % | 17 % | 1.0, 0.5, 1.1 % |
| 40 to 60 % | 16,246 ha | 8 % | 12 % | 27 % | 0.1, 0.1, 0.1 % |
| 60 to 80 % | 1,625 ha | 5 % | 1 % | 16 % | 0.0, 0.0, 0.0 % |

It is still little. The water is dark on the radar images, 4 to 6 dB below what is usual there. But rice
fields are under water for months of every year: their usual echo is low already, and ranges widely. Even if
nothing were taken for weather, the published limits would mark only 17 to 56 % of it, depending on the image.

In the images of all orbits, by how much of a square of 2 km the published ratio takes for water:

| Of the square under water | 2 to 20 % | 20 to 35 % | 35 to 50 % | 50 to 100 % |
|---|---|---|---|---|
| Kakhovka, from all ground | 84 % | 68 % | 63 % | 27 % |
| Kakhovka, from the land alone | 83 % | 62 % | 50 % | 18 % |
| Kakhovka, what takes out less | 85 % | 69 % | 63 % | 27 % |
| Platte, from all ground | 79 % | 76 % |  |  |
| Platte, from the land alone | 78 % | 72 % |  |  |
| Platte, what takes out less | 80 % | 76 % |  |  |
| Valencia, from all ground | 50 % | 45 % |  |  |
| Valencia, from the land alone | 28 % | 44 % | 32 % | 19 % |
| Valencia, what takes out less | 61 % | 78 % | 75 % | 70 % |

**What is marked where there was no flood.** Squares of 2 km in which something was marked, and those with
more than 1 % ([results/floods.json](results/floods.json), "2.1 before", "2.1 water" for the land alone,
"2.1 both"):

| Place | Squares | from all ground | from the land alone | what takes out less |
|---|---|---|---|---|
| `ream` | 1,712 | 657 and 320 | 643 and 311 | 659 and 320 |
| `odesa` | 1,872 | 251 and 4 | 249 and 5 | 249 and 5 |
| `duqm` | 416 | 90 and 0 | 90 and 0 | 90 and 0 |
| `lulea` | 2,160 | 369 and 71 | 316 and 92 | 385 and 110 |
| `ijmuiden` | 1,888 | 147 and 1 | 137 and 1 | 141 and 1 |
| `gaza` | 954 | 0 and 0 | 0 and 0 | 0 and 0 |
| `oleshky8` | 539 | 14 and 0 | 14 and 0 | 14 and 0 |
| `platte` | 245 | 13 and 5 | 11 and 3 | 15 and 5 |
| `valencia8` | 588 | 166 and 107 | 117 and 68 | 229 and 150 |

In section 7 something was marked on 1.5 % of the squares without a flood. Here it is 39 % at Valencia, 38 % at
Ream, 22 % at Duqm, 18 % at Luleå, 13 % at Odesa and 7 % at IJmuiden. And the rule that was chosen marks more
than the two others at Luleå and at Valencia.

Not all of that is for nothing. At Ream about half of it is the harbour's building site, where some 20 ha were
filled and levelled: smooth ground is as dark as water. The other half are bare plots inland, in the dry
season. Around Valencia rice fields are put under water for the winter. In Luleå it is built-up ground in
spring, and some wood around Christmas, both frozen.

**Site activity** (`replay.py NAME … --recipe site_activity_radar`, `coast-before` and `coast-now` in
[results/replays.json](results/replays.json)). Here water stays in, because ships and piers may be what
somebody is looking for. So the wind is taken out of the water by itself, and the weather out of the land.

| Place | Images | Confirmed places a year on 10 km² | Marked in the worst month, median of its images |
|---|---|---|---|
| `ream` | 55 | 7 → 7 | 3.7 → 2.4 % |
| `odesa` | 30 | 8 → 6 | 1.3 → 1.2 % |
| `duqm` | 27 | 14 → 13 | 1.8 → 1.9 % |
| `lulea` | 36 | 14 → 10 | 3.3 → 1.3 % |
| `ijmuiden` | 30 | 10 → 12 | 4.6 → 1.0 % |

It confirms about as many places as before. What is gone are days like 9 April 2024 at IJmuiden, when the
echo of the sea was 6 dB above usual and that of the land was not, and 4.6 % of the ground was marked; and
the first three months of 2025 at Luleå, when the sea was frozen and returned 2 to 5 dB more.

**Decision.** `_open_water` in `snitch/detectors.py`, for every method that takes the weather out: floods,
forest radar, site activity, and the radar that construction asks. Battle damage compares means of many
images, and only of built-up ground.

**Not settled.** A lagoon and rice fields that are under water for a part of the year (Valencia) still leave
up to 1.2 dB. Tidal flats were not among the places.

## 11. Is it a cloud, or has the ground turned white?

**Why.** What is suddenly white is taken for a cloud, until an earlier image shows the same: clouds move on,
roofs stay. Asked were the last three images from the 60 days before that had shown at least 30 % of the
site, because one that hid nearly everything says little. A reviewer drew the consequence: where white ground
covers two thirds of a small site, every image hides those two thirds as a cloud. So none shows 30 %, and none
can vouch for the next. That site was never judged again, on 37 clear images in a row.

It is no invention. South-east of Berlin a wood became a car factory in 2020 and 2021. A site of 16 ha under
the new hall was not judged on any of six cloudless days from May to September 2021.

**Data.** Every photograph (Sentinel-2) of six squares of 3 km. In four of them large light halls were built,
two are among the cloudiest places with a city. What a clear day looks like is learned from the two years
before. The rest was gone through image by image as Snitch does it, in sites of 16 ha and of 1 km² side
by side.

| Name | Where | Centre | Gone through | Images |
|---|---|---|---|---|
| `gruenheide` | car factory, Germany | 13.800, 52.395 | February 2020 to September 2022 | 387 |
| `arnstadt` | battery factory, Germany | 10.945, 50.868 | February 2020 to September 2022 | 388 |
| `texas` | car factory near Austin | −97.617, 30.224 | June 2020 to May 2022 | 289 |
| `shanghai` | car factory by the sea | 121.772, 30.878 | January 2019 to December 2020 | 285 |
| `libreville` | city in Gabon | 9.415, 0.455 | January 2023 to June 2024 | 105 |
| `manaus` | city in Brazil | −60.050, −3.020 | January 2023 to June 2024 | 211 |

**Tried.** An earlier image is also asked if less than a certain share of its *whole tile* (110 km) was under
cloud, however little it showed of the site. On such a day a cloud that covers just this site is unlikely.
Three things were counted ([results/white_ground.json](results/white_ground.json)):

- *Cloud shown as ground:* what was white and was shown, but looked as always on the clear days before and
  after. In all sites of 16 ha, over all images.
- *Never judged again:* white ground is laid over a site, under the real clouds of the next 200 days. On which
  day is it seen? There are 52 sites in four of the squares. Each has two or three first days, 70 or 100 % of it
  turns white, and the archive takes that for bare ground or for cloud. That makes 572 cases.
- *Blind:* sites that were not judged on five clear days in a row, without any white ground added.

| An earlier image is asked if | Cloud shown as ground | Never judged again, of 572 | Seen on day, median (Grünheide, Manaus, Shanghai, Libreville) | Blind, of 294 sites of 16 ha and 51 of 1 km² |
|---|---|---|---|---|
| It showed 30 % of the site | 1,932 ha | 556 | never, never, never, never | 15, 1 |
| or less than 10 % of the tile were under cloud | 1,938 ha | 164 | 16, 91, 42, 186 | 14, 1 |
| or less than 20 % | 1,939 ha | 41 | 16, 83, 42, 85 | 14, 1 |
| or less than 40 % | 1,936 ha | 41 | 14, 42, 42, 54 | 13, 3 |
| or less than 60 % | 1,944 ha | 47 | 14, 30, 22, 54 | 13, 2 |
| always | 4,058 ha | 98 | 14, 92, 22, 76 | 21, 5 |
| It showed 30 %, and besides those three the last one below 40 % | 1,981 ha | 43 | 14, 38, 42, 54 | 12, 1 |
| **It showed 30 %, and besides those three the last three below 40 %** | 2,012 ha | 38 | 14, 40, 42, 54 | 11, 1 |

**What it shows.**

- The 38 cases that remain are 24 in Shanghai, 10 in Manaus and 4 in Libreville. If a site counts once for each
  first day, that is about eleven.
- With a limit of up to 40 % no more cloud gets through than before. If every earlier image were asked, it
  would be twice as much.
- Where it is always cloudy, fair days are rare: only 12 % of the images of Libreville come from a tile with
  less than 40 % cloud, and 3 % from one below 20 %. That is what speaks for 40 rather than 20.
- If the two kinds share three places, an image that showed nothing takes the place of one that did. Three
  cloudy visits on fair days, and a roof that was known already was a cloud again. In Shanghai three sites
  of 1 km² were blind for a while instead of one. So three of each kind are asked now. That lets 4 % more
  cloud through than the old rule, which is 0.006 % of the ground looked at.
- *Five* earlier images instead of three, all of the first kind, let 3 to 9 % more cloud through. That was not
  followed up.

**And ground that has turned dark?** "General change" does not count what is darker in all colours alike, as
that may be the shadow of a cloud that nobody saw. But a shadow is gone on the next image, and new asphalt is
not. Beside the factory near Arnstadt 2.4 ha of changed ground passed for a shadow for months. So another rule
was tried on the photographs of all six places (551 images, four of the six colours): what was at least 0.7
times as much darker on the image before is no shadow.

- Without any rule for shadows 1,585 patches of a quarter of a hectare or more would have been marked that were
  gone soon after, and 239 that stayed. With the new one it is three quarters of what stayed, and 124 patches of
  what went.
- But what counts is a place that two images confirm. There were 283 of them as it is. The new rule adds 23, and
  only 3 of these stayed. Nowhere would a quarter of a hectare that stayed have been confirmed 15 days sooner or
  more. Ground that has changed for good does not look like a shadow on every image, and two are enough.

So nothing was changed there.

**Decision.** Asked are the last three images that showed 30 % of the site, and besides them the last three
that showed less although less than 40 % of their tile were under cloud (`snitch/clearsky.py`,
`pipeline._looks_before`). Ground that turned white while Snitch was still learning is judged as well: of 36
clear images 35 are, all but the first.

**Not settled.** Some sites are still not judged within 200 days, most of them in Shanghai. There haze often
covers the site on days for which the archive notes 1 to 5 % of cloud.

## 12. Does "Vegetation loss" tell a felling from the seasons?

**Why.** In a live site in Velasco (Bolivia) the method marked 2 to 24 % of the forest that still stood, on
four days in December 2026, and its event grew to 513 ha where about 376 had been cleared. The former version
(1.1) fitted a curve with a *trend* to every pixel, once, and drew that trend on for years. And a drought or
haze, which takes green from everything at once, counted as a loss.

**Data.** Every photograph (Sentinel-2) of 51 squares of 5 km, at 20 m, most of them since July 2024
([results/vegetation-places.json](results/vegetation-places.json)). A 52nd, `gaza`, is in the results but is
not counted: much of its green was really destroyed, and it is not known here which part of it when. The
method learned from the two years before, or from up to four where they show too little. 36 of the squares
were used to choose the new rule. 15 others were set apart and first looked at when it was committed
(`881d4a3`). When forest was cleared is known from section 1, with the corrected dates. After a fire, what
lacks half of its green a year later counts as gone. A clearing counts as found once a fifth of it is marked,
or half a hectare where that is less (the average one has 5.9 ha). Everywhere else a confirmed place counts as
one for nothing. That is too strict, some of them are real, and in three squares most of them:

| | "Standing" forest | Confirmed as lost by 2.0 | Most of it on | What the photographs show |
|---|---|---|---|---|
| `C1`, Congo | 306 ha | 205 ha | 10 November 2025 to 9 January 2026 | felled, and green again in April. Section 1 had missed that |
| `P5`, Pará | 750 ha | 217 ha | 18 November 2024 | a fire went through it. Eight months later it still had less green than the forest around it |
| `V0`, Bolivia | 2,266 ha | 397 ha | 21 to 29 December 2026 | the clearing in the live site, too fresh for the rule by which section 1 dates |

The blind look at photographs in section 1 also had 15 pieces of such ground among its places, five each from
`P5`, `V0` and `G1`. Of those in `P5` four had burnt and one could not be told, of those in `V0` four had
changed, but of those in `G1` only one. In the tables all of it counts as for nothing all the same.

**The rule (version 2.0).** One wave a year for every pixel and no trend. The loss of NDVI and of the burn
ratio is asked for in two ways, and both indices have to show it: how many times further from the curve than
the ground normally strays, and what share of its green is gone. It counts from three times the spread *and* a
quarter of the green. What the middle of all green ground lost that day, up to 15 %, is the weather. Ground
without much green is not judged.

**Result on the 15 places that had no part in choosing it**
([results/vegetation.json](results/vegetation.json), `vegetation.py table`):

| | Of 86 clearings in two plantations, found on the first image / within three / ever | Of 2,251 ha burnt, the same | Marked on the average image | On the worst | Places a year on 10 km², reported | Confirmed | Still so a year later | Ground ever confirmed |
|---|---|---|---|---|---|---|---|---|
| Version 1.1 | 97 / 98 / 100 % | 100 / 100 / 100 % | 15 % (7.7 to 24 %) | 93 % | 95 | 81 (60 to 106) | 13 | 48 % (33 to 64 %) |
| **Version 2.0** | 72 / 77 / 80 % | 99 / 99 / 100 % | 1.0 % (0.55 to 1.6 %) | 52 % | 33 | 21 (13 to 30) | 4.3 | 7.7 % (4.1 to 12 %) |

In brackets is where 90 of 100 results lie when the 12 places without a fire are drawn again and again. *Still
so a year later* is not known for a fifth of the confirmed places, because no photograph shows them then. Of
the others it is 18 % with version 1.1 and 26 % with 2.0.

One by one, version 1.1 → 2.0, where no fire had been. *Marked* is the share of the ground on the average
image, *confirmed* are places a year on 10 km²:

| | | Learned from | Marked | On the worst image | Confirmed | Ground ever confirmed |
|---|---|---|---|---|---|---|
| `jaci` | forest and pasture, Rondônia | 51 | 7.0 % → 1.1 % | 41 % → 4.3 % | 88 → 13 | 26 % → 4.4 % |
| `R1` | pulpwood, cut in blocks, Sumatra | 22 | 23 % → 0.95 % | 59 % → 3.6 % | 126 → 12 | 56 % → 2.6 % |
| `K2` | rubber that sheds its leaves, Cambodia | 45 | 5.7 % → 4.1 % | 70 % → 52 % | 98 → 102 | 60 % → 46 % |
| `smokies` | forest without leaves in winter, Tennessee | 79 | 1.2 % → 0.00 % | 11 % → 0.17 % | 29 → 0.0 | 6.4 % → 0.00 % |
| `kruger` | savanna, South Africa | 57 | 0.84 % → 0.07 % | 6.7 % → 2.5 % | 20 → 8.7 | 7.0 % → 1.4 % |
| `punjab` | wheat and rice, India | 92 | 5.6 % → 0.02 % | 25 % → 0.10 % | 133 → 1.5 | 50 % → 0.16 % |
| `rioja` | vineyards, Spain | 49 | 33 % → 0.25 % | 78 % → 2.0 % | 200 → 20 | 86 % → 3.7 % |
| `moianes` | pine wood through the drought of 2023, Catalonia | 117 | 2.1 % → 0.62 % | 21 % → 3.4 % | 84 → 26 | 28 % → 6.7 % |
| `limerick` | pasture, Ireland | 36 | 36 % → 1.8 % | 68 % → 9.8 % | 39 → 41 | 84 % → 15 % |
| `nairobi` | the edge of a city, Kenya | 30 | 56 % → 0.56 % | 93 % → 1.2 % | 159 → 16 | 94 % → 2.0 % |
| `gippsland` | pasture and fields, Australia | 42 | 27 % → 2.6 % | 59 % → 9.7 % | 82 → 32 | 76 % → 15 % |
| `almonds` | orchards and fields, California | 199 | 10 % → 1.5 % | 28 % → 6.0 % | 63 → 19 | 52 % → 10 % |

All 86 clearings lie in two of these places. Of the 48 in the rubber of `K2` version 2.0 finds 92, 96 and 100
%, of the 38 in the pulpwood of `R1` 47, 53 and 55. There was no natural forest with clearings among them.

The burnt ground is one fire, more or less: 2,056 of the 2,251 ha are on Rhodes. One by one, on the first image
/ within three / ever, with the four places that had a part in choosing the rule (*) and that this section had
left out:

| | | | Version 2.0 | General change | Fire and burnt ground |
|---|---|---|---|---|---|
| `rhodes` | pine wood, burnt | 2,056 ha | 99 / 99 / 100 % | 63 / 71 / 100 % | 100 / 100 / 100 % |
| `jasper` | conifers, burnt | 192 ha | 97 / 98 / 100 % | 44 / 67 / 99 % | 91 / 97 / 98 % |
| `palisades` | hills, burnt | 3 ha | 84 / 95 / 100 % | 28 / 54 / 100 % | 74 / 78 / 89 % |
| `dadia` * | pine wood, burnt | 1,170 ha | 98 / 98 / 98 % | 10 / 32 / 93 % | 98 / 99 / 99 % |
| `altadena` * | hills, burnt | 120 ha | 100 / 100 / 100 % | 68 / 87 / 100 % | 75 / 76 / 82 % |
| `landiras` * | pine wood, burnt | 105 ha | 84 / 86 / 91 % | 4 / 20 / 88 % | 92 / 92 / 93 % |
| `gruenheide` * | pine wood, felled in winter | 157 ha | 48 / 50 / 98 % | 50 / 52 / 99 % | 7 / 8 / 65 % |

On the 12 places without a fire it does worse than where it was chosen, as was to be expected:

| The places on which it was chosen | Clearings found | Marked on the average image | Confirmed places a year on 10 km² | Ground ever confirmed |
|---|---|---|---|---|
| rain forest in Pará (6) | 99 / 99 / 99 % → 96 / 97 / 99 % | 39 % → 0.70 % | 95 → 20 | 87 % → 6.1 % |
| other rain forest (6) | 99 / 99 / 100 % → 98 / 99 / 100 % | 28 % → 0.97 % | 121 → 15 | 66 % → 7.5 % |
| dry forest (5) | 98 / 98 / 99 % → 87 / 94 / 96 % | 22 % → 0.55 % | 114 → 21 | 86 % → 11 % |
| forest that sheds leaves or needles (3) |  | 21 % → 0.47 % | 88 → 8.7 | 66 % → 1.4 % |
| grass, scrub, olives (6) |  | 28 % → 0.25 % | 62 → 18 | 68 % → 5.8 % |
| city, mangrove (2) |  | 6.6 % → 0.01 % | 66 → 1.0 | 29 % → 0.12 % |
| fields, tea, plantations (4) |  | 29 % → 1.9 % | 102 → 27 | 69 % → 9.5 % |
| **all 32** | 99 / 99 / 100 % → 96 / 98 / 99 % | 26 % → 0.75 % | 89 → 18 | 69 % → 6.1 % |
| **the 12 others** | 97 / 98 / 100 % → 72 / 77 / 80 % | 15 % → 1.0 % | 81 → 21 | 48 % → 7.7 % |

Without the three squares in which most of it is real the others on which it was chosen come to 0.68 %, 16
places and 4.7 %. The 7.5 % of "other rain forest" is `C1` alone, the five others have 1.1.

The 30 squares of section 13 were drawn at random, and had no part in this either. There the average
photograph marks 1.2 % of tropical forest instead of 14 %, 0.12 % instead of 14 % of forest elsewhere and 0.23
% instead of 10 % of fields, real losses included. Confirmed are 19, 0.7 and 4.7 places a year on 10 km²
instead of 89, 64 and 82, and in the squares of forest about three quarters of them are real.

**Where it fails.**

- *Trees that shed their leaves on another day each year.* In the rubber of `K2` it is hardly better than the
  former version. Nearly half of the ground is confirmed as a loss at some time. Section 13 is about that. It
  is as bad in what is left of the dry forest of `G1`: 38 % of the ground is confirmed at some time, nearly all
  of it in the dry months from July to October 2024.
- *A plantation in Sumatra.* In `R1` it finds half of the clearings and outlines a fifth of their ground. The
  former version found every one, and marked a fifth of everything else. Why is not known. There were 22
  photographs to learn from, fewer than at any other place with clearings. But `C1` and `U1` had 36 and 39, and
  all but two of their 200 clearings were found on the first image.
- *The outline.* A clearing that counts as found can be outlined in a small part. Of the hectares cleared in the
  squares of forest it outlines 90 % of 5,660 on the best of the first three images, but only 21 % in `R1`,
  35 % in `V2`, 66 % in `V1`. In the live site in Velasco, at 10 m, it was 24, 63, 64 and 46 % on four dates.
  So the size in a message can be half of the truth, or a fifth. Section 15 is about that.
- *Farmland.* In pasture in Ireland and Australia and among the almonds of California 10 to 15 % of the ground
  is confirmed at some time, in 538 places. An AI agent looked at 21 of them, seven from each square, drawn at
  random. 19 are what farmers and seasons do: a meadow mown or ploughed, grass that dried up, a field left bare,
  orchards without leaves. Two could not be told. It is a change, but seldom a lasting one: of the 409 of which
  that is known 107 were still so a year later (13 % in Ireland, 30 in Australia, 41 among the almonds).
- *Grass that burns.* In the Cerrado of Brazil it confirms 33 places a year on 10 km² and in the Serengeti 13.
  Hardly any of them is still bare a year later.

(Section 13 asks something else, namely whether green was really gone, for whatever reason and however briefly.
There grass that burnt or dried up counts as real.)

**Tried when choosing it,** all of them on the 36 places, and here also on those that had no part. (Without
the places after a fire or a felling, in both halves of the table.)

| | Chosen on: of 866 clearings | marked | confirmed | Others: of 86 clearings | marked | confirmed |
|---|---|---|---|---|---|---|
| **Version 2.0** | 96 / 98 / 99 % | 0.75 % | 18 | 72 / 77 / 80 % | 1.0 % | 21 |
| One index is enough | 98 / 98 / 99 % | 2.6 % | 43 | 79 / 84 / 86 % | 2.3 % | 35 |
| Any share of the green, if it is three spreads | 97 / 98 / 99 % | 1.5 % | 23 | 72 / 77 / 80 % | 1.3 % | 24 |
| A fifth of the green instead of a quarter | 96 / 98 / 99 % | 0.93 % | 19 | 72 / 77 / 80 % | 1.1 % | 22 |
| A third | 90 / 94 / 98 % | 0.55 % | 14 | 71 / 76 / 80 % | 0.88 % | 18 |
| Two spreads instead of three | 98 / 98 / 99 % | 1.7 % | 35 | 80 / 86 / 90 % | 2.0 % | 35 |
| Four | 93 / 95 / 97 % | 0.55 % | 9.2 | 66 / 71 / 74 % | 0.62 % | 12 |
| No weather taken out | 97 / 98 / 99 % | 1.6 % | 32 | 72 / 78 / 80 % | 1.6 % | 30 |
| Two waves a year | 97 / 98 / 99 % | 1.5 % | 26 | 73 / 78 / 80 % | 1.5 % | 34 |

- What finds more marks more, on both kinds of places and in nearly the same order. So another limit would
  only be another compromise. The rule was not picked because it wins somewhere.
- *A trend*, or a second wave, fits the past better and the future worse.

**The other photo methods on the same places.** They had never been held against anything but single sites:

| | Chosen on: of 866 clearings | marked | confirmed | Others: of 86 clearings | marked | confirmed | Burnt ground |
|---|---|---|---|---|---|---|---|
| General change | 88 / 97 / 99 % | 1.4 % | 16 | 77 / 79 / 81 % | 1.5 % | 24 | 61 / 71 / 100 % |
| Fire and burnt ground | 88 / 91 / 96 % | 1.2 % | 11 | 37 / 52 / 63 % | 1.1 % | 15 | 99 / 100 / 100 % |
| Water extent | 0 / 0 / 0 % | 0.19 % | 6.0 | 0 / 0 / 0 % | 0.05 % | 8.3 | 0 / 1 / 3 % |
| Construction | 40 / 52 / 73 % | 0.42 % | 1.8 | 52 / 60 / 74 % | 0.40 % | 4.2 | 17 / 18 / 98 % |

- *General change* sees a fire late, later still in the four places left out of this column (table above). The
  first suspicion was its rule for shadows, as burnt ground is darker.
  That was wrong: the rule hides about a tenth of it. A fire changes two of the six colours a lot and the
  others hardly at all, and the method asks how far off all six are on average. For fires there is *Fire and
  burnt ground*.
- *Fire and burnt ground* also reports what it is not meant for. On the 36 places without a known fire (Pará
  and Peru are left out, where forest burnt in 2024) it confirms 12 places a year on 10 km², 49 in the pasture
  of `limerick`, 46 in the rubber of `K2` and 40 around the clearings in `C1`.
- *Water extent* confirms nothing in 24 of the 44 places without a fire, but 64 places a year on 10 km² in the
  fields of `punjab` and 56 in `vindeln` in northern Sweden. *Construction* confirms 3 a year, 484 places in
  all: 91 in the pasture of `limerick`, 42 in `gippsland`, 40 in `V0`, 35 in `C1`. There the rate is highest,
  54 a year on what little forest was left between the clearings.
- What lies behind that was not looked at. The descriptions of the four methods have these numbers now.
- Of what *General change* confirms, 35 % of the places that could be seen again a year later still looked
  different then, of *Construction* 21 %, of *Fire and burnt ground* 9 %.

**How sure this is.** What burnt was found with the method's own curve, a year later. So the numbers for fires
say how soon it saw them, and not whether. Clearings were dated with the same photographs that the method
reads, though by another rule. Only for radar are they an independent check. And where that rule missed a
felling, as in `C1`, a method that saw it was blamed for it.

**Decision.** Version 2.0 is in use. Nothing about the rule was changed after the 15 places had been looked
at. What the method cannot do is in its description.

## 13. A fair test: does it help to know the season?

**Why.** In a plantation that sheds its leaves (`K2`, section 12) version 2.0 of "Vegetation loss" fails:
46 % of the ground that still stands was at some time confirmed as a loss. So 33 variants of the rule were
tried on `K2` itself, 31 of them on five of the other old places as well and eight on another seven
([results/seasonal_trial.json](results/seasonal_trial.json)), and some of them take nearly all of that away.
That says little. Out of 33 rules one always does well on the places they are tried on. Hence this test, on
squares that nobody picked, of one rule, with a mark that was set beforehand.

**The plan.** Written and committed before any of the squares was drawn (`drawn.py`).

- *Question.* Of the places that version 2.0 confirms in ordinary forest, how many does the new rule take
  away, and how many of those were real? (It can do nothing else: it asks for more than 2.0 does.)
- *The one rule.* Version 2.0 with one thing changed. A pixel has to fall three times as far as it normally
  strays from its curve. Now that is asked of the time of the year as well: the spread is no smaller than what
  the pixel strayed by, as the root of the mean square, on the images of the years before that were taken
  within 45 days of this day of the year. It is kept for eight days of the year. This one was taken out of the
  33 for its reasons and not for its numbers: a season around the day, no factor to be tuned, and the COLD
  method for Landsat (Zhu et al. 2020, [doi](https://doi.org/10.1016/j.rse.2019.03.009)) recommends the same
  according to its abstract, a spread by the time of the year together with a least one.
- *Squares.* 3 km wide, at 10 m, as Snitch works. 16 of forest in the tropics, 8 of forest elsewhere, 6 of
  fields. They are the first points in a fixed row of random ones, spread evenly over the globe between 60°
  south and 65° north, on which the land cover map of 2023 shows trees (or crops) on at least half of the
  square. None is replaced afterwards. If Snitch finds too few clear photographs on one to learn from, it
  counts as that.
- *Time.* Learned from the two years before July 2024, or up to four if they show too little. Watched until
  29 December 2026.
- *What is looked at.* From each square of forest up to four confirmed places that the new rule keeps, up to
  four that it takes away, and one outline laid on ground that 2.0 never confirmed. It keeps a place if it
  confirms at least a fifth of it within 30 days. They are drawn at random, mixed and numbered. The sheets show
  the photographs of the year before, shortly before, of that day, weeks later and a year later, and do not
  say which is which. That matters, because who looks at them also wrote the rule.
- *Real* is where vegetation is gone or badly hurt on the outlined ground: felled, burnt, dug up, built over,
  flooded, dried up. It need not last. *Not real* is what looks the same, what looks as it does in the same
  season of another year, such as trees without leaves, and a cloud, a shadow or haze. What cannot be told is
  left out and counted.
- *The mark.* The rule goes into Snitch if it takes away at least a third of what is not real and at most 5 %
  of what is. Each square counts with all of its places, and those that were looked at stand for the others.
  Drawing the squares again and again gives an interval of 90 % for both. It has to lie above 10 % for the
  first and below 10 % for the second. Otherwise version 2.0 stays as it is.
- *Once.* No other rule is tried on these squares, and the result stands as it comes out. What the former
  version and the other photo methods mark there is counted too, but decides nothing.
- *A second reader* (added before the first sheet was made). Another reader, who gets the sheets and the lines
  above on what is real, but is told nothing of the rules or of what is hoped for, judges them too. What the
  first one says decides, as planned. The second shows how much that depends on who looks.

Before that, the way of looking was practised on three of the old squares (`K2`, `V1`, `P3`): of 8 places that the
new rule takes away none looked real, of 12 that it keeps 8 did and one could not be told, of 3 that were never
marked none did. (It had 60 days there instead of 30.) All three had a part in choosing the rule.

**Result** ([results/drawn-seen.json](results/drawn-seen.json), `drawn.py result`). *The mark is missed.* The
new rule takes away 73 % of the confirmed places that are not real, with a 90 % interval of 55 to 100 %. That
is more than was asked for. But it also takes away 19 % of the real ones (11 to 30 %), and 5 % was allowed.

| Confirmed by version 2.0 and | Places | Looked at | Real | Not | Cannot tell | The second reader: real, not, cannot tell |
|---|---|---|---|---|---|---|
| kept by the new rule | 396 | 53 | 42 | 4 | 7 | 48, 5, 0 |
| taken away by it | 156 | 38 | 23 | 13 | 2 | 26, 12, 0 |
| *never confirmed, for comparison* |  | 24 | 2 | 22 | 0 | 1, 22, 1 |

The real ones that it loses lie in 12 squares and not in a single odd one: small plots, bare ground, burnt
grass, river banks. On the old squares it had looked as if nothing real would be lost: none of the 8 places
looked at there. So that had been luck, or too few.

*How far that depends on who looks.* The second reader, who knew nothing of the rules, could tell 114 of the
115, and of the 105 that both could tell they agree on 104. By the second one's verdicts the new rule takes
away 67 % of what is not real (33 to 80) and 17 % of what is (9 to 27). That misses the mark as well. Without
the 8 verdicts that the first reader was not sure of, 11 % of the real ones are lost, and 14 % without `T15`,
dry forest and fields in Brazil, where 84 of the 156 places lie that the new rule takes away. But both readers
are AI agents, and may be wrong in the same way. Nobody trained in reading satellite images has looked.

**What else this tells about version 2.0.** It is the first look at places that nobody picked. Of what it
confirms in ordinary forest 75 % is real (55 to 96 %; by the second reader 77 %). Much of what is not lies in
one square: without `T15` it is 90 % (79 to 98). Without the 8 verdicts of which the first reader was not sure
it is 68 % (43 to 93). In 9 of the 24 squares of forest it confirmed nothing in two and a half years. And it
marks far less than its predecessor there too (real losses are in these numbers):

| Squares drawn at random | Rule | Ground marked on the average photograph | on the worst | Confirmed places a year on 10 km² | Ground ever confirmed |
|---|---|---|---|---|---|
| 16 of forest in the tropics | 1.1 | 14.09 % | 97 % | 88.5 | 44.2 % |
|  | **2.0** | 1.24 % | 28 % | 18.8 | 6.0 % |
|  | by season | 0.88 % | 20 % | 15.7 | 4.3 % |
| 8 of forest elsewhere | 1.1 | 14.11 % | 95 % | 64.2 | 33.2 % |
|  | **2.0** | 0.12 % | 6 % | 0.7 | 0.4 % |
|  | by season | 0.10 % | 5 % | 0.7 | 0.3 % |
| 6 of fields | 1.1 | 10.41 % | 78 % | 81.7 | 47.4 % |
|  | **2.0** | 0.23 % | 2 % | 4.7 | 1.5 % |
|  | by season | 0.19 % | 2 % | 3.8 | 1.3 % |

The test does not tell how much version 2.0 misses. For that the sheets would have to start from the losses
and not from what was confirmed. And in `T01` (Sumatra) the sheets show no photograph from before, so the
first reader could judge none of the four places kept there. Of the 24 outlines laid on ground that it never
confirmed, two looked real.

**Decision.** Version 2.0 stays as it is, without the season. No other of the 33 variants gets a second try on
these squares. What it confirms in plantations and dry forest that shed their leaves is one of its limits, and
its description says so.

## 14. Does battle damage do elsewhere what it did in its own towns?

**Why.** The averages and the limit of version 3.0 were chosen on five destroyed towns and nine quiet ones
(section 3). What section 2 says about it, 37 to 95 % of the ruins marked and 4 to 15 places a year for
nothing, comes from the same towns. So it may be too good.

**The plan.** Written and committed before a town was drawn or an image of one was read (`towns.py`).

- *Question.* What does version 3.0 mark in towns that had no part in choosing it? Nothing is changed, and no
  variant is tried.
- *Destroyed.* Seven towns that were fought over until little of them was left, while the others were being
  watched: Mariupol, Volnovakha, Siverskodonetsk, Izium, Lysychansk and Soledar for the 550 days since March
  2022, Khan Yunis for the 445 since October 2023. All of them, whatever comes out. How much of each really
  lies in ruins is not known here, and it is surely less in some than in others.
- *Quiet.* Ten towns of 30,000 to 500,000 people, drawn at random from the list of GeoNames, without the
  countries in which there was war. At least 30 % of the square has to be built up. Five are watched for the
  550 days since March 2022, five for the 540 since July 2025. If there are too few radar images to learn
  from, that is the result for that town.
- *Measure.* As in section 2: the ground that was ever part of a confirmed alert, confirmed places a year on
  10 km², and dates with a message.
- *What follows.* What the app and the documents say about the method is put in the words of what comes out
  here, not of section 2. If the middle of the seven lies below 37 %, or that of the ten above 15 places a
  year, they have to say that it does worse elsewhere than it was thought to. These towns are not used to
  improve it.

*Added* when 3.0 had gone through 14 of the 17 towns, and before the former version had seen any of them. The
averages are Snitch's own idea and have their price. Are they worth it elsewhere too? So version 2.0 watches the
same towns (`towns.py run --former` with the code of `7b8e4e4`). It judges every image by itself and leaves it
where the archive put it.

- *Measure.* As above, and in how many pairs of a destroyed and a quiet town more ground is marked in the
  destroyed one. By chance it would be half of them.
- *What follows.* If 3.0 does not mark at least twice as much ground as 2.0 in the middle of the seven, the
  averages go out again.

**Result** ([results/replays.json](results/replays.json), `towns.py table`). In other towns it does worse.

| | Ground ever confirmed, 3.0 | 2.0 | Confirmed places a year on 10 km², 3.0 | 2.0 | Dates with a message, 3.0 | 2.0 |
|---|---|---|---|---|---|---|
| Khan Yunis | 94 % | 15 % | 17 | 18 | 52 % | 69 % |
| Mariupol | 62 % | 5.2 % | 14 | 10 | 56 % | 62 % |
| Siverskodonetsk | 32 % | 1.8 % | 13 | 10 | 42 % | 29 % |
| Soledar | 24 % | 3.1 % | 14 | 13 | 36 % | 24 % |
| Volnovakha | 21 % | 1.2 % | 11 | 6.9 | 64 % | 28 % |
| Izium | 11 % | 0.3 % | 9.7 | 4.5 | 39 % | 13 % |
| Lysychansk | 4.2 % | 0.1 % | 6.6 | 1.3 | 29 % | 11 % |
| ***Destroyed, in the middle*** | **24 %** | **1.8 %** | **13.4** | **10.0** | 42 % | 28 % |
| Tiébo, Senegal | 25 % | 1.3 % | 19 | 4.5 | 53 % | 16 % |
| Qiaotou, China | 21 % | 3.7 % | 13 | 16 | 53 % | 47 % |
| Khlong Sam Wa, Thailand | 8.0 % | 0.4 % | 17 | 7.8 | 63 % | 30 % |
| Rio de Mouro, Portugal | 5.6 % | 0.6 % | 12 | 4.2 | 47 % | 26 % |
| Tychy, Poland | 4.0 % | 0.4 % | 9.0 | 4.9 | 22 % | 14 % |
| Slawi, Indonesia | 3.0 % | 0.2 % | 8.8 | 4.1 | 49 % | 32 % |
| Kissimmee, Florida | 2.6 % | 0.5 % | 3.5 | 3.0 | 51 % | 38 % |
| Baruipur, India | 1.4 % | 0.4 % | 1.8 | 2.4 | 16 % | 15 % |
| Tokushima, Japan | 0.9 % | 0.3 % | 4.9 | 2.7 | 30 % | 22 % |
| ***Quiet, in the middle*** | **4.0 %** | **0.4 %** | **9.0** | **4.2** | 49 % | 26 % |

(Not judged: Cazombo in Angola. The archive has too few radar images of it from the year before.)

- *Destroyed.* In the middle of the seven 24 % of the ground was ever confirmed, and not 37. In the five of
  section 2 the middle is 64 %. It can be nearly everything, as in Khan Yunis, or next to nothing, as in
  Lysychansk.
- *Quiet.* In the middle of the nine there are 9 confirmed places a year on 10 km², so not above 15. The most
  are 19, in Tiébo.
- *Much marked ground does not prove that a town was destroyed.* In Tiébo and Qiaotou, where there was no war,
  25 and 21 % of the ground was confirmed at some time. That is more than in Soledar, Volnovakha, Izium or
  Lysychansk. Of the 63 pairs of a destroyed and a quiet town more is marked in the destroyed one in 55.
- *Seasons.* (Looked at when the result was known.) In Qiaotou, high up in the west of China, the marked
  ground grew to 15 % by March and fell to 5.0 % in April. In both winters the town as a whole returned up to
  1 dB less than usual, which looks like frost. In Tiébo, in the Sahel, marks come after the rains: 20 % in
  October 2026, none in February. The method holds every image against the whole year before, and knows no
  seasons. But most of what is marked in the end does not come from that, see next.
- *What was there?* An extra look at these two towns, also made when the result was known: not planned, not
  blind, by an AI agent on photographs with pixels of 10 m. Quiet had only meant that nobody fought there. In
  Qiaotou 84 of the 166 ha had clearly changed. A village was pulled down (40 ha), cleared ground became a park
  and houses (39 ha), and a large building went up (4 ha). 57 ha had changed probably or in part, 5 could not be
  told, and on 21 nothing was to be seen. In Tiébo new houses had gone up between the older ones at the edges of
  the town, on 67 of the 216 ha, and a pond was partly filled (8 ha). 11 ha could not be told. On the other
  130, in the middle of the town, nothing was to be seen, and why radar marked that is not known. So half or
  more was real in the one, a third at most in the other. The seven other quiet towns were not looked at. The
  measure of section 8 says less: 5 of 15 places in Qiaotou above the 80 % (chance: 3) and 10 of 21 in Tiébo
  (4), where in the two years before it was 8 and 4.
- *Slow.* The fighting over Mariupol ended in May 2022. On the images of May 24 % was marked, in July 38 %, in
  December 44 % and in March 2023 62 %. Over Siverskodonetsk it ended in June 2022, with 0.5 % marked. In
  August it was 11 %, in December 20 % and in March 2023 30 %. What is added so late may as well be the
  clearing of rubble, or building.

*Are the averages worth their price?* They mark more of everything: about 13 times as much in the middle of
the destroyed towns, and about 10 times as much in the middle of the quiet ones, with twice as many confirmed
places there. The mark that was set beforehand asks only for the first. That was too easy, and to have passed
it says little. More is said by the comparison of a destroyed town with a quiet one. For the ground it was
planned, for the other two it was only made when the result was known:

| | Destroyed, in the middle: 3.0, 2.0 | Quiet: 3.0, 2.0 | More in the destroyed town, of 63 pairs: 3.0 | 2.0 | Difference (90 %) |
|---|---|---|---|---|---|
| Ground ever confirmed | 24 %, 1.8 % | 4.0 %, 0.4 % | 55 | 42.5 | 1 more to 24 more |
| Confirmed places a year on 10 km² | 13, 10 | 9.0, 4.2 | 41.5 | 45.5 | 20 fewer to 10 more |
| Dates with a message | 42 %, 28 % | 49 %, 26 % | 34 | 32 | 12 fewer to 16 more |

The last column says what comes out in 90 % of the cases when the towns are drawn again and again. By chance
the pairs would be 31.5. By the ground that they mark, 3.0 tells a destroyed town from a quiet one better than
2.0 does, though how much better is unsure with so few towns. By the number of confirmed places neither of
them does it well. And how often there is news says nothing at all: with both versions a quiet town brings
about as many messages as a destroyed one.

**What follows,** as planned. The middle of the seven lies below 37 %. So the app, the README and BUILD.md now
say that the method can find nearly all of a destroyed town or next to nothing, and that it can mark up to a
quarter of a town in which nobody fought. (For a few hours they gave frost and the rainy season as the reason.
Nobody had looked at a photograph then.) 3.0 marks 13 times as much as 2.0 in the middle of the seven, more
than the two that were asked for. So the averages stay. But whoever gets an alert has to know that quiet towns
bring them too. So its text says that now, and not only the description of the method.

**Not settled.** Why so much is found in one town and so little in another. How much of each lies in ruins is
not known here, and the squares lie around the middle of the towns, not around the fighting. And whether it
would help to compare every image with the same season of the year before. That takes a plan of its own, and
other towns than these.

## 15. How much of a clearing does "Vegetation loss" outline?

**Why.** In section 12 a clearing counts as found once a fifth of it is marked. That hid something. In the
live site in Velasco the clearing had 325 ha on 22 December 2026, and version 2.0 outlined 208 of them, full
of holes. On the other dates it was 24 to 63 %. In dry forest the green goes up and down so much over the year
that what a clearing takes away is just about three usual spreads. One pixel lies above the limit, the next
below it. The message says "199 hectares".

**The plan.** Written and committed before any square but D2 and P3 was looked at for this.

- *The rule.* Nothing changes about what is reported and confirmed: that still takes a score of 3. But the
  outline of a place goes on over all ground connected with it that reaches 0.7 of that. This is the level
  down to which an event goes on in time already ([BUILD.md](../BUILD.md) §10). So no number was picked for
  it.
- *Tried before,* on the live site, D2 and P3. That the larger outline also counts for confirming: 17 instead
  of 7 places a year confirmed for nothing in D2. That it goes on for two or five pixels at most: 47 to 94 %
  of the live clearing outlined, instead of 82 to 95 %. This one: D2 81 → 93 % outlined, but also 2.9 → 6.5 %
  of the ground where nothing went, and P3 100 % as before, with 9 instead of 4 % beyond the edge.
- *Squares.* The 14 others with known clearings: P1, P2, P4 to P6, L1, M1, C1, K1, U1, U2, G1, K2 and R1, at
  20 m as in section 12. And G1 and C1 at 10 m, as Snitch works. V0 is the live site itself, V1 and V2 lie
  beside it. They do not count.
- *Measure.* In hectares, `vegetation.py outlines`. *Gained* is what is outlined more of the clearings, each
  on the best of its first three clear images. *Wrong* is what the outlines take in more beyond the edge of a
  clearing (20 m), and more in the outlines of confirmed places where nothing went.
- *The mark.* The rule goes into Snitch if over the 14 squares it gains at least two hectares for each wrong
  one, and if on both squares at 10 m it gains more than it takes in wrongly. Otherwise the outline stays as
  it is, and the app says that it can leave out half of a clearing.

**Result** (`vegetation.py outlines`). The mark is missed by far. In the 14 squares the new outlines take in
172 ha more of the clearings and 771 ha more that do not belong to one. Much of that lies in forest in Pará
that burnt without being felled, and in the rubber of `K2`. Without those it is 144 ha against 157, and the
mark is missed too. Nor does it gain more than it takes in wrongly on either of the squares at 10 m: 1 ha
against 39 in `G1`, 23 against 29 in `C1`.

| | Cleared | Outlined by 2.0 | with the new rule | Beyond the edge, 2.0 → new | Where nothing went, 2.0 → new |
|---|---|---|---|---|---|
| the 14 squares, 20 m | 4,950 ha | 4,526 ha, 91 % | 4,697 ha, 95 % | 307 → 478 ha | 1,329 → 1,929 ha |
| `G1`, 10 m | 34 ha | 34 ha, 98 % | 34 ha, 100 % | 15 → 23 ha | 104 → 135 ha |
| `C1`, 10 m | 1,380 ha | 1,336 ha, 97 % | 1,359 ha, 98 % | 147 → 166 ha | 252 → 262 ha |

What the plan had not expected: at 20 m version 2.0 already outlines 91 % of what was cleared in these
squares. It fails in some places, not everywhere: 21 % in `R1`, and 35 and 66 % in `V2` and `V1` beside the
live site.

(Found later: most of "where nothing went" in `C1` had been felled after all, see section 1. That concerns 13
of the 771 ha, and 10 of the 29 in `C1` at 10 m. Without them the new rule would gain more there than it takes
in wrongly, but not in `G1`, and over the 14 squares it would still be 172 against 758.)

**Decision.** The outline stays as it is. The description of the method says that it can leave out half of a
clearing. And where ground connected with the outline reaches 0.7 of the limit and is at least a quarter as
large, the text of the alert names it: "Another 110 hectares right next to it lost nearly as much". That is
what was measured on the image and claims nothing about what happened there.

## 16. How much of a flood is marked elsewhere, and what if it covers everything?

**Why.** Section 7 counts as water what the published rule would mark if nothing were taken for the weather.
What that rule never sees does not count as missed. A critical reader of this log pointed that out. Held
against photographs of the same river, the Platte, the method marks 11 to 37 % of the new water on six dates
in 2019, not 80 %. And two days after the crest, when most of the valley was under water, it marked next to
nothing, and nobody would have been told. The method had been chosen on this river and on the Dnipro, and no
other flood had been looked at.

**The plan.** Written and committed before an image of the five towns was read (`flood.py --photographs`).

- *Two questions.* How much of the new water on photographs does version 2.1 mark in floods that had no part
  in choosing it? And when a flood covers most of what is in sight, can Snitch at least say that it cannot
  tell? The method itself stays as it is, and no variant is tried.
- *Floods.* Five towns known from the news, each in the middle of a square of 8 km: Palamas in Greece
  (22.083, 39.467, storm Daniel, 6 to 30 September 2023), Khairpur Nathan Shah in Pakistan (67.733, 27.090,
  27 August to 31 October 2022), Eldorado do Sul in Brazil (−51.305, −29.998, 3 to 31 May 2024), Conselice in
  Italy (11.829, 44.512, 17 May to 10 June 2023) and Lewin Brzeski in Poland (17.617, 50.750, 16 September to
  5 October 2024). All of them, whatever comes out. If there are too few radar images or photographs, that is
  the result.
- *Truth.* Every photograph of these days that shows at least half of the square and has a radar image within
  60 hours. New water is what is under water on it (more green light than shortwave infrared, Xu 2006) and
  was not on the last two clear photographs before the flood.
- *Measure for the first question.* The share of the new water that is marked, and how much of what is marked
  looks dry, in overlapping squares of 2 km, each as if it were a site.
- *Rule for the second.* A message says "too dark to tell: frost, drought, or a flood over most of it", when
  the site and what is around it are, as a whole, darker than on every image of the year that the method
  learned from, and by at least 2.5 dB, which is the most that it takes for weather. Seen beforehand on the
  Platte and the Dnipro: the message comes on all 18 squares that are mostly under water, and on no day
  without a flood. Without the year before, frost in January would have set it off on the Platte.
- *The mark.* The message is built in if both hold. In at least 8 of 10 squares in which a photograph shows
  more than half of the ground newly under water, at least half of that water is marked or the message comes.
  (If there are fewer than ten such squares, those count of which the published rule takes more than half
  for water.) And at 23 places without a flood that had no part in choosing the 2.5 dB, the 17 towns of
  section 14, `gaza` and five coasts of section 10, it comes at most once a year per site on average, and
  nowhere more than three times. Otherwise it stays out, and the app says that such a flood brings no message.
- *What follows from the first question.* The app and the documents give the share on photographs, whatever it
  is, and no longer that of section 7 alone.

**Result** ([results/floods.json](results/floods.json), "elsewhere", `flood.py --table`). A photograph can have a
radar image on either side, and then both count. The last four columns are the squares that are more than half
under new water on the photograph.

| Flood | Photographs | Of the new water marked | Of what is marked, dry | Squares | half of the water marked | the message comes | one or the other |
|---|---|---|---|---|---|---|---|
| Khairpur Nathan Shah | 18 | 61 % (42 to 71) | 3 % | 821 | 608 | 821 | 821 |
| Conselice | 2 | 43 % (24 to 50) | 14 % | 30 | 16 | 0 | 16 |
| Palamas | 2 | 22 % (17 and 64) | 10 % | 24 | 1 | 0 | 1 |
| Lewin Brzeski | 2 | 18 % (8 to 29) | 23 % | 24 | 0 | 0 | 0 |
| Eldorado do Sul | none | cannot be judged | | | | | |

- *How much is marked.* A fifth to three fifths of the new water, and 11 to 37 % on the six dates at the Platte.
  Measured as in section 7, by the method's own limits, it would have been 97 to 100 % at Conselice and Lewin
  Brzeski, and 81 to 97 % at Palamas, as long as less than half of a square was under water. So that yardstick
  says nothing about what a photograph shows. Why the radar does not see the rest was not looked into. Known
  reasons are plants, trees and houses that stand out of the water, and wind on it.
- *Little water is hardly seen.* Where 5 to 20 % of a square is newly under water, 18 % of that is marked, where
  it is 20 to 50 %, 30 %.
- *Eldorado do Sul could not have been watched at all.* The archive has four radar images of it from before the
  flood, and the next one is from 11 May 2024, eight days after it had begun.
- *The message.* At Khairpur Nathan Shah it would have come on every image from 27 August on. At Palamas it
  would have come on 7 September, in 38 of 49 squares. No photograph within 60 hours of that shows the town, so
  it does not count above. On the other images of that flood, and at Conselice and Lewin Brzeski, it would not
  have come.
- *Without a flood* it would have come at one of 22 places, Soledar, 0.44 times a year per site. That is 0.02 a
  year on average. (Cazombo cannot be judged, there is no radar image of it since December 2021.)

**Held against the marks.** First: 838 of 899 squares, 93 in 100, and 80 had been asked for. Second: 0.02 a year
on average and 0.44 at most, and 1 and 3 had been allowed. Both are met, so the message is built in (version
2.2).

But the first mark was badly set. It counts squares, and 821 of the 899 are one town on 18 photographs. At the
other three it is 17 of 78. Asked flood by flood, one of four would have passed. So this does not show that
Snitch notices most large floods. It shows that the message helps where nearly all the land in sight is under
water, and that it costs next to nothing.

**Once more with the method as it is built in** ("own"). In the trial one lesson was learned for the whole 8 km,
and the rule stood beside the method. A site learns for itself, and version 2.2 says by itself when it is too
dark. So every square of 2 km was watched like a site of its own. On all six floods and at all 22 places without
one the message comes on the same squares as before. Of the new water on the photographs 61, 43, 21 and 18 % is
marked (61, 43, 22 and 18 in the trial).

And once with the whole app (`replay.py`, "app knshah"), which watched 15 km² around Khairpur Nathan Shah
from one orbit. The message came with the image of 30 August 2022 and stayed until the last one of 29
October. 22 % of the site was marked on 30 August, 38 to 43 % after that. Twice before the flood it marked a
hundred hectares, on 25 July and 18 August, in the weeks of the monsoon. Whether that was water was not
looked at.

**What follows.** The app says how little of a flood may be marked, that no mark is no proof of dry ground, and
when it cannot tell.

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
.venv/bin/python experiments/flood.py valencia8 --dry 2024-09-16 2024-09-26 \
    --seen 2024-11-10 2024-11-30 2024-12-15 2024-12-20                 # against photographs
.venv/bin/python experiments/fetch.py palamas 22.083 39.467 2023-09-06 2023-10-01 --km 8
.venv/bin/python experiments/flood.py palamas --wet 2023-09-06 2023-09-30 --photographs --edges --tag elsewhere
.venv/bin/python experiments/flood.py palamas --wet 2023-09-06 2023-09-30 --photographs --edges --own --tag own
.venv/bin/python experiments/flood.py --table                          # section 16
.venv/bin/python experiments/water.py try lulea ijmuiden
.venv/bin/python experiments/water.py table
.venv/bin/python experiments/white_ground.py fetch gruenheide 13.800 52.395 2018-01-01 2022-10-01
.venv/bin/python experiments/white_ground.py cloud gruenheide 2020-01-31 2022-10-01
.venv/bin/python experiments/white_ground.py hall gruenheide 2020-03-20 2021-05-15
.venv/bin/python experiments/white_ground.py table
.venv/bin/python experiments/other_ground.py search marinka
.venv/bin/python experiments/other_ground.py try marinka               # needs bakhmut, K1 and platte
.venv/bin/python experiments/other_ground.py table
.venv/bin/python experiments/forest.py fetch L1 -65.3450 -9.1080       # about 3 minutes
.venv/bin/python experiments/forest.py look L1                         # the photographs, to check the dates
.venv/bin/python experiments/forest.py try L1 --rule snitch paper snitch,polar=max
.venv/bin/python experiments/forest.py try V0+V1+V2 --rule snitch snitch,parts=0       # as one site
.venv/bin/python experiments/forest.py fetch A15 -65.3450 -9.1080 --km 15              # 1 GB, 5 GB of memory
.venv/bin/python experiments/forest.py when L1                         # section 4: since when is it bare?
.venv/bin/python experiments/forest.py weather L1                      # what standing forest does as a whole
.venv/bin/python experiments/forest.py chance L1                       # how often a random place would be excused
.venv/bin/python experiments/forest.py table                           # and how sure it is
.venv/bin/python experiments/standing.py count L1                      # what stands there, by both levels
.venv/bin/python experiments/standing.py draw                          # needs all 19 squares
.venv/bin/python experiments/standing.py result
.venv/bin/python experiments/vegetation.py fetch kruger 31.55 -24.4 2024-07-01 2026-12-29
.venv/bin/python experiments/vegetation.py try kruger L1               # L1 needs forest.py fetch L1 as well
.venv/bin/python experiments/vegetation.py table --each
.venv/bin/python experiments/vegetation.py outlines
.venv/bin/python experiments/drawn.py fetch T01 && .venv/bin/python experiments/drawn.py try T01
.venv/bin/python experiments/drawn.py sheets                           # needs all 30 squares
.venv/bin/python experiments/drawn.py result
.venv/bin/python experiments/towns.py run mariupol && .venv/bin/python experiments/towns.py table
```

`--code PATH` lets `replay.py` and `flood.py` run another copy of Snitch, for example an older version
from `git worktree`. `replay.py` takes any of the methods (`--recipe`), and for those that keep to one
radar orbit also `--orbit`.

The trials of experiment 3 were quick scripts that are not kept. So were those of experiment 4, except for
the forests, the "other questions" of experiment 1, the slices in experiment 5, the dark ground in
experiment 11 and the 33 variants of experiment 13 ([their numbers](results/seasonal_trial.json)). What they
settled is in the methods themselves, and `replay.py`, `forest.py` and `vegetation.py` test those.

These numbers cannot be looked up in `results/`, because nobody stored them: all of the first half of section 4;
in section 5 the row with Sentinel-1B alone and the American towns; the darkest water of section 6; what was
tried for floods in section 7; in section 9 the 46 cities and the 4,372 windows; in section 10 what the
published limits would mark around Valencia; and in section 12 which of the 21 places had been mown or ploughed.
