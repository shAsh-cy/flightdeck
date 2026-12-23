# Design brief: glass cockpit

The interface borrows its look from flight instruments because the product maps onto them. The technical term always comes first; the aviation picture is the frame around it.

| Flightdeck | Aviation picture |
|---|---|
| cassette | flight data recorder |
| replay | flight replay |
| fault injection | failure drill from the instructor station |
| trajectory, step | flight track, waypoint |
| divergence | deviation from the filed route |
| gate decision | go or no-go: CLEARED, HOLD, REGRESSION |
| pass^k | landing every one of k flights |

## References

Read on 2026-12-23. No logo, livery, brand or product screen is copied.

| Reference | What it contributes | What we do with it |
|---|---|---|
| Garmin glass-cockpit manuals ([G3X Touch](https://manualshive.com/en/manual/garmin/g3x-touch/3670633?page=57), [G1000 overview](https://corpora.tika.apache.org/base/docs/govdocs1/846/846647.pdf)) | Green bands for normal, amber for caution, red for warning, a red X over an instrument with invalid data, magenta for the GPS course needle, a cyan cursor on the field being tuned | The colour semantics below, and a crossed-out instrument for the error state |
| Airbus flight deck philosophy ([Airbus slides for ICAO](https://www2023.icao.int/ESAF/Documents/meetings/2017/AFI%20FOSAS%202017/Day%201%20Docs/Day_1_2_Airbuspihlo.pdf), [ECAM](https://en.wikipedia.org/wiki/Electronic_centralised_aircraft_monitor)) | The dark cockpit: a light that is off means normal, colour is kept for what needs attention | Passing rows are quiet. Amber and red appear only on faults, misses and regressions |
| Split-flap boards ([Split-Flap](https://www.github.com/baspete/Split-Flap), [Click to Release](https://www.clicktorelease.com/blog/split-flap-display.html)) | Characters on hinged halves, a left to right cascade, settling into fixed columns | The gate board. Flaps settle once, the final text is in the page from the start for readers and search |
| Flight playback ([Flightradar24](https://www.flightradar24.com/blog/inside-flightradar24/updated-individual-playback-in-the-flightradar24-app/)) | A slider that visits any point of a flight, with the readings of that moment beside it, and a trail that carries data | The hero: one scrubber drives the map, the narration and the tape |
| B612 ([Fontsource](https://fontsource.org/fonts/b612/about), [background](https://gigazine.net/gsc_news/en/20190121-b612-font-family)) | A typeface commissioned by Airbus for reading on cockpit displays, under an open licence | The only typeface, with its mono companion for data |

Two searches found nothing useful: award-listed instrument sites, and the design of mission-control displays. No source confirmed that the active route is magenta on a G1000; we use magenta for the active selection because the GPS course needle is.

## What this does better than its references

- A map of a flight shows where it went. This one shows two flights on one route, where they part, and what caused it.
- A board says what departs. This one says what was caught, what was missed, and links each miss to its written reason.
- Every reading names the command that reproduces it.

## Rules

- **Colour.** Cyan: baseline and information. Magenta: candidate and active selection. Green: pass. Amber: a fault Flightdeck injected. Red: regression. White: text. A colour never stands alone: it comes with a word or a shape.
- **Themes.** Night by default. Day is a pale sky with the same meanings at AA contrast.
- **Type.** B612 for text, B612 Mono for ids, commands and numbers that line up. Small capitals plates use `--tracking-plate`.
- **Layout.** One primary element per view, then its numbers, then detail. One left edge. A 4 px grid.
- **Instruments.** A bezel is a thin line and a corner radius, not a drawing of plastic. No gloss, screws, or fake reflections.
- **Motion.** Only `transform` and `opacity`, only with the tokens in `design/`. Motion explains order (what came first) or arrival (what settled). Reduced motion shows the final state.
- **Honesty.** Simulated data carries its plate on every view. An injected fault is always named as Flightdeck's. Nothing is animated to look like live data.

## Acceptance tests carried over from review round 3

Tables read at 390 wide with each value beside its label. No clipped column on desktop. No cut chart label at any size. The first divergence card is fully visible at 1366 by 768. Simulated data is never called measured. Injected faults are never attributed to a model or a tool. Excerpts show the span that differs.
