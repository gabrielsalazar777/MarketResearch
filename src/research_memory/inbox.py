"""Inbox ingestion workflow."""

from __future__ import annotations

import shutil
import traceback
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from psycopg import Connection

from .parsers import (
    is_x_article_markdown_file,
    parse_newsletter_email_file,
    parse_x_article_export_file,
    write_newsletter_markdown_file,
    write_x_article_markdown_file,
)
from .store import (
    IngestionResult,
    ingest_markdown_file,
    ingest_newsletter_markdown_file,
    ingest_pdf_file,
    ingest_tweet_file,
    ingest_x_article_markdown_file,
)


@dataclass(frozen=True)
class InboxFileResult:
    source_path: str
    destination_path: str
    status: str
    documents_seen: int = 0
    documents_inserted: int = 0
    documents_updated: int = 0
    mentions_created: int = 0
    entities_seen: int = 0
    sanitized: bool = False
    sanitize_email_replacements: int = 0
    sanitize_url_replacements: int = 0
    sanitize_dropped_headers: int = 0
    article_link_candidates: List[dict] = field(default_factory=list)
    error: str = ""


@dataclass(frozen=True)
class InboxIngestionResult:
    files_seen: int
    files_succeeded: int
    files_failed: int
    log_path: str = ""
    results: List[InboxFileResult] = field(default_factory=list)


def ensure_inbox_dirs(base_dir: Path) -> None:
    (base_dir / "inbox" / "tweets").mkdir(parents=True, exist_ok=True)
    (base_dir / "inbox" / "articles").mkdir(parents=True, exist_ok=True)
    (base_dir / "inbox" / "pdfs").mkdir(parents=True, exist_ok=True)
    (base_dir / "inbox" / "newsletters").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "processed" / "tweets").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "processed" / "articles").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "processed" / "pdfs").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "processed" / "newsletters").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "failed" / "tweets").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "failed" / "articles").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "failed" / "pdfs").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "failed" / "newsletters").mkdir(parents=True, exist_ok=True)
    (base_dir / "data" / "logs").mkdir(parents=True, exist_ok=True)


def ensure_personal_inbox_dirs(base_dir: Path) -> None:
    for folder in ("tweets", "articles", "pdfs", "newsletters"):
        (base_dir / "inbox" / "personal" / folder).mkdir(parents=True, exist_ok=True)
        (base_dir / "data" / "processed" / "personal" / folder).mkdir(
            parents=True,
            exist_ok=True,
        )
        (base_dir / "data" / "failed" / "personal" / folder).mkdir(
            parents=True,
            exist_ok=True,
        )
    (base_dir / "data" / "logs").mkdir(parents=True, exist_ok=True)


def unique_destination(folder: Path, source: Path, stamp: str) -> Path:
    candidate = folder / f"{stamp}-{source.name}"
    if not candidate.exists():
        return candidate
    stem = source.stem
    suffix = source.suffix
    counter = 2
    while True:
        candidate = folder / f"{stamp}-{stem}-{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def move_file(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))
    return destination


def newsletter_markdown_source(source: Path) -> Path:
    return source.with_suffix(".md")


def x_article_markdown_source(source: Path) -> Path:
    return source.with_suffix(".md")


def article_ingest_kind_and_func(
    source: Path,
) -> tuple[str, Callable[[Connection, Path], IngestionResult]]:
    if is_x_article_markdown_file(source):
        return "x_article", ingest_x_article_markdown_file
    return "article_markdown", ingest_markdown_file


def process_newsletter_email(
    conn: Connection,
    source: Path,
    processed_dir: Path,
    stamp: str,
) -> tuple[IngestionResult, Path, dict]:
    newsletter = parse_newsletter_email_file(source)
    destination = unique_destination(
        processed_dir,
        newsletter_markdown_source(source),
        stamp,
    )
    write_newsletter_markdown_file(
        newsletter,
        destination,
        original_filename=source.name,
    )
    try:
        ingestion = ingest_newsletter_markdown_file(conn, destination)
    except Exception:
        if destination.exists():
            destination.unlink()
        raise
    source.unlink()
    sanitization = newsletter.metadata.get("cleaning", {}).get("artifact_sanitization", {})
    return ingestion, destination, {
        "sanitized": True,
        "sanitize_email_replacements": int(sanitization.get("email_replacements") or 0),
        "sanitize_url_replacements": int(sanitization.get("url_replacements") or 0),
        "sanitize_dropped_headers": 0,
    }


def process_x_article_export(
    conn: Connection,
    source: Path,
    processed_dir: Path,
    stamp: str,
) -> tuple[IngestionResult, Path, dict]:
    article = parse_x_article_export_file(source)
    destination = unique_destination(
        processed_dir,
        x_article_markdown_source(source),
        stamp,
    )
    write_x_article_markdown_file(
        article,
        destination,
        original_filename=source.name,
    )
    try:
        ingestion = ingest_x_article_markdown_file(conn, destination)
    except Exception:
        if destination.exists():
            destination.unlink()
        raise
    source.unlink()
    return ingestion, destination, {}


def process_regular_file(
    conn: Connection,
    source: Path,
    processed_dir: Path,
    stamp: str,
    ingest_func: Callable[[Connection, Path], IngestionResult],
) -> tuple[IngestionResult, Path, dict]:
    ingestion = ingest_func(conn, source)
    destination = unique_destination(processed_dir, source, stamp)
    move_file(source, destination)
    return ingestion, destination, {}


def inbox_file_specs(
    *,
    inbox_root: Path,
    processed_root: Path,
    failed_root: Path,
) -> list[tuple[Path, str, Path, Path, Optional[Callable[[Connection, Path], IngestionResult]]]]:
    tweet_inbox_dir = inbox_root / "tweets"
    article_inbox_dir = inbox_root / "articles"
    pdf_inbox_dir = inbox_root / "pdfs"
    newsletter_inbox_dir = inbox_root / "newsletters"
    files = []
    files.extend(
        (
            source,
            "tweet",
            processed_root / "tweets",
            failed_root / "tweets",
            ingest_tweet_file,
        )
        for source in sorted(tweet_inbox_dir.glob("*.json"))
    )
    files.extend(
        (
            source,
            source_kind,
            processed_root / "articles",
            failed_root / "articles",
            ingest_func,
        )
        for source in sorted(article_inbox_dir.glob("*.md"))
        for source_kind, ingest_func in [article_ingest_kind_and_func(source)]
    )
    files.extend(
        (
            source,
            source_kind,
            processed_root / "articles",
            failed_root / "articles",
            ingest_func,
        )
        for source in sorted(article_inbox_dir.glob("*.markdown"))
        for source_kind, ingest_func in [article_ingest_kind_and_func(source)]
    )
    files.extend(
        (
            source,
            "x_article",
            processed_root / "articles",
            failed_root / "articles",
            None,
        )
        for source in sorted(article_inbox_dir.glob("*.json"))
    )
    files.extend(
        (
            source,
            "pdf",
            processed_root / "pdfs",
            failed_root / "pdfs",
            ingest_pdf_file,
        )
        for source in sorted(pdf_inbox_dir.glob("*.pdf"))
    )
    files.extend(
        (
            source,
            "newsletter_email",
            processed_root / "newsletters",
            failed_root / "newsletters",
            None,
        )
        for source in sorted(newsletter_inbox_dir.glob("*.eml"))
    )
    return files


def ingest_file_specs(
    conn: Connection,
    *,
    files: list[tuple[Path, str, Path, Path, Optional[Callable[[Connection, Path], IngestionResult]]]],
    logs_dir: Path,
    log_prefix: str,
) -> InboxIngestionResult:
    results: List[InboxFileResult] = []
    run_stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    for source, source_kind, processed_dir, failed_dir, ingest_func in files:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        created_destination: Optional[Path] = None
        try:
            if source_kind == "newsletter_email":
                ingestion, destination, sanitize_counts = process_newsletter_email(
                    conn,
                    source,
                    processed_dir,
                    stamp,
                )
                created_destination = destination
            elif source_kind == "x_article" and source.suffix.lower() == ".json":
                ingestion, destination, sanitize_counts = process_x_article_export(
                    conn,
                    source,
                    processed_dir,
                    stamp,
                )
                created_destination = destination
            else:
                assert ingest_func is not None
                ingestion, destination, sanitize_counts = process_regular_file(
                    conn,
                    source,
                    processed_dir,
                    stamp,
                    ingest_func,
                )
            results.append(
                InboxFileResult(
                    source_path=str(source),
                    destination_path=str(destination),
                    status=f"processed:{source_kind}",
                    documents_seen=ingestion.documents_seen,
                    documents_inserted=ingestion.documents_inserted,
                    documents_updated=ingestion.documents_updated,
                    mentions_created=ingestion.mentions_created,
                    entities_seen=ingestion.entities_seen,
                    article_link_candidates=ingestion.article_link_candidates,
                    **sanitize_counts,
                )
            )
        except Exception as exc:  # pragma: no cover - exercised in manual runs
            if created_destination and created_destination.exists():
                created_destination.unlink()
            destination = unique_destination(failed_dir, source, stamp)
            move_file(source, destination)
            error_path = destination.with_suffix(destination.suffix + ".error.txt")
            error_path.write_text(
                f"{type(exc).__name__}: {exc}\n\n{traceback.format_exc()}",
                encoding="utf-8",
            )
            results.append(
                InboxFileResult(
                    source_path=str(source),
                    destination_path=str(destination),
                    status=f"failed:{source_kind}",
                    error=f"{type(exc).__name__}: {exc}",
                )
            )

    succeeded = sum(1 for result in results if result.status.startswith("processed"))
    failed = sum(1 for result in results if result.status.startswith("failed"))
    result = InboxIngestionResult(
        files_seen=len(files),
        files_succeeded=succeeded,
        files_failed=failed,
        log_path=str(logs_dir / f"{log_prefix}-{run_stamp}.json"),
        results=results,
    )
    logs_dir.mkdir(parents=True, exist_ok=True)
    Path(result.log_path).write_text(
        json.dumps(asdict(result), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return result


def ingest_inbox(conn: Connection, base_dir: Path) -> InboxIngestionResult:
    """Ingest all supported files in shared inbox/ and move them by outcome."""
    ensure_inbox_dirs(base_dir)
    return ingest_file_specs(
        conn,
        files=inbox_file_specs(
            inbox_root=base_dir / "inbox",
            processed_root=base_dir / "data" / "processed",
            failed_root=base_dir / "data" / "failed",
        ),
        logs_dir=base_dir / "data" / "logs",
        log_prefix="ingest-inbox",
    )


def ingest_personal_inbox(conn: Connection, base_dir: Path) -> InboxIngestionResult:
    """Ingest local-only personal evidence without entering shared processed folders."""
    ensure_personal_inbox_dirs(base_dir)
    return ingest_file_specs(
        conn,
        files=inbox_file_specs(
            inbox_root=base_dir / "inbox" / "personal",
            processed_root=base_dir / "data" / "processed" / "personal",
            failed_root=base_dir / "data" / "failed" / "personal",
        ),
        logs_dir=base_dir / "data" / "logs",
        log_prefix="ingest-personal-inbox",
    )
