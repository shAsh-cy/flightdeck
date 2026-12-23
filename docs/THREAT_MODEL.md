# Threat model

Scope: Flightdeck as run by a developer on their own machine or in CI, in front of their own agent, model API keys and tool servers. Draft written in Phase 0; mitigations are linked to the code and tests that implement them as they land.

## Assets

| Asset | Why it matters |
|---|---|
| Model API keys | Billing and account access. |
| Secrets inside traffic (tokens in tool arguments or results, credentials in prompts) | Leak through committed cassettes, logs or the published site. |
| The developer's machine | Tool servers and recorded content run or render on it. |
| Integrity of gate decisions | A wrong `pass` ships a regression. |
| Committed cassettes and results | Public once pushed. |

## Actors

- **Developer** running Flightdeck (trusted).
- **Tool server author** (semi-trusted: subjects are ours, but the proxy wraps arbitrary servers).
- **Upstream model provider** (trusted for transport, untrusted for content).
- **Content author**: anyone whose text reaches the agent through tool results or prompts (untrusted).
- **Pull request author** who changes cassettes, fault plans or configuration (untrusted input to the gate).

## Entry points and trust boundaries

1. Gateway HTTP listener (127.0.0.1 only).
2. Tool proxy: bytes from the agent and from the tool server, over stdio (a subprocess) or over Streamable HTTP (a listener on 127.0.0.1 and an upstream URL).
3. Files read as input: cassettes, fault plans, `flightdeck.toml`, labels files.
4. The UI, rendering recorded content from `site/data/`.
5. Subprocess launch of tool servers.
6. Upstream HTTP to model providers.

## Threats and mitigations

| Threat | Mitigation | Where |
|---|---|---|
| API key written to a cassette or log | Gateway drops auth headers before a Frame exists; header deny-list; known key formats (versioned regex set); high-entropy token detection with a tested threshold; deterministic `<redacted:hmac8>` placeholders keyed by a per-repository salt outside the repository; scanner in `make check` and pre-commit | `flightdeck/redaction/`, `scripts/scan_cassettes.py` |
| Secret split across the chunks of a streamed model response | The gateway holds the whole stream before any stage sees it; redaction joins the text each delta field makes up across events (content, tool-call arguments, other string fields) and replaces a secret found there in the event where it starts. The scanner joins the same runs when it reads a stream in a cassette (docs/ADR/0015-streamed-model-responses.md) | `flightdeck/redaction/stream.py`, `flightdeck/redaction/scanner.py`, `packages/flightdeck/tests/redaction/test_stream.py` |
| Key exposure through configuration | Keys only from environment variables or a chmod 600 file outside the repository; never logged | `flightdeck/providers/` |
| Gateway reachable from the network | Binds 127.0.0.1 only (type-enforced in config) | `flightdeck/contracts/config.py`, `flightdeck/gateway/` |
| Gateway used as an open relay | Upstream host allow-list | `flightdeck/gateway/` |
| Hostile tool output in the UI (script injection) | Rendered as text only; `dangerouslySetInnerHTML` banned by lint; strict Content Security Policy (no inline script, no remote origins) | `ui/index.html`, `ui/eslint.config.js` |
| Hostile tool output in the terminal (escape sequences) | CLI escapes control characters when printing recorded content | `flightdeck/cli/` |
| Malicious cassette or fault plan in a pull request | Schema-validated, size-limited, path-confined (no traversal outside the cassette directory), parse limits on depth and length | `flightdeck/cassette/`, `flightdeck/faults/` |
| Another local user or a web page drives the gateway (spends the key, injects steps, forges a final status) | Bound to 127.0.0.1 only; route tokens are an HMAC under a key drawn per process, so they cannot be computed from the run id and task; requests with a Host that is not a loopback name (DNS rebinding) or with any Origin header (browser cross-origin POST) are refused with 403 | `flightdeck/gateway/app.py`, `flightdeck_core/local_callers.py`, `flightdeck/runner/spec.py` |
| A web page drives the Streamable HTTP proxy (calls tools with the agent's trajectory) | Listens on 127.0.0.1 only; the same guard as the gateway (loopback Host names only, any Origin header refused with 403); its own session ids are random and checked on every stateful-era request | `flightdeck_core/local_callers.py`, `flightdeck_core/http_listener.py` |
| Credentials or session ids reach a cassette through the HTTP proxy | Only the interceptor allow-list of headers is recorded, without `mcp-session-id`; `Authorization` and cookies are neither recorded nor forwarded upstream | `flightdeck_core/streamable_http.py`, `flightdeck/proxy/http_upstream.py` |
| Tampered cassette makes the gate pass | Hash chain verified on replay, and a manifest seal that ties the recorded outcome, provider and every other manifest member to the chain; impact selection only skips tasks whose full chains match; a replayed request must reproduce its recorded key (I1). The chain and seal are unkeyed sha256: they catch damage and partial edits, not an author who recomputes every hash. A pull request that changes `cassettes/` must be reviewed as code; the diff of a manifest shows the changed outcome | `flightdeck/cassette/`, `flightdeck/gate/` |
| Fuzzy matching masks a regression | Exact matching only; no fuzzy mode is built, and a test pins that the gate refuses one | `flightdeck/gate/` |
| Tool server reaches the network or reads keys | Started without a shell, allow-listed environment (no API keys), `resource.setrlimit`, a Python audit hook that blocks internet sockets and name lookups. Only for servers started by `flightdeck proxy`; the in-process harness has no such guard (see Residual risks) | `flightdeck/proxy/child.py`, `flightdeck/proxy/guard/` |
| Tests reach the network | Audit hook in `conftest.py` fails any non-loopback connect or name lookup | `conftest.py` |
| Dependency compromise | Locked dependencies with hashes (`uv.lock`, `package-lock.json`); audits in `make full` | `scripts/audit.py` |

## Residual risks

- **The in-process harness runs tool servers without the guard.** The guard (scrubbed environment, resource limits, socket block) covers `flightdeck proxy` only. `record`, `replay`, `run` and `gate`, the mutant suite included, use the in-process harness, which loads the project's own tool servers into the Flightdeck process or one of its workers. They run with that process's environment, including any model API key exported in it, with open sockets and without limits. The agent under test runs there too, so gating a pull request executes its code with that environment. Load only tool servers and agents you trust, do not export a key that the run does not need, and in CI do not give secrets to jobs that run code from forks.
- **The tool server guard is not an OS sandbox.** An audit hook only sees Python-level events; native code or a non-Python server can open sockets. Environment scrubbing and resource limits reduce, not remove, the risk. A limit that the system refuses is reported on stderr and left out: macOS refuses the limit on the address space, and Windows has none of them. Run untrusted servers in an OS-level sandbox.
- **Redaction is pattern-based.** A secret in an unknown format with low entropy will not be caught. The scanner and the entropy threshold are tested on fixtures; the residual false negative rate is unknown. Hashes and ids are exempt: hex of length 32, 40 or 64 and UUIDs, so a secret in one of those shapes is not caught. Paths and snake or kebab identifiers are judged segment by segment when every segment is lower case, one capitalised word, or (for identifiers) a hex id of at most 16 characters; random keys with separators mix case or letters past f with digits inside a segment and are still judged whole. On 2,000 random lower-case base-36 keys of six dash-separated groups, the split rule missed none that the whole-token rule would have caught.
- **The HTTP proxy's upstream is not confined.** `--upstream` accepts any http or https URL, and in record mode the agent's tool calls go there; the tool server guard does not apply to a server Flightdeck did not start.
- **Placeholders are linkable.** The same secret always maps to the same placeholder within a repository (by design, so request hashes are stable). Anyone with the salt can test a guess.
- **Stream redaction follows delta fields, not arbitrary bytes.** Secrets are joined across events only within one delta field of one choice (or one tool call's name or arguments). A secret split between two different fields, or between a data line and an SSE comment line, is looked for in each piece alone. A stream that is not delivered as a whole (one the gateway did not receive to its end) is never written: an upstream that drops the connection ends the trial `errored`.
- **Replay serves redacted responses.** An agent that needs a secret from a tool result sees the placeholder in replay and in record.
