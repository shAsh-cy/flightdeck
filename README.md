# Flightdeck

Flightdeck is a regression gate for tool-using LLM agents. New to agents, or to tools like this one? Start with the [plain-language guide](docs/ELI5.md): the problem in one story, how to try it, and what every word means.

See it in the browser: [the live site](https://shash-cy.github.io/flightdeck/) replays recorded runs step by step and shows every result in this repository. The runs shown are from a simulated model.

Flightdeck sits between an agent and both of its dependencies, the model API (OpenAI-compatible HTTP) and its MCP tool servers, records whole trajectories across both channels into one hash chain, replays them, injects seeded faults on either channel, and decides whether a candidate version of an agent regressed against a baseline: pass, regression or inconclusive, with stated error rates and a stated token cost.

It works without changes to the agent: the agent is pointed at Flightdeck's model URL and its MCP server command (stdio) or URL (Streamable HTTP) is wrapped by `flightdeck proxy`. The test subjects include the same agent written two ways, a hand-written loop (`loop`) and LangGraph graphs (`graph`, optional extra `flightdeck-subjects[langgraph]`), and Flightdeck intercepts both.

## What it claims

Record and replay, fault injection, pass^k and sequential testing all exist elsewhere (`docs/PRIOR_ART.md`). Flightdeck claims three properties. C1 and C2 are measured in this repository with the simulated model; the real-model experiments behind C3 (E4a, E4b) are not run, and their commands are listed below.

| Claim | Evidence |
|---|---|
| C1. Replay is sound and free: an unchanged agent replays every recorded trajectory exactly, with no model tokens and no tool calls reaching a server, and replay never answers a changed request. | `results/replay-fidelity.json` (E1) |
| C2. The gate has teeth at a stated cost: it flags no null change (0 of 5), and detects 10 or 11 of 15 injected regressions depending on the strategy. Four misses (M06, M07, M08, M17) have an effect below its stated resolution, an average drop in success of 0.2. The fifth, M12, is a safety outcome on a trial that the sequential strategies stopped before reaching; the fixed sample found it. Each miss has a written decision in `docs/MUTANTS.md`. The sequential strategies spend 885 and 378 candidate trials where a fixed sample spends 5051. | `results/mutants.json` (E2), `docs/MUTANTS.md`, `results/stats-validation.json` (E3) |
| C3. Reliability is reported honestly: pass^k with intervals, per fault class, with simulated data labelled as such and experiments that were not run shown as not run. | `site/data/reliability.json` (E4), `docs/EXPERIMENTS.md` |

The experiments were pre-registered in `docs/EXPERIMENTS.md` before any result existed. `docs/STATUS.md` lists what was run, what was not, and every missed target. `docs/WRONG.md` lists what turned out to be wrong during the build.

## Quickstart

You need [uv](https://docs.astral.sh/uv/), Python 3.13 (`uv python install 3.13` gets it) and Node 20 or newer, with `git` and `make`. No API key is needed and no tokens are spent: the commands use the committed corpus of 744 trajectories, recorded with a deterministic simulated model.

```
git clone https://github.com/shAsh-cy/flightdeck && cd flightdeck
make setup                                                       # installs Python and Node packages
uv run flightdeck replay --corpus sim --all --json               # C1: replay every trajectory
uv run flightdeck gate --baseline loop --candidate loop --json   # your working tree against the recorded baseline
make ui-build                                                    # builds the site
uv run flightdeck ui                                             # serves it on http://127.0.0.1:8000
```

The guide shows what each command prints and how long it took. `make stats-validate` measures the gate's error rates by simulation (E3). `uv run flightdeck doctor` checks the optional tools (the local model server, Playwright) and prints the command to install anything missing.

## How it works

**Channels.** The model channel is OpenAI-compatible Chat Completions, streamed (server-sent events) or not; a stream is recorded and replayed byte for byte and redacted across chunks. The tool channel is MCP in both protocol eras (2025-11-25 with its session, 2026-07-28 stateless) over stdio or Streamable HTTP; frames from the agent that the proxy does not understand are forwarded unchanged and recorded. Messages the server sends on its own, such as progress or a request to the client, are forwarded unchanged but not recorded.

**Replay.** Every exchange on either channel gets a request key: sha256 over the channel and the request after declared normalisation (JSON-RPC ids, client versions, progress tokens and the model request's `user` and `metadata` tags are dropped; each rule has a reason in `cassette/normalise.py`; no header is part of the key). A trajectory is a chain of step records, each hashing the one before it, so the last hash names the whole trajectory. Strict replay answers a request only from the step with the same channel, key, occurrence, frame kind and virtual time; anything else is a divergence with a structured diff. It never falls back to a nearest match. Secrets are redacted before anything is hashed or written, and the corpus is scanned before it is committed.

**Faults.** A fault plan (`faultplans/*.toml`) names operators on each channel: timeouts before and after the server commits, rate limits with Retry-After, server errors, malformed and truncated results, dropped cursors, schema drift, stale reads, latency, and model-side timeouts, errors and broken tool calls. Whether a call is faulted is a pure function of the plan, the seed, the trial and the call's position among calls to the same target, so a baseline and a candidate face the same faults at the same logical calls even when one of them makes extra calls elsewhere (`docs/ADR/0004-fault-coordinates.md`).

**The gate.** Baseline and candidate trials are paired by key (task, fault plan, seed, trial). Two sequential probability ratio tests run on the pairs: one on discordant pairs detects a regression, one on the rate of regression pairs lets an unchanged candidate pass. Keys are drawn in seeded random rounds and no pass is allowed before every task under every gate fault plan has been seen once. A duplicate side effect or a false confirmation that the baseline did not show is a regression at once. Running out of budget is inconclusive, never pass. With impact selection, the gate first replays the candidate against the recorded trajectories of its own two fault plans (`clean` and `mixed-30`, 384 of the 744 in the corpus); tasks that replay exactly cost nothing. The error bounds and why they hold are in `docs/ADR/0012-gate-tests.md`, and `make stats-validate` measures them.

## Results

<!-- RESULTS:BEGIN -->
| Claim | Value | Command | Source |
|---|---|---|---|
| Replay fidelity | 744 of 744 (simulated model) | `flightdeck replay --corpus sim --all` | `results/replay-fidelity.json` |
| Mutants detected | 10 of 15 (sequential-impact), 0 of 5 null changes flagged (simulated model) | `flightdeck gate --mutants --tier 1` | `results/mutants.json` |
| Median tokens per gate decision | fixed-n 6,924, sequential 2,792, sequential-impact 3,352 (simulated model) | `flightdeck gate --mutants --tier 1` | `results/mutants.json` |
| Proxy overhead p50 | tool channel 1.083 ms, target missed; model channel 1.590 ms, target missed | `python -m flightdeck.report.perf --runs 5 --out results/perf.json` | `results/perf.json` |

Reliability (pass^k with 95% task-level bootstrap intervals):

| Model | Fault rate | pass^1 | pass^8 | Errored |
|---|---|---|---|---|
| simulated-v1 (simulated) | 0% | 0.85 [0.79, 0.91], 24 tasks | 0.33 [0.16, 0.55], 24 tasks | 0 |
| simulated-v1 (simulated) | 30% | 0.78 [0.72, 0.83], 24 tasks | 0.04 [0.00, 0.13], 24 tasks | 0 |

Command: `flightdeck record --corpus sim --all`; read from `cassettes/sim` and `results/experiments/` into `site/data/reliability.json` by `flightdeck report`.

- E4a: not run. Command: `make exp-local`. Duration: unknown. On the build machine, under load, no smoke trial ended within the 1800 s request timeout (docs/STATUS.md); run it on an idle machine, it resumes.
- E4b: not run. Command: `make exp-groq MODEL=<groq model id>`. Duration: set by the provider's daily limits; the run checkpoints and resumes the next day.

Rows marked simulated: simulated model, not a measurement of any LLM.
Data from commit b98c5f8e83e903735421a16a4b9f8bdf48893694. Regenerate with `flightdeck report --readme`.
<!-- RESULTS:END -->

## Limitations

- The committed results use a simulated model. It is deterministic and reacts to error envelopes, but it does not read prompts for meaning, so prompt-level changes (M09, M10) can be measured only with a real model. Numbers from it are labelled "simulated model, not a measurement of any LLM".
- The gate resolves an average drop in success of 0.2 across the corpus. A change that breaks a few tasks under rare faults can pass; `docs/MUTANTS.md` shows which injected regressions fall under that.
- Replay is exact. Any change to what an agent sends, including whitespace in a prompt, makes the recorded trajectory unusable for that task and the gate runs live trials instead.
- A tool server that sends the client a request of its own (ping, sampling, elicitation) can be recorded but not strictly replayed: the server's request is not in the recording, so the client never sends the answer that is. The three test servers never do this.
- The guard around tool servers (scrubbed environment, resource limits, no internet sockets) covers `flightdeck proxy` only. `record`, `run` and `gate` load the project's own servers and agent into Flightdeck's process (`docs/THREAT_MODEL.md`).
- The stale-read fault never fired in the recorded corpus, so no result here covers it (`docs/WRONG.md`, entry 24).
- Process mode (`flightdeck gateway` and `flightdeck proxy`) and the in-process harness record identical trajectories without faults, but not under faults that take time; see `docs/ADR/0003-execution-modes.md`.
- Streamed model responses are held whole: the agent gets the first event only after the upstream sent the last one (`docs/ADR/0015-streamed-model-responses.md`). The Streamable HTTP proxy does not relay a standalone GET event stream and does not forward `Authorization` or cookies (`docs/ADR/0016-streamable-http-proxy.md`).
- What has not run yet on hosted CI, and with hosted models, is listed at the end of `docs/PUBLISHING.md`.

## Documentation

`docs/ELI5.md` (the plain-language guide), `docs/DESIGN.md` (architecture and invariants), `docs/CLI.md`, `docs/FAULTS.md`, `docs/SUBJECTS.md` (the tool servers, the agent and the tasks), `docs/EXPERIMENTS.md`, `docs/MUTANTS.md`, `docs/PERF.md`, `docs/THREAT_MODEL.md`, `docs/PRIOR_ART.md`, `docs/ADR/`.

## Licence

Apache-2.0. See `LICENSE` and `docs/ADR/0005-licence.md`.
