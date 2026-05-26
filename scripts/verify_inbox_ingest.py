#!/usr/bin/env python3
"""Verify that inbox ingestion changed the Docker database it was meant to change."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def read_state(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_state(path: Path, documents: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"documents": documents}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def update_state(current: int, state_path: Path) -> int:
    state = read_state(state_path)
    previous = int(state.get("documents") or 0)
    write_state(state_path, max(previous, current))
    print(f"Inbox DB guard state updated: documents={max(previous, current)}.")
    return 0


def preflight(current: int, state_path: Path) -> int:
    state = read_state(state_path)
    previous = int(state.get("documents") or 0)
    if previous and current < previous:
        print(
            "Refusing to ingest: Docker DB document count dropped "
            f"from {previous} to {current}. This usually means the Docker volume "
            "or DB target changed. Restore/hydrate the DB before ingesting.",
            file=sys.stderr,
        )
        return 1
    if not previous and current:
        write_state(state_path, current)
    return 0


def inserted_from_log(path: Path) -> int:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return sum(int(item.get("documents_inserted") or 0) for item in payload.get("results") or [])


def verify(before: int, after: int, log_path: Path, state_path: Path) -> int:
    inserted = inserted_from_log(log_path)
    delta = after - before
    if inserted > max(delta, 0):
        print(
            "Inbox ingestion verification failed: ingest log reports "
            f"{inserted} inserted documents, but Docker DB document count changed "
            f"from {before} to {after}. The command may have targeted a different DB.",
            file=sys.stderr,
        )
        return 1
    state = read_state(state_path)
    previous = int(state.get("documents") or 0)
    write_state(state_path, max(previous, after))
    print(f"Inbox DB verification OK: documents {before} -> {after}, inserted={inserted}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default="data/db-guard-state.json")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--current", type=int)
    parser.add_argument("--before", type=int)
    parser.add_argument("--after", type=int)
    parser.add_argument("--log")
    args = parser.parse_args()

    state_path = Path(args.state)
    if args.update:
        if args.current is None:
            parser.error("--update requires --current")
        return update_state(args.current, state_path)

    if args.preflight:
        if args.current is None:
            parser.error("--preflight requires --current")
        return preflight(args.current, state_path)

    if args.before is None or args.after is None or not args.log:
        parser.error("verification requires --before, --after, and --log")
    return verify(args.before, args.after, Path(args.log), state_path)


if __name__ == "__main__":
    raise SystemExit(main())
