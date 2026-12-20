# Prior art

Flightdeck does not claim to have invented record and replay for MCP, fault injection into agent tool calls, pass^k reliability under faults, or sequential testing of agents. Each of these exists elsewhere, and the tools below are the ones this project knows of. What Flightdeck claims is three measured properties, listed with their commands in `docs/STATUS.md` (claims C1 to C3) and pre-registered in `docs/EXPERIMENTS.md`:

1. Replay is sound and free: an unchanged agent reproduces every recorded trajectory with zero model tokens and zero tool side effects, and replay never serves a response for a changed request (E1).
2. The gate has teeth at a stated cost: null changes are not flagged, injected regressions above the gate's stated resolution are detected, and the misses below it are listed with a decision, with the trials and tokens it took (E2, E3).
3. Reliability is reported honestly: pass^k under seeded faults with intervals, errored trials counted separately (E4a, E4b).

Only one other tool, mcp-recorder, was installed and measured for this document (section "Head-to-head" below). Every other entry was not inspected and not measured here; it is described only by the category it is known under, and nothing else is claimed about it.

## MCP record and replay

- **mcp-recorder** (0.5.0, inspected and measured). Records an MCP session by proxying a target server (HTTP, or a stdio subprocess) behind a local HTTP endpoint, writes one JSON cassette per session, and replays it as a mock Streamable HTTP MCP server; it also has a verify mode that sends the recorded requests to a live server and diffs the answers (`verifier.py`). Flightdeck shares the basic idea: record the JSON-RPC exchange and serve it back with the caller's request id. It differs in what a match requires (the normalised request key, the occurrence of that key, the frame kind and the virtual time, `packages/flightdeck/src/flightdeck/cassette/stages.py`, `_match`), in judging the whole replayed trajectory against the recording after the session (`runner/verdict.py`, `trajectory_mismatch`), in recording the model channel in the same hash chain as the tool channel, and in redacting requests before they are hashed or written (`docs/ADR/0002-redaction-placement.md`), where mcp-recorder redacts only on explicit flags and never touches request bodies (`scrubber.py`). Two details from its source bear on `docs/THREAT_MODEL.md`: its CLI binds `0.0.0.0` for both `record` and `replay` (`cli.py`), and its stdio transport starts the server with the whole parent environment (`transport.py`, `StdioTransport.connect`), where Flightdeck binds 127.0.0.1 and passes an allow-listed environment (`proxy/child.py`).
- **agent-vcr**. Described as an MCP record and replay tool. Not inspected, not measured.
- **mcp-cassette**. Described as an MCP record and replay tool. Not inspected, not measured.

## Fault-injecting MCP proxies

- **mcp-chaos**, **agentchaos**, **AgentBreak**. Described as proxies that inject faults into MCP tool traffic. Not inspected, not measured. Flightdeck also injects faults, on both the tool and the model channel, from a seeded schedule keyed on trial coordinates (`docs/FAULTS.md`, `docs/ADR/0004-fault-coordinates.md`), so the same plan and seed give the same faults on every run and a faulted trajectory can be replayed.

## pass^k under faults

- **FaultLine**, **agent-reliability-bench**. Described as harnesses that measure pass^k reliability of agents under injected faults. Not inspected, not measured. Flightdeck reports pass^k under its fault plans in E4a and E4b and excludes errored trials from the statistics while counting them.

## Fork from a recorded step

- **tracefork**, **AgentCheck**. Described as tools that replay a recorded agent run up to a step and continue from there. Not inspected, not measured. Flightdeck's `replay-then-live` mode answers from the baseline until the first divergence and runs live from there, writing a branch with the parent's trajectory hash; `flightdeck fork` (replay to step N, then inject a fault) is planned and not implemented (`docs/CLI.md`).

## Sequential regression testing

- **AgentAssay** (arXiv 2603.02601). Described as a paper on sequential regression testing for agents with mutation analysis. Not read for this document. Flightdeck's gate uses a sequential test over paired trials (`docs/ADR/0012-gate-tests.md`) and measures its decisions against a mutant suite (E2, E3).

## Head-to-head

Experiment E6, one run of `uv run python scripts/head_to_head.py --recorder-python <mcp-recorder venv>/bin/python --out results/head-to-head.json --sessions 100 --warmup 3`. Every number below is in `results/head-to-head.json`, with the per-call detail behind it.

### Setup

- **Versions.** Flightdeck at commit `1658d93c61c7` with this script added; mcp 2.4.0 and mcp-types 2.4.0 in Flightdeck's environment. mcp-recorder 0.5.0 in a separate environment with starlette 1.11.2, uvicorn 0.58.0, httpx 0.29.0 and pydantic 2.14.4, and no mcp SDK (mcp-recorder does not depend on it). Python 3.13.18 in both.
- **Machine.** AMD Ryzen 7 7840HS, 6 logical CPUs, 11.7 GiB memory, Linux 6.6.87.2 under WSL2. The machine was shared with other heavy processes: the 1, 5 and 15 minute load averages were 15.17, 13.33 and 14.36 before the run and 15.35, 13.99 and 14.11 after it. Timings are noisy, p99 most of all.
- **Session.** The catalog tool server on a fresh seed of `catalog-01`, and one scripted MCP SDK client (`mcp.Client`, `mode="legacy"`): initialize, tools/list, then 10 tools/call requests (4 `search_products` with pages, 4 `get_product`, 1 `compare`, 1 `save_shortlist`). The same script is recorded once by each tool.
- **mcp-recorder** records by proxying the catalog server as a stdio subprocess and replays as its HTTP mock server; the client speaks Streamable HTTP to it on 127.0.0.1. Its CLI binds `0.0.0.0`, so the script runs the same app factories the CLI calls (`create_proxy_app`, `create_replay_app`, `create_matcher`) under uvicorn on 127.0.0.1. Its `record` command fails with the Starlette that its unbounded dependency (`starlette>=0.52.1`) resolved to: for a stdio target, `proxy.py` (`_create_transport_proxy`) passes `on_startup` and `on_shutdown` to `Starlette`, which 1.11.2 rejects with `TypeError: Starlette.__init__() got an unexpected keyword argument 'on_startup'`. The HTTP-target factory passes `on_shutdown` the same way; it was read, not run. The script records through a shim that maps those two hooks onto a Starlette lifespan and changes nothing else. Replay needs no shim.
- **Flightdeck** runs in the in-process harness (`TrialRunner`, mode `record`, then mode `replay`), with a suite whose agent is the script; the client talks over in-memory transports through the tool pipeline (redaction, cassette stage, fault stage). The run used the in-process harness (`method` in `results/head-to-head.json`); at the commit measured (1658d93) process mode was not wired: the stdio proxy only passed bytes through and the standalone gateway had an empty trial registry. Both were wired afterwards and are covered by `tests/e2e/`; this comparison has not been rerun in process mode, so the Flightdeck row uses in-memory transports, not stdio.

### How mcp-recorder matches

From its installed source:

- **Cassette** (`_types.py`): JSON, format version 1.0, session metadata and a list of interactions, each typed `jsonrpc_request`, `notification` or `lifecycle`, holding the request and response JSON-RPC objects, the HTTP status, whether the response was SSE, and the latency.
- **`method_params`**, the default (`matcher.py`, `MethodParamsMatcher`): key = method plus a SHA-256 prefix of the params serialised with sorted keys, after removing `_meta`; one FIFO queue per key, so a recorded response is served once.
- **`strict`** (`StrictMatcher`): the same with `_meta` kept.
- **`sequential`** (`SequentialMatcher`): the next unconsumed recorded request, whatever was asked.
- **Replay** (`replayer.py`, `create_replay_app`): a miss returns a JSON-RPC error `-32600` "No matching interaction for <method> [<tool>]" with HTTP 200, and the session goes on; a hit is served with the caller's id; notifications get 202. Recordings left unconsumed or requests that missed are only reported as a warning when the replay server stops (`cli.py`, `replay`).

### Replay latency per call

From the client's side: `time.perf_counter_ns` around each `call_tool`, 1000 timed calls per row after 3 untimed sessions, p50 and p99 by nearest rank (`flightdeck.report.perf_model.percentile`). mcp-recorder gets a fresh replay process per session, because its matcher consumes what it serves; Flightdeck runs one replay trial per session. The floors are unrecorded calls to a live server over each transport in one long session: the catalog server, and the perf harness's echo server, which does no work and so gives the transport alone.

| Row | Transport | p50 ms | p99 ms |
|---|---|---|---|
| mcp-recorder replay | Streamable HTTP | 5.385 | 19.369 |
| Flightdeck replay | in-process memory | 1.293 | 10.028 |
| floor: echo server | Streamable HTTP (MCP SDK server) | 17.850 | 38.818 |
| floor: echo server | in-process memory | 1.890 | 18.505 |
| floor: echo server | stdio | 3.333 | 20.163 |
| floor: live catalog | Streamable HTTP | 72.512 | 922.492 |
| floor: live catalog | in-process memory | 47.352 | 87.697 |
| floor: live catalog | stdio | 58.652 | 649.804 |

Per tool, p50 in ms (n = 400, 400, 100, 100):

| Row | search_products | get_product | compare | save_shortlist |
|---|---|---|---|---|
| mcp-recorder replay | 5.922 | 4.755 | 5.389 | 5.682 |
| Flightdeck replay | 1.545 | 1.084 | 1.313 | 1.028 |

What this shows and does not show:

- The transports differ, so the two replay rows are not a comparison of the tools' matching code. Each replay's p50 is below its own transport's echo floor: Flightdeck 1.293 against 1.890 ms in memory, mcp-recorder 5.385 against 17.850 ms over HTTP. A replay skips the server's tool dispatch, and mcp-recorder's replay app is a thin Starlette route while the floor's server is the MCP SDK's Streamable HTTP server.
- Both replays avoid the live server's work. Every catalog tools/call writes its state file (the virtual clock advances), and the live floors are 47.352 to 72.512 ms at p50 on this machine under this load.
- Flightdeck in process mode (stdio between a real agent process, the proxy and the server) was not measured; the stdio echo floor (3.333 ms at p50) is the nearest figure.

### Changed requests

Each tool replays its recording of the unchanged script to a changed script. "Live answer" means the response the live server gives to that call in that changed script from a fresh seed; a served response that differs from it is a wrong answer the client cannot detect. Calls answered with the live answer are out of 10 (11 in case d).

| Case | method_params | sequential | strict | Flightdeck replay |
|---|---|---|---|---|
| unchanged | 10 of 10 | 10 of 10 | 10 of 10 | 10 of 10; trial matched |
| a: `search_products` query `keyboard` changed to `dock` | error on that call, 9 of 10 | wrong answer on that call, silently, 9 of 10 | error on that call, 9 of 10 | no response on that call, session torn down, 4 calls not sent; 5 of 10; trial diverged |
| b: argument `cursor: "0"` added (the server's default, so the live answer is unchanged) | error, 9 of 10 | 10 of 10 (the next recorded answer happens to be the live one) | error, 9 of 10 | no response, torn down; 5 of 10; trial diverged |
| c: two `get_product` calls swapped | 10 of 10 | 2 wrong answers, silently, 8 of 10 | 10 of 10 | 10 of 10 served; trial diverged |
| d: `save_shortlist` sent twice (live answers version 2 the second time) | error on the extra call, 10 of 11 | wrong answer to the extra `save_shortlist` (the recorded `get_product` response), then an error on the last call, 9 of 11 | error on the extra call, 10 of 11 | no response on the extra call, torn down; 9 of 11; trial diverged |
| e: one `get_product` moved to the end | 10 of 10 | 4 wrong answers, silently, 6 of 10 | 10 of 10 | 10 of 10 served; trial diverged |

- mcp-recorder's `method_params` and `strict` modes behaved the same on every case here; the only difference between them is whether `_meta` is part of the key. Neither ever served a wrong answer. A changed request gets a JSON-RPC error and the session continues. Reordering is accepted and served correctly, because a match ignores position.
- `sequential` served a wrong answer, with nothing to tell the client, in a, c, d and e.
- Flightdeck never served a wrong answer either. A request with no exact match is never answered: the harness cancels the agent, so the client gets no response to that call and the session ends (`runner/trial.py`, `_watched`), and the trial is `diverged` with `ReplayDivergenceError`. Reordered requests that each match exactly (the same key and occurrence) are served, as invariant I1 allows, and the trial is then marked `diverged` after the session, because the step sequence differs from the recording ("step 6: replay sent tool 3254380a6e15#0 at step 6, recording has tool d64a6c3ecf3a#0 at step 6" in case c). mcp-recorder has no equivalent verdict beyond the warning its CLI prints at shutdown.
- What the client sees on a Flightdeck miss was measured in the in-process harness only; in process mode it was not measured.

### Side effects

- mcp-recorder: the replay processes are given no target server, and the catalog state file used for the recording had the same SHA-256 before and after all 121 replay sessions (103 timing sessions and 18 matrix rows).
- Flightdeck: 109 replay trials (103 timing, 6 matrix) forwarded 0 requests to the tool server, and none left a shortlist row in the state file, which the runner reseeds before each trial and which `save_shortlist` would have written. The recording trial forwarded 13 (initialize, notifications/initialized, tools/list and 10 calls).

### Caveats

One other tool, one subject server, one scripted session, one run. The two replays run over different transports, and Flightdeck ran in its in-process harness rather than as separate processes. mcp-recorder needed a compatibility shim to record with the Starlette version installed, and was launched on 127.0.0.1 through its own app factories rather than through its CLI. The machine was shared with other heavy processes, so latencies, especially p99, vary between runs.
