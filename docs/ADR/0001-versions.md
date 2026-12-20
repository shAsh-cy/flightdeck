# ADR 0001: Tool and library versions

Status: accepted, 2026-12-19.

## Context

Every external API named in the design was checked against the installed version in Phase 0. This file records what was installed and what was verified, so a reviewer can reproduce it.

## Machine

WSL2, Linux 6.6.87.2-microsoft-standard-WSL2, Ubuntu 24.04, AMD Ryzen 7 7840HS, 6 logical CPUs, 11 GB memory. No Docker, no root.

## Tools

| Tool | Version | Source |
|---|---|---|
| git | 2.43.0 | system |
| make | 4.3 | system |
| Node | 26.14.0 | system |
| npm | 11.21.3 | system |
| uv | 0.14.0 | official installer into `~/.local/bin` (the snap package on the PATH fails under WSL with an XDG_RUNTIME_DIR error) |
| Python | 3.13.18 | `uv python install 3.13` |
| llama.cpp | b13525 (commit a902b6a89), CPU build | GitHub release `llama-b13525-bin-ubuntu-x64.tar.gz` into `~/.local/opt/llama.cpp` |
| Playwright Chromium | headless shell 161.0.8219.4 (revision 1260) | `npx playwright install chromium`; system libraries reused from an earlier extraction under `~/.cache/ms-playwright/syslibs`, found by the Makefile |

## Python libraries (locked in uv.lock with hashes)

mcp 2.4.0, msgspec 0.23.0, httpx 0.29.0 (with h2 4.4.1), starlette 1.11.2, uvicorn 0.58.0, numpy 2.5.5, anyio 4.16.0, pydantic 2.14.4 (through mcp only), pytest 9.2.0, pytest-asyncio 1.5.0, pytest-xdist 3.9.0, pytest-cov 7.1.0, pytest-timeout 2.4.0, hypothesis 6.177.1, coverage 7.18.0, mypy 2.5.0, ruff 0.17.8, import-linter 2.18.

## UI libraries (locked in ui/package-lock.json)

react 19.3.1, vite 8.4.4, typescript 6.0.3 (ADR 0007), vitest 5.1.2, eslint 10.17.0, typescript-eslint 8.76.0, @playwright/test 1.66.1, jscpd 5.4.4, json-schema-to-typescript 16.0.0.

## Verified behaviour

- **MCP SDK 2.4.0 implements both eras.** `mcp_types.version` lists handshake versions `2024-11-05` to `2025-11-25` and the modern version `2026-07-28`. `Client(mode="legacy")` performs `initialize` and `notifications/initialized`; `Client(mode="2026-07-28")` sends no handshake and puts `io.modelcontextprotocol/protocolVersion`, `clientInfo` and `clientCapabilities` in every request's `params._meta`; `Client(mode="auto")` probes `server/discover` and falls back to `initialize`. Captured over stdio with a byte-level tee; stdio framing is one compact JSON object per line in both eras.
- **msgspec 0.23.0 can produce canonical JSON.** `msgspec.json.Encoder(order="sorted")` sorts keys recursively, writes no whitespace and writes floats in shortest round-trip form. It encodes NaN as `null`, so `flightdeck.canonical.json` rejects non-finite floats before encoding. orjson is not needed.
- **msgspec JSON Schema export** cannot introspect the recursive `JsonValue` alias; fields that hold arbitrary JSON are typed `object` and exported as an unconstrained schema through a `schema_hook`.
- **llama-server b13525** with `--jinja` returns OpenAI-compatible `tool_calls` for the local model (ADR 0008).

## Addendum, 2026-12-20: LangGraph 1.2.25 for the graph agent

The `langgraph` extra of `flightdeck-subjects` first asked for `langgraph>=1.3`, which locked 1.3.5. That release was published two days before the graph agent was built and is not in this machine's package cache, and the build installs nothing from the network. 1.2.25 is in the cache with every dependency, so the extra is `langgraph>=1.2.25,<1.3` and the lock pins the cached versions: langgraph 1.2.25, langgraph-checkpoint 4.3.2, langgraph-prebuilt 1.1.3, langgraph-sdk 0.4.14, langchain-core 1.9.0 (a dependency of langgraph; no LangChain model wrapper is used), langsmith 0.16.8, jsonpatch 1.48, uuid-utils 0.20.0, zstandard 0.25.0.

The agent uses only `StateGraph`, `START`, `END`, conditional edges, `compile` and `ainvoke`; 1.3 was not tried. Verified on 1.2.25: an async node runs in the caller's event loop, so the MCP client and the injected sleep work inside nodes; a state key annotated with `operator.add` appends without converting messages to LangChain types; and `recursion_limit` must exceed the number of steps a run takes by one (a graph of k steps needs a limit of k + 1), which `agents/graph/build.py` accounts for.

The workspace depends on `flightdeck-subjects[langgraph]`, so `uv sync --frozen` (in `make setup` and CI) installs the extra. Moving to 1.3 is a lock update once it is available offline.
