"""Seed databases, built from code so no binary fixture is ever committed.

The same task id always gives a byte-identical file. The file is written next to
``dest`` and renamed over it, so a reader never sees a half-written database.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from flightdeck_subjects.servers import calendar, catalog, refunds
from flightdeck_subjects.tasks import SEEDS, get_task
from flightdeck_subjects.tasks.spec import SeedData

SCHEMAS: Final[Mapping[str, str]] = {
    "refunds": refunds.SCHEMA,
    "catalog": catalog.SCHEMA,
    "calendar": calendar.SCHEMA,
}


def build_seed(task_id: str, dest: Path) -> None:
    """Write the seed database of ``task_id`` to ``dest`` atomically."""
    subject = get_task(task_id).subject
    tmp = dest.with_name(f".{dest.name}.seed-tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        _fill(conn, SCHEMAS[subject], SEEDS[subject])
        conn.commit()
    finally:
        conn.close()
    tmp.replace(dest)


def _fill(conn: sqlite3.Connection, schema: str, seed: SeedData) -> None:
    conn.executescript(schema)
    conn.execute("INSERT INTO meta VALUES ('now_ms', ?)", (seed.now_ms,))
    for table, rows in seed.tables.items():
        for row in rows:
            columns = ", ".join(f'"{name}"' for name in row)
            marks = ", ".join("?" for _ in row)
            conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))  # noqa: S608
