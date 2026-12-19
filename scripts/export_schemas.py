"""Export JSON Schemas from the contract structs into schemas/.

Usage: python scripts/export_schemas.py [--check]
With --check, exit 1 if any schema file on disk differs from a fresh export.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import msgspec

from flightdeck.contracts.cassette import Manifest, StepRecord
from flightdeck.contracts.faultplan import FaultPlan
from flightdeck.contracts.results import SiteData

ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = ROOT / "schemas"


def _any_json(t: type) -> dict[str, object]:
    """Fields typed ``object`` hold any JSON value."""
    if t is object:
        return {"description": "any JSON value"}
    raise TypeError(f"no JSON Schema for {t!r}")


def _schema(title: str, types: tuple[type, ...]) -> str:
    (refs, components) = msgspec.json.schema_components(
        types, schema_hook=_any_json, ref_template="#/$defs/{name}"
    )
    doc: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": title,
        "$defs": components,
    }
    if len(refs) == 1:
        doc.update(refs[0])
    else:
        doc["oneOf"] = refs
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def exports() -> dict[str, str]:
    return {
        "fault-plan.schema.json": _schema("Flightdeck fault plan", (FaultPlan,)),
        "cassette-manifest.schema.json": _schema("Flightdeck cassette manifest", (Manifest,)),
        "cassette-step.schema.json": _schema("Flightdeck cassette step record", (StepRecord,)),
        "results.schema.json": _schema("Flightdeck results and site data", (SiteData,)),
    }


def main(argv: list[str]) -> int:
    check = "--check" in argv
    stale = []
    for name, text in exports().items():
        path = SCHEMAS / name
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8")
    if stale:
        print("stale schemas (run make schemas): " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
