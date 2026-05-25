"""Persistence and query operations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from .cleaning import compact_snippet, load_json, normalize_text, split_text_chunks
from .embeddings import EmbeddingProvider, embedding_to_pgvector
from .entities import ExtractedMention, extract_cashtags, normalize_alias, normalize_ticker
from .parsers import (
    ParsedMarkdownArticle,
    ParsedNewsletterEmail,
    ParsedPdfDocument,
    ParsedTweet,
    parse_current_tweet_export,
    parse_markdown_article_file,
    parse_newsletter_email_file,
    parse_newsletter_markdown_file,
    parse_pdf_file,
)
from .quality import (
    DEFAULT_SCORER_VERSION,
    QUALITY_SCORE_BY_LABEL,
    quality_hybrid_multiplier,
    score_document_quality,
    validate_quality_label,
)


@dataclass(frozen=True)
class IngestionResult:
    run_id: str
    documents_seen: int
    documents_inserted: int
    documents_updated: int
    mentions_created: int
    entities_seen: int


@dataclass(frozen=True)
class EmbeddingResult:
    chunks_seen: int
    chunks_embedded: int
    batches: int
    prompt_tokens: int
    total_tokens: int
    model: str
    dimensions: int


@dataclass(frozen=True)
class QualityScoringResult:
    documents_seen: int
    events_inserted: int
    scorer_version: str
    labels: Dict[str, int]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_ingestion_run(
    conn: Connection,
    *,
    source_kind: str,
    input_path: Optional[str],
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    run_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ingestion_runs
              (id, source_kind, input_path, started_at, status, metadata)
            VALUES (%s, %s, %s, %s, 'running', %s)
            """,
            (
                run_id,
                source_kind,
                input_path,
                utcnow(),
                Jsonb(metadata or {}),
            ),
        )
    return run_id


def complete_ingestion_run(
    conn: Connection,
    *,
    run_id: str,
    status: str,
    documents_seen: int,
    documents_inserted: int,
    documents_updated: int,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE ingestion_runs
            SET completed_at = %s,
                status = %s,
                documents_seen = %s,
                documents_inserted = %s,
                documents_updated = %s,
                metadata = metadata || %s
            WHERE id = %s
            """,
            (
                utcnow(),
                status,
                documents_seen,
                documents_inserted,
                documents_updated,
                Jsonb(metadata or {}),
                run_id,
            ),
        )


def upsert_source_for_tweet(conn: Connection, tweet: ParsedTweet) -> int:
    handle = tweet.screen_name or "unknown"
    source_key = f"x:{handle.lower()}"
    name = tweet.name or handle
    url = f"https://twitter.com/{handle}" if handle != "unknown" else None
    metadata = {"user_id": tweet.user_id, "parser": "current_tweet_export_v1"}
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sources (source_key, source_type, name, handle, url, metadata)
            VALUES (%s, 'x_account', %s, %s, %s, %s)
            ON CONFLICT (source_key) DO UPDATE
            SET name = EXCLUDED.name,
                handle = EXCLUDED.handle,
                url = EXCLUDED.url,
                metadata = sources.metadata || EXCLUDED.metadata,
                updated_at = now()
            RETURNING id
            """,
            (source_key, name, tweet.screen_name, url, Jsonb(metadata)),
        )
        row = cur.fetchone()
    return int(row["id"])


def upsert_source_for_markdown_article(conn: Connection, article: ParsedMarkdownArticle) -> int:
    source_key = f"markdown:{normalize_alias(article.source_name)}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sources (source_key, source_type, name, handle, url, metadata)
            VALUES (%s, 'markdown_source', %s, %s, %s, %s)
            ON CONFLICT (source_key) DO UPDATE
            SET name = EXCLUDED.name,
                handle = EXCLUDED.handle,
                url = coalesce(EXCLUDED.url, sources.url),
                metadata = sources.metadata || EXCLUDED.metadata,
                updated_at = now()
            RETURNING id
            """,
            (
                source_key,
                article.source_name,
                article.author_handle,
                article.url,
                Jsonb({"parser": "markdown_article_v1"}),
            ),
        )
        row = cur.fetchone()
    return int(row["id"])


def upsert_source_for_pdf_document(conn: Connection, pdf: ParsedPdfDocument) -> int:
    source_key = f"pdf:{normalize_alias(pdf.source_name)}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sources (source_key, source_type, name, handle, url, metadata)
            VALUES (%s, 'pdf_source', %s, NULL, %s, %s)
            ON CONFLICT (source_key) DO UPDATE
            SET name = EXCLUDED.name,
                url = coalesce(EXCLUDED.url, sources.url),
                metadata = sources.metadata || EXCLUDED.metadata,
                updated_at = now()
            RETURNING id
            """,
            (
                source_key,
                pdf.source_name,
                pdf.url,
                Jsonb({"parser": "pdf_document_v1"}),
            ),
        )
        row = cur.fetchone()
    return int(row["id"])


def upsert_source_for_newsletter_email(conn: Connection, newsletter: ParsedNewsletterEmail) -> int:
    sender = (newsletter.sender_email or "unknown").lower()
    newsletter_key = normalize_alias(newsletter.newsletter_name or newsletter.source_name)
    source_key = f"newsletter_email:{sender}:{newsletter_key}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sources (source_key, source_type, name, handle, url, metadata)
            VALUES (%s, 'newsletter_email', %s, %s, %s, %s)
            ON CONFLICT (source_key) DO UPDATE
            SET name = EXCLUDED.name,
                handle = EXCLUDED.handle,
                url = coalesce(EXCLUDED.url, sources.url),
                metadata = sources.metadata || EXCLUDED.metadata,
                updated_at = now()
            RETURNING id
            """,
            (
                source_key,
                newsletter.source_name,
                newsletter.sender_email,
                newsletter.url,
                Jsonb(
                    {
                        "parser": "newsletter_email_v1",
                        "sender_name": newsletter.sender_name,
                        "newsletter_name": newsletter.newsletter_name,
                    }
                ),
            ),
        )
        row = cur.fetchone()
    return int(row["id"])


def upsert_document(
    conn: Connection,
    *,
    tweet: ParsedTweet,
    source_id: int,
    run_id: str,
) -> tuple[int, str]:
    """Insert or update a tweet document. Returns (document_id, action)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, content_hash
            FROM documents
            WHERE document_type = 'tweet' AND source_document_id = %s
            """,
            (tweet.source_document_id,),
        )
        existing = cur.fetchone()
        if existing is None:
            cur.execute(
                """
                INSERT INTO documents (
                  document_type, source_id, source_document_id, url,
                  author_handle, author_name, author_id, title, raw_text,
                  normalized_text, posted_at, raw_payload, metadata,
                  content_hash, ingestion_run_id
                )
                VALUES (
                  'tweet', %s, %s, %s,
                  %s, %s, %s, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s
                )
                RETURNING id
                """,
                (
                    source_id,
                    tweet.source_document_id,
                    tweet.url,
                    tweet.screen_name,
                    tweet.name,
                    tweet.user_id,
                    f"Tweet by @{tweet.screen_name}" if tweet.screen_name else "Tweet",
                    tweet.raw_text,
                    tweet.normalized_text,
                    tweet.created_at,
                    Jsonb(tweet.raw_payload),
                    Jsonb(tweet.metadata),
                    tweet.content_hash,
                    run_id,
                ),
            )
            row = cur.fetchone()
            return int(row["id"]), "inserted"

        action = "unchanged" if existing["content_hash"] == tweet.content_hash else "updated"
        cur.execute(
            """
            UPDATE documents
            SET source_id = %s,
                url = %s,
                author_handle = %s,
                author_name = %s,
                author_id = %s,
                title = %s,
                raw_text = %s,
                normalized_text = %s,
                posted_at = %s,
                raw_payload = %s,
                metadata = %s,
                content_hash = %s,
                ingestion_run_id = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (
                source_id,
                tweet.url,
                tweet.screen_name,
                tweet.name,
                tweet.user_id,
                f"Tweet by @{tweet.screen_name}" if tweet.screen_name else "Tweet",
                tweet.raw_text,
                tweet.normalized_text,
                tweet.created_at,
                Jsonb(tweet.raw_payload),
                Jsonb(tweet.metadata),
                tweet.content_hash,
                run_id,
                existing["id"],
            ),
        )
    return int(existing["id"]), action


def upsert_pdf_document(
    conn: Connection,
    *,
    pdf: ParsedPdfDocument,
    source_id: int,
    run_id: str,
) -> tuple[int, str]:
    """Insert or update a PDF document. Returns (document_id, action)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, content_hash
            FROM documents
            WHERE document_type = 'pdf' AND source_document_id = %s
            """,
            (pdf.source_document_id,),
        )
        existing = cur.fetchone()
        if existing is None:
            cur.execute(
                """
                INSERT INTO documents (
                  document_type, source_id, source_document_id, url,
                  author_handle, author_name, author_id, title, raw_text,
                  normalized_text, posted_at, raw_payload, metadata,
                  content_hash, ingestion_run_id
                )
                VALUES (
                  'pdf', %s, %s, %s,
                  NULL, %s, NULL, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s
                )
                RETURNING id
                """,
                (
                    source_id,
                    pdf.source_document_id,
                    pdf.url,
                    pdf.author_name,
                    pdf.title,
                    pdf.raw_text,
                    pdf.normalized_text,
                    pdf.published_at,
                    Jsonb(pdf.raw_payload),
                    Jsonb(pdf.metadata),
                    pdf.content_hash,
                    run_id,
                ),
            )
            row = cur.fetchone()
            return int(row["id"]), "inserted"

        action = "unchanged" if existing["content_hash"] == pdf.content_hash else "updated"
        cur.execute(
            """
            UPDATE documents
            SET source_id = %s,
                url = %s,
                author_name = %s,
                title = %s,
                raw_text = %s,
                normalized_text = %s,
                posted_at = %s,
                raw_payload = %s,
                metadata = %s,
                content_hash = %s,
                ingestion_run_id = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (
                source_id,
                pdf.url,
                pdf.author_name,
                pdf.title,
                pdf.raw_text,
                pdf.normalized_text,
                pdf.published_at,
                Jsonb(pdf.raw_payload),
                Jsonb(pdf.metadata),
                pdf.content_hash,
                run_id,
                existing["id"],
            ),
        )
    return int(existing["id"]), action


def upsert_markdown_document(
    conn: Connection,
    *,
    article: ParsedMarkdownArticle,
    source_id: int,
    run_id: str,
) -> tuple[int, str]:
    """Insert or update a Markdown article document. Returns (document_id, action)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, content_hash
            FROM documents
            WHERE document_type = 'article_markdown' AND source_document_id = %s
            """,
            (article.source_document_id,),
        )
        existing = cur.fetchone()
        if existing is None:
            cur.execute(
                """
                INSERT INTO documents (
                  document_type, source_id, source_document_id, url,
                  author_handle, author_name, author_id, title, raw_text,
                  normalized_text, posted_at, raw_payload, metadata,
                  content_hash, ingestion_run_id
                )
                VALUES (
                  'article_markdown', %s, %s, %s,
                  %s, %s, NULL, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s
                )
                RETURNING id
                """,
                (
                    source_id,
                    article.source_document_id,
                    article.url,
                    article.author_handle,
                    article.author_name,
                    article.title,
                    article.raw_text,
                    article.normalized_text,
                    article.published_at,
                    Jsonb(article.raw_payload),
                    Jsonb(article.metadata),
                    article.content_hash,
                    run_id,
                ),
            )
            row = cur.fetchone()
            return int(row["id"]), "inserted"

        action = "unchanged" if existing["content_hash"] == article.content_hash else "updated"
        cur.execute(
            """
            UPDATE documents
            SET source_id = %s,
                url = %s,
                author_handle = %s,
                author_name = %s,
                title = %s,
                raw_text = %s,
                normalized_text = %s,
                posted_at = %s,
                raw_payload = %s,
                metadata = %s,
                content_hash = %s,
                ingestion_run_id = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (
                source_id,
                article.url,
                article.author_handle,
                article.author_name,
                article.title,
                article.raw_text,
                article.normalized_text,
                article.published_at,
                Jsonb(article.raw_payload),
                Jsonb(article.metadata),
                article.content_hash,
                run_id,
                existing["id"],
            ),
        )
    return int(existing["id"]), action


def upsert_newsletter_document(
    conn: Connection,
    *,
    newsletter: ParsedNewsletterEmail,
    source_id: int,
    run_id: str,
) -> tuple[int, str]:
    """Insert or update a newsletter email document. Returns (document_id, action)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, content_hash
            FROM documents
            WHERE document_type = 'newsletter_email' AND source_document_id = %s
            """,
            (newsletter.source_document_id,),
        )
        existing = cur.fetchone()
        if existing is None:
            cur.execute(
                """
                INSERT INTO documents (
                  document_type, source_id, source_document_id, url,
                  author_handle, author_name, author_id, title, raw_text,
                  normalized_text, posted_at, raw_payload, metadata,
                  content_hash, ingestion_run_id
                )
                VALUES (
                  'newsletter_email', %s, %s, %s,
                  NULL, %s, NULL, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s
                )
                RETURNING id
                """,
                (
                    source_id,
                    newsletter.source_document_id,
                    newsletter.url,
                    newsletter.sender_name,
                    newsletter.title,
                    newsletter.raw_text,
                    newsletter.normalized_text,
                    newsletter.published_at,
                    Jsonb(newsletter.raw_payload),
                    Jsonb(newsletter.metadata),
                    newsletter.content_hash,
                    run_id,
                ),
            )
            row = cur.fetchone()
            return int(row["id"]), "inserted"

        action = "unchanged" if existing["content_hash"] == newsletter.content_hash else "updated"
        cur.execute(
            """
            UPDATE documents
            SET source_id = %s,
                url = %s,
                author_handle = NULL,
                author_name = %s,
                title = %s,
                raw_text = %s,
                normalized_text = %s,
                posted_at = %s,
                raw_payload = %s,
                metadata = %s,
                content_hash = %s,
                ingestion_run_id = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (
                source_id,
                newsletter.url,
                newsletter.sender_name,
                newsletter.title,
                newsletter.raw_text,
                newsletter.normalized_text,
                newsletter.published_at,
                Jsonb(newsletter.raw_payload),
                Jsonb(newsletter.metadata),
                newsletter.content_hash,
                run_id,
                existing["id"],
            ),
        )
    return int(existing["id"]), action


def upsert_chunk(conn: Connection, *, document_id: int, text: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO document_chunks (document_id, chunk_index, text, token_count)
            VALUES (%s, 0, %s, %s)
            ON CONFLICT (document_id, chunk_index) DO UPDATE
            SET text = EXCLUDED.text,
                token_count = EXCLUDED.token_count,
                updated_at = now()
            RETURNING id
            """,
            (document_id, text, len(text.split())),
        )
        row = cur.fetchone()
    return int(row["id"])


def replace_document_chunks(
    conn: Connection,
    *,
    document_id: int,
    chunks: List[str],
    chunk_metadata: Optional[List[Dict[str, Any]]] = None,
) -> List[int]:
    if chunk_metadata is not None and len(chunk_metadata) != len(chunks):
        raise ValueError("chunk_metadata must match chunks length")
    with conn.cursor() as cur:
        cur.execute("DELETE FROM document_chunks WHERE document_id = %s", (document_id,))
        chunk_ids: List[int] = []
        for index, text in enumerate(chunks):
            metadata = chunk_metadata[index] if chunk_metadata else {}
            cur.execute(
                """
                INSERT INTO document_chunks (
                  document_id, chunk_index, text, token_count, metadata
                )
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (document_id, index, text, len(text.split()), Jsonb(metadata)),
            )
            row = cur.fetchone()
            chunk_ids.append(int(row["id"]))
    return chunk_ids


def build_pdf_page_chunks(pdf: ParsedPdfDocument) -> tuple[List[str], List[Dict[str, Any]]]:
    chunks: List[str] = []
    chunk_metadata: List[Dict[str, Any]] = []
    for page in pdf.pages:
        page_chunks = [chunk for chunk in split_text_chunks(page.raw_text) if chunk]
        for index, chunk in enumerate(page_chunks, start=1):
            chunks.append(chunk)
            chunk_metadata.append(
                {
                    "parser": "pdf_document_v1",
                    "source": "pdf_page",
                    "page_number": page.page_number,
                    "page_chunk_index": index,
                    "page_chunk_count": len(page_chunks),
                    "page_char_count": page.char_count,
                }
            )
    return chunks, chunk_metadata


def chunks_needing_embeddings(
    conn: Connection,
    *,
    model: str,
    limit: int,
) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, text
            FROM document_chunks
            WHERE text <> ''
              AND (
                embedding IS NULL
                OR embedding_model IS DISTINCT FROM %s
              )
            ORDER BY id
            LIMIT %s
            """,
            (model, limit),
        )
        return [dict(row) for row in cur.fetchall()]


def update_chunk_embedding(
    conn: Connection,
    *,
    chunk_id: int,
    embedding: List[float],
    model: str,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE document_chunks
            SET embedding = %s::vector,
                embedding_model = %s,
                updated_at = now()
            WHERE id = %s
            """,
            (embedding_to_pgvector(embedding), model, chunk_id),
        )


def embed_missing_chunks(
    conn: Connection,
    *,
    provider: EmbeddingProvider,
    model: str,
    dimensions: int,
    batch_size: int,
    limit: int,
) -> EmbeddingResult:
    if dimensions != 1536:
        raise ValueError("Current schema stores vector(1536); use 1536 dimensions.")
    if batch_size <= 0:
        raise ValueError("batch_size must be positive.")
    if limit <= 0:
        raise ValueError("limit must be positive.")

    chunks_seen = 0
    chunks_embedded = 0
    batches = 0
    prompt_tokens = 0
    total_tokens = 0
    remaining = limit

    while remaining > 0:
        current_limit = min(batch_size, remaining)
        chunks = chunks_needing_embeddings(conn, model=model, limit=current_limit)
        if not chunks:
            break

        texts = [chunk["text"] for chunk in chunks]
        batch = provider.embed_texts(texts, model=model, dimensions=dimensions)
        if len(batch.embeddings) != len(chunks):
            raise RuntimeError("Embedding provider returned an unexpected vector count.")

        for chunk, embedding in zip(chunks, batch.embeddings):
            if len(embedding) != dimensions:
                raise RuntimeError(
                    f"Embedding dimension mismatch: expected {dimensions}, got {len(embedding)}."
                )
            update_chunk_embedding(
                conn,
                chunk_id=int(chunk["id"]),
                embedding=embedding,
                model=model,
            )

        conn.commit()
        count = len(chunks)
        chunks_seen += count
        chunks_embedded += count
        batches += 1
        prompt_tokens += batch.usage.prompt_tokens
        total_tokens += batch.usage.total_tokens
        remaining -= count

    return EmbeddingResult(
        chunks_seen=chunks_seen,
        chunks_embedded=chunks_embedded,
        batches=batches,
        prompt_tokens=prompt_tokens,
        total_tokens=total_tokens,
        model=model,
        dimensions=dimensions,
    )


def insert_document_quality_event(
    conn: Connection,
    *,
    document_id: int,
    quality_label: str,
    quality_score: float,
    scorer_kind: str,
    scorer_version: str,
    reasons: List[Dict[str, Any]],
    metadata: Optional[Dict[str, Any]] = None,
    created_by: Optional[str] = None,
) -> int:
    label = validate_quality_label(quality_label)
    if scorer_kind not in {"auto", "llm", "human"}:
        raise ValueError("scorer_kind must be auto, llm, or human")
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO document_quality_events (
              document_id, quality_label, quality_score, scorer_kind,
              scorer_version, reasons, metadata, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                document_id,
                label,
                quality_score,
                scorer_kind,
                scorer_version,
                Jsonb(reasons),
                Jsonb(metadata or {}),
                created_by,
            ),
        )
        row = cur.fetchone()
    return int(row["id"])


def documents_needing_auto_quality(
    conn: Connection,
    *,
    scorer_version: str,
    limit: int,
    rescore: bool = False,
) -> List[Dict[str, Any]]:
    if limit <= 0:
        raise ValueError("limit must be positive.")
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.*, count(em.id) AS mention_count
            FROM documents d
            LEFT JOIN entity_mentions em ON em.document_id = d.id
            WHERE (%s OR NOT EXISTS (
              SELECT 1
              FROM document_quality_events q
              WHERE q.document_id = d.id
                AND q.scorer_kind = 'auto'
                AND q.scorer_version = %s
                AND q.metadata ->> 'content_hash' = d.content_hash
            ))
            GROUP BY d.id
            ORDER BY d.id
            LIMIT %s
            """,
            (rescore, scorer_version, limit),
        )
        return [dict(row) for row in cur.fetchall()]


def score_documents_quality(
    conn: Connection,
    *,
    limit: int = 1000,
    scorer_version: str = DEFAULT_SCORER_VERSION,
    rescore: bool = False,
) -> QualityScoringResult:
    documents = documents_needing_auto_quality(
        conn,
        scorer_version=scorer_version,
        limit=limit,
        rescore=rescore,
    )
    labels: Dict[str, int] = {}
    inserted = 0
    for document in documents:
        decision = score_document_quality(
            document,
            mention_count=int(document.get("mention_count") or 0),
        )
        insert_document_quality_event(
            conn,
            document_id=int(document["id"]),
            quality_label=decision.quality_label,
            quality_score=decision.quality_score,
            scorer_kind="auto",
            scorer_version=scorer_version,
            reasons=decision.reasons,
            metadata={
                "content_hash": document["content_hash"],
                "positive_count": decision.positive_count,
                "negative_count": decision.negative_count,
            },
        )
        labels[decision.quality_label] = labels.get(decision.quality_label, 0) + 1
        inserted += 1
    conn.commit()
    return QualityScoringResult(
        documents_seen=len(documents),
        events_inserted=inserted,
        scorer_version=scorer_version,
        labels=labels,
    )


def mark_document_quality(
    conn: Connection,
    *,
    document_id: int,
    quality_label: str,
    reason: str,
    created_by: str = "manual",
) -> int:
    label = validate_quality_label(quality_label)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT content_hash FROM documents WHERE id = %s",
            (document_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"Document {document_id} does not exist.")

    event_id = insert_document_quality_event(
        conn,
        document_id=document_id,
        quality_label=label,
        quality_score=QUALITY_SCORE_BY_LABEL[label],
        scorer_kind="human",
        scorer_version="manual_override_v1",
        reasons=[
            {
                "rule": "manual_override",
                "polarity": "human",
                "weight": QUALITY_SCORE_BY_LABEL[label],
                "detail": reason,
            }
        ],
        metadata={"content_hash": row["content_hash"]},
        created_by=created_by,
    )
    conn.commit()
    return event_id


def upsert_stock_entity(conn: Connection, ticker: str) -> int:
    ticker = normalize_ticker(ticker)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO entities (entity_type, canonical_name, ticker, status)
            VALUES ('stock', %s, %s, 'auto')
            ON CONFLICT (entity_type, canonical_name) DO UPDATE
            SET ticker = EXCLUDED.ticker,
                updated_at = now()
            RETURNING id
            """,
            (ticker, ticker),
        )
        row = cur.fetchone()
        entity_id = int(row["id"])
        for alias, alias_type in ((ticker, "ticker"), (f"${ticker}", "cashtag")):
            cur.execute(
                """
                INSERT INTO entity_aliases (entity_id, alias, normalized_alias, alias_type)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (entity_id, normalized_alias) DO NOTHING
                """,
                (entity_id, alias, normalize_alias(alias), alias_type),
            )
    return entity_id


def replace_mentions(
    conn: Connection,
    *,
    document_id: int,
    chunk_id: Optional[int],
    mentions: Iterable[ExtractedMention],
) -> int:
    created = 0
    with conn.cursor() as cur:
        cur.execute("DELETE FROM entity_mentions WHERE document_id = %s", (document_id,))
        for mention in mentions:
            entity_id = upsert_stock_entity(conn, mention.ticker)
            cur.execute(
                """
                INSERT INTO entity_mentions (
                  document_id, chunk_id, entity_id, mention_text, mention_type,
                  reason, start_index, end_index, confidence
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (document_id, entity_id, mention_text, start_index, end_index)
                DO NOTHING
                """,
                (
                    document_id,
                    chunk_id,
                    entity_id,
                    mention.mention_text,
                    mention.mention_type,
                    mention.reason,
                    mention.start_index,
                    mention.end_index,
                    mention.confidence,
                ),
            )
            created += cur.rowcount
    return created


def ingest_tweet_file(conn: Connection, path: Path) -> IngestionResult:
    payload = load_json(path)
    tweets = parse_current_tweet_export(payload)
    run_id = create_ingestion_run(
        conn,
        source_kind="current_tweet_export_v1",
        input_path=str(path),
        metadata={"parser": "current_tweet_export_v1"},
    )
    inserted = 0
    updated = 0
    mentions_created = 0
    entity_tickers = set()
    try:
        for tweet in tweets:
            source_id = upsert_source_for_tweet(conn, tweet)
            document_id, action = upsert_document(
                conn,
                tweet=tweet,
                source_id=source_id,
                run_id=run_id,
            )
            if action == "inserted":
                inserted += 1
            elif action == "updated":
                updated += 1
            chunk_id = upsert_chunk(
                conn,
                document_id=document_id,
                text=tweet.normalized_text,
            )
            mentions = extract_cashtags(tweet.raw_text)
            entity_tickers.update(mention.ticker for mention in mentions)
            mentions_created += replace_mentions(
                conn,
                document_id=document_id,
                chunk_id=chunk_id,
                mentions=mentions,
            )
        complete_ingestion_run(
            conn,
            run_id=run_id,
            status="completed",
            documents_seen=len(tweets),
            documents_inserted=inserted,
            documents_updated=updated,
            metadata={
                "mentions_created": mentions_created,
                "entities_seen": len(entity_tickers),
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        with conn:
            complete_ingestion_run(
                conn,
                run_id=run_id,
                status="failed",
                documents_seen=len(tweets),
                documents_inserted=inserted,
                documents_updated=updated,
            )
        raise
    return IngestionResult(
        run_id=run_id,
        documents_seen=len(tweets),
        documents_inserted=inserted,
        documents_updated=updated,
        mentions_created=mentions_created,
        entities_seen=len(entity_tickers),
    )


def ingest_markdown_file(conn: Connection, path: Path) -> IngestionResult:
    article = parse_markdown_article_file(path)
    run_id = create_ingestion_run(
        conn,
        source_kind="markdown_article_v1",
        input_path=str(path),
        metadata={"parser": "markdown_article_v1"},
    )
    inserted = 0
    updated = 0
    mentions_created = 0
    entity_tickers = set()
    try:
        source_id = upsert_source_for_markdown_article(conn, article)
        document_id, action = upsert_markdown_document(
            conn,
            article=article,
            source_id=source_id,
            run_id=run_id,
        )
        if action == "inserted":
            inserted += 1
        elif action == "updated":
            updated += 1

        chunks = split_text_chunks(article.body_text)
        replace_document_chunks(conn, document_id=document_id, chunks=chunks)
        mentions = extract_cashtags(article.raw_text)
        entity_tickers.update(mention.ticker for mention in mentions)
        mentions_created += replace_mentions(
            conn,
            document_id=document_id,
            chunk_id=None,
            mentions=mentions,
        )
        complete_ingestion_run(
            conn,
            run_id=run_id,
            status="completed",
            documents_seen=1,
            documents_inserted=inserted,
            documents_updated=updated,
            metadata={
                "mentions_created": mentions_created,
                "entities_seen": len(entity_tickers),
                "chunks_created": len(chunks),
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        with conn:
            complete_ingestion_run(
                conn,
                run_id=run_id,
                status="failed",
                documents_seen=1,
                documents_inserted=inserted,
                documents_updated=updated,
            )
        raise
    return IngestionResult(
        run_id=run_id,
        documents_seen=1,
        documents_inserted=inserted,
        documents_updated=updated,
        mentions_created=mentions_created,
        entities_seen=len(entity_tickers),
    )


def ingest_parsed_newsletter(
    conn: Connection,
    path: Path,
    newsletter: ParsedNewsletterEmail,
    *,
    parser_name: str,
) -> IngestionResult:
    run_id = create_ingestion_run(
        conn,
        source_kind="newsletter_email_v1",
        input_path=str(path),
        metadata={
            "parser": parser_name,
            "newsletter_name": newsletter.newsletter_name,
        },
    )
    inserted = 0
    updated = 0
    mentions_created = 0
    entity_tickers = set()
    try:
        source_id = upsert_source_for_newsletter_email(conn, newsletter)
        document_id, action = upsert_newsletter_document(
            conn,
            newsletter=newsletter,
            source_id=source_id,
            run_id=run_id,
        )
        if action == "inserted":
            inserted += 1
        elif action == "updated":
            updated += 1

        chunks = split_text_chunks(newsletter.body_text)
        chunk_metadata = [
            {
                "parser": parser_name,
                "source": "newsletter_email_clean_text",
                "chunk_index": index,
            }
            for index, _ in enumerate(chunks)
        ]
        replace_document_chunks(
            conn,
            document_id=document_id,
            chunks=chunks,
            chunk_metadata=chunk_metadata,
        )
        mentions = extract_cashtags(newsletter.body_text)
        entity_tickers.update(mention.ticker for mention in mentions)
        mentions_created += replace_mentions(
            conn,
            document_id=document_id,
            chunk_id=None,
            mentions=mentions,
        )
        complete_ingestion_run(
            conn,
            run_id=run_id,
            status="completed",
            documents_seen=1,
            documents_inserted=inserted,
            documents_updated=updated,
            metadata={
                "mentions_created": mentions_created,
                "entities_seen": len(entity_tickers),
                "chunks_created": len(chunks),
                "cleaning": newsletter.metadata.get("cleaning"),
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        with conn:
            complete_ingestion_run(
                conn,
                run_id=run_id,
                status="failed",
                documents_seen=1,
                documents_inserted=inserted,
                documents_updated=updated,
            )
        raise
    return IngestionResult(
        run_id=run_id,
        documents_seen=1,
        documents_inserted=inserted,
        documents_updated=updated,
        mentions_created=mentions_created,
        entities_seen=len(entity_tickers),
    )


def ingest_newsletter_email_file(conn: Connection, path: Path) -> IngestionResult:
    newsletter = parse_newsletter_email_file(path)
    return ingest_parsed_newsletter(
        conn,
        path,
        newsletter,
        parser_name="newsletter_email_v1",
    )


def ingest_newsletter_markdown_file(conn: Connection, path: Path) -> IngestionResult:
    newsletter = parse_newsletter_markdown_file(path)
    return ingest_parsed_newsletter(
        conn,
        path,
        newsletter,
        parser_name="newsletter_markdown_v1",
    )


def ingest_pdf_file(conn: Connection, path: Path) -> IngestionResult:
    pdf = parse_pdf_file(path)
    run_id = create_ingestion_run(
        conn,
        source_kind="pdf_document_v1",
        input_path=str(path),
        metadata={"parser": "pdf_document_v1", "page_count": len(pdf.pages)},
    )
    inserted = 0
    updated = 0
    mentions_created = 0
    entity_tickers = set()
    try:
        source_id = upsert_source_for_pdf_document(conn, pdf)
        document_id, action = upsert_pdf_document(
            conn,
            pdf=pdf,
            source_id=source_id,
            run_id=run_id,
        )
        if action == "inserted":
            inserted += 1
        elif action == "updated":
            updated += 1

        chunks, chunk_metadata = build_pdf_page_chunks(pdf)
        replace_document_chunks(
            conn,
            document_id=document_id,
            chunks=chunks,
            chunk_metadata=chunk_metadata,
        )
        mentions = extract_cashtags(pdf.raw_text)
        entity_tickers.update(mention.ticker for mention in mentions)
        mentions_created += replace_mentions(
            conn,
            document_id=document_id,
            chunk_id=None,
            mentions=mentions,
        )
        complete_ingestion_run(
            conn,
            run_id=run_id,
            status="completed",
            documents_seen=1,
            documents_inserted=inserted,
            documents_updated=updated,
            metadata={
                "mentions_created": mentions_created,
                "entities_seen": len(entity_tickers),
                "chunks_created": len(chunks),
                "page_count": len(pdf.pages),
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        with conn:
            complete_ingestion_run(
                conn,
                run_id=run_id,
                status="failed",
                documents_seen=1,
                documents_inserted=inserted,
                documents_updated=updated,
            )
        raise
    return IngestionResult(
        run_id=run_id,
        documents_seen=1,
        documents_inserted=inserted,
        documents_updated=updated,
        mentions_created=mentions_created,
        entities_seen=len(entity_tickers),
    )


def row_to_result(row: DictRow, *, reason: str, directness: str, matched: Optional[str]) -> Dict[str, Any]:
    values = dict(row)
    chunk_metadata = values.get("chunk_metadata") or {}
    matched_chunk_id = values.get("chunk_id")
    if matched_chunk_id is None:
        matched_chunk_id = values.get("matched_chunk_id")
    matched_chunk_index = values.get("chunk_index")
    if matched_chunk_index is None:
        matched_chunk_index = values.get("matched_chunk_index")
    result = {
        "document_id": values["id"],
        "source_document_id": values["source_document_id"],
        "source": values["source_name"],
        "author_handle": values["author_handle"],
        "author_name": values["author_name"],
        "title": values["title"],
        "posted_at": values["posted_at"].isoformat() if values["posted_at"] else None,
        "url": values["url"],
        "snippet": compact_snippet(values.get("matched_text") or values["normalized_text"]),
        "reason_returned": reason,
        "directness": directness,
        "matched": matched,
    }
    if matched_chunk_id is not None:
        result["matched_chunk_id"] = int(matched_chunk_id)
    if matched_chunk_index is not None:
        result["matched_chunk_index"] = int(matched_chunk_index)
    if values.get("chunk_count") is not None:
        result["chunk_count"] = int(values["chunk_count"])
    if values.get("quality_label") is not None:
        result["quality_label"] = values["quality_label"]
        result["quality_score"] = float(values["quality_score"] or 0)
        result["quality_scorer_kind"] = values.get("quality_scorer_kind")
        result["quality_scorer_version"] = values.get("quality_scorer_version")
        result["quality_reasons"] = values.get("quality_reasons") or []
    if chunk_metadata:
        result["chunk_metadata"] = chunk_metadata
        if chunk_metadata.get("page_number"):
            result["location"] = f"page {chunk_metadata['page_number']}"
    if values.get("vector_distance") is not None:
        result["semantic_distance"] = float(values["vector_distance"])
    return result


def attach_chunk_context(
    conn: Connection,
    results: List[Dict[str, Any]],
    *,
    context_window: int = 1,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    if not results or (context_window <= 0 and not full_document):
        return results
    document_ids = sorted({int(result["document_id"]) for result in results})
    chunks_by_document = fetch_chunks_for_documents(conn, document_ids)
    for result in results:
        chunks = chunks_by_document.get(int(result["document_id"]), [])
        if not chunks:
            continue
        if full_document:
            result["full_document_chunks"] = chunks
            continue
        matched_index = result.get("matched_chunk_index")
        if matched_index is None:
            continue
        before, after = sibling_context_chunks(
            chunks,
            matched_index=int(matched_index),
            context_window=context_window,
        )
        if before:
            result["context_before"] = before
        if after:
            result["context_after"] = after
    return results


def fetch_chunks_for_documents(conn: Connection, document_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not document_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, document_id, chunk_index, text, metadata
            FROM document_chunks
            WHERE document_id = ANY(%s)
            ORDER BY document_id, chunk_index
            """,
            (document_ids,),
        )
        rows = cur.fetchall()
    chunks_by_document: Dict[int, List[Dict[str, Any]]] = {}
    for row in rows:
        chunk = {
            "chunk_id": int(row["id"]),
            "chunk_index": int(row["chunk_index"]),
            "text": row["text"],
            "snippet": compact_snippet(row["text"]),
            "metadata": row["metadata"] or {},
        }
        metadata = row["metadata"] or {}
        if metadata.get("page_number"):
            chunk["location"] = f"page {metadata['page_number']}"
        chunks_by_document.setdefault(int(row["document_id"]), []).append(chunk)
    return chunks_by_document


def sibling_context_chunks(
    chunks: List[Dict[str, Any]],
    *,
    matched_index: int,
    context_window: int,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    low = matched_index - context_window
    high = matched_index + context_window
    before = [
        chunk for chunk in chunks if low <= int(chunk["chunk_index"]) < matched_index
    ]
    after = [
        chunk for chunk in chunks if matched_index < int(chunk["chunk_index"]) <= high
    ]
    return before, after


def search_documents(conn: Connection, query: str, *, limit: int = 10) -> List[Dict[str, Any]]:
    return search_documents_window(conn, query, limit=limit)


def search_documents_window(
    conn: Connection,
    query: str,
    *,
    limit: int = 10,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    include_noise: bool = True,
    context_window: int = 1,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    pattern = f"%{normalize_text(query)}%"
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH matched AS (
              SELECT DISTINCT ON (d.id)
                     d.*, s.name AS source_name,
                     c.id AS chunk_id,
                     c.text AS matched_text,
                     c.metadata AS chunk_metadata,
                     c.chunk_index,
                     cc.chunk_count,
                     cq.quality_label,
                     cq.quality_score,
                     cq.scorer_kind AS quality_scorer_kind,
                     cq.scorer_version AS quality_scorer_version,
                     cq.reasons AS quality_reasons
              FROM documents d
              JOIN sources s ON s.id = d.source_id
              LEFT JOIN document_chunks c ON c.document_id = d.id
              LEFT JOIN (
                SELECT document_id, count(*) AS chunk_count
                FROM document_chunks
                GROUP BY document_id
              ) cc ON cc.document_id = d.id
              LEFT JOIN document_current_quality cq ON cq.document_id = d.id
              WHERE (
                  to_tsvector(
                    'english',
                    concat_ws(' ', coalesce(d.title, ''), coalesce(c.text, d.normalized_text, ''))
                  )
                    @@ plainto_tsquery('english', %s)
                  OR coalesce(c.text, d.normalized_text, '') ILIKE %s
                  OR coalesce(d.title, '') ILIKE %s
                  OR d.normalized_text ILIKE %s
                )
                AND (%s::timestamptz IS NULL OR d.posted_at >= %s)
                AND (%s::timestamptz IS NULL OR d.posted_at <= %s)
                AND (%s OR coalesce(cq.quality_label, '') <> 'noise')
              ORDER BY d.id,
                       CASE WHEN coalesce(c.text, '') ILIKE %s THEN 0 ELSE 1 END,
                       c.chunk_index NULLS LAST
            )
            SELECT *
            FROM matched
            ORDER BY
              CASE quality_label
                WHEN 'noise' THEN 2
                WHEN 'low_signal' THEN 1
                ELSE 0
              END,
              posted_at DESC NULLS LAST,
              id DESC
            LIMIT %s
            """,
            (
                query,
                pattern,
                pattern,
                pattern,
                since,
                since,
                until,
                until,
                include_noise,
                pattern,
                limit,
            ),
        )
        rows = cur.fetchall()
    results = [
        row_to_result(row, reason="text_search", directness="direct_text", matched=query)
        for row in rows
    ]
    return attach_chunk_context(
        conn,
        results,
        context_window=context_window,
        full_document=full_document,
    )


def semantic_search_documents(
    conn: Connection,
    *,
    query_vector: List[float],
    limit: int = 10,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    include_noise: bool = True,
    context_window: int = 1,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    vector = embedding_to_pgvector(query_vector)
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH ranked_chunks AS (
              SELECT d.*, s.name AS source_name,
                     c.id AS chunk_id,
                     c.text AS matched_text,
                     c.metadata AS chunk_metadata,
                     c.chunk_index,
                     cc.chunk_count,
                     cq.quality_label,
                     cq.quality_score,
                     cq.scorer_kind AS quality_scorer_kind,
                     cq.scorer_version AS quality_scorer_version,
                     cq.reasons AS quality_reasons,
                     c.embedding <=> %s::vector AS vector_distance,
                     CASE cq.quality_label
                       WHEN 'noise' THEN 0.250
                       WHEN 'low_signal' THEN 0.050
                       ELSE 0.000
                     END AS quality_distance_penalty,
                     row_number() OVER (
                       PARTITION BY d.id
                       ORDER BY c.embedding <=> %s::vector
                     ) AS document_rank
              FROM document_chunks c
              JOIN documents d ON d.id = c.document_id
              JOIN sources s ON s.id = d.source_id
              JOIN (
                SELECT document_id, count(*) AS chunk_count
                FROM document_chunks
                GROUP BY document_id
              ) cc ON cc.document_id = d.id
              LEFT JOIN document_current_quality cq ON cq.document_id = d.id
              WHERE c.embedding IS NOT NULL
                AND (%s::timestamptz IS NULL OR d.posted_at >= %s)
                AND (%s::timestamptz IS NULL OR d.posted_at <= %s)
                AND (%s OR coalesce(cq.quality_label, '') <> 'noise')
            )
            SELECT *
            FROM ranked_chunks
            WHERE document_rank = 1
            ORDER BY
              (vector_distance + quality_distance_penalty) ASC,
              posted_at DESC NULLS LAST,
              id DESC
            LIMIT %s
            """,
            (vector, vector, since, since, until, until, include_noise, limit),
        )
        rows = cur.fetchall()
    results = [
        row_to_result(row, reason="semantic_vector", directness="semantic_chunk", matched=None)
        for row in rows
    ]
    return attach_chunk_context(
        conn,
        results,
        context_window=context_window,
        full_document=full_document,
    )


def merge_hybrid_results(
    text_results: List[Dict[str, Any]],
    semantic_results: List[Dict[str, Any]],
    *,
    limit: int,
) -> List[Dict[str, Any]]:
    combined: Dict[int, Dict[str, Any]] = {}

    for index, result in enumerate(text_results, start=1):
        item = dict(result)
        item["hybrid_score"] = (1.0 / index) * quality_hybrid_multiplier(item.get("quality_label"))
        item["retrieval_modes"] = ["text"]
        combined[int(item["document_id"])] = item

    for index, result in enumerate(semantic_results, start=1):
        document_id = int(result["document_id"])
        semantic_score = (1.0 / index) * quality_hybrid_multiplier(result.get("quality_label"))
        if document_id not in combined:
            item = dict(result)
            item["hybrid_score"] = semantic_score
            item["retrieval_modes"] = ["semantic"]
            combined[document_id] = item
            continue

        item = combined[document_id]
        item["hybrid_score"] += semantic_score
        item["retrieval_modes"] = ["text", "semantic"]
        item["reason_returned"] = "hybrid_text_semantic"
        item["directness"] = "text_and_semantic"
        if result.get("semantic_distance") is not None:
            item["semantic_distance"] = result["semantic_distance"]
        if not item.get("location") and result.get("location"):
            item["location"] = result["location"]
            item["chunk_metadata"] = result.get("chunk_metadata")

    return sorted(
        combined.values(),
        key=lambda item: (
            -float(item["hybrid_score"]),
            item.get("posted_at") or "",
            -int(item["document_id"]),
        ),
    )[:limit]


def hybrid_search_documents(
    conn: Connection,
    query: str,
    *,
    query_vector: List[float],
    limit: int = 10,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    include_noise: bool = True,
    context_window: int = 1,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    text_results = search_documents_window(
        conn,
        query,
        limit=limit * 2,
        since=since,
        until=until,
        include_noise=include_noise,
        context_window=0,
        full_document=False,
    )
    semantic_results = semantic_search_documents(
        conn,
        query_vector=query_vector,
        limit=limit * 2,
        since=since,
        until=until,
        include_noise=include_noise,
        context_window=0,
        full_document=False,
    )
    merged = merge_hybrid_results(text_results, semantic_results, limit=limit)
    return attach_chunk_context(
        conn,
        merged,
        context_window=context_window,
        full_document=full_document,
    )


def source_account_documents(
    conn: Connection,
    handle: str,
    *,
    limit: int = 20,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    context_window: int = 0,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    normalized_handle = handle.lstrip("@").lower()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.*, s.name AS source_name,
                   cq.quality_label,
                   cq.quality_score,
                   cq.scorer_kind AS quality_scorer_kind,
                   cq.scorer_version AS quality_scorer_version,
                   cq.reasons AS quality_reasons
            FROM documents d
            JOIN sources s ON s.id = d.source_id
            LEFT JOIN document_current_quality cq ON cq.document_id = d.id
            WHERE (
                lower(d.author_handle) = %s
                OR lower(s.handle) = %s
              )
              AND (%s::timestamptz IS NULL OR d.posted_at >= %s)
              AND (%s::timestamptz IS NULL OR d.posted_at <= %s)
            ORDER BY d.posted_at DESC NULLS LAST, d.id DESC
            LIMIT %s
            """,
            (normalized_handle, normalized_handle, since, since, until, until, limit),
        )
        rows = cur.fetchall()
    return [
        row_to_result(row, reason="source_account", directness="source_direct", matched=handle)
        for row in rows
    ]


def ticker_documents(
    conn: Connection,
    ticker: str,
    *,
    limit: int = 20,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    context_window: int = 1,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    normalized_ticker = normalize_ticker(ticker)
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH matched AS (
              SELECT DISTINCT ON (d.id)
                d.id AS matched_document_id,
                em.chunk_id,
                em.reason,
                em.mention_text,
                e.canonical_name
              FROM entities e
              JOIN entity_mentions em ON em.entity_id = e.id
              JOIN documents d ON d.id = em.document_id
              WHERE e.entity_type = 'stock'
                AND lower(e.ticker) = lower(%s)
              ORDER BY d.id, em.id
            )
            SELECT d.*, s.name AS source_name,
                   matched.reason, matched.mention_text, matched.canonical_name,
                   c.id AS chunk_id,
                   c.text AS matched_text,
                   c.metadata AS chunk_metadata,
                   c.chunk_index,
                   cc.chunk_count,
                   cq.quality_label,
                   cq.quality_score,
                   cq.scorer_kind AS quality_scorer_kind,
                   cq.scorer_version AS quality_scorer_version,
                   cq.reasons AS quality_reasons
            FROM matched
            JOIN documents d ON d.id = matched.matched_document_id
            JOIN sources s ON s.id = d.source_id
            LEFT JOIN document_chunks c ON c.id = matched.chunk_id
            LEFT JOIN (
              SELECT document_id, count(*) AS chunk_count
              FROM document_chunks
              GROUP BY document_id
            ) cc ON cc.document_id = d.id
            LEFT JOIN document_current_quality cq ON cq.document_id = d.id
            WHERE (%s::timestamptz IS NULL OR d.posted_at >= %s)
              AND (%s::timestamptz IS NULL OR d.posted_at <= %s)
            ORDER BY d.posted_at DESC NULLS LAST, d.id DESC
            LIMIT %s
            """,
            (normalized_ticker, since, since, until, until, limit),
        )
        rows = cur.fetchall()
    results = [
        row_to_result(
            row,
            reason=row["reason"] or "ticker_mention",
            directness="direct_ticker",
            matched=row["mention_text"] or normalized_ticker,
        )
        for row in rows
    ]
    return attach_chunk_context(
        conn,
        results,
        context_window=context_window,
        full_document=full_document,
    )


def create_theme(
    conn: Connection,
    name: str,
    *,
    aliases: Optional[List[str]] = None,
    status: str = "proposed",
    description: Optional[str] = None,
) -> int:
    if status not in {"proposed", "canonical", "parked"}:
        raise ValueError("theme status must be proposed, canonical, or parked")
    aliases = aliases or []
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO themes (name, status, description)
            VALUES (%s, %s, %s)
            ON CONFLICT (name) DO UPDATE
            SET status = EXCLUDED.status,
                description = coalesce(EXCLUDED.description, themes.description),
                updated_at = now()
            RETURNING id
            """,
            (name, status, description),
        )
        row = cur.fetchone()
        theme_id = int(row["id"])
        for alias in [name] + aliases:
            cur.execute(
                """
                INSERT INTO theme_aliases (theme_id, alias, normalized_alias)
                VALUES (%s, %s, %s)
                ON CONFLICT (theme_id, normalized_alias) DO NOTHING
                """,
                (theme_id, alias, normalize_alias(alias)),
            )
    conn.commit()
    return theme_id


def list_themes(conn: Connection) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT t.id, t.name, t.status, t.description,
                   array_remove(array_agg(ta.alias ORDER BY ta.alias), NULL) AS aliases
            FROM themes t
            LEFT JOIN theme_aliases ta ON ta.theme_id = t.id
            GROUP BY t.id
            ORDER BY t.name
            """
        )
        rows = cur.fetchall()
    return [dict(row) for row in rows]


def theme_documents(
    conn: Connection,
    theme_or_query: str,
    *,
    limit: int = 20,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    include_noise: bool = False,
    context_window: int = 1,
    full_document: bool = False,
) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ta.alias
            FROM themes t
            JOIN theme_aliases ta ON ta.theme_id = t.id
            WHERE lower(t.name) = lower(%s)
               OR lower(ta.alias) = lower(%s)
            """,
            (theme_or_query, theme_or_query),
        )
        aliases = [row["alias"] for row in cur.fetchall()]

    terms = aliases or [theme_or_query]
    results: List[Dict[str, Any]] = []
    seen = set()
    for term in terms:
        for result in search_documents_window(
            conn,
            term,
            limit=limit,
            since=since,
            until=until,
            include_noise=include_noise,
            context_window=context_window,
            full_document=full_document,
        ):
            if result["document_id"] in seen:
                continue
            seen.add(result["document_id"])
            result["reason_returned"] = "theme_alias_text_search" if aliases else "theme_text_search"
            result["directness"] = "theme_text"
            result["matched"] = term
            results.append(result)
            if len(results) >= limit:
                return results
    return results
