# ADR 0008: Local model for owner-run experiments

Status: accepted, 2026-12-19.

## Context

Bulk trials run on a local open-weight model through llama.cpp on the CPU, at zero cost. The machine has 11 GB of memory (under the 12 GB needed for an 8B model at Q4_K_M with room for the KV cache) and 6 logical CPUs.

## Decision

| Item | Value |
|---|---|
| Model | Qwen3.5-4B, instruct, native tool calling |
| File | `Qwen3.5-4B-Q4_K_M.gguf` from the `ggml-org/Qwen3.5-4B-GGUF` repository |
| Quantisation | Q4_K_M |
| Size | 3,032,091,584 bytes |
| sha256 | `217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14` |
| Location | `~/.local/share/flightdeck/models/` (never committed) |
| Server | llama.cpp b13525, `llama-server -m <file> --jinja --host 127.0.0.1 --port 18080 -c 8192 -t 6` |

## Smoke test

One request with one tool (`lookup_order`) and the instruction "Look up order A-1001", temperature 0. The response had `finish_reason: "tool_calls"` and a call to `lookup_order` with `{"order_id":"A-1001"}`.

Measured on this machine, single request:

| | Tokens | Time | Rate |
|---|---|---|---|
| Prompt | 290 | 7.73 s | 37.5 tokens/s |
| Generation | 92 | 9.14 s | 9.95 tokens/s |

## Consequences

- The model emits `reasoning_content` before tool calls by default (most of the 92 generated tokens above). Owner-run experiments pass `chat_template_kwargs: {"enable_thinking": false}` through the provider's `extra_body` to keep trials within the budget; the setting is recorded in each run's configuration. Whether that changes success rates is not measured here.
- Tool call ids from llama-server are random. They are part of the recorded response, so replay is unaffected; live runs are not byte-reproducible, which is expected of a sampled model.
- Durations for E4a were to be calibrated from the Phase 2 smoke run, not from this single request. On the build machine the smoke run could not calibrate them: under load no trial ended within the 1800 s request timeout (docs/STATUS.md, 2026-12-20).
