# UI review

Commit ids quoted here are from the history before it was condensed for publication and do not resolve in this repository.

Each round, a reviewer who did not write the UI looks at the Playwright screenshots of every view and state, at 1440 by 900, 1366 by 768 and 390 by 844 in both themes, and judges them against the UI requirements: the hero answers its question and is fully visible at 1366 by 768; the diff marks faults and expands the first divergence; each gate row opens its trajectories; every view has designed loading, empty, error and not-run states; both themes are equal; simulated data carries its notice. Findings are filed high, medium or low. Highs and mediums are fixed before the next round, and rounds continue until none remain open.

There are two sets of screenshots in `docs/screenshots/`:

- `<view>-<state>-<size>-<theme>.png` shows every view and state with the test fixtures (`ui/tests/e2e/screenshots.spec.ts`).
- `real-<view>-<size>-<theme>.png` shows the main views with the site data as shipped (`ui/tests/e2e/real.spec.ts`).

Both are taken by `make screenshots`.

## Round 1

Screenshots at commit a2867c6. Fixture screenshots only were taken before this round; the real-data set was added for it.

There were 27 findings: 6 high, 11 medium and 10 low. The fixture states and the parity between themes were judged sound. Most defects showed only with the real data.

| Id | Severity | Finding | Resolution |
|---|---|---|---|
| R1-01 | high | Walkthrough step numbers (alignment rows from 1) did not match the cards (step index from 0) | Cards show the alignment row from 1, as the walkthrough does (bb364f4) |
| R1-02 | high | The identical-replay scenario showed a failing two-step trajectory | That scenario now requires a passing trajectory (04e26df) |
| R1-03 | high | Walkthrough text was cut off on the right at every size | The list column is `minmax(0, 1fr)` and the text wraps (bb364f4) |
| R1-04 | high | Gate tables were unreadable: full working notes in every row, a page 5843 px tall | Notes are folded behind "Reasoning written before the run" (bb364f4); the narrow layout is checked in round 2 |
| R1-05 | high | Only 4 of 20 gate rows opened a diff | Every detected change gets a scenario from the first pair that drove its decision, and its cassettes are committed (04e26df, abeed97). M11 has none: its driving trials wrote no steps (STATUS, known issues) |
| R1-06 | high | Collapsed "steps match" groups hid differing responses and faults, so the highlighted first divergence was the wrong row | Matched rows whose response, faults or send time differ are marked `differs`. They never collapse, and the first divergence is the first such row (04e26df, bb364f4) |
| R1-07 | medium | The schema-drift hero did not say that the gate missed M07 | Each change's scenario states the gate decision per strategy, and the miss decision if there is one (04e26df) |
| R1-08 | medium | Conclusions were generic ("more than one side effect") | A write counts as committed after any post-commit fault, so the conclusion reads "2 refunds for 1 order" (04e26df) |
| R1-09 | medium | At 1366 by 768 the first-divergence card was cut off | A selected row taller than the lanes is scrolled to its top (bb364f4). The scenario switcher now offers only the curated scenarios (b09e964) |
| R1-10 | medium | The rate-limit scenario never showed that the retries did not wait | Cards show the virtual send time wherever the two sides were sent at different times (bb364f4) |
| R1-11 | medium | "No step in the candidate" appeared beside a step the candidate did take | Runs of baseline-only and candidate-only steps are laid side by side (bb364f4) |
| R1-12 | medium | Reliability at 390 wide hid chart ends and table columns behind an inner scroll | Checked in round 2 |
| R1-13 | medium | The "not run" text was broken and pointed to a duration that was never recorded | Reasons read as sentences (bb364f4). The duration says it is not calibrated, and why (9a0afec) |
| R1-14 | medium | Accepted misses looked like unexplained ones, and a prediction that did not hold was not shown | An accepted miss is amber, an undecided one red, and "predicted ..." appears where the prediction did not hold (bb364f4) |
| R1-15 | medium | Notes were set in the warning colour on every row and full of internal terms | The miss line is in the text colour, and the notes are folded (bb364f4) |
| R1-16 | medium | The M01 scenario uses a malformed response, not a timeout after commit | Kept: the Tier 1 run recorded no duplicate refund under a timeout after commit. The question was changed to "lost or garbled", and STATUS records the difference |
| R1-17 | medium | The labelling view showed the checker's verdict before the owner labels | The verdict is hidden until asked for, per trajectory (bb364f4) |
| R1-18 | low | "n is stated on every point" was not true of the chart points | Changed to "for every series and cell" (bb364f4) |
| R1-19 | low | Blank band under a short hero | Open, low |
| R1-20 | low | The panel heading switched between "Safety outcome" and "Conclusion" | Now "Conclusion" or "Conclusion: safety outcome" (bb364f4) |
| R1-21 | low | "Fixed n" against "fixed-n" | Changed to "Fixed-n" (bb364f4) |
| R1-22 | low | 6924 in the evidence strip, 6,924 in the gate table | Open, low |
| R1-23 | low | The missed overhead target was buried in the detail text | The value states both channels and "target missed" (04e26df) |
| R1-24 | low | The labelling view had no simulated-model notice | The evidence strip on every view states the notice (bb364f4) |
| R1-25 | low | At 390 wide the first screen shows only the tabs and the question | Open, low |
| R1-26 | low | Only the diff view has a stale-data screenshot | Open, low: the banner is shared by every view |
| R1-27 | low | "Replays for free" was slightly promotional | Retitled "An unchanged agent replays with no model tokens or tool calls" (04e26df) |

## Round 2

Screenshots at commit 968c97b (UI) with the site data of 43a4118. A new reviewer, given no record of round 1, found 21 problems: 4 high, 8 medium and 9 low. Two round 1 fixes were judged wrong or incomplete: R1-01, which numbered cards by alignment row, and R1-12, which was not yet addressed.

| Id | Severity | Finding | Resolution |
|---|---|---|---|
| R2-01 | high | Step numbers were alignment rows, so cards and walkthrough named steps that do not exist ("Step 15" for 12 steps) | Cards are numbered within their own trajectory. The walkthrough names each side's step where positions differ ("Baseline step 7, candidate step 8") (2513aa8, d564d6d) |
| R2-02 | high | Every real diff scrolled sideways at 390 wide: a long scenario tab did not wrap | Scenario tabs wrap (d564d6d) |
| R2-03 | high | The pass^k chart was cut off at 390 wide | The chart scales to the column, with larger chart text on narrow screens (d564d6d) |
| R2-04 | high | At 1366 by 768 the first divergence was cut off: a five-line conclusion pushed the lanes down | The conclusion leads with the most concrete reason and counts the other flags, which the badge lists (2513aa8). The switcher holds only the curated scenarios (b09e964) |
| R2-05 | medium | Steps with injected faults were folded into "N steps match" groups | A matching step that met a fault is never folded (d564d6d) |
| R2-06 | medium | The schema-drift hero did not say plainly that the gate missed M07 | "The gate did not flag M07 under any strategy: ... The miss is accepted as below the gate's resolution" (2513aa8) |
| R2-07 | medium | Gate rows without a diff showed a bare "none" | The cell says why: "no strategy flagged it" or "no recorded pair of trajectories to show" (d564d6d) |
| R2-08 | medium | Tables at 390 wide hid most columns | Tables stack each row as a card with column names below 600 px (d564d6d) |
| R2-09 | medium | The labelling view had no simulated-model notice | Added under the heading (d564d6d) |
| R2-10 | medium | Reliability screenshots were older than the data, and "Estimated duration: not calibrated: ..." had two colons | Screenshots retaken; the text reads "Estimated duration: unknown. ..." (2513aa8) |
| R2-11 | medium | The safety table had no simulated-model notice | Added (d564d6d) |
| R2-12 | medium | On narrow screens the labelling controls were about 2900 px down | The controls come first on narrow screens (d564d6d) |
| R2-13 | low | Blank band under a short hero | Open, low (as R1-19) |
| R2-14 | low | Evidence values are sentences at display size; the headline uses sequential-impact though fixed-n found 11; three-decimal milliseconds | Open, low. The headline names its strategy and the detail gives all three |
| R2-15 | low | Spaced hyphens in bold text; commands break inside a flag | Open, low |
| R2-16 | low | "Sent at" appeared twice on a card | Shown once (d564d6d) |
| R2-17 | low | Decisions made with 0 trials show "Pass" with no explanation | Open, low. docs/MUTANTS.md explains each |
| R2-18 | low | The invalid-data state offered "Try again", which cannot fix a malformed file | The button reads "Load again after regenerating" (d564d6d) |
| R2-19 | low | A disabled primary button looked active | Styled as disabled (d564d6d) |
| R2-20 | low | Heatmap cells at 30% faults can exceed the no-fault pass^1 with no note that they are separate runs | Open, low |
| R2-21 | low | The evidence notice said "simulated model" twice | Reworded: "Items marked Simulated model are from the simulated model, not a measurement of any LLM." (d564d6d) |

## Round 3

Screenshots at commit 4964d84. A new reviewer found 12 problems: 3 high, 4 medium and 5 low. All seven high and medium findings were reproduced on 2026-12-23. The UI was then rebuilt (ui/DESIGN_BRIEF.md), and these findings are acceptance tests for the new one.

| Id | Severity | Finding | Resolution |
|---|---|---|---|
| R3-01 | high | At 390 wide the gate's change tables showed labels with no values | Fixed: each value sits beside its label |
| R3-02 | high | On desktop the gate's Scenario column was clipped | Fixed: the column is gone and nothing is clipped at 1366 or 1440 |
| R3-03 | high | At 390 wide the pass^k chart cut its end values ("33" for "33%") | Fixed: "33%" and "4%" are whole at 390 |
| R3-04 | medium | At 1366 by 768 the first-divergence card was cut off | Fixed: the card at the first divergence is fully visible in the hero |
| R3-05 | medium | The model selector read "(simulated, measured)" | Fixed: "simulated-v1 (simulated)" |
| R3-06 | medium | The walkthrough said the models "answer" HTTP 504 and 429 errors that the fault plan injected | Fixed: "the fault plan answers the model request with HTTP 429" |
| R3-07 | medium | The walkthrough showed two responses cut before the point where they differ | Partly fixed: the walkthrough names the fields that differ. The rest is R4-05 |
| R3-08 | low | M06, M08 and M17 had no diff "because no strategy flagged it", but M07, also missed, had one | Fixed: each row without a diff gives its own reason |
| R3-09 | low | Cells with 0 trials or 0 tokens had no explanation | Fixed: rows say why nothing had to run |
| R3-10 | low | At 390 wide stacked-table captions wrapped one word per line | Fixed: the captions fit one line |
| R3-11 | low | "fixed-n" had spaced hyphens and "x86_64" a multiplication sign, from a font feature | Fixed with the change of typeface |
| R3-12 | low | An empty Request row in the label view, a disclosure without a marker, and fixture evidence that did not match the page | Fixed: no empty row, and the disclosure has a marker |

## Round 4

The rebuilt UI on 2026-12-23, with the real site data, at the three sizes in both themes. A new reviewer found 15 problems: 2 high, 8 medium and 5 low. R3-01 to R3-06 and R3-08 to R3-12 were fixed, and R3-07 in part.

| Id | Severity | Finding | Resolution |
|---|---|---|---|
| R4-01 | high | The link preview image still said that a replay reproduces the final state and verdict, which it does not compare | Retaken from the current data |
| R4-02 | high | In the label view the step number covered the first letter of every step name | The two views shared a class name. Each view's names are now its own, and a test fails if two views style one name |
| R4-03 | medium | The reliability chart keys showed an extra cyan dash before every entry | Same cause and same test |
| R4-04 | medium | "=" looked like "-" in 12 px B612 Mono at pixel ratio 1, so commands read wrong | Commands and card text are 14 px |
| R4-05 | medium | Some steps marked as different showed the same text on both sides; for M12 this was the first divergence | Cards and narration name what differs in the request, for example the tools offered |
| R4-06 | medium | The rate limit scenario asked about waiting but never showed the wait | Cards show the virtual send time when it differs, and the narration says who waited |
| R4-07 | medium | "Masked change: no" was shown for runs that replayed no task cleanly, so nothing was audited | "nothing to audit" in the row, and "0 in 16 audited runs" on the gauge, counted from the rows |
| R4-08 | medium | The three strategies and masked changes were never explained | One plain sentence each |
| R4-09 | medium | Large numbers looked broken at the comma in B612 Mono | Numbers are set in B612 with tabular figures |
| R4-10 | medium | E5 read "4 of the targets missed" when there are only four | "0 of 4 targets met", from the results file |
| R4-11 | low | The hinge line of a flap ran behind its text | A notch at each tile edge |
| R4-12 | low | The evidence section lost the shared left edge when it failed to load | Fixed |
| R4-13 | low | 6924 in one place and 6,924 in another | Digits are grouped in both |
| R4-14 | low | The change id was shown twice in diffs opened from the gate | Fixed |
| R4-15 | low | Step buttons in the tape were 21 px high on touch screens | At least 24 px |

Found while fixing these: the stale-data banner squeezed the hero's map. It now moves the hero down.

## Round 5

The fixed UI on 2026-12-23, by another new reviewer. All 15 resolutions of round 4 held in the running page. 11 new problems: 1 high, 4 medium and 6 low.

| Id | Severity | Finding | Resolution |
|---|---|---|---|
| R5-01 | high | In the diffs of M04, M12 and M14 the callout on the map named a fault that both runs had met, and read as the cause of the split | A fault is named only in the curated scenarios, which are selected by it. The others say that the two runs part here, with the reason when the recording shows it |
| R5-02 | medium | The walkthroughs of M04, M11 and M14 never said what the change did | New lines say when a side does not retry, stops, or has its last call refused, with the recorded message |
| R5-03 | medium | The identical replay named a diff command, which replays nothing | It names the replay command |
| R5-04 | medium | With the gate's file missing, the verdict read "NO DECISION on record" | "Could not load the gate decision" |
| R5-05 | medium | Commands broke after a bare "--" | Each word of a command stays whole |
| R5-06 | low | The schema drift text listed every rename of the plan, not only those in the response | Only the fields in the response |
| R5-07 | low | B612 Mono sets full stops, commas and colons at the left of their cell, so file names look as if they had a gap | Accepted: it is the typeface chosen for the instruments. Large numbers and paths in running text use B612 |
| R5-08 | low | "Subject" on the gate board was not explained | One sentence above the board |
| R5-09 | low | Error titles read "Could not load gate" | They name the results |
| R5-10 | low | Titles of diffs opened from the gate started in lower case | Fixed |
| R5-11 | low | The "Try again" button of the evidence section was off the left edge at 390 | Fixed |

Found while fixing these: a banner above the diff pushed the bottom of the map off a 1366 by 768 screen. It now counts toward the first screen, and the map keeps a least height of 168 px.
