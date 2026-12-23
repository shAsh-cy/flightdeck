# ADR 0017: the draft spool is fsynced once, when the trajectory is finished

Date: 2026-12-23. Status: accepted.

## Context

In process mode the stdio and HTTP proxies append each tool step to the trajectory's spool file (`flightdeck.session.FileDraftSpool`), and the gateway merges that file into the hash chain when the agent's final status arrives (ADR 0003). Until now every append ended with an `fsync`, so that a step the agent had seen was never lost. That call was most of the tool channel's overhead: about 11 ms of 18 ms per call in the results of 2026-12-20 (docs/PERF.md).

What each mechanism protects against:

- A completed `write` puts the line in the kernel's page cache. Every process on the machine reads it from there, and it stays when the process that wrote it crashes or is killed.
- An `fsync` adds protection against a power loss or a kernel crash, which lose the page cache.

After a power loss the spool of an unfinished trajectory has no reader. The gateway holds the trajectory in memory (its token, its step counter, the model channel's steps), so the trajectory ends with the gateway, and no command resumes one from a spool. A sealed cassette does not depend on the spool being on the device either: `frames.jsonl` and `manifest.json` are each fsynced before they are renamed into place.

## Decision

`FileDraftSpool.append` writes the line, checks that all of it was written, and does not fsync. `read_spool`, which the gateway calls when the trajectory is finished and before anything is sealed, fsyncs the file it has read. A second read of the same spool finds nothing left to flush. The sync is done by the reader because the gateway decides when a trajectory is finished, and the proxy may still be running then (ADR 0016).

The one `fsync` is not needed for the cassette. It is kept so that the evidence a cassette was built from is on the device before the cassette is.

## Which file system the spool is on

- **Process mode** (`flightdeck gateway --task` with `flightdeck proxy`): `<project>/.flightdeck-local/process/<token>/tool-steps.spool`, beside the task's state file, on the file system that holds the project. That is normally a disk, so the `fsync` at the end reaches it, as do those of the cassette's files.
- **The in-process harness** (`record`, `run`, `gate`, `replay`): no spool. The pipelines and the cassette writer share a process. Its workers' SQLite state is in `/dev/shm` when the machine has it (`worker_root` in `cli/compose.py`), which is memory and is thrown away. Nothing in this decision depends on that folder, and no spool is written there.
- **The perf harness**: its throwaway project, and so its spool, is in the system temporary folder. If that folder is in memory, an `fsync` costs nothing there. Results since this change contain no `fsync` per call on any file system.

## What is lost

A power loss or a kernel crash during a recording can now lose steps the agent had already seen, or leave a torn line at the end of the spool. The trajectory was lost in that case before this change too; only a person reading the spool by hand sees the difference.

An incomplete spool never becomes a cassette. The spool has no hash chain of its own, so other checks refuse it: a line that does not decode is a `CassetteError`, and the writer refuses steps that are not contiguous from 0.

## Consequences

- An append costs a `write` instead of a device flush. The `spool` stage in docs/PERF.md gives the current cost.
- Killing the proxy, the agent or the tool server loses no completed step. `test_steps_appended_by_a_process_that_is_killed_are_all_read` and `tests/e2e/test_robustness.py` cover this.
- A finished trajectory pays one `fsync` for its spool, in replay as well as in record.

## Rejected

- **Keeping one fsync per step.** It protects a file nothing reads after the event it guards against.
- **`fdatasync`, or a sync every N steps.** Most of the cost is the device flush, which both keep, for the same absent reader.
- **No fsync at all.** Defensible for the reasons above. One flush per trajectory is cheap next to the two the cassette's own files need.
