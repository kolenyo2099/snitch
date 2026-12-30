# Review, December 2026

Two questions were put to every part of Snitch: *would a real change on the ground reach the person
who waits for it?* and *would that person know if it could not?* This is what was wrong, what became
of it, and what is still open. How things work now is in [BUILD.md](BUILD.md). The audit of August
2026, which compared the code with its specification, is in the history: `git show 042e1f0:AUDIT.md`.

## Changes that nobody would have heard of

| What was wrong | Now |
|---|---|
| Installed with Docker, as the README says, Snitch could not open a single satellite image: a system library was missing. On Linux it often did not even start, because Docker creates the data folder for `root` | Both work. CI installs it that way on a fresh machine and reads a real image |
| Passwords in `.env` never reached the containers, so email and Matrix could not work there | They do, and every channel has a test button |
| A download that broke off once failed for ever. The library that reads images keeps the half it got and never asks again, so three attempts on three nights sent no request at all | Nothing that failed is kept, and a file is asked for twice |
| An image that could not be read on three nights was given up, also when the whole archive was down | It is tried for as long as the checks reach back to it, which is 30 days |
| An alert that could not be delivered was dropped after 14 hours | It is never given up, and each channel catches up by itself |
| Only the web server knew when a site was due. While it was down nothing was checked, and an archive that was away for five minutes at the wrong moment cost a day, or a week | The worker knows it too. A check is made again until it works |
| At a site with an old clearing still in sight, a new one was not confirmed if a cloud had covered it on the image before. Small changes are only told when they are confirmed | Each piece of ground is looked for on its own, for as long as clouds were in the way |
| Two unrelated specks could confirm each other, and one cloudy image reset the count | An event is a place. It is confirmed when the same ground shows it again on the next clear image |
| Images that were published late, or needed by a second method, were skipped. A site with too few clear images sent the queue in circles | Every check looks 30 days back, per method, and says what is missing |
| A pipeline of 200 km, or two parks far apart, was accepted as a site for its small area. Images are read for the whole rectangle around it, so every single one failed, on a page that said "Being watched" | What could never be read is refused when the site is made, with the reason |
| A frozen January opened a "flood" of 2,000 hectares, behind which the real one in March was no news | Weather that changes the whole site is taken out first |
| A site that saw nothing but cloud, a dead worker, a full disk: the site still read "active" | Each site says whether it is being watched, and why not. Trouble that lasts an hour is a message, and so is, once a week, that all is well |
| One click on "Dismiss" hid that a site was not being watched, and a site without any method left, or with one whose recipe had been deleted, passed for a watched one | What could hide a change stays until it is over, at least one method stays on, and a missing recipe is said |
| An image that Snitch had only looked back at read "Nothing new", with a green tick, although new ground was marked on it. And where ground differed without an alert, no page said where | It says how much changed for the first time, and all ground that differs is outlined. The tick is kept for images on which nothing does |
| For the first two months of a war there was nothing to compare an image of battle damage with. Each was stored as "Nothing differs from normal" | An image that nothing was compared with is marked as not judged, and does not count as a time the site was seen. "Score past images again" now gives it a result |
| "One is expected about every 6 days" was said of radar everywhere. Where one satellite is all there is it takes 12, and one visit left out raised the alarm | The images that have come so far tell how often one comes |
| The first screen kept its good news when every request failed, unless nobody answered at all. A proxy that answers for a server that is down looked like Snitch | Whatever is not an answer of Snitch counts as none, and nothing is claimed that is not known |
| "False alarm", pressed in the morning on a list from the evening, silenced growth of the night that nobody had seen | A verdict counts for what its reader has seen. Lists refresh by themselves |
| Two clicks on the map replaced an area that had been loaded from a file, the Delete key emptied the map but not the form, and where the lines of an outline crossed, half of the ground was dropped | What is saved is what is on the map, and all the ground it encloses |
| Email that was switched on without an address passed for a way of being told | A channel can only be switched on when it can send |
| Whoever entered a server of their own for alerts on phones, and mistyped it, got a note in red next to it. The switch and the topic were saved all the same, and the alerts went to the public server | What belongs to one channel is saved together or not at all |
| An address with a topic in it, the way a browser shows it, was taken for the server. Every alert went to a topic that nobody read, and counted as sent | It is refused, on the page and once more before anything is sent |

## Accounts with others

Snitch has one password and no users. Yet some of what it did wanted an account somewhere else, and
that belongs to one person. Everybody who opened the page, and the worker every night, used the key
of whoever had entered it. When it expired, or its budget was used up, sites went unwatched. Now
nothing that finds a change needs an account, and there is a way of hearing about it that needs none.

| What was wrong | Now |
|---|---|
| Battle damage was calculated by Google Earth Engine, which takes a Cloud project, a registration, a service account and a key file | Snitch calculates it itself, on open radar images |
| It averaged the images of two months. Destruction showed after 30 to 60 days, and in a city where nothing had happened there was news on 43 of 44 dates | Every new image is judged when it comes, and another one confirms. Large areas were seen after two to four days and confirmed after ten to fourteen. In the same city somebody is told something on 20 of 44 dates |
| Photographs came from one open archive. The other one wanted keys, and could never work: it asked an undocumented address for them, and they have to be made by hand | A second open archive stands in, and Snitch knows that it is the same overpass, although the two name and date it differently |
| A phone could be reached only through an account for email, Slack or Matrix | Through the free app ntfy, with before and after. The Settings page makes up a topic that cannot be guessed |
| The vision model wanted a key for somebody's service. If that did not answer, nobody was told | It talks to one that runs on your own computer, and the page says when it does not answer |

What was given up for it: the exact numbers of the published battle damage program, and the speed and
the cloud masks of Earth Engine. The Docker image needs 43 packages instead of 118.

## Alarms about nothing

The methods were run on real images of five places with a known history (clearings in Bolivia and
Paraguay, a flood in Nebraska, a fire in California, the building of a factory in Texas).

| What was wrong | Now |
|---|---|
| "General change" compared two dates and marked 60 to 80% of a site on every image | Every pixel is compared with its own seasons over two years. So are construction, fire and water |
| Flooding divided radar values in the wrong unit, so noise counted as water | Decibels, as published |
| Radar activity took frost and wet soil for activity | What shifts the whole scene is taken out, and restless ground needs a larger change |
| Thin cloud and its shadow were changes | The site's own clear weather shows them |
| Steep ground was never left out, because the elevation could not be read without an account | It is read from public files. Forest edges no longer count as cliffs, nor the floor of a narrow valley as a slope |
| A clearing became "high severity" on the eleventh image, though nothing had happened to it: it was compared with its own quiet weeks | A change is compared with what was there before it |
| Switching a broken channel off threw away the alerts that waited for it, a second outage within a week was never reported, and an email that one of two readers was refused counted as sent | Alerts wait for the next channel. An outage is told again after a week, or when it comes back after a day. A refused reader is named and gets it later |
| Scoring past images again could lose verdicts, notes and unsent alerts, and settings saved while it ran were lost or mixed in | They carry over, and one pass uses one set of settings |
| One message for every patch, and one for every small change seen once, half of which are gone on the next image | One message per site and night. Small changes wait for a second image |
| Snitch cried wolf about itself too. A method kept its error after it was switched off, and a site that was being watched was "not being watched properly" because someone had looked back to years without images | Only what keeps a method that is on from seeing is a problem of the site |

## What only the real archives could show

At first the two catalogues could not be reached from where this was made. Once they could, three
sites were watched live: a forest in Bolivia, once with photographs and once by radar, and the town of
Bakhmut. They have about 1,000 images since 2022. What that turned up led to 5,500 radar images of
eighteen places: towns that were shelled, quiet ones, coasts and floods. Another 2,750 are of forests on
three continents. What was tried on them, with the numbers and what did not work, is in
[experiments/](experiments/README.md). Every fault below had passed all tests.

| What was wrong | Now |
|---|---|
| Since 2022 ESA stores photographs with 1,000 added to every value. One archive has taken that off and notes so with each image. On about a million images the note is wrong, and Snitch took it off once more. The forest turned black: 1,800 to 2,400 hectares of "loss" on three dates. This fault came in with the rework described here | The note is held against the darkest ground in the image, and against the date and version of its processing |
| Some entries of that catalogue lead to files that only paying customers can open, and the image counted as unreadable | The same image is taken from the other archive |
| Forest disturbance by radar had been tried on invented images only. Held against real clearings it did report the large ones, but also more than a hundred places a year on 10 km² of forest that still stands, nearly all of them "confirmed" | A new version reports two to six such places a year, and most of them are never confirmed. On the same 1,361 clearings the published method found no more, and later. On the squares that had no part in making the new one it reported two and a half to three times as many places for nothing. What the new one misses is said in its description |
| A tile of 110 km can be "0.4% cloud" with that cloud right over the site. On such days clouds passed for new roofs, and while the method learned, for normal ground | A patch of more than ten hectares is not a roof |
| In the drought of 2024 the whole forest turned pale and red, and the smoke of its fires looked red too. On one day 313 hectares, most of them under smoke, passed for lost forest | What the drought did to the site as a whole is taken out before smoke is looked for |
| "Vegetation loss" learned a curve with a slow trend for every spot, once, and drew that trend on for years. It also took every drought for a loss. In a forest in Bolivia it marked up to a quarter of the trees that stood. On twelve places around the world, on ground where nothing is known to have gone, it marked 15% on the average photograph, and confirmed 81 places a year on 10 km² | No trend. The green and the burn ratio both have to fall by a quarter, and what the whole site lost that day is weather. On the same twelve places, which had no part in making the rule, that leaves 1.0% and 21 places. The price: of the clearings there, all of them in two plantations, it finds 80 in 100 instead of all. In the squares of forest on which it was chosen it is 99. Pasture, orchards, dry forest in a dry year and trees that shed their leaves on another day each year are still hard |
| Of a clearing of 325 hectares it outlined 208, full of holes, and the message named that size as if it were all | The alert says how much ground right next to the outline lost nearly as much. To draw the outline further took in more that was wrong than right |
| The gaps in that outline, six hundred of them, were drawn as red specks and hid the bare ground. On the small map they looked like the change, and the ground between them like none | A gap is only drawn where there is something to see inside it |
| The page behind a message took up to 8 seconds to open where years of images are kept, because one file was read again for each of them | It is read once: 2.5 seconds, and the same dates for all 113 events that were compared |
| ESA takes the haze off every photograph. On a day of dense smoke it took off more blue than there was, on two thirds of the site, and what was left counted as ground | Ground without any blue in the light of day was not seen. The same rule stands behind the note about the 1,000: should another wrong one slip through, the forest is "not visible" and not gone |
| A change that radar had found was "under cloud" when the satellite had only looked elsewhere, and one that radar had confirmed still asked for three clear photographs | The sentences are made from the rule that applies |
| Houses in Bakhmut that had been ruins since 2023 were said to have been destroyed "between 27 and 29 November 2026". The image of the 27th was taken from the other side, from where radar never saw it. For the same reason the photograph "from before" was one of last month and showed the same ruins | Only images from the same side can say that something was not there yet. Looking back dates a change, and the photographs follow |
| A shelled town goes down house by house, and no single image shows that. Of Bakhmut and Gaza City, which lie in ruins, 5% and 3% were ever reported | The average of the last images counts as well: 66% and 95%. The price is 9 instead of 6 places a year on 10 km² of a town where nothing happened. In seven other destroyed towns, which had no part in choosing it, it is 4 to 94%, and 24% in the middle (BUILD.md §8, R9) |
| The archive puts its radar images up to 60 m beside each other. Mostly they stay there for months, and then every wall and every river bank looks changed | Each is moved to where the others lie before it is compared. A small site is read with two kilometres around it, or there is too little to go by |
| From 29 May to 1 June 2026 the clock of one radar satellite was wrong by a fifth of a second, and its images show ground 1.2 km further on. ESA has written that down, but the images do not say so. With one of them, 1,369 hectares of quiet Uzhhorod were reported as damaged until the next image came | Images from those days are left out, and the site says why. Should it happen again, Snitch knows such an image by its picture: it only fits those before it if it is moved |
| A large flood was taken for bad weather, the more so the larger it was. Three days after the Kakhovka dam broke, a site that was half under water had an eighth of that marked, and one that was mostly under water nothing | The hills and the land around tell what the weather did, and what is under water does not count for that. Of what the method's own limits take for water, two thirds to four fifths are marked now, as long as less than half of the site is flooded. Of the water on photographs it is less: 61, 43, 22 and 18 % in four other floods. That is said now, and a message is sent when a site is darker than ever before |
| After that update a site in Bakhmut was "being watched" as before. But the version before had kept nothing that a new image could be averaged with, so for the first weeks shelling would not have been seen any better | The images of the last 100 days are read once more, as company for the next one |
| The first alert after it said that "change has grown to 1,084 hectares", in a town that has been ruins for more than three years. On the chart the damage fell from 1,100 hectares to 20 and rose again. For another event one photograph was both the one from before and the one from after | Such an alert says that the new version of the method may be the reason. Results that cannot be compared are pale on the chart, and one version alone says when something happened |
| One damaged radar file among 3,100 gave Gaza City an echo weaker than radar can measure. In an average that would have been a city destroyed overnight | What is weaker than radar can measure is no data |

## What two more reviews of that code found

The code that the live check had led to was read again, once for the calculation and once for what the
worker does. What they found was proven with a script first, and what concerns the methods was measured on
more real images: six coasts, two forests of 15 by 15 km, and all photographs of six places from up to five
years.

| What was wrong | Now |
|---|---|
| Open water passed for the weather. The wind moves its echo by several decibels. So by the sea a flood on a calm day could go unseen, a wood could seem to be felled in a storm, and a harbour did look busy | Open water is told by its echo, and the land says what the weather did |
| What had just been felled was part of the forest that the rest is held against, and hid itself. Where the forest around a small site went too, nothing on the site was ever reported | A second look leaves it out, and what was felled around the site is remembered. On sites of 1 km², 46 of 100 clearings of half a hectare to two are reported on the first image instead of 37, for one more place in two years on 10 km² that is reported for nothing. If all of a forest goes at once, radar cannot tell that from a drought, and the site says so |
| On a large forest site a shower over one part of it looked like felling there: 41 places on one day | The weather is asked for in every kilometre. On the two large squares, which had no part in this, it reports 130 places for nothing in three and a half years instead of 253 |
| A clearing had "happened between" two radar images, the first of which did not show it. But photographs had shown bare ground before that: for 80 of 118 clearings in burnt forest, and for 33 of 247 others | The date starts at the last clear photograph on which the trees still stand. That was right for 99 of 100 |
| A new white roof over more than two thirds of a small site was a cloud, on every image, and the site was never judged again | Images from fair days may show that it is none, however little they showed. South-east of Berlin a new factory hall is seen from the second clear image on |
| If another radar orbit was chosen while a method was learning, every image after that was a change. After an update, images from two orbits could be compared with each other | What was learned from the other orbit is thrown away, and old images keep their old result |
| An event on ground that its method had stopped judging stayed open for ever | It ends, and says why |
| A look back at past images could send "now high severity" for a change that was no stronger than before: there were only more images to compare it with | That is no news, and is not sent |
| Jobs that were waiting went on with a site after it had been paused or deleted | They leave it alone |
| Photographs that the archive lists days late were never found | They are asked for again |
| An outage longer than Snitch makes up for looked like quiet weeks, and one while images were read again left battle damage without them | The site says from when to when nobody watched. The images are asked for again |
| A verdict given while past images were scored again was lost if the worker was restarted before the end | It is kept |
| The new images of a site waited until its own look back was through, which can take hours | They come in between |
| What is normal on a very large site could not be stored, and the first page took four seconds with many events | It can, and it takes a third of a second |

## Who gets in

| What was wrong | Now |
|---|---|
| On an installation without a password, any website open in the same browser could use the API | The page that asks has to be Snitch's own |
| Passwords could be guessed without limit through the request header | The same growing pause everywhere, and one for all addresses together |
| The Settings page wrote the password and webhook addresses into `config.yaml`, which is under version control | They go into `data/settings.yaml`, readable for Snitch only |
| The sign-in cookie depended on the password alone, so whoever got hold of one could try passwords on it at home | A secret of the installation is part of it |
| Behind a proxy on the same computer everybody was let in without the password, unless a second setting said otherwise | Once there is a password, everybody needs it |
| Started with `--root-path`, the server asked nobody for a password | It asks, whatever stands in front of the paths. A test tries every one of them |
| Another website could show Snitch invisibly and collect the clicks | Browsers refuse to show it inside another page |

## The page

It showed database rows: runs, diagnostics, incidents. It now answers what somebody wants to know when
opening it. What changed, is it real, and is anything being missed?

- One entry per change on the ground, however many images show it, worst first, with before and after
  on top of each other. The verdict is one click, for several at once too, and can be undone.
- What radar found is shown on photographs as well. Hardly anybody can judge a radar picture.
- Each image can be laid on the map, clouds and all, so "could not see" can be checked by eye.
- The threshold of a site can be tried on all images so far, to see what it would have reported.
- When nobody answers any more the page says so, instead of showing the last good news.
- Two open windows do not undo each other's settings, a second click by accident does no harm, and what
  was typed is still there after signing in again.
- Plain words throughout, in messages too. Phones, keyboard, dark mode, screen readers.

## How this was checked

- More than 1,000 tests, without network, which give the same answer on every day of the year. The rules
  that matter were broken on purpose, one by one, to see a test fail.
- The version without accounts was reviewed twice more, once for the settings and messages and once for
  the calculation and what the worker does. Each of the 24 findings was reproduced before it was fixed,
  and has a test.
- Months of monitoring were replayed on the real images above, and one installation with Docker was run
  from an empty folder to a delivered email.
- Battle damage was replayed on real radar images: two towns that burnt down, five that were shelled, and
  nine towns and cities in which nothing happened. Then on seventeen others that had no part in making it:
  seven destroyed ones, and ten quiet ones drawn at random. It does worse there. BUILD.md §8 has what it
  found, and what it marked for nothing.
- Forest disturbance by radar was tried on 19 squares of forest in South America, Africa and Asia, and on
  two of 15 by 15 km. The published method was rebuilt from its two papers and followed through the same
  images, step by step, to see what each step of Snitch's own is worth. The dates by which the clearings are
  known were wrong at first: smoke, drought and fires that went through forest without felling it had passed
  for clearings. They were corrected, checked against photographs without knowing what the new dates say, and
  everything was measured again. Then forest in the Congo that had been taken for standing turned out to be
  felled. A second look, with the rule for it written down before, settled how far that goes. It had made Snitch
  look better beside the published method than it is.
- Alerts were sent to a real ntfy server, with pictures and without, and looked at in its web app.
- Three installations that the first version had run itself were taken over: verdicts and notes are
  still there, old problems are closed, and the work it had queued up a dozen times over is done once.
  What it had declared "not sure yet" by itself waits for a person again.
- All screens were used in a browser on that data, from 320 to 1,360 pixels wide.
- The terrain rules were compared on the real elevation of 13 places.
- Whole years of monitoring were simulated at random, with clouds, clearings, dead mail servers and
  power cuts, and every change had to be told in time, once, and as it was.
- Two reviews of the result by fresh eyes found twenty more faults, each with a script that proves it.
  They are fixed, and the scripts, or tests made from them, were run again.

## Open

- **Not tried for want of an account:** Slack, Matrix, and mail servers with TLS. All are tested
  against stand-ins only.
- **Not tried for want of a connection:** the public server ntfy.sh, and the app on a real phone. "Send
  test message" tries both.
- **Radar has one source.** If the Planetary Computer closed, five of the nine methods would have
  nothing to compare, or nothing to check their finds against. They would say so.
- **Forest disturbance by radar** can miss a clearing for weeks, while the felled trees lie there or rain
  has soaked the ground. Where the sky allows it, photographs should watch as well. It has not been tried
  where winters are cold: frozen conifers return several decibels less.
- **Rain over a part of a large site:** only forest disturbance asks for the weather part by part. Floods and
  site activity still take one number for the whole site.
- **Browsers:** the page was used in Chromium only, not in Firefox or Safari, nor with a screen reader.
- **Two methods, one clearing** makes two events.
- **Looking back** with a radar method shows radar pictures only.
- **Narrow valleys:** where most ground is steep, floods are looked for only on the flat part. The site
  says how much is left out.
- **An area across the 180° line** has to be drawn as two sites.
- **An event at a brand-new site** cannot say when it began, only that it is older than the first image.
