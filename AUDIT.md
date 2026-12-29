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
| An image that could not be read on three nights was given up, also when the whole archive was down, or the Earth Engine budget of the month used up | It is tried for as long as the checks reach back to it, which is 30 days |
| An alert that could not be delivered was dropped after 14 hours | It is never given up, and each channel catches up by itself |
| At a site with an old clearing still in sight, a new one was not confirmed if a cloud had covered it on the image before. Small changes are only told when they are confirmed | Each piece of ground is looked for on its own, for as long as clouds were in the way |
| Two unrelated specks could confirm each other, and one cloudy image reset the count | An event is a place. It is confirmed when the same ground shows it again on the next clear image |
| Images that were published late, or needed by a second method, were skipped. A site with too few clear images sent the queue in circles | Every check looks 30 days back, per method, and says what is missing |
| A pipeline of 200 km, or two parks far apart, was accepted as a site for its small area. Images are read for the whole rectangle around it, so every single one failed, on a page that said "Being watched" | What could never be read is refused when the site is made, with the reason |
| Direct access to Copernicus could never work: it asked an undocumented address for keys that have to be made by hand | It takes those keys, keeps to four connections, and "Check" opens a real image |
| A frozen January opened a "flood" of 2,000 hectares, behind which the real one in March was no news | Weather that changes the whole site is taken out first |
| A site that saw nothing but cloud, a dead worker, a full disk: the site still read "active" | Each site says whether it is being watched, and why not. Trouble that lasts an hour is a message, and so is, once a week, that all is well |
| One click on "Dismiss" hid that a site was not being watched, and a site without any method left passed for a watched one | What could hide a change stays until it is over, and at least one method stays on |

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

## Who gets in

| What was wrong | Now |
|---|---|
| On an installation without a password, any website open in the same browser could use the API | The page that asks has to be Snitch's own |
| Passwords could be guessed without limit through the request header | The same growing pause everywhere, and one for all addresses together |
| The Settings page wrote the password and webhook addresses into `config.yaml`, which is under version control | They go into `data/settings.yaml`, readable for Snitch only |
| The sign-in cookie depended on the password alone, so whoever got hold of one could try passwords on it at home | A secret of the installation is part of it |

## The page

It showed database rows: runs, diagnostics, incidents. It now answers what somebody wants to know when
opening it. What changed, is it real, and is anything being missed?

- One entry per change on the ground, however many images show it, worst first, with before and after
  on top of each other. The verdict is one click, for several at once too, and can be undone.
- What radar found is shown on photographs as well. Hardly anybody can judge a radar picture.
- Each image can be laid on the map, clouds and all, so "could not see" can be checked by eye.
- The threshold of a site can be tried on all images so far, to see what it would have reported.
- When nobody answers any more the page says so, instead of showing the last good news.
- Plain words throughout, in messages too. Phones, keyboard, dark mode, screen readers.

## How this was checked

- About 500 tests, without network, which give the same answer on every day of the year. The rules
  that matter were broken on purpose, one by one, to see a test fail.
- Months of monitoring were replayed on the real images above, and one installation with Docker was run
  from an empty folder to a delivered email.
- Two installations that the first version had run itself were taken over: verdicts and notes are still
  there, old problems are closed, and the work it had queued up a dozen times over is done once.
- All screens were used in a browser on that data, from 320 to 1,360 pixels wide.
- The terrain rules were compared on the real elevation of 13 places.

## Open

- **Not tried for want of an account:** Copernicus with S3 keys, Google Earth Engine (battle damage),
  Slack, Matrix, and mail servers with TLS. All are tested against stand-ins only.
- **Forest disturbance by radar** was tested on synthetic images only, not on a real clearing.
- **Two methods, one clearing** makes two events.
- **Looking back** with a radar method shows radar pictures only.
- **Narrow valleys:** where most ground is steep, floods are looked for only on the flat part. The site
  says how much is left out.
- **An area across the 180° line** has to be drawn as two sites.
- **An event at a brand-new site** cannot say when it began, only that it is older than the first image.
