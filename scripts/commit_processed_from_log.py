#!/usr/bin/env python3
"""Commit and push shareable processed evidence files."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def run_git(repo_dir: Path, args: list[str], *, capture: bool = False) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=False,
        capture_output=capture,
        text=True,
    )
    if completed.returncode != 0:
        if completed.stderr:
            sys.stderr.write(completed.stderr)
        if completed.stdout and not capture:
            sys.stderr.write(completed.stdout)
        raise RuntimeError(f"git {' '.join(args)} failed")
    return completed.stdout.strip() if capture else ""


def repo_root_for(base_dir: Path) -> Path:
    output = run_git(base_dir, ["rev-parse", "--show-toplevel"], capture=True)
    return Path(output).resolve()


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def destination_to_repo_path(base_dir: Path, repo_dir: Path, destination: str) -> Path:
    raw_path = Path(destination)
    absolute = raw_path if raw_path.is_absolute() else base_dir / raw_path
    absolute = absolute.resolve()
    processed_root = (base_dir / "data" / "processed").resolve()
    if not is_relative_to(absolute, processed_root):
        raise ValueError(f"Refusing to share non-processed path from ingest log: {destination}")
    if not absolute.exists():
        raise FileNotFoundError(f"Processed file does not exist: {absolute}")
    return absolute.relative_to(repo_dir.resolve())


def processed_paths_from_log(log_path: Path, base_dir: Path, repo_dir: Path) -> list[Path]:
    payload = json.loads(log_path.read_text(encoding="utf-8"))
    paths: list[Path] = []
    seen = set()
    for item in payload.get("results") or []:
        status = str(item.get("status") or "")
        destination = str(item.get("destination_path") or "")
        if not status.startswith("processed") or not destination:
            continue
        repo_path = destination_to_repo_path(base_dir, repo_dir, destination)
        key = repo_path.as_posix()
        if key in seen:
            continue
        seen.add(key)
        paths.append(repo_path)
    return paths


def untracked_processed_paths(base_dir: Path, repo_dir: Path) -> list[Path]:
    """Return untracked, non-ignored files under data/processed."""
    processed_root = (base_dir / "data" / "processed").resolve()
    if not processed_root.exists():
        return []
    processed_repo_path = processed_root.relative_to(repo_dir.resolve()).as_posix()
    output = run_git(
        repo_dir,
        ["ls-files", "--others", "--exclude-standard", "--", processed_repo_path],
        capture=True,
    )
    paths: list[Path] = []
    for line in output.splitlines():
        repo_path = Path(line)
        absolute = (repo_dir / repo_path).resolve()
        if absolute.is_file() and is_relative_to(absolute, processed_root):
            paths.append(repo_path)
    return paths


def merge_paths(*path_groups: list[Path]) -> list[Path]:
    paths: list[Path] = []
    seen = set()
    for group in path_groups:
        for path in group:
            key = path.as_posix()
            if key in seen:
                continue
            seen.add(key)
            paths.append(path)
    return paths


def paths_with_pending_changes(repo_dir: Path, paths: list[Path]) -> list[Path]:
    pending: list[Path] = []
    for path in paths:
        status = run_git(
            repo_dir,
            ["status", "--porcelain", "--", path.as_posix()],
            capture=True,
        )
        if status:
            pending.append(path)
    return pending


def ensure_branch(repo_dir: Path, branch: str) -> None:
    current = run_git(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"], capture=True)
    if current != branch:
        raise RuntimeError(
            f"Refusing to push processed evidence to {branch!r} while on branch {current!r}."
        )


def ensure_no_staged_changes(repo_dir: Path) -> None:
    staged = run_git(repo_dir, ["diff", "--cached", "--name-only"], capture=True)
    if staged:
        raise RuntimeError(
            "Refusing to auto-commit because files are already staged:\n" + staged
        )


def stage_processed_paths(repo_dir: Path, paths: list[Path]) -> None:
    run_git(repo_dir, ["add", "--", *[path.as_posix() for path in paths]])


def has_staged_changes(repo_dir: Path) -> bool:
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "--cached", "--quiet"],
        check=False,
    )
    return completed.returncode == 1


def default_commit_message(paths: list[Path]) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"Share processed evidence from {stamp} ({len(paths)} files)"


def commit_and_push(
    *,
    repo_dir: Path,
    paths: list[Path],
    remote: str,
    branch: str,
    message: str,
    dry_run: bool = False,
) -> int:
    if not paths:
        print("No processed evidence files are ready to share.")
        return 0

    print("Processed evidence files to share:")
    for path in paths:
        print(f"- {path.as_posix()}")

    ensure_branch(repo_dir, branch)
    ensure_no_staged_changes(repo_dir)
    if dry_run:
        print("Dry run only; no git commit or push was made.")
        return 0

    stage_processed_paths(repo_dir, paths)
    if not has_staged_changes(repo_dir):
        print("Processed evidence files are already committed; nothing to push.")
        return 0

    run_git(repo_dir, ["commit", "-m", message])
    run_git(repo_dir, ["pull", "--rebase", "--autostash", remote, branch])
    run_git(repo_dir, ["push", remote, branch])
    print(f"Committed and pushed processed evidence to {remote}/{branch}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True, help="Path to an ingest-inbox JSON log.")
    parser.add_argument("--base-dir", default=".", help="Research Memory directory.")
    parser.add_argument("--remote", default="origin", help="Git remote to push.")
    parser.add_argument("--branch", default="main", help="Git branch to push.")
    parser.add_argument("--message", help="Commit message.")
    parser.add_argument(
        "--skip-untracked-processed",
        action="store_true",
        help="Only share files listed in the ingest log; do not sweep untracked data/processed files.",
    )
    parser.add_argument("--dry-run", action="store_true", help="List files without committing.")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    log_path = Path(args.log)
    if not log_path.is_absolute():
        log_path = base_dir / log_path
    repo_dir = repo_root_for(base_dir)
    log_paths = processed_paths_from_log(log_path.resolve(), base_dir, repo_dir)
    extra_paths = [] if args.skip_untracked_processed else untracked_processed_paths(base_dir, repo_dir)
    paths = paths_with_pending_changes(repo_dir, merge_paths(log_paths, extra_paths))
    message = args.message or default_commit_message(paths)
    try:
        return commit_and_push(
            repo_dir=repo_dir,
            paths=paths,
            remote=args.remote,
            branch=args.branch,
            message=message,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print(f"Processed evidence auto-share failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
