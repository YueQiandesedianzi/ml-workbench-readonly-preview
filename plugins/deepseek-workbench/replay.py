"""Controlled adapter for the workbench's own frontend/server.py.

Only the six names published by server.CASE_META are accepted. This script
imports reconstruct_case; it never starts HTTP, executes prototypes mutates events.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

MAX_EVENT_BYTES = 2 * 1024 * 1024
ALLOWED_SUFFIXES = {".jsonl"}


class ReplayError(Exception):
    """An expected, safe-to-display configuration or input error."""


def resolve_root(value: str) -> Path:
    if not value:
        raise ReplayError("Set workbenchRoot to the ML workbench project directory.")
    try:
        root = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ReplayError(f"The configured workbench root is unavailable: {exc}") from exc
    if not root.is_dir():
        raise ReplayError("workbenchRoot must be an existing directory.")
    backend = root / "frontend" / "server.py"
    if not backend.is_file():
        raise ReplayError("workbenchRoot does not contain frontend/server.py.")
    return root


def load_backend(root: Path):
    """Load exactly the configured project's backend, without writing bytecode."""
    path = root / "frontend" / "server.py"
    if path.resolve(strict=True) != path:
        raise ReplayError("The replay backend must not be a symbolic link.")
    if path.stat().st_size > 256 * 1024:
        raise ReplayError("The replay backend is unexpectedly large.")
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("_ml_workbench_hosted_replay", path)
    if spec is None or spec.loader is None:
        raise ReplayError("Cannot load frontend/server.py.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "reconstruct_case", None)):
        raise ReplayError("frontend/server.py does not export reconstruct_case(events).")
    return module


def events_for(root: Path, backend, filename: str) -> list[dict]:
    if filename not in {item.get("file") for item in backend.CASE_META}:
        raise ReplayError("Unknown case. Select one of the six curated event logs.")
    if Path(filename).suffix not in ALLOWED_SUFFIXES:
        raise ReplayError("Only curated JSONL snapshots are supported.")
    path = root / filename
    if path.resolve(strict=True) != path or path.parent != root:
        raise ReplayError("A curated event log must be a regular file directly in workbenchRoot.")
    if not path.is_file() or path.stat().st_size > MAX_EVENT_BYTES:
        raise ReplayError(f"The case is missing or exceeds {MAX_EVENT_BYTES} bytes: {filename}")
    events = backend.parse_events(path)
    if len(events) > 4096:
        raise ReplayError("The case has too many events for the read-only preview.")
    return events


def summary(backend, events: list[dict], data: dict, meta: dict) -> dict:
    best = None
    for round_data in data["rounds"]:
        for run in round_data["runs"]:
            for key, value in run["metrics"].items():
                # bool is an int subclass but is not a score.
                if type(value) in (int, float) and not key.startswith("n_feature") and not key.endswith("_std"):
                    if best is None or value > best[1]:
                        best = (key, value)
    return {
        "file": meta["file"],
        "title": meta["title"],
        "desc": meta["desc"],
        "exists": True,
        "events_count": len(events),
        "rounds": len(data["rounds"]),
        "best": {"key": best[0], "value": round(best[1], 4)} if best else None,
    }


def replay(root_value: str, selected: str | None) -> dict:
    root = resolve_root(root_value)
    backend = load_backend(root)
    if selected is not None:
        events = events_for(root, backend, selected)
        data = backend.reconstruct_case(events)
        meta = next(item for item in backend.CASE_META if item["file"] == selected)
        data.update({key: meta[key] for key in ("file", "title", "desc")})
        return {"ok": True, "case": data}
    cases = []
    for meta in backend.CASE_META:
        events = events_for(root, backend, meta["file"])
        data = backend.reconstruct_case(events)
        cases.append(summary(backend, events, data, meta))
    return {"ok": True, "cases": cases}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--case")
    args = parser.parse_args()
    try:
        result = replay(args.root, args.case)
    except (ReplayError, OSError, ValueError, KeyError, TypeError) as exc:
        # No traceback or local stack paths are sent to the browser.
        result = {"ok": False, "error": "replay-failed", "message": str(exc)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
