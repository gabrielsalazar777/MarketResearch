"""Command-line interface for Research Evidence Memory."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Dict, Iterable, List, Optional

from psycopg.errors import UndefinedTable

from .cleaning import clean_tweet_records, load_json, write_json
from .config import (
    embedding_batch_size,
    embedding_dimensions,
    embedding_model,
    env_value,
    translation_batch_size,
    translation_model,
)
from .db import connect, ping
from .email_sanitizer import sanitize_eml_file
from .embeddings import OpenAIEmbeddingClient
from .gmail import (
    DEFAULT_GMAIL_MAX_RESULTS,
    DEFAULT_GMAIL_QUERY,
    sync_gmail_newsletters,
)
from .graph import (
    add_research_edge,
    add_theme_ticker_membership,
    graph_neighborhood,
    mark_research_edge,
    resolve_node,
    sync_age_graph,
    theme_members,
)
from .inbox import ensure_inbox_dirs, ensure_personal_inbox_dirs, ingest_inbox, ingest_personal_inbox
from .language import LANGUAGE_BUCKETS, TRANSLATABLE_LANGUAGE_BUCKETS
from .migrations import apply_migrations, migration_files
from .parsers import is_x_article_markdown_file
from .quality import DEFAULT_SCORER_VERSION
from .shared_sync import result_to_dict, sync_shared_processed_evidence
from .store import (
    create_theme,
    detect_missing_languages,
    embed_missing_chunks,
    embed_missing_translations,
    hybrid_search_documents,
    ingest_markdown_file,
    ingest_newsletter_email_file,
    ingest_newsletter_markdown_file,
    ingest_pdf_file,
    ingest_tweet_file,
    ingest_x_article_markdown_file,
    list_themes,
    mark_document_quality,
    search_documents_window,
    score_documents_quality,
    source_account_documents,
    theme_documents,
    ticker_documents,
    translate_missing_chunks,
)
from .theme_exchange import (
    DEFAULT_THEME_PACK_PATH,
    apply_theme_pack_delta,
    diff_theme_packs,
    format_theme_delta,
    load_theme_pack,
    merge_pack,
    theme_pack_from_db,
    write_theme_pack,
)
from .translation import DEFAULT_TRANSLATION_PROMPT_VERSION, OpenAITranslationClient


QUERY_SCHEMA_COMMANDS = {
    "create-theme",
    "hybrid-search",
    "list-themes",
    "search",
    "source",
    "theme",
    "theme-add-ticker",
    "theme-export",
    "theme-import",
    "theme-members",
    "ticker",
}


class PendingMigrationsError(RuntimeError):
    def __init__(self, pending: List[str]):
        self.pending = pending
        super().__init__(", ".join(pending))


def pending_schema_migrations() -> List[str]:
    expected = [path.name for path in migration_files()]
    if not expected:
        return []

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.schema_migrations') AS table_name")
            row = cur.fetchone() or {}
            if not row.get("table_name"):
                return expected

            cur.execute("SELECT version FROM schema_migrations")
            applied = {item["version"] for item in cur.fetchall()}

    return [version for version in expected if version not in applied]


def ensure_query_schema_current() -> None:
    pending = pending_schema_migrations()
    if pending:
        raise PendingMigrationsError(pending)


def query_schema_hint(pending: Optional[List[str]] = None) -> str:
    lines = [
        "Database schema is behind the current research-memory code.",
        "Run `research-memory migrate` from the repository root, then retry.",
    ]
    if pending:
        preview = ", ".join(pending[:5])
        if len(pending) > 5:
            preview = f"{preview}, ... (+{len(pending) - 5} more)"
        lines.append(f"Pending migrations: {preview}")
    return "\n".join(lines)


def configure_standard_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not reconfigure:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (TypeError, ValueError):
            continue


def print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str, ensure_ascii=False))


def progress_stream(json_mode: bool):
    return sys.stderr if json_mode else sys.stdout


def emit_progress(message: str, *, json_mode: bool = False) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] {message}", file=progress_stream(json_mode), flush=True)


def phase_start(name: str, *, json_mode: bool = False) -> float:
    emit_progress(f"START: {name}", json_mode=json_mode)
    return perf_counter()


def phase_done(
    name: str,
    started_at: float,
    *,
    json_mode: bool = False,
    detail: Optional[str] = None,
) -> None:
    elapsed = perf_counter() - started_at
    suffix = f" | {detail}" if detail else ""
    emit_progress(f"DONE: {name} ({elapsed:.1f}s){suffix}", json_mode=json_mode)


def progress_callback(json_mode: bool):
    return lambda message: emit_progress(message, json_mode=json_mode)


def print_results(results: Iterable[Dict[str, Any]]) -> None:
    found = False
    for index, result in enumerate(results, start=1):
        found = True
        author_handle = result.get("author_handle")
        source = result.get("source") or "unknown"
        author = f"@{author_handle}" if author_handle else source
        posted = result.get("posted_at") or "unknown time"
        print(f"{index}. {author} | {posted}")
        if result.get("title"):
            print(f"   title: {result['title']}")
        print(f"   reason: {result.get('reason_returned')} | directness: {result.get('directness')}")
        if result.get("match_source"):
            print(f"   match_source: {result['match_source']}")
        if result.get("retrieval_modes"):
            print(f"   retrieval: {', '.join(result['retrieval_modes'])}")
        if result.get("matched"):
            print(f"   matched: {result['matched']}")
        if result.get("location"):
            print(f"   location: {result['location']}")
        if result.get("matched_chunk_index") is not None:
            chunk_count = result.get("chunk_count") or "?"
            print(f"   chunk: {result['matched_chunk_index']} of {chunk_count}")
        if result.get("semantic_distance") is not None:
            print(f"   semantic_distance: {result['semantic_distance']:.4f}")
        if result.get("quality_label"):
            score = result.get("quality_score")
            score_text = f"{score:.3f}" if isinstance(score, (int, float)) else str(score)
            print(
                "   quality: "
                f"{result['quality_label']} ({score_text}, {result.get('quality_scorer_kind')})"
            )
        if result.get("url"):
            print(f"   url: {result['url']}")
        print(f"   snippet: {result.get('snippet') or ''}")
        if result.get("translated_snippet"):
            language = result.get("translation_language") or "translated"
            print(f"   {language}_translation: {result['translated_snippet']}")
        if result.get("context_before") or result.get("context_after"):
            before_count = len(result.get("context_before") or [])
            after_count = len(result.get("context_after") or [])
            print(f"   context: {before_count} before, {after_count} after")
        if result.get("full_document_chunks"):
            print(f"   full_document_chunks: {len(result['full_document_chunks'])}")
    if not found:
        print("No results.")


def print_article_link_candidates(candidates: Iterable[Dict[str, Any]], *, indent: str = "") -> None:
    items = list(candidates)
    if not items:
        print(f"{indent}X Article links to review: none found.")
        return
    print(f"{indent}X Article links to review:")
    for item in items:
        link = item.get("article_url") or item.get("tweet_url") or "(no link)"
        author = f"@{item['author_handle']}" if item.get("author_handle") else "unknown author"
        reasons = ", ".join(item.get("reasons") or [])
        print(f"{indent}- {link}")
        print(
            f"{indent}  tweet={item.get('tweet_url') or item.get('tweet_id')} | "
            f"{author} | {item.get('posted_at') or 'unknown time'} | reasons={reasons}"
        )


def article_link_candidates_from_results(results: Iterable[Any]) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    for item in results:
        if isinstance(item, dict):
            item_candidates = item.get("article_link_candidates") or []
        else:
            item_candidates = getattr(item, "article_link_candidates", []) or []
        candidates.extend(dict(candidate) for candidate in item_candidates)
    return candidates


def add_common_result_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=int, default=10, help="Maximum results to return.")
    parser.add_argument("--since", help="Only include documents at or after this timestamp/date.")
    parser.add_argument("--until", help="Only include documents at or before this timestamp/date.")
    parser.add_argument(
        "--context-window",
        type=int,
        default=1,
        help="Sibling chunks to include around each matched chunk for long-form documents.",
    )
    parser.add_argument(
        "--full-document",
        action="store_true",
        help="Return all chunks for each matched parent document.",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON output.")


def parse_datetime_arg(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid datetime/date: {value}. Use YYYY-MM-DD or ISO datetime."
        ) from exc


def default_repo_dir_for_base(base_dir: Path) -> Path:
    resolved = base_dir.resolve()
    if (resolved / ".git").exists():
        return resolved
    if (resolved.parent / ".git").exists():
        return resolved.parent
    return resolved.parent


def cmd_migrate(_: argparse.Namespace) -> int:
    applied = apply_migrations()
    if applied:
        print("Applied migrations:")
        for version in applied:
            print(f"- {version}")
    else:
        print("No migrations to apply.")
    return 0


def cmd_db_health(_: argparse.Namespace) -> int:
    ok = ping()
    print("Database OK" if ok else "Database unavailable")
    return 0 if ok else 1


def cmd_clean_tweets(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    output_path = Path(args.output)
    payload = load_json(input_path)
    cleaned = clean_tweet_records(payload)
    write_json(output_path, cleaned)
    print(f"Wrote {len(cleaned)} cleaned tweets to {output_path}")
    return 0


def cmd_ingest_tweets(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    with connect() as conn:
        result = ingest_tweet_file(conn, input_path)
    print_json(result.__dict__)
    return 0


def cmd_ingest_markdown(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    with connect() as conn:
        if is_x_article_markdown_file(input_path):
            result = ingest_x_article_markdown_file(conn, input_path)
        else:
            result = ingest_markdown_file(conn, input_path)
    print_json(result.__dict__)
    return 0


def cmd_ingest_pdf(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    with connect() as conn:
        result = ingest_pdf_file(conn, input_path)
    print_json(result.__dict__)
    return 0


def cmd_ingest_newsletter(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    with connect() as conn:
        if input_path.suffix.lower() in {".md", ".markdown"}:
            result = ingest_newsletter_markdown_file(conn, input_path)
            payload = {
                **result.__dict__,
                "artifact_format": "newsletter_markdown",
                "sanitized": True,
            }
        else:
            result = ingest_newsletter_email_file(conn, input_path)
            sanitize_result = sanitize_eml_file(input_path)
            payload = {
                **result.__dict__,
                "artifact_format": "eml",
                "sanitized": True,
                "sanitize_file_changed": sanitize_result.changed,
                "sanitize_email_replacements": sanitize_result.email_replacements,
                "sanitize_url_replacements": sanitize_result.url_replacements,
                "sanitize_dropped_headers": sanitize_result.dropped_headers,
            }
    print_json(payload)
    return 0


def cmd_embed_chunks(args: argparse.Namespace) -> int:
    model = args.model or embedding_model()
    dimensions = args.dimensions or embedding_dimensions()
    batch_size = args.batch_size or embedding_batch_size()
    provider = OpenAIEmbeddingClient.from_env()
    started_at = phase_start("Embed original chunks", json_mode=True)
    with connect() as conn:
        result = embed_missing_chunks(
            conn,
            provider=provider,
            model=model,
            dimensions=dimensions,
            batch_size=batch_size,
            limit=args.limit,
            ingested_since=parse_datetime_arg(args.ingested_since),
            progress=progress_callback(True),
        )
    phase_done(
        "Embed original chunks",
        started_at,
        json_mode=True,
        detail=f"{result.chunks_embedded}/{result.chunks_seen} embedded, batches={result.batches}",
    )
    print_json(result.__dict__)
    return 0


def cmd_detect_languages(args: argparse.Namespace) -> int:
    with connect() as conn:
        result = detect_missing_languages(
            conn,
            limit=args.limit,
            force=args.force,
            ingested_since=parse_datetime_arg(args.ingested_since),
        )
    print_json(result.__dict__) if args.json else print(
        "Language detection complete: "
        f"{result.documents_updated} document(s), {result.chunks_updated} chunk(s), "
        f"languages={result.languages}"
    )
    return 0


def cmd_translate_missing(args: argparse.Namespace) -> int:
    model = args.model or translation_model()
    batch_size = args.batch_size or translation_batch_size()
    provider = None if args.dry_run else OpenAITranslationClient.from_env()
    languages = args.language or list(TRANSLATABLE_LANGUAGE_BUCKETS)
    document_type = None if args.document_type == "all" else args.document_type
    with connect() as conn:
        result = translate_missing_chunks(
            conn,
            provider=provider,
            target_language=args.target,
            model=model,
            prompt_version=args.prompt_version,
            limit=args.limit,
            batch_size=batch_size,
            include_noise=args.include_noise,
            force=args.force,
            document_type=document_type,
            languages=languages,
            ingested_since=parse_datetime_arg(args.ingested_since),
            dry_run=args.dry_run,
        )
    print_json(result.__dict__) if args.json else print(
        "Translation complete: "
        f"{result.chunks_translated}/{result.chunks_seen} chunk(s), "
        f"batches={result.batches}, model={result.model}, "
        f"prompt_versions={result.prompt_versions}."
    )
    return 0


def cmd_embed_translations(args: argparse.Namespace) -> int:
    model = args.model or embedding_model()
    dimensions = args.dimensions or embedding_dimensions()
    batch_size = args.batch_size or embedding_batch_size()
    provider = OpenAIEmbeddingClient.from_env()
    started_at = phase_start("Embed translated chunks", json_mode=args.json)
    with connect() as conn:
        result = embed_missing_translations(
            conn,
            provider=provider,
            target_language=args.target,
            model=model,
            dimensions=dimensions,
            batch_size=batch_size,
            limit=args.limit,
            ingested_since=parse_datetime_arg(args.ingested_since),
            progress=progress_callback(args.json),
        )
    phase_done(
        "Embed translated chunks",
        started_at,
        json_mode=args.json,
        detail=(
            f"{result.translations_embedded}/{result.translations_seen} embedded, "
            f"batches={result.batches}"
        ),
    )
    print_json(result.__dict__) if args.json else print(
        "Translation embeddings complete: "
        f"{result.translations_embedded}/{result.translations_seen} translation(s), "
        f"batches={result.batches}, model={result.model}."
    )
    return 0


def cmd_score_quality(args: argparse.Namespace) -> int:
    with connect() as conn:
        result = score_documents_quality(
            conn,
            limit=args.limit,
            scorer_version=args.scorer_version,
            rescore=args.rescore,
            ingested_since=parse_datetime_arg(args.ingested_since),
        )
    print_json(result.__dict__)
    return 0


def cmd_mark_quality(args: argparse.Namespace) -> int:
    with connect() as conn:
        event_id = mark_document_quality(
            conn,
            document_id=args.document_id,
            quality_label=args.label,
            reason=args.reason,
            created_by=args.created_by,
        )
    print(f"Quality event {event_id}: document {args.document_id} -> {args.label}")
    return 0


def cmd_init_dirs(args: argparse.Namespace) -> int:
    base_dir = Path(args.base_dir)
    ensure_inbox_dirs(base_dir)
    ensure_personal_inbox_dirs(base_dir)
    print(f"Ready: {base_dir / 'inbox' / 'tweets'}")
    print(f"Ready: {base_dir / 'inbox' / 'articles'}")
    print(f"Ready: {base_dir / 'inbox' / 'pdfs'}")
    print(f"Ready: {base_dir / 'inbox' / 'newsletters'}")
    print(f"Ready personal: {base_dir / 'inbox' / 'personal' / 'tweets'}")
    print(f"Ready personal: {base_dir / 'inbox' / 'personal' / 'articles'}")
    print(f"Ready personal: {base_dir / 'inbox' / 'personal' / 'pdfs'}")
    print(f"Ready personal: {base_dir / 'inbox' / 'personal' / 'newsletters'}")
    print(f"Processed files: {base_dir / 'data' / 'processed' / 'tweets'}")
    print(f"Processed files: {base_dir / 'data' / 'processed' / 'articles'}")
    print(f"Processed files: {base_dir / 'data' / 'processed' / 'pdfs'}")
    print(f"Processed files: {base_dir / 'data' / 'processed' / 'newsletters'}")
    print(f"Personal processed files: {base_dir / 'data' / 'processed' / 'personal'}")
    print(f"Failed files: {base_dir / 'data' / 'failed' / 'tweets'}")
    print(f"Failed files: {base_dir / 'data' / 'failed' / 'articles'}")
    print(f"Failed files: {base_dir / 'data' / 'failed' / 'pdfs'}")
    print(f"Failed files: {base_dir / 'data' / 'failed' / 'newsletters'}")
    return 0


def cmd_ingest_inbox(args: argparse.Namespace) -> int:
    if not args.skip_migrate:
        apply_migrations()
    base_dir = Path(args.base_dir)
    with connect() as conn:
        result = ingest_inbox(conn, base_dir)
    payload = {
        "files_seen": result.files_seen,
        "files_succeeded": result.files_succeeded,
        "files_failed": result.files_failed,
        "results": [item.__dict__ for item in result.results],
    }
    if args.json:
        print_json(payload)
    else:
        print(
            "Inbox ingestion complete: "
            f"{result.files_succeeded} processed, {result.files_failed} failed, "
            f"{result.files_seen} seen."
        )
        print(f"Log: {result.log_path}")
        if result.files_seen == 0:
            print(f"Drop tweet JSON files into {base_dir / 'inbox' / 'tweets'}")
            print(
                "Drop Markdown articles or X Article export JSON files into "
                f"{base_dir / 'inbox' / 'articles'}"
            )
            print(f"Drop PDFs into {base_dir / 'inbox' / 'pdfs'}")
            print(f"Drop newsletter .eml files into {base_dir / 'inbox' / 'newsletters'}")
        for item in result.results:
            print(f"- {item.status}: {item.source_path} -> {item.destination_path}")
            if item.status.startswith("processed"):
                print(
                    "  "
                    f"documents={item.documents_seen}, inserted={item.documents_inserted}, "
                    f"updated={item.documents_updated}, mentions={item.mentions_created}, "
                    f"entities={item.entities_seen}"
                )
                if item.sanitized:
                    print(
                        "  "
                        f"sanitized_email=replacements:{item.sanitize_email_replacements}, "
                        f"url_tracking_removed:{item.sanitize_url_replacements}, "
                        f"headers_dropped:{item.sanitize_dropped_headers}"
                    )
            elif item.error:
                print(f"  error={item.error}")
        candidates = article_link_candidates_from_results(result.results)
        if candidates and not args.hide_article_candidates:
            print("")
            print_article_link_candidates(candidates)
    return 1 if result.files_failed else 0


def cmd_ingest_personal_inbox(args: argparse.Namespace) -> int:
    if not args.skip_migrate:
        apply_migrations()
    base_dir = Path(args.base_dir)
    with connect() as conn:
        result = ingest_personal_inbox(conn, base_dir)
    payload = {
        "files_seen": result.files_seen,
        "files_succeeded": result.files_succeeded,
        "files_failed": result.files_failed,
        "results": [item.__dict__ for item in result.results],
    }
    if args.json:
        print_json(payload)
    else:
        print(
            "Personal inbox ingestion complete: "
            f"{result.files_succeeded} processed, {result.files_failed} failed, "
            f"{result.files_seen} seen."
        )
        print(f"Log: {result.log_path}")
        if result.files_seen == 0:
            print(f"Drop personal tweet JSON files into {base_dir / 'inbox' / 'personal' / 'tweets'}")
            print(
                "Drop personal Markdown articles or X Article export JSON files into "
                f"{base_dir / 'inbox' / 'personal' / 'articles'}"
            )
            print(f"Drop personal PDFs into {base_dir / 'inbox' / 'personal' / 'pdfs'}")
            print(f"Drop personal newsletter .eml files into {base_dir / 'inbox' / 'personal' / 'newsletters'}")
        for item in result.results:
            print(f"- {item.status}: {item.source_path} -> {item.destination_path}")
            if item.status.startswith("processed"):
                print(
                    "  "
                    f"documents={item.documents_seen}, inserted={item.documents_inserted}, "
                    f"updated={item.documents_updated}, mentions={item.mentions_created}, "
                    f"entities={item.entities_seen}"
                )
                if item.sanitized:
                    print(
                        "  "
                        f"sanitized_email=replacements:{item.sanitize_email_replacements}, "
                        f"url_tracking_removed:{item.sanitize_url_replacements}, "
                        f"headers_dropped:{item.sanitize_dropped_headers}"
                    )
            elif item.error:
                print(f"  error={item.error}")
        candidates = article_link_candidates_from_results(result.results)
        if candidates and not args.hide_article_candidates:
            print("")
            print_article_link_candidates(candidates)
    return 1 if result.files_failed else 0


def cmd_article_candidates_from_log(args: argparse.Namespace) -> int:
    log_path = Path(args.log)
    payload = json.loads(log_path.read_text(encoding="utf-8"))
    candidates = article_link_candidates_from_results(payload.get("results") or [])
    if args.json:
        print_json({"article_link_candidates": candidates})
    else:
        print_article_link_candidates(candidates)
    return 0


def cmd_sync_gmail_newsletters(args: argparse.Namespace) -> int:
    query = args.query or env_value("RESEARCH_MEMORY_GMAIL_QUERY") or DEFAULT_GMAIL_QUERY
    max_results = args.max_results or int(
        env_value("RESEARCH_MEMORY_GMAIL_MAX_RESULTS") or DEFAULT_GMAIL_MAX_RESULTS
    )
    result = sync_gmail_newsletters(
        base_dir=Path(args.base_dir),
        query=query,
        max_results=max_results,
        credentials_path=Path(args.credentials) if args.credentials else None,
        token_path=Path(args.token) if args.token else None,
        state_path=Path(args.state) if args.state else None,
        force=args.force,
        skip_if_missing_credentials=args.skip_if_missing_credentials,
        open_browser=not args.no_browser,
    )
    payload = asdict(result)
    if args.json:
        print_json(payload)
    elif result.status == "skipped":
        print(f"Gmail newsletter sync skipped: {result.skipped_reason}")
        print(f"Log: {result.log_path}")
    else:
        print(
            "Gmail newsletter sync complete: "
            f"{result.files_downloaded} downloaded, {result.messages_skipped} skipped, "
            f"{result.messages_matched} matched."
        )
        print(f"Output: {result.output_dir}")
        print(f"Log: {result.log_path}")
        for item in result.files:
            print(f"- {item.status}: {item.subject or item.gmail_message_id} -> {item.path}")
    return 0


def cmd_sync_shared_evidence(args: argparse.Namespace) -> int:
    base_dir = Path(args.base_dir)
    repo_dir = Path(args.repo_dir) if args.repo_dir else default_repo_dir_for_base(base_dir)
    run_started_at = datetime.now(timezone.utc)
    with connect() as conn:
        started_at = phase_start("Shared evidence pull and ingest", json_mode=args.json)
        result = sync_shared_processed_evidence(
            conn,
            repo_dir=repo_dir,
            base_dir=base_dir,
            remote=args.remote,
            branch=args.branch,
            state_path=Path(args.state) if args.state else None,
            skip_pull=args.skip_pull,
            all_files=args.all,
            include_untracked=args.include_untracked,
            before_ingest=None if args.skip_migrate else apply_migrations,
        )
        phase_done(
            "Shared evidence pull and ingest",
            started_at,
            json_mode=args.json,
            detail=(
                f"{result.files_ingested} ingested, {result.files_skipped} skipped, "
                f"{result.files_failed} failed"
            ),
        )
        started_at = phase_start("Detect languages", json_mode=args.json)
        language_result = detect_missing_languages(
            conn,
            limit=args.language_limit,
            ingested_since=run_started_at,
        )
        phase_done(
            "Detect languages",
            started_at,
            json_mode=args.json,
            detail=(
                f"{language_result.documents_updated} document(s), "
                f"{language_result.chunks_updated} chunk(s)"
            ),
        )
        started_at = phase_start("Score document quality", json_mode=args.json)
        quality_result = score_documents_quality(
            conn,
            limit=args.quality_limit,
            scorer_version=args.scorer_version,
            rescore=False,
            ingested_since=run_started_at,
        )
        phase_done(
            "Score document quality",
            started_at,
            json_mode=args.json,
            detail=f"{quality_result.events_inserted} event(s), labels={quality_result.labels}",
        )
        conn.commit()
    translation_payload: Dict[str, Any] = {"status": "skipped", "reason": "disabled"}
    if not args.no_translate:
        if env_value("OPENAI_API_KEY", "OPENAI_KEY"):
            translation_provider = OpenAITranslationClient.from_env()
            try:
                started_at = phase_start(
                    "Translate missing non-English chunks",
                    json_mode=args.json,
                )
                with connect() as conn:
                    translation_result = translate_missing_chunks(
                        conn,
                        provider=translation_provider,
                        target_language=args.translation_target,
                        model=args.translation_model or translation_model(),
                        prompt_version=args.translation_prompt_version,
                        limit=args.translation_limit,
                        batch_size=args.translation_batch_size or translation_batch_size(),
                        include_noise=args.include_noise_translations,
                        ingested_since=run_started_at,
                    )
                translation_payload = {"status": "ok", **translation_result.__dict__}
                phase_done(
                    "Translate missing non-English chunks",
                    started_at,
                    json_mode=args.json,
                    detail=(
                        f"{translation_result.chunks_translated}/"
                        f"{translation_result.chunks_seen} translated"
                    ),
                )
            except Exception as exc:
                translation_payload = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                phase_done(
                    "Translate missing non-English chunks",
                    started_at,
                    json_mode=args.json,
                    detail=f"failed: {type(exc).__name__}",
                )
        else:
            translation_payload = {
                "status": "skipped",
                "reason": "missing_openai_key",
            }
            emit_progress("SKIP: Translate missing non-English chunks | missing OpenAI key", json_mode=args.json)
    else:
        emit_progress("SKIP: Translate missing non-English chunks | disabled", json_mode=args.json)
    started_at = phase_start("Graph sync", json_mode=args.json)
    with connect() as conn:
        graph_result = sync_age_graph(conn, progress=progress_callback(args.json))
        conn.commit()
    phase_done(
        "Graph sync",
        started_at,
        json_mode=args.json,
        detail=f"{graph_result.nodes_created} nodes, {graph_result.edges_created} edges",
    )
    embedding_payload: Dict[str, Any] = {"status": "skipped", "reason": "disabled"}
    if not args.no_embed:
        if env_value("OPENAI_API_KEY", "OPENAI_KEY"):
            provider = OpenAIEmbeddingClient.from_env()
            started_at = phase_start("Embed original chunks", json_mode=args.json)
            with connect() as conn:
                embedding_result = embed_missing_chunks(
                    conn,
                    provider=provider,
                    model=args.model or embedding_model(),
                    dimensions=args.dimensions or embedding_dimensions(),
                    batch_size=args.batch_size or embedding_batch_size(),
                    limit=args.embed_limit,
                    ingested_since=run_started_at,
                    progress=progress_callback(args.json),
                )
            embedding_payload = {"status": "ok", **embedding_result.__dict__}
            phase_done(
                "Embed original chunks",
                started_at,
                json_mode=args.json,
                detail=(
                    f"{embedding_result.chunks_embedded}/"
                    f"{embedding_result.chunks_seen} embedded"
                ),
            )
        else:
            embedding_payload = {
                "status": "skipped",
                "reason": "missing_openai_key",
            }
            emit_progress("SKIP: Embed original chunks | missing OpenAI key", json_mode=args.json)
    else:
        emit_progress("SKIP: Embed original chunks | disabled", json_mode=args.json)
    translation_embedding_payload: Dict[str, Any] = {"status": "skipped", "reason": "disabled"}
    if not args.no_embed:
        if env_value("OPENAI_API_KEY", "OPENAI_KEY"):
            provider = OpenAIEmbeddingClient.from_env()
            try:
                started_at = phase_start("Embed translated chunks", json_mode=args.json)
                with connect() as conn:
                    translation_embedding_result = embed_missing_translations(
                        conn,
                        provider=provider,
                        target_language=args.translation_target,
                        model=args.model or embedding_model(),
                        dimensions=args.dimensions or embedding_dimensions(),
                        batch_size=args.batch_size or embedding_batch_size(),
                        limit=args.translation_embed_limit,
                        ingested_since=run_started_at,
                        progress=progress_callback(args.json),
                    )
                translation_embedding_payload = {
                    "status": "ok",
                    **translation_embedding_result.__dict__,
                }
                phase_done(
                    "Embed translated chunks",
                    started_at,
                    json_mode=args.json,
                    detail=(
                        f"{translation_embedding_result.translations_embedded}/"
                        f"{translation_embedding_result.translations_seen} embedded"
                    ),
                )
            except Exception as exc:
                translation_embedding_payload = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                phase_done(
                    "Embed translated chunks",
                    started_at,
                    json_mode=args.json,
                    detail=f"failed: {type(exc).__name__}",
                )
        else:
            translation_embedding_payload = {
                "status": "skipped",
                "reason": "missing_openai_key",
            }
            emit_progress("SKIP: Embed translated chunks | missing OpenAI key", json_mode=args.json)
    else:
        emit_progress("SKIP: Embed translated chunks | disabled", json_mode=args.json)

    payload = {
        "shared_evidence": result_to_dict(result),
        "language_detection": language_result.__dict__,
        "quality": quality_result.__dict__,
        "translations": translation_payload,
        "graph": asdict(graph_result),
        "embeddings": embedding_payload,
        "translation_embeddings": translation_embedding_payload,
    }
    if args.json:
        print_json(payload)
    else:
        print(
            "Shared evidence sync complete: "
            f"{result.files_ingested} ingested, {result.files_skipped} skipped, "
            f"{result.files_failed} failed, {result.candidate_files} candidate file(s)."
        )
        print(f"Git refs: {result.before_ref[:8]} -> {result.after_ref[:8]}")
        print(f"State: {result.state_path}")
        for item in result.results:
            detail = item.reason or item.error or (
                f"documents={item.documents_seen}, inserted={item.documents_inserted}, "
                f"updated={item.documents_updated}"
            )
            print(f"- {item.status}: {item.relative_path} ({detail})")
        print(
            "Language detection: "
            f"{language_result.documents_updated} document(s), "
            f"{language_result.chunks_updated} chunk(s), languages={language_result.languages}"
        )
        print(
            "Quality scoring: "
            f"{quality_result.events_inserted} event(s), labels={quality_result.labels}"
        )
        if translation_payload["status"] == "ok":
            print(
                "Translations: "
                f"{translation_payload['chunks_translated']} translated, "
                f"{translation_payload['chunks_seen']} seen."
            )
        elif translation_payload["status"] == "failed":
            print(f"Translations failed: {translation_payload['error']}")
        else:
            print(f"Translations skipped: {translation_payload['reason']}")
        print(
            "Graph sync: "
            f"{graph_result.nodes_created} nodes, {graph_result.edges_created} edges."
        )
        if embedding_payload["status"] == "ok":
            print(
                "Embeddings: "
                f"{embedding_payload['chunks_embedded']} embedded, "
                f"{embedding_payload['chunks_seen']} seen."
            )
        else:
            print(f"Embeddings skipped: {embedding_payload['reason']}")
        if translation_embedding_payload["status"] == "ok":
            print(
                "Translation embeddings: "
                f"{translation_embedding_payload['translations_embedded']} embedded, "
                f"{translation_embedding_payload['translations_seen']} seen."
            )
        elif translation_embedding_payload["status"] == "failed":
            print(f"Translation embeddings failed: {translation_embedding_payload['error']}")
        else:
            print(f"Translation embeddings skipped: {translation_embedding_payload['reason']}")
        candidates = article_link_candidates_from_results(result.results)
        if candidates:
            print("")
            print_article_link_candidates(candidates)
    return 1 if result.files_failed else 0


def cmd_search(args: argparse.Namespace) -> int:
    with connect() as conn:
        results = search_documents_window(
            conn,
            args.query,
            limit=args.limit,
            since=parse_datetime_arg(args.since),
            until=parse_datetime_arg(args.until),
            context_window=args.context_window,
            full_document=args.full_document,
        )
    print_json(results) if args.json else print_results(results)
    return 0


def cmd_hybrid_search(args: argparse.Namespace) -> int:
    model = args.model or embedding_model()
    dimensions = args.dimensions or embedding_dimensions()
    provider = OpenAIEmbeddingClient.from_env()
    batch = provider.embed_texts([args.query], model=model, dimensions=dimensions)
    with connect() as conn:
        results = hybrid_search_documents(
            conn,
            args.query,
            query_vector=batch.embeddings[0],
            embedding_model=model,
            limit=args.limit,
            since=parse_datetime_arg(args.since),
            until=parse_datetime_arg(args.until),
            context_window=args.context_window,
            full_document=args.full_document,
        )
    print_json(results) if args.json else print_results(results)
    return 0


def cmd_source(args: argparse.Namespace) -> int:
    with connect() as conn:
        results = source_account_documents(
            conn,
            args.handle,
            limit=args.limit,
            since=parse_datetime_arg(args.since),
            until=parse_datetime_arg(args.until),
            context_window=args.context_window,
            full_document=args.full_document,
        )
    print_json(results) if args.json else print_results(results)
    return 0


def cmd_ticker(args: argparse.Namespace) -> int:
    with connect() as conn:
        results = ticker_documents(
            conn,
            args.ticker,
            limit=args.limit,
            since=parse_datetime_arg(args.since),
            until=parse_datetime_arg(args.until),
            context_window=args.context_window,
            full_document=args.full_document,
        )
    print_json(results) if args.json else print_results(results)
    return 0


def cmd_create_theme(args: argparse.Namespace) -> int:
    with connect() as conn:
        theme_id = create_theme(
            conn,
            args.name,
            aliases=args.alias,
            status=args.status,
            description=args.description,
            actor=theme_actor(args),
        )
    print(f"Theme {theme_id}: {args.name} ({args.status})")
    return 0


def cmd_list_themes(args: argparse.Namespace) -> int:
    with connect() as conn:
        themes = list_themes(conn)
    if args.json:
        print_json(themes)
    else:
        for theme in themes:
            aliases = ", ".join(theme.get("aliases") or [])
            print(f"{theme['id']}. {theme['name']} [{theme['status']}] aliases: {aliases}")
        if not themes:
            print("No themes.")
    return 0


def cmd_theme(args: argparse.Namespace) -> int:
    with connect() as conn:
        results = theme_documents(
            conn,
            args.query,
            limit=args.limit,
            since=parse_datetime_arg(args.since),
            until=parse_datetime_arg(args.until),
            include_noise=args.include_noise,
            context_window=args.context_window,
            full_document=args.full_document,
        )
    print_json(results) if args.json else print_results(results)
    return 0


def cmd_graph_sync(args: argparse.Namespace) -> int:
    started_at = phase_start("Graph sync", json_mode=args.json)
    with connect() as conn:
        result = sync_age_graph(conn, progress=progress_callback(args.json))
    phase_done(
        "Graph sync",
        started_at,
        json_mode=args.json,
        detail=f"{result.nodes_created} nodes, {result.edges_created} edges",
    )
    payload = asdict(result)
    if args.json:
        print_json(payload)
    else:
        print(
            "Graph sync complete: "
            f"{result.nodes_created} nodes and {result.edges_created} edges "
            f"projected into AGE graph {result.graph_name}."
        )
    return 0


def cmd_graph_neighborhood(args: argparse.Namespace) -> int:
    with connect() as conn:
        result = graph_neighborhood(
            conn,
            node_type=args.node_type,
            identifier=args.identifier,
            depth=args.depth,
        )
    if args.json:
        print_json(result)
    else:
        print_graph_neighborhood(result)
    return 0


def print_graph_neighborhood(result: Dict[str, Any]) -> None:
    start = result["start"]
    print(f"Start: {start['node_key']} | {start['name']}")
    print(f"Nodes: {len(result['nodes'])}")
    for edge in result["edges"]:
        print(
            "- "
            f"{edge['from_node_key']} -[{edge['relationship_type']}:{edge['status']}]-> "
            f"{edge['to_node_key']}"
        )


def cmd_graph_edge_add(args: argparse.Namespace) -> int:
    with connect() as conn:
        from_ref = resolve_node(conn, args.from_type, args.from_identifier)
        to_ref = resolve_node(conn, args.to_type, args.to_identifier)
        edge_id = add_research_edge(
            conn,
            from_ref=from_ref,
            relationship_type=args.relationship_type,
            to_ref=to_ref,
            status=args.status,
            confidence=args.confidence,
            evidence_document_id=args.evidence_document,
            evidence_chunk_id=args.evidence_chunk,
            creator_kind=args.creator_kind,
            extractor_version=args.extractor_version,
            reason=args.reason,
            created_by=args.created_by,
        )
    print(f"Research edge {edge_id}: {from_ref.node_key} -[{args.relationship_type}]-> {to_ref.node_key}")
    return 0


def cmd_graph_edge_mark(args: argparse.Namespace) -> int:
    with connect() as conn:
        edge_id = mark_research_edge(conn, args.edge_id, status=args.status)
    print(f"Research edge {edge_id}: status -> {args.status}")
    return 0


def cmd_theme_add_ticker(args: argparse.Namespace) -> int:
    with connect() as conn:
        result = add_theme_ticker_membership(
            conn,
            theme_name=args.theme,
            ticker=args.ticker,
            status=args.status,
            reason=args.reason,
            actor=theme_actor(args),
        )
    print(
        "Theme membership "
        f"{result['membership_id']}: {args.ticker.upper()} -> {args.theme} ({args.status})"
    )
    return 0


def cmd_theme_members(args: argparse.Namespace) -> int:
    with connect() as conn:
        members = theme_members(conn, args.theme)
    if args.json:
        print_json(members)
    else:
        for member in members:
            ticker = member.get("ticker") or member["canonical_name"]
            print(f"{ticker} [{member['status']}] {member.get('reason') or ''}".rstrip())
        if not members:
            print("No theme members.")
    return 0


def theme_actor(args: argparse.Namespace) -> Optional[str]:
    return getattr(args, "actor", None) or env_value("RESEARCH_MEMORY_ACTOR")


def theme_pack_path(value: Optional[str]) -> Path:
    return Path(value).expanduser() if value else DEFAULT_THEME_PACK_PATH


def confirm_theme_delta(args: argparse.Namespace, delta, *, action: str) -> bool:
    if getattr(args, "dry_run", False):
        if not getattr(args, "json", False):
            print("Dry run: no changes applied.")
        return False
    if not delta.has_changes():
        return False
    if getattr(args, "yes", False):
        return True
    if getattr(args, "json", False):
        return False
    answer = input(f"Apply non-conflicting {action} changes? [y/N] ").strip().lower()
    return answer in {"y", "yes"}


def cmd_theme_export(args: argparse.Namespace) -> int:
    path = theme_pack_path(args.path)
    actor = theme_actor(args)
    with connect() as conn:
        local_pack = theme_pack_from_db(conn, exported_by=actor)
    shared_pack = load_theme_pack(path)
    delta = diff_theme_packs(local_pack, shared_pack)
    if args.json:
        print_json(
            {
                "path": str(path),
                "delta": delta.to_dict(),
                "has_changes": delta.has_changes(),
                "has_conflicts": delta.has_conflicts(),
            }
        )
    else:
        print(f"Theme pack: {path}")
        print(format_theme_delta(delta, title="Theme export preview"))
        if delta.has_conflicts():
            print("\nConflicts are left unchanged in the shared pack.")
    if not confirm_theme_delta(args, delta, action="export"):
        if delta.has_changes() and not args.json and not args.dry_run:
            print("Cancelled.")
        return 0
    merged = merge_pack(shared_pack, local_pack, delta, exported_by=actor)
    write_theme_pack(path, merged)
    if not args.json:
        print(
            "Theme export complete: "
            f"{len(delta.themes_to_add) + len(delta.themes_to_update)} theme change(s), "
            f"{len(delta.memberships_to_add) + len(delta.memberships_to_update)} "
            "membership change(s)."
        )
    return 0


def cmd_theme_import(args: argparse.Namespace) -> int:
    path = theme_pack_path(args.path)
    if not path.exists():
        print(f"Theme pack not found: {path}", file=sys.stderr)
        return 1
    incoming_pack = load_theme_pack(path)
    with connect() as conn:
        current_pack = theme_pack_from_db(conn)
    delta = diff_theme_packs(incoming_pack, current_pack)
    if args.json:
        print_json(
            {
                "path": str(path),
                "delta": delta.to_dict(),
                "has_changes": delta.has_changes(),
                "has_conflicts": delta.has_conflicts(),
            }
        )
    else:
        print(f"Theme pack: {path}")
        print(format_theme_delta(delta, title="Theme import preview"))
        if delta.has_conflicts():
            print("\nConflicts are skipped. Resolve them explicitly before import can apply them.")
    if not confirm_theme_delta(args, delta, action="import"):
        if delta.has_changes() and not args.json and not args.dry_run:
            print("Cancelled.")
        return 0
    with connect() as conn:
        applied = apply_theme_pack_delta(conn, incoming_pack, delta)
    if not args.json:
        print(
            "Theme import complete: "
            f"{applied['themes']} theme change(s), "
            f"{applied['memberships']} membership change(s)."
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="research-memory",
        description="Ingest and query local research evidence.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    migrate = sub.add_parser("migrate", help="Apply database migrations.")
    migrate.set_defaults(func=cmd_migrate)

    health = sub.add_parser("db-health", help="Check database connectivity.")
    health.set_defaults(func=cmd_db_health)

    clean = sub.add_parser("clean-tweets", help="Write a cleaned tweet JSON view.")
    clean.add_argument("input", help="Path to the current-shape tweet JSON export.")
    clean.add_argument(
        "--output",
        "-o",
        required=True,
        help="Output path for cleaned JSON.",
    )
    clean.set_defaults(func=cmd_clean_tweets)

    ingest = sub.add_parser("ingest-tweets", help="Ingest current-shape tweet JSON.")
    ingest.add_argument("input", help="Path to the current-shape tweet JSON export.")
    ingest.set_defaults(func=cmd_ingest_tweets)

    ingest_md = sub.add_parser("ingest-markdown", help="Ingest a Markdown article file.")
    ingest_md.add_argument("input", help="Path to a Markdown article file.")
    ingest_md.set_defaults(func=cmd_ingest_markdown)

    ingest_pdf = sub.add_parser("ingest-pdf", help="Ingest a local PDF file.")
    ingest_pdf.add_argument("input", help="Path to a PDF file.")
    ingest_pdf.set_defaults(func=cmd_ingest_pdf)

    ingest_newsletter = sub.add_parser(
        "ingest-newsletter",
        help="Ingest a local .eml newsletter file.",
    )
    ingest_newsletter.add_argument("input", help="Path to a .eml newsletter file.")
    ingest_newsletter.set_defaults(func=cmd_ingest_newsletter)

    embed = sub.add_parser("embed-chunks", help="Generate embeddings for document chunks.")
    embed.add_argument(
        "--limit",
        type=int,
        default=500,
        help="Maximum chunks to embed in this run. Defaults to 500.",
    )
    embed.add_argument(
        "--batch-size",
        type=int,
        help="OpenAI embedding batch size. Defaults to environment/config.",
    )
    embed.add_argument("--model", help="Embedding model. Defaults to environment/config.")
    embed.add_argument(
        "--dimensions",
        type=int,
        help="Embedding dimensions. Current schema expects 1536.",
    )
    embed.add_argument(
        "--ingested-since",
        help="Only embed chunks whose parent documents were ingested at or after this ISO timestamp.",
    )
    embed.set_defaults(func=cmd_embed_chunks)

    detect = sub.add_parser("detect-languages", help="Detect document/chunk language buckets.")
    detect.add_argument(
        "--limit",
        type=int,
        default=10000,
        help="Maximum documents and chunks to inspect. Defaults to 10000.",
    )
    detect.add_argument("--force", action="store_true", help="Refresh existing detection metadata.")
    detect.add_argument(
        "--ingested-since",
        help="Only detect documents/chunks ingested at or after this ISO timestamp.",
    )
    detect.add_argument("--json", action="store_true", help="Print JSON output.")
    detect.set_defaults(func=cmd_detect_languages)

    translate = sub.add_parser("translate-missing", help="Translate missing non-English chunks.")
    translate.add_argument("--target", default="en", help="Target language. Defaults to en.")
    translate.add_argument(
        "--limit",
        type=int,
        default=500,
        help="Maximum chunks to translate. Defaults to 500.",
    )
    translate.add_argument(
        "--batch-size",
        type=int,
        help="Translation batch size. Defaults to environment/config.",
    )
    translate.add_argument("--model", help="Translation model. Defaults to environment/config.")
    translate.add_argument(
        "--prompt-version",
        default=DEFAULT_TRANSLATION_PROMPT_VERSION,
        help="Translation prompt version to record.",
    )
    translate.add_argument(
        "--document-type",
        default="all",
        help="Document type to translate, or 'all'. Defaults to all eligible types.",
    )
    translate.add_argument(
        "--language",
        action="append",
        choices=list(LANGUAGE_BUCKETS),
        help="Language bucket to translate; can be repeated.",
    )
    translate.add_argument("--include-noise", action="store_true", help="Translate noise documents too.")
    translate.add_argument("--force", action="store_true", help="Refresh current-hash translations.")
    translate.add_argument(
        "--ingested-since",
        help="Only translate chunks whose parent documents were ingested at or after this ISO timestamp.",
    )
    translate.add_argument("--dry-run", action="store_true", help="Count eligible chunks without API calls.")
    translate.add_argument("--json", action="store_true", help="Print JSON output.")
    translate.set_defaults(func=cmd_translate_missing)

    embed_translations = sub.add_parser(
        "embed-translations",
        help="Generate embeddings for translated chunk text.",
    )
    embed_translations.add_argument("--target", default="en", help="Target language. Defaults to en.")
    embed_translations.add_argument(
        "--limit",
        type=int,
        default=500,
        help="Maximum translations to embed. Defaults to 500.",
    )
    embed_translations.add_argument(
        "--batch-size",
        type=int,
        help="OpenAI embedding batch size. Defaults to environment/config.",
    )
    embed_translations.add_argument("--model", help="Embedding model. Defaults to environment/config.")
    embed_translations.add_argument(
        "--dimensions",
        type=int,
        help="Embedding dimensions. Current schema expects 1536.",
    )
    embed_translations.add_argument(
        "--ingested-since",
        help="Only embed translations whose parent documents were ingested at or after this ISO timestamp.",
    )
    embed_translations.add_argument("--json", action="store_true", help="Print JSON output.")
    embed_translations.set_defaults(func=cmd_embed_translations)

    score = sub.add_parser("score-quality", help="Auto-score document quality.")
    score.add_argument(
        "--limit",
        type=int,
        default=1000,
        help="Maximum documents to score. Defaults to 1000.",
    )
    score.add_argument(
        "--scorer-version",
        default=DEFAULT_SCORER_VERSION,
        help="Auto scorer version to record.",
    )
    score.add_argument(
        "--rescore",
        action="store_true",
        help="Append a new auto score even when this scorer version already scored the current content.",
    )
    score.add_argument(
        "--ingested-since",
        help="Only score documents ingested at or after this ISO timestamp.",
    )
    score.set_defaults(func=cmd_score_quality)

    mark_quality = sub.add_parser("mark-quality", help="Manually override document quality.")
    mark_quality.add_argument("document_id", type=int, help="Document id to label.")
    mark_quality.add_argument(
        "label",
        choices=["noise", "low_signal", "normal", "high_signal", "must_review"],
        help="Quality label to apply.",
    )
    mark_quality.add_argument(
        "--reason",
        required=True,
        help="Human-readable reason for the override.",
    )
    mark_quality.add_argument(
        "--created-by",
        default="manual",
        help="Name/handle for the person setting the override.",
    )
    mark_quality.set_defaults(func=cmd_mark_quality)

    init_dirs = sub.add_parser("init-dirs", help="Create local inbox/data directories.")
    init_dirs.add_argument(
        "--base-dir",
        default=".",
        help="Research-memory project directory. Defaults to current directory.",
    )
    init_dirs.set_defaults(func=cmd_init_dirs)

    inbox = sub.add_parser("ingest-inbox", help="Ingest supported files from local inbox folders.")
    inbox.add_argument(
        "--base-dir",
        default=".",
        help="Research-memory project directory. Defaults to current directory.",
    )
    inbox.add_argument(
        "--skip-migrate",
        action="store_true",
        help="Do not apply migrations before ingesting.",
    )
    inbox.add_argument(
        "--hide-article-candidates",
        action="store_true",
        help="Do not print X Article candidate links from this ingest run.",
    )
    inbox.add_argument("--json", action="store_true", help="Print JSON output.")
    inbox.set_defaults(func=cmd_ingest_inbox)

    personal_inbox = sub.add_parser(
        "ingest-personal-inbox",
        help="Ingest local-only files from inbox/personal into data/processed/personal.",
    )
    personal_inbox.add_argument(
        "--base-dir",
        default=".",
        help="Research-memory project directory. Defaults to current directory.",
    )
    personal_inbox.add_argument(
        "--skip-migrate",
        action="store_true",
        help="Do not apply migrations before ingesting.",
    )
    personal_inbox.add_argument(
        "--hide-article-candidates",
        action="store_true",
        help="Do not print X Article candidate links from this ingest run.",
    )
    personal_inbox.add_argument("--json", action="store_true", help="Print JSON output.")
    personal_inbox.set_defaults(func=cmd_ingest_personal_inbox)

    article_candidates = sub.add_parser(
        "article-candidates-from-log",
        help="Print X Article candidate links from an ingest-inbox log.",
    )
    article_candidates.add_argument("log", help="Path to an ingest-inbox JSON log.")
    article_candidates.add_argument("--json", action="store_true", help="Print JSON output.")
    article_candidates.set_defaults(func=cmd_article_candidates_from_log)

    gmail_sync = sub.add_parser(
        "sync-gmail-newsletters",
        help="Download read-only Gmail newsletter emails into inbox/newsletters.",
    )
    gmail_sync.add_argument(
        "--base-dir",
        default=".",
        help="Research-memory project directory. Defaults to current directory.",
    )
    gmail_sync.add_argument(
        "--query",
        help=f"Gmail search query. Defaults to {DEFAULT_GMAIL_QUERY!r}.",
    )
    gmail_sync.add_argument(
        "--max-results",
        type=int,
        help=f"Maximum Gmail messages to fetch. Defaults to {DEFAULT_GMAIL_MAX_RESULTS}.",
    )
    gmail_sync.add_argument(
        "--credentials",
        help="Path to OAuth client JSON. Defaults to secrets/gmail-oauth-client.json.",
    )
    gmail_sync.add_argument(
        "--token",
        help="Path to local OAuth token JSON. Defaults to secrets/gmail-token.json.",
    )
    gmail_sync.add_argument(
        "--state",
        help="Path to local Gmail sync state JSON. Defaults to data/gmail/newsletter-sync-state.json.",
    )
    gmail_sync.add_argument(
        "--force",
        action="store_true",
        help="Redownload messages even when the local sync state has already seen them.",
    )
    gmail_sync.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the OAuth URL without opening a browser automatically.",
    )
    gmail_sync.add_argument(
        "--skip-if-missing-credentials",
        action="store_true",
        help="Exit successfully when no OAuth client JSON exists.",
    )
    gmail_sync.add_argument("--json", action="store_true", help="Print JSON output.")
    gmail_sync.set_defaults(func=cmd_sync_gmail_newsletters)

    shared_sync = sub.add_parser(
        "sync-shared-evidence",
        help="Pull main and ingest newly shared processed evidence files.",
    )
    shared_sync.add_argument(
        "--base-dir",
        default=".",
        help="Research-memory project directory. Defaults to current directory.",
    )
    shared_sync.add_argument(
        "--repo-dir",
        help="Git repository directory. Defaults to the parent of base-dir.",
    )
    shared_sync.add_argument("--remote", default="origin", help="Git remote to pull.")
    shared_sync.add_argument("--branch", default="main", help="Git branch to pull.")
    shared_sync.add_argument(
        "--state",
        help="Path to local shared sync state JSON. Defaults to data/shared-sync-state.json.",
    )
    shared_sync.add_argument(
        "--skip-pull",
        action="store_true",
        help="Do not run git pull; ingest from current working tree.",
    )
    shared_sync.add_argument(
        "--all",
        action="store_true",
        help="Consider all tracked processed evidence files, not only newly pulled files.",
    )
    shared_sync.add_argument(
        "--include-untracked",
        action="store_true",
        help="Also consider local untracked files under data/processed.",
    )
    shared_sync.add_argument(
        "--skip-migrate",
        action="store_true",
        help="Do not apply migrations inside shared sync; useful after an explicit migrate.",
    )
    shared_sync.add_argument(
        "--quality-limit",
        type=int,
        default=1000,
        help="Maximum documents to quality-score after ingestion.",
    )
    shared_sync.add_argument(
        "--language-limit",
        type=int,
        default=10000,
        help="Maximum documents/chunks to language-detect after ingestion.",
    )
    shared_sync.add_argument(
        "--scorer-version",
        default=DEFAULT_SCORER_VERSION,
        help="Auto scorer version to record.",
    )
    shared_sync.add_argument("--no-translate", action="store_true", help="Skip translation.")
    shared_sync.add_argument(
        "--translation-target",
        default="en",
        help="Translation target language. Defaults to en.",
    )
    shared_sync.add_argument(
        "--translation-limit",
        type=int,
        default=500,
        help="Maximum chunks to translate after ingestion.",
    )
    shared_sync.add_argument(
        "--translation-embed-limit",
        type=int,
        default=500,
        help="Maximum translated chunks to embed after ingestion.",
    )
    shared_sync.add_argument(
        "--translation-batch-size",
        type=int,
        help="Translation batch size. Defaults to environment/config.",
    )
    shared_sync.add_argument(
        "--translation-model",
        help="Translation model. Defaults to environment/config.",
    )
    shared_sync.add_argument(
        "--translation-prompt-version",
        default=DEFAULT_TRANSLATION_PROMPT_VERSION,
        help="Translation prompt version to record.",
    )
    shared_sync.add_argument(
        "--include-noise-translations",
        action="store_true",
        help="Translate chunks from noise documents too.",
    )
    shared_sync.add_argument(
        "--embed-limit",
        type=int,
        default=500,
        help="Maximum chunks to embed after ingestion.",
    )
    shared_sync.add_argument("--no-embed", action="store_true", help="Skip embeddings.")
    shared_sync.add_argument(
        "--batch-size",
        type=int,
        help="OpenAI embedding batch size. Defaults to environment/config.",
    )
    shared_sync.add_argument("--model", help="Embedding model. Defaults to environment/config.")
    shared_sync.add_argument(
        "--dimensions",
        type=int,
        help="Embedding dimensions. Current schema expects 1536.",
    )
    shared_sync.add_argument("--json", action="store_true", help="Print JSON output.")
    shared_sync.set_defaults(func=cmd_sync_shared_evidence)

    search = sub.add_parser("search", help="Search document text.")
    search.add_argument("query", help="Search query.")
    add_common_result_flags(search)
    search.set_defaults(func=cmd_search)

    hybrid = sub.add_parser("hybrid-search", help="Search with full-text and embeddings.")
    hybrid.add_argument("query", help="Search query.")
    add_common_result_flags(hybrid)
    hybrid.add_argument("--model", help="Embedding model. Defaults to environment/config.")
    hybrid.add_argument(
        "--dimensions",
        type=int,
        help="Embedding dimensions. Current schema expects 1536.",
    )
    hybrid.set_defaults(func=cmd_hybrid_search)

    source = sub.add_parser("source", help="Show posts from a source account.")
    source.add_argument("handle", help="Twitter/X handle, with or without @.")
    add_common_result_flags(source)
    source.set_defaults(func=cmd_source)

    ticker = sub.add_parser("ticker", help="Show documents mentioning a ticker cashtag.")
    ticker.add_argument("ticker", help="Ticker, with or without $.")
    add_common_result_flags(ticker)
    ticker.set_defaults(func=cmd_ticker)

    create = sub.add_parser("create-theme", help="Create or update a proposed/canonical theme.")
    create.add_argument("name", help="Theme name.")
    create.add_argument(
        "--alias",
        action="append",
        default=[],
        help="Theme alias; can be repeated.",
    )
    create.add_argument(
        "--status",
        choices=["proposed", "canonical", "rejected", "parked"],
        default="proposed",
        help="Theme status.",
    )
    create.add_argument("--description", help="Optional theme description.")
    create.add_argument("--actor", help="Human or system name responsible for this decision.")
    create.set_defaults(func=cmd_create_theme)

    list_cmd = sub.add_parser("list-themes", help="List themes.")
    list_cmd.add_argument("--json", action="store_true", help="Print JSON output.")
    list_cmd.set_defaults(func=cmd_list_themes)

    theme = sub.add_parser("theme", help="Search by theme name, alias, or text.")
    theme.add_argument("query", help="Theme name/alias or free text.")
    add_common_result_flags(theme)
    theme.add_argument(
        "--include-noise",
        action="store_true",
        help="Include documents currently labeled noise.",
    )
    theme.set_defaults(func=cmd_theme)

    graph_sync = sub.add_parser("graph-sync", help="Rebuild the Apache AGE graph projection.")
    graph_sync.add_argument("--json", action="store_true", help="Print JSON output.")
    graph_sync.set_defaults(func=cmd_graph_sync)

    graph_neighborhood_cmd = sub.add_parser(
        "graph-neighborhood",
        help="Show graph neighbors around a source, document, chunk, entity, or theme.",
    )
    graph_neighborhood_cmd.add_argument(
        "node_type",
        choices=["source", "document", "chunk", "entity", "theme"],
        help="Starting graph node type.",
    )
    graph_neighborhood_cmd.add_argument("identifier", help="Node id, ticker, handle, or name.")
    graph_neighborhood_cmd.add_argument("--depth", type=int, default=2, help="Traversal depth.")
    graph_neighborhood_cmd.add_argument("--json", action="store_true", help="Print JSON output.")
    graph_neighborhood_cmd.set_defaults(func=cmd_graph_neighborhood)

    graph_edge = sub.add_parser("graph-edge", help="Add or mark explicit research edges.")
    graph_edge_sub = graph_edge.add_subparsers(dest="graph_edge_command", required=True)
    graph_edge_add = graph_edge_sub.add_parser("add", help="Add an explicit graph edge.")
    graph_edge_add.add_argument("from_type", choices=["source", "document", "chunk", "entity", "theme"])
    graph_edge_add.add_argument("from_identifier")
    graph_edge_add.add_argument("relationship_type")
    graph_edge_add.add_argument("to_type", choices=["source", "document", "chunk", "entity", "theme"])
    graph_edge_add.add_argument("to_identifier")
    graph_edge_add.add_argument(
        "--status",
        choices=["active", "proposed", "canonical", "rejected"],
        default="proposed",
    )
    graph_edge_add.add_argument("--confidence", type=float, default=1.0)
    graph_edge_add.add_argument("--reason")
    graph_edge_add.add_argument("--evidence-document", type=int)
    graph_edge_add.add_argument("--evidence-chunk", type=int)
    graph_edge_add.add_argument(
        "--creator-kind",
        choices=["system", "auto", "human", "llm"],
        default="human",
    )
    graph_edge_add.add_argument("--extractor-version", default="manual_v1")
    graph_edge_add.add_argument("--created-by")
    graph_edge_add.set_defaults(func=cmd_graph_edge_add)

    graph_edge_mark = graph_edge_sub.add_parser("mark", help="Change a graph edge status.")
    graph_edge_mark.add_argument("edge_id", type=int)
    graph_edge_mark.add_argument(
        "--status",
        choices=["active", "proposed", "canonical", "rejected"],
        required=True,
    )
    graph_edge_mark.set_defaults(func=cmd_graph_edge_mark)

    theme_add_ticker = sub.add_parser(
        "theme-add-ticker",
        help="Add or update a ticker membership for a theme.",
    )
    theme_add_ticker.add_argument("theme")
    theme_add_ticker.add_argument("ticker")
    theme_add_ticker.add_argument(
        "--status",
        choices=["proposed", "canonical", "rejected"],
        default="proposed",
    )
    theme_add_ticker.add_argument("--reason")
    theme_add_ticker.add_argument(
        "--actor",
        help="Human or system name responsible for this membership decision.",
    )
    theme_add_ticker.set_defaults(func=cmd_theme_add_ticker)

    theme_members_cmd = sub.add_parser("theme-members", help="List ticker members for a theme.")
    theme_members_cmd.add_argument("theme")
    theme_members_cmd.add_argument("--json", action="store_true", help="Print JSON output.")
    theme_members_cmd.set_defaults(func=cmd_theme_members)

    theme_export = sub.add_parser(
        "theme-export",
        help="Merge local DB themes into the shared theme pack after preview approval.",
    )
    theme_export.add_argument(
        "path",
        nargs="?",
        help=f"Theme pack path. Defaults to {DEFAULT_THEME_PACK_PATH}.",
    )
    theme_export.add_argument("--actor", help="Name recorded as the exporter.")
    theme_export.add_argument("--yes", action="store_true", help="Apply without prompting.")
    theme_export.add_argument("--dry-run", action="store_true", help="Preview without writing.")
    theme_export.add_argument("--json", action="store_true", help="Print JSON preview.")
    theme_export.set_defaults(func=cmd_theme_export)

    theme_import = sub.add_parser(
        "theme-import",
        help="Import the shared theme pack into the local DB after preview approval.",
    )
    theme_import.add_argument(
        "path",
        nargs="?",
        help=f"Theme pack path. Defaults to {DEFAULT_THEME_PACK_PATH}.",
    )
    theme_import.add_argument("--yes", action="store_true", help="Apply without prompting.")
    theme_import.add_argument("--dry-run", action="store_true", help="Preview without applying.")
    theme_import.add_argument("--json", action="store_true", help="Print JSON preview.")
    theme_import.set_defaults(func=cmd_theme_import)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    configure_standard_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in QUERY_SCHEMA_COMMANDS:
            ensure_query_schema_current()
        return int(args.func(args))
    except PendingMigrationsError as exc:
        print(query_schema_hint(exc.pending), file=sys.stderr)
        return 1
    except UndefinedTable as exc:
        print(query_schema_hint(), file=sys.stderr)
        print(f"Original database error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
