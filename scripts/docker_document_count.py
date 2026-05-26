#!/usr/bin/env python3
"""Print the document count from the Docker Postgres database."""

from __future__ import annotations

import shutil
import subprocess
import sys


def compose_command() -> list[str]:
    if shutil.which("docker-compose"):
        return ["docker-compose"]
    return ["docker", "compose"]


def main() -> int:
    command = [
        *compose_command(),
        "exec",
        "-T",
        "db",
        "psql",
        "-U",
        "research_memory",
        "-d",
        "research_memory",
        "-At",
        "-c",
        "SELECT count(*) FROM public.documents;",
    ]
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        sys.stderr.write(result.stderr or result.stdout)
        return result.returncode
    value = result.stdout.strip()
    if not value.isdigit():
        sys.stderr.write(f"Unexpected document count output: {value!r}\n")
        return 1
    print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
