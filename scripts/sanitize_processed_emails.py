#!/usr/bin/env python3
"""Sanitize processed newsletter emails before committing shared artifacts."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "src"))

from research_memory.email_sanitizer import main  # noqa: E402


if __name__ == "__main__":
    default_newsletter_dir = PROJECT_DIR / "data" / "processed" / "newsletters"
    args = sys.argv[1:]
    if not any(not arg.startswith("-") for arg in args):
        args.append(str(default_newsletter_dir))
    raise SystemExit(main(args))
