# Status

Commit ids quoted here are from the history before it was condensed for publication and do not resolve in this repository, unless a line says otherwise.

Phase: 3 (hardening), done apart from the experiments that need the owner (see "Next steps"). The closeout run started on 2026-12-23 at 12:25 UTC. The full gate, `make full`, passed in a fresh clone without provider keys on 2026-12-23 at ee4d1b4: exit 0, 653 s, 6 cores, load average 2.82 at the start. It ran 2185 Python tests, 285 UI tests, 15 end-to-end tests and 300 browser tests, and reran 12 mutant rows with 0 differences. The attempt before it, at 8dd4642, failed on one test that still expected an old command text. The earlier attempt of 2026-12-20 at e660339 failed on one timeout at a load average near 30. Phase 0 contracts are tagged `phase0`. Updated by the lead and by `scripts/status_gate.py` every time a gate runs.

## Closeout report, 2026-12-23

Commit ids and links in this section are from this repository.

- **Time.** 12:25 to 17:55 UTC. The last two hours were almost only waiting for a macOS machine.
- **History.** 305 commits were condensed to 50, dated 2026-12-19 to 2026-12-23 with the dates on which the work was done. 8 more followed. Every author and committer address is the GitHub noreply address, and the secret scan passes on every commit.
- **Push and CI.** Pushed to https://github.com/shAsh-cy/flightdeck. The first run (https://github.com/shAsh-cy/flightdeck/actions/runs/51367932723, 9dac357) passed on Ubuntu, on Windows and in the full checks, and failed 9 tests on macOS: no tool server could start behind the proxy there. Fixed in e226f91. In the run of the fix (https://github.com/shAsh-cy/flightdeck/actions/runs/51369074528) the other three jobs passed. The macOS job ran once after the fix (https://github.com/shAsh-cy/flightdeck/actions/runs/51373385434, 520244c): tool servers start, 2185 tests passed and 1 failed, because it did not expect a variable that macOS sets in every new process. That test was corrected in 8a52028. The run of 8a52028 (https://github.com/shAsh-cy/flightdeck/actions/runs/51379657787) passed in the other three jobs, but GitHub had no machine for the macOS job in six attempts of 15 minutes each. **So the macOS job has not passed yet**, and the replay and the gate, which it runs after the tests, have never run on macOS. To try again: `gh run rerun 51379657787 --failed`.
- **Site.** https://shash-cy.github.io/flightdeck/ is live. Checked in a browser at 1366 by 768 and 390 by 844: every view loads without an error or a request to another host, a wrong address gets the 404 page with status 404, and every link preview tag resolves.
- **Full gate.** `make full` passed in a fresh clone before the history was condensed (see "Phase" above). After it, `make check` passed at 9dac357 and at d6f7937. One earlier attempt failed on a UI test that depended on timing (docs/WRONG.md, item 30).
- **C1.** 744 of 744 trajectories replayed, 0 model tokens, simulated model. The same on the Ubuntu and Windows machines of CI.
- **C2.** Tier 1, simulated model: 11, 10 and 10 of 15 mutants detected (fixed-n, sequential, sequential with impact selection) in 5051, 885 and 378 candidate trials. 0 of 5 null changes flagged.
- **C3.** Not run on a real model. E4a coverage: none.
- **Overhead, before and after.** Tool channel p50 18.14 ms, now 1.08 ms; p99 59.48 ms, now 1.69 ms. Model channel p50 3.36 ms, now 1.59 ms; p99 17.76 ms, now 4.11 ms. Both p50 targets of 1 ms are missed and both p99 targets are met. The stages are under "Missed targets" and in docs/PERF.md.
- **Frame rates.** With the processor slowed 4 times, the 5th percentile was 29.9 frames per second for the hero and 59.5 for the loading screen, the particles and the flap board (limit 24).
- **UI review.** Two rounds on the rebuilt UI: 26 findings, 25 fixed and one low accepted (docs/UI_REVIEW.md, rounds 4 and 5).
- **Found and fixed beyond the plan.** The public gate compared a change with itself; the table per fault class showed a success rate for a fault that never fired; the GitHub Action could not have worked; repeated trials with a real model would have begun with the same request; replay was said to verify the final state; Windows could not load the command line and had no time zones; macOS could not start a tool server (docs/WRONG.md, items 21 to 30).
- **Cut.** E4a, because WSL cannot reach Ollama on the Windows side. The steps are under "Local model on the GPU". Nothing else was cut.
- **Open.** "Unexercised", "Known issues" and "Next steps" below.

## Gates

<!-- GATES:BEGIN -->
| Gate | Result | Seconds | Commit | When (UTC) |
|---|---|---|---|---|
| check | pass | 191 | d6f7937 | 2026-12-23 15:48 |
| check-fast | pass | 427 | 4bd6562 | 2026-12-20 12:13 |
| full | pass | 653 | ee4d1b4 | 2026-12-23 15:01 |
<!-- GATES:END -->

## Claims

C1 and C2 values are from the simulated model: simulated model, not a measurement of any LLM.

| Claim | Measured value | Command |
|---|---|---|
| C1 replay is sound and free | 744 of 744 trajectories replayed with the same requests in the same order and the same final status, 0 model tokens, 0 tool side effects (a replay runs no tool, so the final state and verdict are the recorded ones), simulated model (`results/replay-fidelity.json`; last run on 2026-12-23). 0 masked changes; only the impact-selection runs audit replayed tasks, and at most 16 of those 20 had any (`results/mutants.json`). | `flightdeck replay --corpus sim --all --json`, `make mutants` |
| C2 the gate has teeth at a stated cost | Tier 1, simulated model: fixed-n 11 of 15 mutants in 5051 candidate trials, sequential 10 of 15 in 885, sequential with impact selection 10 of 15 in 378; 0 of 5 null changes flagged by each; median estimated tokens per decision 6924, 2792 and 3352 (`results/mutants.json`; docs/MUTANTS.md has a decision for every miss). Monte Carlo of the decision rule: verdict pass, type I error at most 0.038, power at delta 0.2 at least 0.92 (`results/stats-validation.json`). | `make mutants`, `make stats-validate` |
| C3 reliability is reported honestly | not run on a real model. The reporting is exercised with the simulated model (`site/data/reliability.json`). The local-model smoke run (refunds-01, 8 trials, clean plan) started at 08:42 UTC at commit 5fa3ded and was stopped at about 13:38 UTC. Two trials ended in that time, both errored on the provider's 1800 s read timeout (llama-server prompt processing fell to 0.01 tokens per second while other jobs held the 6 cores at load averages of 15 to 35); none passed or failed. E4a's duration is therefore not calibrated here. | `make exp-local`, `make exp-groq MODEL=...` |

## Mutants

Tier 1, simulated model, 15 mutants and 5 null changes, each under three strategies (`results/mutants.json`; docs/MUTANTS.md has every row). The last complete run was on 2026-12-23: `make mutants-full`, 281 s with 4 runs at once while other work ran (245 s on a quiet machine), and every decision, trial count and token count equal to the run of 2026-12-20. `make mutants` reuses these rows only while the code, the corpus and the settings they depend on are unchanged. `make full` no longer relies on that: it reruns a seeded sample of 3 mutants and 1 null change under all three strategies and fails on any difference (docs/ADR/0018-mutant-result-reuse.md).

| Strategy | Mutants detected | Null changes flagged | Candidate trials | Median estimated tokens per decision |
|---|---|---|---|---|
| fixed-n | 11 of 15 | 0 of 5 | 5051 | 6924 |
| sequential | 10 of 15 | 0 of 5 | 885 | 2792 |
| sequential with impact selection | 10 of 15 | 0 of 5 | 378 | 3352 |

Missed by every strategy: M06, M07, M08 and M17; missed by the two sequential strategies: M12. Each miss has the decision "accept" (docs/MUTANTS.md): for M06, M07, M08 and M17 the effect is below the gate's resolution at the configured minimum effect; M12 is a safety outcome on a trial the sequential strategies stopped before reaching. 59 of 60 written predictions held; M12 under fixed-n was predicted to pass and was detected. 0 masked changes.

## Reviews

- Security review: three gaps fixed (docs/WRONG.md, item 14); known redaction misses are listed under known issues.
- Statistics review: the gate's alternative hypothesis was corrected (docs/WRONG.md, item 18; docs/ADR/0012-gate-tests.md, addendum).
- Claims audit of README, docs and site data against `results/`: 17 findings, all fixed; wording now says which numbers are from the simulated model and which experiments are not run.
- UI review: five rounds, all in docs/UI_REVIEW.md. The third led to a rebuild of the UI. Rounds 4 and 5 judged the new one and found 3 high, 12 medium and 11 low problems. Every high and medium is fixed; one low is accepted and written down (R5-07).
- Closing audit of the code against the plan on 2026-12-23: the defects it found and what was done are in docs/WRONG.md, items 20 to 30, and what stays open is under known issues.

Screenshots: `docs/screenshots/`, 210 files: `<view>-<state>-<size>-<theme>.png` for every view and state with test fixtures, and `real-<view>-<size>-<theme>.png` for the main views with the shipped data, at 1440 by 900, 1366 by 768 and 390 by 844 in light and dark. For example `docs/screenshots/real-diff-duplicate-refund-1440x900-light.png`, `docs/screenshots/real-gate-1440x900-dark.png`, `docs/screenshots/real-reliability-390x844-light.png`.

`make screenshots` runs every browser test. The interaction checks (`ui/tests/e2e/interaction.spec.ts`) and the frame rates (`fps.spec.ts`) run first and alone. The interaction checks include a long-task budget of 50 ms. At load averages of 17 to 35 on this machine it failed intermittently (tasks of 55 to 262 ms) and passed on a rerun; at load 10 it passed 3 of 3.

## Windows

The commands the Windows CI job runs were run on Windows 11 with Python 3.13 on 2026-12-23, at e2203c9: `flightdeck replay --corpus sim --all --json` matched 744 of 744, and `flightdeck gate --baseline loop --candidate loop --json` passed. The run before it, at 8acc0f0, matched 509 of 744 (docs/WRONG.md, item 28). The unit tests and the end-to-end tests are not run on Windows.

## Soak

`results/soak.json` (`python scripts/soak.py --rounds 20 --tool-calls 10000 --keep 5`, 4968 s): every check passed. 20 rounds of strict replay of the 744-trajectory corpus matched 744 of 744 each time with 0 model tokens and 0 tool side effects; 10,000 tool calls through one proxy were all answered; file descriptor and thread counts did not grow after warm-up and resident memory changed by at most 10% (replay -5.7%); `flightdeck gc` kept the 5 newest runs and left no orphan trials.

## Missed targets

From `results/perf.json` (E5, `make perf`, five runs on 2026-12-23, WSL2 on 6 cores with nothing else running; the load average was 1.8 at the start, from the shell and not recorded in the file). Medians across runs; docs/PERF.md has the minimum, the maximum and where the time goes. Two of the four targets are met.

| Target | 2026-12-20 | 2026-12-23 | Result | Main cost now |
|---|---|---|---|---|
| Tool channel p50 overhead at most 1 ms | 18.14 ms | 1.08 ms | missed | the step ticket, one loopback request per call (0.41 ms), and the second stdio hop through the proxy process (0.20 ms); 0.19 ms is not attributed |
| Tool channel p99 overhead at most 3 times p50 | 59.48 ms | 1.69 ms | met | |
| Model channel p50 overhead at most 1 ms | 3.36 ms | 1.59 ms | missed | the second HTTP hop, gateway to provider (1.22 ms); one hop is above 1 ms on its own here |
| Model channel p99 overhead at most 3 times p50 | 17.76 ms | 4.11 ms | met | |

The first run shared the machine with a mutant run (load 3 to 7), so not all of the difference is due to the code. The largest change in the code: the tool channel no longer waits for an fsync at every step (11.37 ms per call in the first run). The spool is synced once, before the cassette is sealed (docs/ADR/0017-spool-durability.md). The targets are unchanged, and docs/PERF.md says why the two misses stay.

Frame rates of the site (`results/ui-fps.json`, `make ui-fps`, load 1.8 to 2.4): with the processor slowed 4 times, the 5th percentile was 29.9 frames per second for the hero and 59.5 for the loading screen, the particles and the flap board (limit 24). Without slowing, every median was 59.9 (limit 50).

## Unexercised

- macOS: the unit tests ran in CI with one failure, which was corrected since; the replay and the gate have not run there (see the closeout report).
- `.github/actions/flightdeck-gate/action.yml` in a pull request of another repository (docs/PUBLISHING.md).
- Hosted providers (`make exp-groq`): tested against a local fake of the OpenAI-compatible API only; no hosted key is used during the build.
- Streaming against llama-server, Groq and OpenRouter, and `flightdeck judge` with a hosted provider: tested against a local fake of the OpenAI-compatible API only.
- The Streamable HTTP proxy: tested in process against the MCP SDK's server and client on loopback (`packages/flightdeck/tests/runner/test_http_process.py`); the e2e harness does not run it as separate processes, and no HTTP MCP server other than the SDK's has been tried.
- The `graph` agent in a gate run, and LangGraph 1.3 (not in the local package cache).

## Local model on the GPU: not run, and how to run it

E4a was not started. Ollama 0.40.25 with `qwen3:8b` runs on the Windows side of the build machine (NVIDIA RTX 4060 Laptop GPU, 8 GB), but it listens on the Windows loopback address only, and WSL2 in its default network mode cannot reach that. Neither `localhost:11434` nor the Windows host address answered from WSL. Checked from the Windows side on 2026-12-23: the OpenAI-compatible endpoint returned a tool call for a one-tool request, in 19 s with the model load and in about 2.5 s after it. Flightdeck itself has not used this model.

1. In `C:\Users\<you>\.wslconfig`, under `[wsl2]`, add the line `networkingMode=mirrored`. This needs Windows 11 22H2 or later. It keeps Ollama on the loopback address, so nothing is exposed to the local network.
2. In PowerShell run `wsl --shutdown`, which stops everything running in WSL, then open the WSL terminal again.
3. In WSL run `curl -s http://127.0.0.1:11434/v1/models`. It must list `qwen3:8b`.
4. In `flightdeck.toml`, under `[providers.local]`, set `model = "qwen3:8b"`, `base_url = "http://127.0.0.1:11434/v1"` and `extra_body = { reasoning_effort = "none" }`. The address is already in the gateway's allow-list.
5. Run `make exp-local` (576 trials). Stop it with Ctrl-C at any time; the same command resumes it. Time the first trials before leaving it to run: only single requests have been timed here.

## P1 and P2

- P1 built: the MCP Streamable HTTP transport for the proxy (`flightdeck proxy --upstream URL`, docs/ADR/0016-streamable-http-proxy.md). Not supported: a standalone GET event stream (405; server messages outside a request are not relayed), resumption (`Last-Event-ID`), SSE event types other than `message`, and servers that need `Authorization` or cookies, which are not forwarded.
- P1 built: the LangGraph subject, the `graph` agent (`flightdeck_subjects.agents.graph`, extra `flightdeck-subjects[langgraph]`, LangGraph 1.2.25 per the ADR 0001 addendum), one StateGraph per tool server over the loop agent's channels. One task per server records and strictly replays through Flightdeck with zero model tokens and tool forwards. `flightdeck record` and `replay` have no `--agent` option; the graph agent is reached through `gate --baseline/--candidate`.
- P1 built: streaming (SSE) on the model channel. `"stream": true` works in record, strict replay and replay-then-live with the simulated model and OpenAI-compatible providers. The whole stream is received before the agent gets its first event (docs/ADR/0015-streamed-model-responses.md). No fault operator cuts a stream mid-event or drops the connection after the last chunk; adding one changes the fault-plan contract.
- P1 built: the judge labeller. `flightdeck judge` labels the labelling set pass or fail with a model (default `local`, prompt `judge-v1`, temperature 0, fixed seed) into a judge file that `judge-agreement --judge` reads; the owner-label readers refuse a judge file (docs/ADR/0014-judge-file.md). Exercised on 3 trajectories of `cassettes/sim` with the local model, 208.7 to 242.9 s per call (timed in the shell during development, not recorded under `results/`). The 100-trajectory judge run and E7 are not run: E7 waits for the owner's labels.
- P2: forking a trajectory at a step from the UI is not built.

## Dependency advisories

`make audit` on 2026-12-23 at 4964d84: npm 0; Python 4, all in orjson 3.13.0 and none with a fixed version (PYSEC-2026-4403, 4404, 4405 and 4406). orjson is installed only by the optional LangGraph extra (through langgraph-sdk and langsmith). Flightdeck, its proxy, its gateway and the default `loop` agent never import it, so only the `graph` agent is exposed.

## Known issues

- In process mode a trajectory that ends without a final status still leaves no cassette. The in-process harness writes the steps of every trial that sent a request (docs/ADR/0003-execution-modes.md).
- Process mode (gateway plus proxy) and the in-process harness give different virtual times under timeout and latency faults (docs/ADR/0003-execution-modes.md, addendum).
- Process mode, `rate_limit`: the proxy and the gateway each keep a virtual clock, and nothing moves the proxy's while the agent waits. After one injected rate limit, every later call to that tool in the trajectory is refused too, where the in-process harness lets it through once the wait is over. All committed results come from the harness.
- `stale_read` returns the answer an identical earlier request got, so it needs the same read twice around a write. No task in the corpus does that, and the operator fired in 0 of 744 trajectories. The site marks its cell "not exercised".
- A recording made against a tool server that sends requests to the client (sampling, elicitation, ping) cannot be replayed strictly: the server's request is forwarded but not recorded, so the client's answer to it never comes in the replay. The subjects' servers send none.
- A secret used as the JSON-RPC method name of a message is redacted in the recorded body but not in the record's `method` field.
- `flightdeck record --all` has no `--resume`: a stopped recording starts over.
- `flightdeck gate --mutants --model <id>` ignores the model. The suite runs the provider's model from `flightdeck.toml`; change it there.
- `flightdeck judge-agreement` prints its result and writes no file. The site reads E7 from `results/judge-agreement.json`, so run it with `--json > results/judge-agreement.json`.
- One browser test, "keyboard: skip link first", failed once in a run of 250 and then passed 25 repeats and 24 more with the processor slowed. The cause was not found.
- Logs are not redacted. The gate worker and `flightdeck proxy` write warnings and errors to stderr with exception text that has not passed through the redactor; cassettes, results and site data are redacted and scanned. Low: the subjects carry no secrets, and the logs are not committed.
- `flightdeck.toml` is trusted input. A change to it can add upstream hosts to the allow-list or point `api_key_env` at another variable; review it like code (docs/THREAT_MODEL.md).
- Known redaction misses, found by the security review: a 48-character hex string, a secret split by dots into short segments, and an `sk-` key shorter than the pattern requires. The corpus is synthetic and carries none.
- In strict replay the Streamable HTTP proxy answers a notification or an unknown message with 202, because the upstream's own answer to those is relayed when recording but not recorded.
- In replay-then-live the shadow run of the replayed prefix sends the redacted request bytes to the live tool server, not the agent's original bytes. The subjects' tool requests contain nothing redaction changes (docs/ADR/0003-execution-modes.md, addendum). Shadow mismatches are counted per trial and logged, and are not yet part of `TrialResult`.
- Statistics, low: the task-level bootstrap for pass^k undercovers with only 24 tasks, so its 95% intervals are somewhat narrower than nominal; the gate's sampling within a round is without replacement, which the error bounds treat as with replacement (docs/ADR/0012-gate-tests.md, addendum of 2026-12-20); and the Monte Carlo draws up to 400 pairs where the default corpus has 384 keys.
- Fixed during integration, recorded here because earlier runs were affected: worker state folders were shared between processes on one machine (fixed in 2844e9b), and the trial bound was a fixed 600 s, too short for the local model on this CPU (now `trial_timeout_s` per provider).

## Open TODOs

None.

## Workstreams

The runner, statistics, gate and report work (one workstream in the original plan) was split into three so each fits one owner: W6 runner, run store and CLI; W8 statistics and gate; W9 reports, scenarios and the perf harness. All nine are merged into main.

## Next steps

The experiments that need the owner, in order. Durations are as measured on the build machine (6 logical CPUs under WSL2, shared with other work); docs/EXPERIMENTS.md has each command's output files.

1. Label trajectories for E7 in the Label view (`uv run flightdeck report && make ui-build && uv run flightdeck ui`), at least 30, target 100, then `uv run flightdeck label-export <file>`. Owner time only.
2. `uv run flightdeck judge`, then `uv run flightdeck judge-agreement .flightdeck-local/labels.json --judge .flightdeck-local/judge-labels.json --json > results/judge-agreement.json`. Measured 209 to 243 s per trajectory with the local model, so about 6 to 7 hours for 100.
3. `make exp-local` (E4a, 576 trials with the local model). Duration unknown: the smoke run here ended no trial within the 1800 s request timeout under load. Run it on an idle machine; it resumes.
4. `make exp-groq MODEL=<model id>` (E4b, 192 trials per model, needs `GROQ_API_KEY`). Duration set by the free-tier quotas; it checkpoints at the daily limit and resumes.
5. `make mutants-local` (E2 Tier 2 with the local model, including the prompt mutants M09 and M10). Not run. It needs a baseline recorded with the same model first, and prints the command for it. A local-model call took 209 to 243 s on the CPU here, so plan in days there; on the GPU it has not been timed.

After each: `uv run flightdeck report --readme`, commit `results/` and then `site/data` and README.
