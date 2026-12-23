# Command line

`flightdeck [--config PATH] <command> [options] [--json]`

`--config` defaults to `flightdeck.toml` in the current folder. Relative paths in the configuration are resolved against the folder that holds it. Every command accepts `--json`: standard output is then exactly one JSON document, and progress lines go to standard error. Text that came from a recording (paths, request bodies, error messages) is printed with control and format characters escaped, so a recorded value cannot move the cursor or reorder the line.

Logs go to `<local_dir>/logs/flightdeck.log`, rotated at `retention.log_max_bytes` with `retention.log_backups` old files kept. Every line passes through the redactor before it is written.

## Exit codes

| Code | Name | Meaning |
| --- | --- | --- |
| 0 | OK | Success. For `gate`: pass. |
| 1 | REGRESSION | `gate` only: the candidate regressed. |
| 2 | INCONCLUSIVE | `gate` only: the budget ran out before a decision. Never reported as pass. |
| 3 | ERROR | Not the subject's fault: bad input, configuration, infrastructure, or a command that is not implemented. |
| 4 | FOUND_PROBLEMS | `doctor`, `replay` and `scan`: problems were found and listed. |
| 64 | USAGE | The arguments could not be parsed. |
| 75 | RESUMABLE | Stopped at a quota limit or by an interrupt. Run the same command with `--resume` to continue. |

With `--json`, an error is reported as `{"error": "<kind>", "message": "<text>"}`. The kind is the typed error's class name (for example `ConfigError`), `not_implemented`, `quota_exhausted`, `interrupted` or `internal`. An internal error prints only the exception type; the traceback goes to the log.

## Recording and replaying

### record

`flightdeck record --corpus NAME (--all | --task ID) [--plan PLAN] [--trials N] [--seed S] [--provider P] [--model M] [--workers W]`

Runs trials live and writes each trajectory to `cassettes/<corpus>/<subject>/<task>/<plan>/s<seed>-t<trial>`. `--all` records the E1 corpus (every task with the `clean` plan and every single-class fault plan, one trial each, 744 trajectories for 24 tasks) and marks the run as the baseline. `--task` records `--trials` trials of one task under `--plan` (default `clean`) and `--seed` (default 20261219). The provider defaults to `simulated`; `--model` overrides the provider's model id. Workers default to 4 and are further limited by the provider's `concurrency`.

JSON: `{"run_id", "corpus", "trials", "baseline", "verdicts": {"pass", "fail", "diverged", "errored"}}`. Exit 0, or 75 if a quota stopped the run.

### replay

`flightdeck replay --corpus NAME --all [--provider P] [--model M] [--workers W]`

Replays every trajectory in the corpus strictly with the current agent code: no request reaches a model or a tool server. Writes `results/replay-fidelity.json` (the `ReplayFidelity` contract: `replayed`, `matched`, `mismatches` with `trajectory` and `reason`, `model_tokens`, `tool_side_effects`, `simulated`, `command`) and prints the same document with `--json`. Each mismatch reason starts with `divergence`, `chain`, `final_state` or `verdict`.

Exit 0 when every trajectory matched with zero model tokens and zero tool side effects, 4 otherwise, 3 if the corpus is empty.

### run

`flightdeck run --experiment E4a|E4b --provider P [--model M] [--workers W] [--resume]`

Runs an experiment grid: E4a is every task under `clean`, `mixed-10` and `mixed-30` with 8 trials each; E4b is the first four tasks of each subject under `clean` and `mixed-30` with 8 trials each. Before starting it prints an estimated duration, from `<local_dir>/calibration.json` when present (`{"seconds_per_trial": {"<provider>": seconds}}`) and otherwise from built-in defaults, bounded below by the provider's request and token limits, per minute and per day (at about 5 requests and 4000 tokens per trial).

With a real model each trial sends its own model seed, derived from the run seed and the trial index, at temperature 0.7 unless the provider's `extra_body.temperature` says otherwise (docs/ADR/0021-trial-sampling.md).

Results are appended to `results/experiments/<experiment>-<model>.jsonl`, one canonical JSON line per trial as it finishes; when the run completes the file is rewritten in trial-key order from the run store, so the final file does not depend on completion order. Trajectories go to the machine-local cassette folder. A per-minute limit is waited out. A daily limit or an interrupt leaves the run resumable (exit 75); `--resume` continues the latest unfinished run with the same configuration and skips trials already stored, except errored ones, which it runs again. A run that reached its last trial with errored ones among them counts as unfinished, so `--resume` retries those and nothing else. Errored trials are stored and counted but excluded from the statistics.

JSON: `{"run_id", "experiment", "trials", "resumed_from", "errored", "results", "estimate"}`.

## Comparing agents

### gate

`flightdeck gate --baseline AGENT --candidate AGENT [--strategy fixed-n|sequential|sequential-impact] [--mode replay-then-live] [--corpus NAME] [--provider P] [--model M] [--workers W]`

Decides whether the candidate agent regressed against the baseline over the gate's tasks and fault plans (`[gate]` in `flightdeck.toml`).

The candidate is always the working tree. The baseline is a recording: when `--baseline` names the agent that recorded the baseline corpus, its outcomes are read from the corpus manifests, whatever the working tree now holds. `flightdeck gate --baseline loop --candidate loop` therefore compares the working tree's `loop` with the `loop` that recorded the corpus (docs/ADR/0019-gate-baseline.md). The corpus is `--corpus`, by default `sim` for the simulated provider and `<provider>-<model>` for any other.

- A corpus recorded with another provider, model or response-shaping settings (the manifest's provider identity) than the run asks for is refused with exit 3 and the command that records a matching one. So is a corpus that holds more than one version of the baseline agent.
- A gate key the corpus has no pass or fail for is an errored pair, excluded and counted.
- A baseline agent the corpus has no recording of runs live beside the candidate, for example `--baseline graph --candidate loop`. An agent without a recording is not compared with itself: both sides would run the same code.
- The result's `reason`, in the text line and in the JSON, ends by saying which was used: `baseline: recorded corpus sim, loop@<code identity>` or `baseline: live trials of graph, which has no recording in corpus sim`.

The default strategy is `sequential-impact` and the mode `replay-then-live`, which answers from the baseline corpus until the candidate's first divergence and runs live from there. An agent whose every request matches the recording passes by replay, with no trials and no tokens. Live trajectories go to a branch corpus, never into the baseline. A pass is refused, and the result is inconclusive, when more than 10% of the candidate trials drawn were excluded as errored or diverged.

Prints one summary line, or the `GateResult` contract with `--json`; an error with `--json` is an error document (see Exit codes). Exit 0 pass, 1 regression, 2 inconclusive, 3 error, 64 usage.

`--baseline` and `--candidate` are required unless `--mutants` is given.

`flightdeck gate --mutants [--tier 1|2] [--jobs N] [--fresh | --sample SEED | --record-scenarios] [--provider P] [--workers W] [--resume]` runs the mutant suite of E2: every change in `mutants/mutants.toml` of the tier or below, under all three strategies. Tier 1 uses the simulated provider; tier 2 is run with `--provider local` (`make mutants-local`).

- Each (change, strategy) runs in a worker subprocess (`python -m flightdeck.gate.worker --factory flightdeck.cli.compose:mutant_worker_factory`) with the change's patch applied to a temporary copy of `subjects/` and that copy first on `PYTHONPATH`, so the candidate agent is the patched code. `[change.overrides]` replace provider settings for the candidate (for example `competence`), which also changes its provider identity, so a recording made with the baseline settings never proves it unaffected.
- Baseline outcomes come only from the baseline corpus of the provider and its model: `sim` for the simulated provider (`make corpus`), `<provider>-<model>` for any other (`local-qwen3.5-4b-q4_k_m`). The run store keeps a copy, which is imported again from the manifests when it is missing or no longer matches them. Without such a corpus, or when it was recorded with other model settings, the command stops before any trial with exit 3 and prints the `flightdeck record` command that makes it. The patched process never runs the baseline live: a key with no recorded pass or fail is an errored pair, excluded and counted.
- The candidate runs replay-then-live against that corpus. Its live trajectories are written to `cassettes/mutants/<change id>/<subject>/<task>/<plan>/s<seed>-t<trial>` (tier 2: under `<local_dir>/cassettes/mutants-tier2/`), shared by the three strategies, so scenarios can be built from them. Only keys where the candidate diverged from the recording or ended before it are written, and every key when `[change.overrides]` change the provider identity, since those keys are recorded live. Masking-audit trajectories of the impact strategy go to `<local_dir>/cassettes/mutant-audits/` and are not published.
- Before running it prints an estimated duration: an upper bound with every pending run spending the whole budget, at the seconds per trial in `<local_dir>/calibration.json`; when the provider has no figure there, four live trials are timed first and the result is saved.
- `--jobs N` (default 1) runs N gate runs at once. The results do not depend on N.
- Rows are written to `results/mutants.json` (tier 2: `results/mutants-tier2.json`) in the `GateReport` shape after every run: per strategy the decision, candidate trials, tokens, driving trajectory hashes, the curated scenario drawn from the change's run, and `miss_decision` from `mutants.toml` (`pending` when a miss has none). Rows are in the order of `mutants.toml` and the strategies.
- The file carries a `content_key`: a hash of the subjects, the code except `flightdeck/report/`, `uv.lock`, the fault plans, the baseline manifests, the gate and provider settings and the changes (docs/ADR/0018-mutant-result-reuse.md). A rerun with the same key resumes and skips finished rows; miss decisions, notes and scenarios are read again. With any other key the suite starts over: it empties the file and removes the changes' recordings first. `--fresh` always starts over.
- `--sample SEED` draws three mutants and one null change, runs them from scratch into `<local_dir>/mutant-sample/` and compares every measured field with the committed rows. It exits 4 when a row differs, and never writes `results/`.
- After the rows, a Tier 1 run records the trials that curated scenarios need and the gate's fault plans do not reach (M01 under `tool-timeout_after_commit-30`), unless they are recorded. `--record-scenarios` does only that.

The make targets: `make mutants` (reuse on a matching key), `make mutants-full` (`--fresh`), `make mutants-sample` (`--sample`, part of `make full`) and `make scenario-corpus` (`--record-scenarios`), each with all but two processors as `--jobs`.

Progress and the estimate go to standard error with `--json`. JSON: `{"results", "tier", "rows", "strategies"}`, the per-strategy summaries. Exit 0, or 3 if a worker failed: the rows finished so far are kept, the reason goes to standard error and the JSON document is `{"error": "mutants_failed", "results"}`.

### diff

`flightdeck diff A B`

Aligns two recorded trajectories (cassette directories) by request identity and prints them side by side, marking steps only in A (`-`), only in B (`+`) and in both (`=`), followed by the first divergence with both request bodies (escaped, cut at 300 characters). JSON: `{"rows": [{"op", "base", "cand"}], "first_divergence", "base_steps", "cand_steps"}`. Exit 0, or 3 if either path is not a cassette.

### fork

`flightdeck fork TRAJECTORY --step N --fault F`

Planned (P2): replay a trajectory up to step N, then run the rest live with fault F injected. Not implemented; exits 3 with `not_implemented` and changes nothing.

## Reports and labels

### report

`flightdeck report [--readme]`

Writes `site/data/` and, with `--readme`, rewrites the results block in `README.md`. It reads committed files only, never the run store, so the output is the same byte for byte in a fresh clone:

- reliability from the manifests of `cassettes/sim` (the baseline corpus) and every `results/experiments/*.jsonl` line; errored trials are excluded from the statistics and counted;
- the gate table from `results/mutants.json`, statistics validation and perf from their results files;
- scenarios from `cassettes/sim` paired with `cassettes/mutants/<change id>` for the curated mutants, and the identical-replay scenario once `results/replay-fidelity.json` shows every trajectory matched; recordings that do not show what their scenario states are an error;
- the labelling set from `cassettes/sim`;
- `meta.json`'s `data_commit` from `git log -1 --format=%H -- results` (empty outside a git checkout).

Exit 0 or 3.

### label-export

`flightdeck label-export LABELS [--out PATH]`

Validates a labels file exported from the UI's labelling view: a JSON list of `{"trajectory_id", "label", "note"}`, at most 5 MB, each id a 64-character trajectory hash, each label `pass` or `fail`. Labels are trimmed and lower-cased, one per trajectory (two different labels for one trajectory are an error), sorted by id, and written to `--out` (default `<local_dir>/labels.json`). JSON: `{"labels", "out"}`. Exit 0 or 3.

### judge

`flightdeck judge [--provider P] [--model M] [--corpus NAME] [--limit N] [--out PATH] [--resume]`

Asks a model to label each trajectory of the labelling set `pass` or `fail`, for E7. The trajectories are the ones `report` puts in the labelling view: the first `--limit` (default 100) distinct trajectories of `cassettes/<corpus>` (default `sim`) by trajectory hash. The provider defaults to `local` (the llama.cpp server in `flightdeck.toml`); hosted providers go through the same key and quota rules as every other command. The simulated provider is refused, since it does not read text. One request per trajectory, one at a time.

The model sees the task (the first user message the agent got), one line per model reply and tool result as the labelling view shows them (at most 40 lines), and the agent's final summary. The request is deterministic: the prompt `judge-v1` kept in `flightdeck/report/judge.py`, temperature 0, seed 20261219, at most 8 tokens, plus the provider's `extra_body`. An answer is a label only if, after trimming whitespace, lower-casing and dropping one trailing full stop, it is exactly `pass` or `fail`; anything else is recorded as `unparseable` with the raw answer, never guessed. An HTTP error answer is recorded as `error`.

The output is a judge file, `--out` (default `<local_dir>/judge-labels.json`), rewritten after every answer:

```
{"kind": "flightdeck-judge-labels",
 "settings": {"prompt_id", "prompt_sha256", "provider", "model", "temperature", "seed", "max_tokens", "extra_body", "corpus", "label_values"},
 "entries": [{"trajectory_id", "status": "labelled" | "unparseable" | "error", "label": "pass" | "fail" | null, "answer", "seconds"}]}
```

It is an object, not the list of owner labels the UI exports, so it cannot be read as owner labels (see `judge-agreement`). `judge` never reads, writes or fills in owner labels.

An existing judge file is refused unless `--resume` is given. `--resume` keeps the answered entries (`labelled` and `unparseable`, since the request is deterministic), asks again for `error` entries and missing trajectories, and refuses a file written with other settings (prompt, provider, model, seed, `extra_body`, corpus). A quota limit or an interrupt stops the run with exit 75 and a provider failure with exit 3; in both cases the answers so far are in the file.

Before the first call it prints an estimated duration from `seconds_per_judge_call` in `<local_dir>/calibration.json` (`{"seconds_per_judge_call": {"<provider>": seconds}}`), bounded below by the provider's request limits; without a figure it says so. After a run the mean duration of its calls is saved there. Progress goes to standard error with `--json`.

JSON: `{"out", "prompt_id", "model", "asked", "labelled", "unparseable", "errors"}`. Exit 0 when every trajectory has an answer; exit 3 with `{"error": "judge_incomplete", ...}` and the same fields when some calls got an HTTP error (rerun with `--resume`); 75 after a quota stop or an interrupt.

### judge-agreement

`flightdeck judge-agreement LABELS --judge JUDGE_FILE`

Cohen's kappa between the owner's labels (`LABELS`, the list exported from the UI) and the judge's (`JUDGE_FILE`, written by `judge`), over the trajectories both labelled. Judge entries that are `unparseable` or `error` have no label and are left out; the number of owner-labelled trajectories with an unparseable judge answer is reported. Refuses with exit 3 when the owner has fewer than 30 labels or fewer than 30 are shared, when `LABELS` is a judge file, and when `JUDGE_FILE` is not one. `label-export` refuses a judge file the same way, and the UI's import accepts only a list, so a judge file cannot become owner labels by mistake. JSON: `{"kappa", "n", "judge_unparseable", "prompt_id"}`.

## Maintenance

### doctor

`flightdeck doctor`

Checks uv, Python 3.13, Node 20 or newer, the pinned llama.cpp server, the local model file, Playwright's Chromium and the redaction salt (present and readable only by the owner), and prints the command that fixes each missing piece. JSON: `{"checks": [{"name", "ok", "detail", "fix"}], "problems"}`. Exit 0 when everything is present, 4 otherwise.

### gc

`flightdeck gc [--keep N]`

Keeps the newest N runs per suite (default `retention.keep_runs_per_suite`) and every baseline run, deletes the rest with their trials, and removes cassette blobs no trajectory refers to, in the repository cassettes and the machine-local ones. JSON: `{"runs_deleted", "trials_deleted", "blobs_deleted"}`. Exit 0.

### scan

`flightdeck scan --paths PATH [PATH ...]`

Scans files and folders for values the redactor should have removed. Each finding names the file and the rule, never the value. JSON: `{"findings": [{"path", "rule"}]}`. Exit 0 when clean, 4 when anything was found.

## Servers

All servers bind to 127.0.0.1 only and run until interrupted.

### ui

`flightdeck ui [--port 8000] [--dist ui/dist]`

Serves the built UI and `site/data/` read-only (GET and HEAD). Paths with hidden, empty or `..` segments, and files outside the two folders, are refused with 404. Every response carries the Content-Security-Policy declared in `index.html`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `Cache-Control: no-cache`. Exit 3 if the UI has not been built.

### gateway

`flightdeck gateway [--port P] [--task ID [--mode record|replay] [--corpus NAME] [--plan PLAN] [--seed S] [--trial N] [--provider P] [--model M]]`

Runs the model gateway and the hub that stdio proxies join. The port defaults to `gateway.port` (0 picks a free port). The model API is `POST /t/<token>/v1/chat/completions`, OpenAI-compatible, with tools, `tool_choice` and tool-call responses. A request with `"stream": true` is answered with `text/event-stream` (`chat.completion.chunk` events, then `data: [DONE]`), recorded and replayed byte for byte; errors, injected or not, are JSON with their HTTP status, as before a stream starts. Send `stream_options.include_usage` to get the usage chunk, which token accounting reads. The whole stream is received from the upstream before the first event is sent to the agent (docs/ADR/0015-streamed-model-responses.md).

With `--task`, the gateway hosts one trajectory of that task for process mode (docs/ADR/0003-execution-modes.md): it seeds the task's state file, then prints the hub URL, the trajectory token, the model base URL (`<hub>/t/<token>/v1`) and the state file path. Point the agent's model client at the base URL and replace its tool server command with `flightdeck proxy --hub <hub> --token <token> -- <server> --state <state file>`, or, for a tool server reached over Streamable HTTP, point the agent's MCP client at the URL that `flightdeck proxy --hub <hub> --token <token> --upstream <server URL>` prints. When the agent has finished, send its final status JSON (`{"status", "summary"}`, or an empty body if it declared none) to `POST <hub>/hub/<token>/finish`; the gateway then checks the state, writes the cassette `<corpus>/<subject>/<task>/<plan>/s<seed>-t<trial>` (record) or compares the replayed trajectory with it (replay), and answers `{"verdict", "outcome", "trajectory_hash", "cassette", "matched", "model_forwards", "live_tokens", ...}`. A trajectory that is never finished leaves no cassette. The corpus defaults to `process`, the mode to `record`, the plan to `clean`, the seed to 20261219 and the trial to 0.

JSON: `{"hub", "token", "model_base_url", "model", "run_id", "task", "subject", "era", "mode", "state", "cassette"}`, printed once the gateway accepts connections. It then serves until interrupted.

### proxy

`flightdeck proxy --hub URL --token TOKEN -- COMMAND [ARGS ...]`

`flightdeck proxy --hub URL --token TOKEN --upstream URL [--port P] [--json]`

The tool-channel proxy of process mode. It joins the trajectory named by `--token` on the gateway at `--hub` (127.0.0.1 only), runs the tool pipeline (redaction, policy, cassette, faults) on every message, and forwards frames byte for byte, taking step order, cassette and faults from the hub. It reads the same `--config` as the gateway, for the redaction salt and the fault plans. In replay mode no request reaches the tool server.

With `-- COMMAND`, the proxy speaks MCP over stdio: the agent starts `flightdeck proxy` in place of the server, and the proxy starts COMMAND with an allow-listed environment. A tool server that exits during a call is reported to the gateway, so the trial ends `errored`. Exits with the tool server's exit code, or 3 if the proxy itself failed.

With `--upstream URL`, the proxy fronts an MCP server that speaks Streamable HTTP at URL (`http://` or `https://`). It listens on `http://127.0.0.1:<port>/mcp` (`--port`, default a free port) and prints that URL (`url: ...`, or `{"url", "upstream"}` with `--json`) once it accepts connections; point the agent's MCP client at it. It serves until interrupted and then exits 0, or 3 if it could not join the trajectory or start listening. Strict replay never contacts the upstream, which need not be running. Details and the reasons behind them are in docs/ADR/0016-streamable-http-proxy.md:

- Both eras. POST carries one JSON-RPC message. A request's answer is sent as `application/json` with the status it was recorded with, or as a `text/event-stream` when the server answered that way or sent a server message (progress, a sampling request) first; server messages are forwarded unchanged and not recorded. Notifications and client responses are answered `202 Accepted`, or with the server's own answer when it gave one.
- Stateful era (2025-11-25): the proxy issues its own `Mcp-Session-Id` on `initialize`, requires it afterwards (400 when absent, 404 when unknown) and ends the session on DELETE, also upstream. The upstream's session id is kept by the proxy. Neither is recorded.
- Stateless era (2026-07-28, any `MCP-Protocol-Version` the handshake does not negotiate): no session. `MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name` and `Mcp-Param-*` are forwarded unchanged, so a version mismatch is the server's error, recorded and replayed with its HTTP status.
- Refused: a POST without `Content-Type: application/json` (415) or without `Accept` naming both `application/json` and `text/event-stream` (406), a body over 16 MiB (413), any path but `/mcp` (404), and GET or any other method (405 with `Allow: POST, DELETE`: there is no standalone GET event stream, so server messages sent outside a request are not relayed). Requests with a Host that is not a loopback name or with any Origin header are refused with 403, as by the gateway.
- Not supported: resumption (`Last-Event-ID`), event types other than `message`, and servers that need `Authorization` or cookies, which are not forwarded. The deprecated HTTP+SSE transport is not supported.
- An upstream that cannot be reached, answers HTTP 5xx or 429, or ends its event stream before the response is reported to the gateway (the trial ends `errored`), and the agent gets HTTP 502 with a JSON-RPC error.
