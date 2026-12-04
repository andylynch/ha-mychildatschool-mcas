# MyChildAtSchool (MCAS) for Home Assistant

[![hacs](https://img.shields.io/badge/HACS-custom-41BDF5.svg)](https://hacs.xyz)
[![lint](https://github.com/robbrad/ha-mychildatschool-mcas/actions/workflows/lint.yml/badge.svg)](https://github.com/robbrad/ha-mychildatschool-mcas/actions/workflows/lint.yml)
[![tests](https://github.com/robbrad/ha-mychildatschool-mcas/actions/workflows/tests.yml/badge.svg)](https://github.com/robbrad/ha-mychildatschool-mcas/actions/workflows/tests.yml)

Home Assistant integration for the [MyChildAtSchool](https://www.mychildatschool.com)
parent portal (Bromcom MCAS), exposing your child's attendance, behaviour,
detentions and dinner balance as sensors, plus the school's academic calendar
as a calendar entity.

## Sensors

| Sensor | Description |
| --- | --- |
| `Attendance today` | `Present` / `Not present` / `No data`, with each period's mark as attributes |
| `Attendance this week` | Percentage of recorded school days present in the last 7 days |
| `Attendance this year` | Percentage attendance for the academic year to date, with the present/absent/late mark totals as attributes |
| `Behaviour events` | Count of behaviour events in the last 7 days, with the events (including the behaviour level, e.g. "Lesson Mark 1: Above Expected Attitude and Behaviour") as attributes |
| `Behaviour points` | Behaviour points for the academic year, with positive/negative splits, all-time totals, a per-subject breakdown, the most recent events and this week's events (`week_events`, each with its subject and point sign) |
| `Detentions` | Outstanding detentions |
| `Dinner balance` | Dinner money credit balance (GBP) |
| `School day` | Whether today is a `School day`, `Weekend`, `Holiday` or `Staff day`, per the school's own calendar, plus the next school day |
| `Lessons today` | Number of timetabled lessons today, with subject, class and teacher as attributes |
| `Lessons next school day` | Number of timetabled lessons on the next school day (skipping weekends and holidays), with the date, subject, class and teacher as attributes |
| `Next lesson` | Subject of the next timetabled lesson, with day, period, class and teacher |
| `Reports` | School reports available to view |
| `Clubs and trips` | Clubs and trips the pupil is enrolled on |

## Calendar

`School calendar` is a calendar entity (not a sensor) listing the school's
`Holiday` and `Staff day` runs for the current academic year, so half-terms and
INSET days show up directly on HA's calendar dashboard card and in automations.
School days and weekends are left out on purpose - a year of those would be
~190 one-day events, which is noise rather than information.

## Installation

Add this repository as a custom repository in HACS, install, restart Home
Assistant, then add **MyChildAtSchool (MCAS)** from
*Settings → Devices & Services* and sign in with your parent portal account.

Polling defaults to every 4 hours - attendance and behaviour points don't
change more often than that. Change it any time from *Settings → Devices &
Services → MyChildAtSchool → Configure*, without editing anything or
re-adding the integration.

## How it works

MCAS is an ASP.NET WebForms site, but its pages talk to a real `api/v1` REST
backend through a single generic proxy web service. This integration logs in with
the normal parent credentials and then calls that backend directly, which is far
more robust than scraping the rendered pages.

Attendance is served one day at a time, so past school days are cached for the
life of the config entry and only today and yesterday are re-fetched. That keeps
the load on the school's portal to a few requests per poll. Behaviour events are
only available as an HTML fragment and are parsed with BeautifulSoup.

## Notes

- One MCAS login covers one pupil; the pupil's student ID is used as the unique ID.
- **Sensors are only created for modules your school has enabled.** Schools license
  MCAS modules individually, and the integration reads that configuration at setup.
  A sensor that could only ever read zero is worse than no sensor, because it looks
  authoritative - a school running catering through a different provider would
  otherwise show a permanent £0.00 dinner balance.
- `Attendance today` reads `No data` at weekends, during holidays and before
  morning registration. That is normal, not a failure - pair it with `School day`.
- `Attendance today` reads `Present` as soon as the periods taken so far are all
  present - it does not wait for the PM register to be marked before showing
  the AM result. A `pending` attribute flags that a period is still awaiting its
  mark, distinct from the pupil actually being marked absent.
- The timetable page only ever renders one week at a time, so `Lessons next
  school day` follows the same week-selector postback the portal's own "Next >"
  button uses to also fetch whichever week comes after it - including over a
  half term, since the selector's own list already skips weeks with nothing in
  them. Without this, the next school day's lessons would read empty every
  Friday evening, exactly when they matter most. The postback is sent to the
  page's actual URL rather than a rebuilt one, because `MCSTimetable.aspx`
  redirects to an extensionless URL and a redirected POST gets replayed as a
  GET - silently dropping the postback and returning the current week again.

## Disclaimer

Not affiliated with or endorsed by Bromcom. Uses the same endpoints as the parent
portal, with your own credentials.
