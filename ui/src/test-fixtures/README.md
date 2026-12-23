# Test fixtures

These JSON files are test fixtures, not results. They are made up to exercise
the UI and conform to the types in `src/generated/results.ts`.

- Vitest tests import them directly.
- The Playwright screenshot spec serves them through route interception.
- `npm run dev` serves them for `data/` requests that `public/data/` does not
  have (a dev-server-only plugin in `vite.config.ts`).

They are never copied to `public/data/` and never shipped in a build. Real data
comes from `site/data/`, written by `make report` and copied by
`scripts/sync_site_data.py`.

| File | What it covers |
|---|---|
| `meta.json` | site metadata |
| `evidence.json` | four evidence items, one not run |
| `scenarios/index.json` | two scenarios |
| `scenarios/duplicate-refund.json` | a `timeout_after_commit` fault and a duplicate refund (mutant M01) |
| `scenarios/clean-replay.json` | a null change that replays identically |
| `reliability.json` | measured simulated series, a not-run series, a smoke run, a heatmap |
| `gate.json` | mutants and null changes under three strategies |
| `labels.json` | three trajectories to label, no labels |
| `open-items.json` | the experiment checklist: complete, partly run and not run, one experiment in two parts |
