#!/usr/bin/env python3
"""Commit and push the shared Research Memory theme pack."""

from __future__ import annotations

import argparse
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


def theme_pack_repo_path(base_dir: Path, repo_dir: Path, pack_path: Path) -> Path:
    absolute = pack_path if pack_path.is_absolute() else base_dir / pack_path
    absolute = absolute.resolve()
    expected_pack = (base_dir / "shared" / "themes" / "theme-pack.json").resolve()
    if absolute != expected_pack:
        raise ValueError(f"Refusing to share non-theme-pack path: {pack_path}")
    if not absolute.exists():
        raise FileNotFoundError(f"Theme pack does not exist: {absolute}")
    return absolute.relative_to(repo_dir.resolve())


def ensure_branch(repo_dir: Path, branch: str) -> None:
    current = run_git(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"], capture=True)
    if current != branch:
        raise RuntimeError(
            f"Refusing to push shared themes to {branch!r} while on branch {current!r}."
        )


def ensure_no_staged_changes(repo_dir: Path) -> None:
    staged = run_git(repo_dir, ["diff", "--cached", "--name-only"], capture=True)
    if staged:
        raise RuntimeError(
            "Refusing to auto-commit because files are already staged:\n" + staged
        )


def has_worktree_change(repo_dir: Path, repo_path: Path) -> bool:
    status = run_git(
        repo_dir,
        ["status", "--short", "--", repo_path.as_posix()],
        capture=True,
    )
    return bool(status.strip())


def has_staged_changes(repo_dir: Path) -> bool:
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "--cached", "--quiet"],
        check=False,
    )
    return completed.returncode == 1


def default_commit_message() -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"Share research theme pack from {stamp}"


def commit_and_push_theme_pack(
    *,
    repo_dir: Path,
    repo_path: Path,
    remote: str,
    branch: str,
    message: str,
    dry_run: bool = False,
) -> int:
    if not has_worktree_change(repo_dir, repo_path):
        print("Shared theme pack is already committed; nothing to push.")
        return 0

    print("Shared theme pack to push:")
    print(f"- {repo_path.as_posix()}")

    ensure_branch(repo_dir, branch)
    ensure_no_staged_changes(repo_dir)
    if dry_run:
        print("Dry run only; no git commit or push was made.")
        return 0

    run_git(repo_dir, ["add", "--", repo_path.as_posix()])
    if not has_staged_changes(repo_dir):
        print("Shared theme pack is already committed; nothing to push.")
        return 0

    run_git(repo_dir, ["commit", "-m", message])
    run_git(repo_dir, ["pull", "--rebase", "--autostash", remote, branch])
    run_git(repo_dir, ["push", remote, branch])
    print(f"Committed and pushed shared theme pack to {remote}/{branch}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-dir", default=".", help="Research Memory directory.")
    parser.add_argument(
        "--pack",
        default="shared/themes/theme-pack.json",
        help="Theme pack path, relative to Research Memory by default.",
    )
    parser.add_argument("--remote", default="origin", help="Git remote to push.")
    parser.add_argument("--branch", default="main", help="Git branch to push.")
    parser.add_argument("--message", help="Commit message.")
    parser.add_argument("--dry-run", action="store_true", help="List without committing.")
    args = parser.parse_args()

    base_dir = Path(args.base_dir).resolve()
    repo_dir = repo_root_for(base_dir)
    try:
        repo_path = theme_pack_repo_path(base_dir, repo_dir, Path(args.pack))
        return commit_and_push_theme_pack(
            repo_dir=repo_dir,
            repo_path=repo_path,
            remote=args.remote,
            branch=args.branch,
            message=args.message or default_commit_message(),
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print(f"Shared theme auto-share failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
