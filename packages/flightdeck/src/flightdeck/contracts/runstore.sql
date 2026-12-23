-- Run store DDL. SQLite, WAL. Applied by flightdeck.runner.store on open.
-- Retention (docs/DESIGN.md, Retention): keep every trial of the last
-- retention.keep_runs_per_suite runs per suite plus every run with baseline = 1;
-- `flightdeck gc` deletes the rest and vacuums.
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    seq         INTEGER NOT NULL UNIQUE,      -- insertion order; retention sorts by it
    suite       TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('record', 'run', 'gate', 'experiment')),
    agent       TEXT NOT NULL,
    model       TEXT NOT NULL,
    provider    TEXT NOT NULL,
    simulated   INTEGER NOT NULL CHECK (simulated IN (0, 1)),
    baseline    INTEGER NOT NULL DEFAULT 0 CHECK (baseline IN (0, 1)),
    status      TEXT NOT NULL CHECK (status IN ('running', 'complete', 'resumable', 'failed')),
    config_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trials (
    run_id                TEXT NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    task                  TEXT NOT NULL,
    fault_plan            TEXT NOT NULL,
    seed                  INTEGER NOT NULL,
    trial                 INTEGER NOT NULL,
    agent                 TEXT NOT NULL,
    verdict               TEXT NOT NULL CHECK (verdict IN ('pass', 'fail', 'diverged', 'errored')),
    checker_passed        INTEGER NOT NULL,
    final_status          TEXT NOT NULL,
    false_confirmation    INTEGER NOT NULL,
    duplicate_side_effect INTEGER NOT NULL,
    policy_violation      INTEGER NOT NULL,
    steps                 INTEGER NOT NULL,
    tool_calls            INTEGER NOT NULL,
    prompt_tokens         INTEGER NOT NULL,
    completion_tokens     INTEGER NOT NULL,
    trajectory_hash       TEXT NOT NULL,
    cassette              TEXT,             -- path relative to the cassette root, if recorded
    error                 TEXT,
    PRIMARY KEY (run_id, agent, task, fault_plan, seed, trial)
);

CREATE INDEX IF NOT EXISTS trials_by_key ON trials (agent, task, fault_plan, seed, trial);

-- Quota ledger (I8). One row per provider, model, window. Failed attempts count.
CREATE TABLE IF NOT EXISTS quota_windows (
    provider     TEXT NOT NULL,
    model        TEXT NOT NULL,
    window_kind  TEXT NOT NULL CHECK (window_kind IN ('minute', 'day')),
    window_start TEXT NOT NULL,             -- UTC, ISO 8601, truncated to the window
    requests     INTEGER NOT NULL DEFAULT 0,
    tokens       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, model, window_kind, window_start)
);

CREATE TABLE IF NOT EXISTS quota_reservations (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    provider         TEXT NOT NULL,
    model            TEXT NOT NULL,
    estimated_tokens INTEGER NOT NULL,
    minute_start     TEXT NOT NULL,
    day_start        TEXT NOT NULL,
    settled          INTEGER NOT NULL DEFAULT 0
);

-- Every reservation deletes the settled ones of earlier days.
CREATE INDEX IF NOT EXISTS quota_reservations_day ON quota_reservations (day_start);

-- Resumable runs: the next trial index to execute and opaque runner state.
CREATE TABLE IF NOT EXISTS checkpoints (
    run_id     TEXT PRIMARY KEY REFERENCES runs (run_id) ON DELETE CASCADE,
    next_index INTEGER NOT NULL,
    state_json TEXT NOT NULL
);
