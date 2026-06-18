"""Sync shared processed evidence from git into the local database."""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from psycopg import Connection

from .parsers import is_x_article_markdown_file
from .store import (
    IngestionResult,
    ingest_markdown_file,
    ingest_newsletter_email_file,
    ingest_newsletter_markdown_file,
    ingest_pdf_file,
    ingest_tweet_file,
    ingest_x_article_markdown_file,
)

DEFAULT_SHARED_SYNC_STATE_PATH = Path("data/shared-sync-state.json")
PROCESSED_PREFIX = Path("data/processed")

GitRunner = Callable[[Path, list[str]], str]
BeforeIngestHook = Callable[[], None]


@dataclass(frozen=True)
class SharedEvidenceFileResult:
    relative_path: str
    status: str
    evidence_kind: str = ""
    sha256: str = ""
    documents_seen: int = 0
    documents_inserted: int = 0
    documents_updated: int = 0
    mentions_created: int = 0
    entities_seen: int = 0
    article_link_candidates: list[dict] = field(default_factory=list)
    reason: str = ""
    error: str = ""


@dataclass(frozen=True)
class SharedEvidenceIngestionResult:
    before_ref: str
    after_ref: str
    pulled: bool
    state_path: str
    candidate_files: int
    files_ingested: int
    files_skipped: int
    files_failed: int
    results: list[SharedEvidenceFileResult] = field(default_factory=list)


def run_git(repo_dir: Path, args: list[str]) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def current_git_ref(repo_dir: Path, runner: GitRunner = run_git) -> str:
    return runner(repo_dir, ["rev-parse", "HEAD"]).strip()


def current_branch(repo_dir: Path, runner: GitRunner = run_git) -> str:
    return runner(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()


def ensure_branch(repo_dir: Path, branch: str, runner: GitRunner = run_git) -> None:
    active = current_branch(repo_dir, runner)
    if active != branch:
        raise RuntimeError(f"Shared evidence sync expects branch {branch!r}; current branch is {active!r}.")


def pull_ff_only(
    repo_dir: Path,
    *,
    remote: str = "origin",
    branch: str = "main",
    runner: GitRunner = run_git,
) -> None:
    ensure_branch(repo_dir, branch, runner)
    runner(repo_dir, ["pull", "--ff-only", remote, branch])


def git_changed_processed_files(
    repo_dir: Path,
    before_ref: str,
    after_ref: str,
    runner: GitRunner = run_git,
) -> list[Path]:
    if before_ref == after_ref:
        return []
    output = runner(
        repo_dir,
        [
            "diff",
            "--name-only",
            "--diff-filter=AMR",
            before_ref,
            after_ref,
            "--",
            str(PROCESSED_PREFIX),
        ],
    )
    return [Path(line.strip()) for line in output.splitlines() if line.strip()]


def git_tracked_processed_files(repo_dir: Path, runner: GitRunner = run_git) -> list[Path]:
    output = runner(repo_dir, ["ls-files", str(PROCESSED_PREFIX)])
    return [Path(line.strip()) for line in output.splitlines() if line.strip()]


def local_processed_files(repo_dir: Path) -> list[Path]:
    processed_dir = repo_dir / PROCESSED_PREFIX
    if not processed_dir.exists():
        return []
    paths: list[Path] = []
    for folder, suffixes in {
        "tweets": {".json"},
        "articles": {".md", ".markdown"},
        "pdfs": {".pdf"},
        "newsletters": {".eml", ".md", ".markdown"},
    }.items():
        folder_path = processed_dir / folder
        if not folder_path.exists():
            continue
        paths.extend(
            path.relative_to(repo_dir)
            for path in sorted(folder_path.iterdir())
            if path.is_file() and path.suffix.lower() in suffixes
        )
    return paths


def load_sync_state(path: Path) -> dict:
    if not path.exists():
        return {"files": {}}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload.get("files"), dict):
        payload["files"] = {}
    return payload


def save_sync_state(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def processed_file_kind(relative_path: Path, absolute_path: Optional[Path] = None) -> Optional[str]:
    parts = relative_path.parts
    if len(parts) < 4 or Path(*parts[:2]) != PROCESSED_PREFIX:
        return None
    folder = parts[2]
    suffix = relative_path.suffix.lower()
    if folder == "tweets" and suffix == ".json":
        return "tweet"
    if folder == "articles" and suffix in {".md", ".markdown"}:
        if absolute_path and is_x_article_markdown_file(absolute_path):
            return "x_article"
        return "article_markdown"
    if folder == "pdfs" and suffix == ".pdf":
        return "pdf"
    if folder == "newsletters" and suffix == ".eml":
        return "newsletter_email"
    if folder == "newsletters" and suffix in {".md", ".markdown"}:
        return "newsletter_markdown"
    return None


def unique_ordered_paths(paths: Iterable[Path]) -> list[Path]:
    seen = set()
    ordered: list[Path] = []
    for path in paths:
        normalized = Path(path)
        key = normalized.as_posix()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(normalized)
    return ordered


def state_has_content_hash(state: dict, sha256: str) -> bool:
    for record in state.get("files", {}).values():
        if record.get("sha256") == sha256:
            return True
    return False


def should_ingest_file(
    repo_dir: Path,
    relative_path: Path,
    state: dict,
) -> tuple[bool, SharedEvidenceFileResult]:
    absolute_path = repo_dir / relative_path
    kind = processed_file_kind(relative_path, absolute_path)
    if not kind:
        return False, SharedEvidenceFileResult(
            relative_path=relative_path.as_posix(),
            status="skipped",
            reason="unsupported_processed_file",
        )
    if not absolute_path.exists():
        return False, SharedEvidenceFileResult(
            relative_path=relative_path.as_posix(),
            status="skipped",
            evidence_kind=kind,
            reason="missing_file",
        )
    digest = file_sha256(absolute_path)
    record = state.get("files", {}).get(relative_path.as_posix())
    if record and record.get("sha256") == digest:
        return False, SharedEvidenceFileResult(
            relative_path=relative_path.as_posix(),
            status="skipped",
            evidence_kind=kind,
            sha256=digest,
            reason="same_path_and_content_already_synced",
        )
    if state_has_content_hash(state, digest):
        return False, SharedEvidenceFileResult(
            relative_path=relative_path.as_posix(),
            status="skipped",
            evidence_kind=kind,
            sha256=digest,
            reason="same_content_already_synced",
        )
    return True, SharedEvidenceFileResult(
        relative_path=relative_path.as_posix(),
        status="pending",
        evidence_kind=kind,
        sha256=digest,
    )


def ingest_processed_file(
    conn: Connection,
    repo_dir: Path,
    pending: SharedEvidenceFileResult,
) -> SharedEvidenceFileResult:
    path = repo_dir / pending.relative_path
    if pending.evidence_kind == "tweet":
        ingestion = ingest_tweet_file(conn, path)
    elif pending.evidence_kind == "article_markdown":
        ingestion = ingest_markdown_file(conn, path)
    elif pending.evidence_kind == "x_article":
        ingestion = ingest_x_article_markdown_file(conn, path)
    elif pending.evidence_kind == "pdf":
        ingestion = ingest_pdf_file(conn, path)
    elif pending.evidence_kind == "newsletter_email":
        ingestion = ingest_newsletter_email_file(conn, path)
    elif pending.evidence_kind == "newsletter_markdown":
        ingestion = ingest_newsletter_markdown_file(conn, path)
    else:
        raise ValueError(f"Unsupported evidence kind: {pending.evidence_kind}")
    return result_from_ingestion(pending, ingestion)


def result_from_ingestion(
    pending: SharedEvidenceFileResult,
    ingestion: IngestionResult,
) -> SharedEvidenceFileResult:
    return SharedEvidenceFileResult(
        relative_path=pending.relative_path,
        status="ingested",
        evidence_kind=pending.evidence_kind,
        sha256=pending.sha256,
        documents_seen=ingestion.documents_seen,
        documents_inserted=ingestion.documents_inserted,
        documents_updated=ingestion.documents_updated,
        mentions_created=ingestion.mentions_created,
        entities_seen=ingestion.entities_seen,
        article_link_candidates=ingestion.article_link_candidates,
    )


def record_synced_file(state: dict, result: SharedEvidenceFileResult) -> None:
    state.setdefault("files", {})[result.relative_path] = {
        "sha256": result.sha256,
        "evidence_kind": result.evidence_kind,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "documents_seen": result.documents_seen,
        "documents_inserted": result.documents_inserted,
        "documents_updated": result.documents_updated,
    }


def sync_shared_processed_evidence(
    conn: Connection,
    *,
    repo_dir: Path,
    base_dir: Path,
    remote: str = "origin",
    branch: str = "main",
    state_path: Optional[Path] = None,
    skip_pull: bool = False,
    all_files: bool = False,
    include_untracked: bool = False,
    runner: GitRunner = run_git,
    before_ingest: Optional[BeforeIngestHook] = None,
) -> SharedEvidenceIngestionResult:
    repo_dir = repo_dir.resolve()
    base_dir = base_dir.resolve()
    state_file = state_path or base_dir / DEFAULT_SHARED_SYNC_STATE_PATH
    state_existed = state_file.exists()
    state = load_sync_state(state_file)
    before_ref = current_git_ref(repo_dir, runner)
    if skip_pull:
        after_ref = before_ref
    else:
        pull_ff_only(repo_dir, remote=remote, branch=branch, runner=runner)
        after_ref = current_git_ref(repo_dir, runner)
    if before_ingest:
        before_ingest()
    if all_files or not state_existed:
        candidates = git_tracked_processed_files(repo_dir, runner)
    else:
        candidates = git_changed_processed_files(repo_dir, before_ref, after_ref, runner)
    if include_untracked:
        candidates = [*candidates, *local_processed_files(repo_dir)]

    results: list[SharedEvidenceFileResult] = []
    for relative_path in unique_ordered_paths(candidates):
        should_ingest, pending = should_ingest_file(repo_dir, relative_path, state)
        if not should_ingest:
            results.append(pending)
            continue
        try:
            ingested = ingest_processed_file(conn, repo_dir, pending)
            record_synced_file(state, ingested)
            results.append(ingested)
        except Exception as exc:
            conn.rollback()
            results.append(
                SharedEvidenceFileResult(
                    relative_path=pending.relative_path,
                    status="failed",
                    evidence_kind=pending.evidence_kind,
                    sha256=pending.sha256,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
        else:
            conn.commit()

    save_sync_state(state_file, state)
    return SharedEvidenceIngestionResult(
        before_ref=before_ref,
        after_ref=after_ref,
        pulled=not skip_pull,
        state_path=str(state_file),
        candidate_files=len(candidates),
        files_ingested=sum(1 for result in results if result.status == "ingested"),
        files_skipped=sum(1 for result in results if result.status == "skipped"),
        files_failed=sum(1 for result in results if result.status == "failed"),
        results=results,
    )


def result_to_dict(result: SharedEvidenceIngestionResult) -> dict:
    return asdict(result)
