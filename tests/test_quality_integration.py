import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from research_memory.config import database_url
from research_memory.embeddings import EmbeddingBatch, EmbeddingUsage, embedding_to_pgvector
from research_memory.graph import (
    add_research_edge,
    add_theme_ticker_membership,
    graph_neighborhood,
    mark_research_edge,
    resolve_node,
    sync_age_graph,
)
from research_memory.migrations import migration_files
from research_memory.store import (
    create_theme,
    detect_missing_languages,
    embed_missing_translations,
    insert_document_quality_event,
    ingest_x_article_markdown_file,
    mark_document_quality,
    search_documents_window,
    semantic_search_documents,
    theme_documents,
    translate_missing_chunks,
)
from research_memory.theme_exchange import (
    apply_theme_pack_delta,
    diff_theme_packs,
    empty_theme_pack,
    theme_pack_from_db,
)
from research_memory.translation import TranslationBatch, TranslationOutput, TranslationUsage
from research_memory.translation import CONTEXT_TRANSLATION_PROMPT_VERSION


@pytest.fixture
def pg_conn():
    url = os.environ.get("RESEARCH_MEMORY_TEST_DATABASE_URL") or database_url()
    schema = f"rm_test_{uuid.uuid4().hex}"
    try:
        admin = psycopg.connect(url, row_factory=dict_row)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres integration database is unavailable: {exc}")

    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    admin.close()

    conn = psycopg.connect(url, row_factory=dict_row)
    conn.autocommit = False
    with conn.cursor() as cur:
        cur.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
        for path in migration_files():
            cur.execute(Path(path).read_text(encoding="utf-8"))
    conn.commit()

    try:
        yield conn
    finally:
        conn.close()
        cleanup = psycopg.connect(url)
        cleanup.autocommit = True
        with cleanup.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        cleanup.close()


def insert_test_document(
    conn,
    *,
    text: str,
    source_document_id: str,
    posted_at: datetime,
    document_type: str = "tweet",
    title: str | None = None,
    chunks: list[str] | None = None,
    quality_label: str | None = None,
    embedding: list[float] | None = None,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sources (source_key, source_type, name)
            VALUES (%s, 'test', %s)
            RETURNING id
            """,
            (f"test:{source_document_id}", f"Test {source_document_id}"),
        )
        source_id = int(cur.fetchone()["id"])
        cur.execute(
            """
            INSERT INTO documents (
              document_type, source_id, source_document_id, title, raw_text,
              normalized_text, posted_at, raw_payload, content_hash
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, '{}'::jsonb, %s)
            RETURNING id
            """,
            (
                document_type,
                source_id,
                source_document_id,
                title or f"Doc {source_document_id}",
                text,
                text,
                posted_at,
                f"hash:{source_document_id}",
            ),
        )
        document_id = int(cur.fetchone()["id"])
        chunk_texts = chunks or [text]
        if embedding is None:
            for index, chunk_text in enumerate(chunk_texts):
                cur.execute(
                    """
                    INSERT INTO document_chunks (document_id, chunk_index, text, token_count)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (document_id, index, chunk_text, len(chunk_text.split())),
                )
        else:
            cur.execute(
                """
                INSERT INTO document_chunks (
                  document_id, chunk_index, text, token_count, embedding, embedding_model
                )
                VALUES (%s, 0, %s, %s, %s::vector, 'test-model')
                """,
                (document_id, text, len(text.split()), embedding_to_pgvector(embedding)),
            )

    if quality_label:
        insert_document_quality_event(
            conn,
            document_id=document_id,
            quality_label=quality_label,
            quality_score=-8.0 if quality_label == "noise" else 0.0,
            scorer_kind="auto",
            scorer_version="test",
            reasons=[],
            metadata={"content_hash": f"hash:{source_document_id}"},
        )
    conn.commit()
    return document_id


def current_quality_label(conn, document_id: int) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT quality_label FROM document_current_quality WHERE document_id = %s",
            (document_id,),
        )
        return str(cur.fetchone()["quality_label"])


def chunk_id_for_document(conn, document_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM document_chunks WHERE document_id = %s ORDER BY chunk_index LIMIT 1",
            (document_id,),
        )
        return int(cur.fetchone()["id"])


class FakeTranslationProvider:
    def __init__(self, translated_text: str = "Memory demand is improving.") -> None:
        self.translated_text = translated_text
        self.calls = 0
        self.items_by_call = []
        self.prompt_versions = []

    def translate_texts(self, items, *, target_language: str, model: str, prompt_version: str):
        self.calls += 1
        self.items_by_call.append(list(items))
        self.prompt_versions.append(prompt_version)
        return TranslationBatch(
            translations=[
                TranslationOutput(
                    id=item.id,
                    source_language=item.source_language,
                    target_language=target_language,
                    translated_text=self.translated_text,
                    confidence=0.9,
                    notes=f"{model}:{prompt_version}",
                )
                for item in items
            ],
            usage=TranslationUsage(input_tokens=10, output_tokens=5, total_tokens=15),
        )


class FakeEmbeddingProvider:
    def __init__(self, vector: list[float]) -> None:
        self.vector = vector

    def embed_texts(self, texts, *, model: str, dimensions: int):
        return EmbeddingBatch(
            embeddings=[self.vector for _ in texts],
            usage=EmbeddingUsage(prompt_tokens=len(texts), total_tokens=len(texts)),
        )


def test_current_quality_view_prefers_human_over_auto(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text="Google Cloud will supply compute to everyone except GDM LOL",
        source_document_id="override",
        posted_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
        quality_label="noise",
    )

    mark_document_quality(
        pg_conn,
        document_id=document_id,
        quality_label="normal",
        reason="Manual review found this useful.",
        created_by="test",
    )
    insert_document_quality_event(
        pg_conn,
        document_id=document_id,
        quality_label="noise",
        quality_score=-8.0,
        scorer_kind="auto",
        scorer_version="newer_auto",
        reasons=[],
        metadata={"content_hash": "hash:override"},
    )

    assert current_quality_label(pg_conn, document_id) == "normal"

    mark_document_quality(
        pg_conn,
        document_id=document_id,
        quality_label="high_signal",
        reason="Newer manual override.",
        created_by="test",
    )

    assert current_quality_label(pg_conn, document_id) == "high_signal"


def test_translation_tables_exist(pg_conn):
    with pg_conn.cursor() as cur:
        cur.execute("SELECT to_regclass('chunk_translations') AS translations")
        assert cur.fetchone()["translations"] == "chunk_translations"
        cur.execute("SELECT to_regclass('chunk_translation_embeddings') AS embeddings")
        assert cur.fetchone()["embeddings"] == "chunk_translation_embeddings"


def test_detect_languages_and_translate_missing_are_idempotent(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text="반도체수요가예상보다강하고메모리가격상승가능성이커지고있습니다",
        source_document_id="korean-translate",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )

    detection = detect_missing_languages(pg_conn, force=True)
    provider = FakeTranslationProvider("Semiconductor demand is stronger than expected.")
    result = translate_missing_chunks(
        pg_conn,
        provider=provider,
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
    )
    repeat = translate_missing_chunks(
        pg_conn,
        provider=provider,
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
    )

    assert detection.chunks_updated >= 1
    assert result.chunks_translated == 1
    assert repeat.chunks_seen == 0
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            SELECT ct.translated_text
            FROM chunk_translations ct
            JOIN document_chunks c ON c.id = ct.chunk_id
            WHERE c.document_id = %s
            """,
            (document_id,),
        )
        assert cur.fetchone()["translated_text"] == "Semiconductor demand is stronger than expected."


def test_translation_eligibility_skips_noise_by_default(pg_conn):
    insert_test_document(
        pg_conn,
        text="ㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋㅋ",
        source_document_id="korean-noise",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="noise",
    )
    normal_id = insert_test_document(
        pg_conn,
        text="반도체수요가예상보다강하고메모리가격상승가능성이커지고있습니다",
        source_document_id="korean-normal",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )

    detect_missing_languages(pg_conn, force=True)
    result = translate_missing_chunks(
        pg_conn,
        provider=FakeTranslationProvider(),
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
    )

    assert result.chunks_translated == 1
    with pg_conn.cursor() as cur:
        cur.execute("SELECT chunk_id FROM chunk_translations")
        assert int(cur.fetchone()["chunk_id"]) == chunk_id_for_document(pg_conn, normal_id)


def test_context_translation_for_non_tweet_chunks_uses_sibling_context(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text=(
            "Ceci est une note sur les semi-conducteurs.\n\n"
            "La demande de mémoire augmente fortement pour les accélérateurs AI.\n\n"
            "Suppliers monitor available capacity."
        ),
        source_document_id="french-article",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        document_type="article_markdown",
        title="Article français sur la mémoire",
        chunks=[
            "Ceci est une note sur les semi-conducteurs.",
            "La demande de mémoire augmente fortement pour les accélérateurs AI.",
            "Suppliers monitor available capacity.",
        ],
        quality_label="normal",
    )

    detect_missing_languages(pg_conn, force=True)
    provider = FakeTranslationProvider("Memory demand is increasing sharply.")
    result = translate_missing_chunks(
        pg_conn,
        provider=provider,
        model="fake-translator",
        limit=10,
        batch_size=10,
    )

    assert result.chunks_translated == 1
    assert provider.prompt_versions == [CONTEXT_TRANSLATION_PROMPT_VERSION]
    middle = [
        item
        for item in provider.items_by_call[0]
        if item.text == "La demande de mémoire augmente fortement pour les accélérateurs AI."
    ][0]
    assert middle.document_type == "article_markdown"
    assert middle.title == "Article français sur la mémoire"
    assert middle.chunk_index == 1
    assert middle.chunk_count == 3
    assert middle.previous_text == "Ceci est une note sur les semi-conducteurs."
    assert middle.next_text == "Suppliers monitor available capacity."

    with pg_conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT prompt_version, ct.metadata->>'translation_mode' AS mode
            FROM chunk_translations ct
            JOIN document_chunks c ON c.id = ct.chunk_id
            WHERE c.document_id = %s
            """,
            (document_id,),
        )
        rows = cur.fetchall()
    assert rows == [
        {
            "prompt_version": CONTEXT_TRANSLATION_PROMPT_VERSION,
            "mode": "context",
        }
    ]


def test_ingested_since_limits_detection_and_translation_to_new_documents(pg_conn):
    cutoff = datetime(2026, 5, 21, tzinfo=timezone.utc)
    old_id = insert_test_document(
        pg_conn,
        text="Ceci est une ancienne note sur les semi-conducteurs.",
        source_document_id="old-french",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )
    new_id = insert_test_document(
        pg_conn,
        text="Ceci est une nouvelle note sur la demande de mémoire.",
        source_document_id="new-french",
        posted_at=datetime(2026, 5, 22, tzinfo=timezone.utc),
        quality_label="normal",
    )
    with pg_conn.cursor() as cur:
        cur.execute(
            "UPDATE documents SET ingested_at = %s WHERE id = %s",
            (datetime(2026, 5, 20, tzinfo=timezone.utc), old_id),
        )
        cur.execute(
            "UPDATE documents SET ingested_at = %s WHERE id = %s",
            (datetime(2026, 5, 22, tzinfo=timezone.utc), new_id),
        )
    pg_conn.commit()

    detection = detect_missing_languages(pg_conn, force=True, ingested_since=cutoff)
    result = translate_missing_chunks(
        pg_conn,
        provider=FakeTranslationProvider("This is a new note about memory demand."),
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
        ingested_since=cutoff,
    )

    assert detection.documents_updated == 1
    assert detection.chunks_updated == 1
    assert result.chunks_translated == 1
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.document_id
            FROM chunk_translations ct
            JOIN document_chunks c ON c.id = ct.chunk_id
            ORDER BY ct.id
            """
        )
        translated_document_ids = [int(row["document_id"]) for row in cur.fetchall()]
    assert translated_document_ids == [new_id]


def test_search_matches_translated_text_and_returns_original(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text="반도체수요가예상보다강하고메모리가격상승가능성이커지고있습니다",
        source_document_id="translation-search",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )
    detect_missing_languages(pg_conn, force=True)
    translate_missing_chunks(
        pg_conn,
        provider=FakeTranslationProvider("Memory demand is improving quickly."),
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
    )

    results = search_documents_window(pg_conn, "memory demand", limit=5)

    assert results[0]["document_id"] == document_id
    assert results[0]["match_source"] == "translation_text"
    assert "메모리" in results[0]["snippet"]
    assert "Memory demand" in results[0]["translated_snippet"]


def test_translation_embedding_can_power_semantic_search(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text="반도체수요가예상보다강하고메모리가격상승가능성이커지고있습니다",
        source_document_id="translation-vector",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )
    query_vector = [1.0] + [0.0] * 1535
    detect_missing_languages(pg_conn, force=True)
    translate_missing_chunks(
        pg_conn,
        provider=FakeTranslationProvider("Memory demand is improving quickly."),
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
    )
    embed_missing_translations(
        pg_conn,
        provider=FakeEmbeddingProvider(query_vector),
        target_language="en",
        model="test-embed",
        dimensions=1536,
        batch_size=5,
        limit=10,
    )

    results = semantic_search_documents(
        pg_conn,
        query_vector=query_vector,
        embedding_model="test-embed",
        limit=5,
    )

    assert results[0]["document_id"] == document_id
    assert results[0]["match_source"] == "translation_embedding"
    assert "Memory demand" in results[0]["translated_snippet"]


def test_theme_lookup_can_match_translation_text(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text="反導体需要急増利益率改善",
        source_document_id="translation-theme",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )
    create_theme(pg_conn, "Memory Recovery", aliases=["margin improvement"])
    detect_missing_languages(pg_conn, force=True)
    translate_missing_chunks(
        pg_conn,
        provider=FakeTranslationProvider("Semiconductor demand and margin improvement."),
        model="fake-translator",
        prompt_version="test_prompt",
        limit=10,
        batch_size=5,
    )

    results = theme_documents(pg_conn, "Memory Recovery", limit=5)

    assert [result["document_id"] for result in results] == [document_id]
    assert results[0]["match_source"] == "translation_text"


def test_search_downranks_noise_but_does_not_hide_it(pg_conn):
    noise_id = insert_test_document(
        pg_conn,
        text="alpha catalyst LOL",
        source_document_id="noise-search",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="noise",
    )
    normal_id = insert_test_document(
        pg_conn,
        text="alpha catalyst revenue increased 25 percent with sourced detail",
        source_document_id="normal-search",
        posted_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
        quality_label="normal",
    )

    results = search_documents_window(pg_conn, "alpha catalyst", limit=2)

    assert [result["document_id"] for result in results] == [normal_id, noise_id]
    assert results[1]["quality_label"] == "noise"


def test_search_matches_document_titles(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        title="Markets Daily: Nvidia and the red-hot chip rally",
        text="The body discusses broader market structure without the exact title phrase.",
        source_document_id="title-search",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )

    results = search_documents_window(pg_conn, "red-hot chip rally", limit=5)

    assert [result["document_id"] for result in results] == [document_id]
    assert results[0]["title"] == "Markets Daily: Nvidia and the red-hot chip rally"


def test_x_article_ingestion_participates_in_search(pg_conn, tmp_path: Path):
    path = tmp_path / "x-article.md"
    path.write_text(
        """---
research_memory_type: "x_article_export"
schema_version: "x_article_markdown_v1"
title: "SIVE CPO Laser Chokepoint"
source: "X Articles"
author: "Alea"
author_handle: "aleabitoreddit"
url: "https://x.com/i/article/2056688641448321024"
published_at: "2026-05-19T10:59:03+00:00"
source_document_id: "https://x.com/i/article/2056688641448321024"
canonical_content_hash: "hash:x-article"
---

# SIVE CPO Laser Chokepoint

## Article Body

Sivers Photonics maps to $SIVE optical CPO supply-chain customers.
""",
        encoding="utf-8",
    )

    result = ingest_x_article_markdown_file(pg_conn, path)
    rows = search_documents_window(pg_conn, "Sivers Photonics CPO", limit=5)

    assert result.documents_inserted == 1
    assert any(
        row["source_document_id"] == "https://x.com/i/article/2056688641448321024"
        for row in rows
    )
    with pg_conn.cursor() as cur:
        cur.execute(
            "SELECT document_type FROM documents WHERE source_document_id = %s",
            ("https://x.com/i/article/2056688641448321024",),
        )
        assert cur.fetchone()["document_type"] == "x_article"


def test_search_adds_neighbor_chunks_for_long_form_documents(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        document_type="newsletter_email",
        title="Long form SpaceX context",
        text="intro chunk\n\nSpaceX catalyst detail\n\nclosing chunk",
        chunks=[
            "intro macro context before the match",
            "SpaceX catalyst detail about supply chain and launch cadence",
            "closing valuation context after the match",
        ],
        source_document_id="long-context",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )

    results = search_documents_window(pg_conn, "SpaceX catalyst", limit=1)

    assert results[0]["document_id"] == document_id
    assert results[0]["matched_chunk_index"] == 1
    assert results[0]["chunk_count"] == 3
    assert results[0]["context_before"][0]["chunk_index"] == 0
    assert results[0]["context_after"][0]["chunk_index"] == 2


def test_search_context_does_not_use_next_tweet_as_neighbor(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        text="unique alpha tweet",
        source_document_id="tweet-context-one",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )
    insert_test_document(
        pg_conn,
        text="chronologically adjacent but unrelated tweet",
        source_document_id="tweet-context-two",
        posted_at=datetime(2026, 5, 20, 1, tzinfo=timezone.utc),
        quality_label="normal",
    )

    results = search_documents_window(pg_conn, "unique alpha", limit=1)

    assert results[0]["document_id"] == document_id
    assert results[0]["chunk_count"] == 1
    assert "context_before" not in results[0]
    assert "context_after" not in results[0]


def test_search_full_document_returns_all_parent_chunks(pg_conn):
    document_id = insert_test_document(
        pg_conn,
        document_type="article_markdown",
        text="first chunk\n\nsecond alpha chunk",
        chunks=["first chunk", "second alpha chunk"],
        source_document_id="full-document",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="normal",
    )

    results = search_documents_window(
        pg_conn,
        "alpha",
        limit=1,
        full_document=True,
    )

    assert results[0]["document_id"] == document_id
    assert [chunk["chunk_index"] for chunk in results[0]["full_document_chunks"]] == [0, 1]


def test_theme_excludes_noise_by_default_and_can_include_it(pg_conn):
    noise_id = insert_test_document(
        pg_conn,
        text="alpha catalyst LOL",
        source_document_id="noise-theme",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="noise",
    )
    normal_id = insert_test_document(
        pg_conn,
        text="alpha catalyst revenue increased 25 percent with sourced detail",
        source_document_id="normal-theme",
        posted_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
        quality_label="normal",
    )
    create_theme(pg_conn, "Alpha Theme", aliases=["alpha catalyst"])

    default_results = theme_documents(pg_conn, "Alpha Theme", limit=5)
    include_results = theme_documents(pg_conn, "Alpha Theme", limit=5, include_noise=True)

    assert [result["document_id"] for result in default_results] == [normal_id]
    assert {result["document_id"] for result in include_results} == {normal_id, noise_id}


def test_semantic_search_downranks_noise_with_pgvector(pg_conn):
    query_vector = [1.0] + [0.0] * 1535
    close_vector = [0.99, 0.1] + [0.0] * 1534
    noise_id = insert_test_document(
        pg_conn,
        text="perfect vector match but low signal LOL",
        source_document_id="noise-vector",
        posted_at=datetime(2026, 5, 20, tzinfo=timezone.utc),
        quality_label="noise",
        embedding=query_vector,
    )
    normal_id = insert_test_document(
        pg_conn,
        text="slightly less close vector match with sourced research detail",
        source_document_id="normal-vector",
        posted_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
        quality_label="normal",
        embedding=close_vector,
    )

    results = semantic_search_documents(pg_conn, query_vector=query_vector, limit=2)

    assert [result["document_id"] for result in results] == [normal_id, noise_id]


def test_theme_membership_appears_in_graph_neighborhood(pg_conn):
    add_theme_ticker_membership(
        pg_conn,
        theme_name="AI buildout",
        ticker="AMD",
        status="canonical",
        reason="Manual test membership.",
    )

    neighborhood = graph_neighborhood(pg_conn, node_type="entity", identifier="AMD", depth=1)

    assert any(node["name"] == "AI buildout" for node in neighborhood["nodes"])
    assert any(
        edge["relationship_type"] == "BELONGS_TO_THEME"
        and edge["status"] == "canonical"
        for edge in neighborhood["edges"]
    )


def test_research_edge_add_and_mark_respects_status(pg_conn):
    add_theme_ticker_membership(pg_conn, theme_name="Optical networking", ticker="AVGO")
    entity = resolve_node(pg_conn, "entity", "AVGO")
    theme = resolve_node(pg_conn, "theme", "Optical networking")

    edge_id = add_research_edge(
        pg_conn,
        from_ref=entity,
        relationship_type="benefits_from",
        to_ref=theme,
        status="proposed",
        confidence=0.7,
        reason="Manual hypothesis under review.",
        created_by="pytest",
    )
    mark_research_edge(pg_conn, edge_id, status="canonical")

    with pg_conn.cursor() as cur:
        cur.execute("SELECT status FROM research_edges WHERE id = %s", (edge_id,))
        assert cur.fetchone()["status"] == "canonical"


def test_graph_sync_projects_relational_truth_into_age(pg_conn):
    add_theme_ticker_membership(
        pg_conn,
        theme_name="Semiconductors",
        ticker="NVDA",
        status="canonical",
        reason="Manual test membership.",
    )

    graph_name = "research_memory_pytest"
    try:
        result = sync_age_graph(pg_conn, graph_name=graph_name)

        assert result.nodes_created >= 2
        assert result.edges_created >= 1
        with pg_conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM ag_catalog.cypher(
                  'research_memory_pytest',
                  $$ MATCH (n) RETURN count(n) $$
                ) AS (nodes agtype)
                """
            )
            assert int(str(cur.fetchone()["nodes"])) == result.nodes_created
            cur.execute(
                """
                SELECT * FROM ag_catalog.cypher(
                  'research_memory_pytest',
                  $$ MATCH ()-[r]->() RETURN count(r) $$
                ) AS (edges agtype)
                """
            )
            assert int(str(cur.fetchone()["edges"])) == result.edges_created
    finally:
        with pg_conn.cursor() as cur:
            cur.execute(
                """
                SELECT ag_catalog.drop_graph(%s, true)
                WHERE EXISTS (SELECT 1 FROM ag_catalog.ag_graph WHERE name = %s)
                """,
                (graph_name, graph_name),
            )
        pg_conn.commit()


def test_theme_exchange_imports_rejected_membership_with_actor(pg_conn):
    incoming = empty_theme_pack(exported_by="Gabe")
    incoming["themes"] = [
        {
            "name": "AI Accelerators And Memory",
            "status": "canonical",
            "description": "AI compute supply chain.",
            "aliases": ["AI Accelerators And Memory", "AI compute"],
            "updated_by": "Gabe",
        }
    ]
    incoming["memberships"] = [
        {
            "theme": "AI Accelerators And Memory",
            "ticker": "TSLA",
            "status": "rejected",
            "reason": "Not a direct accelerator supply-chain name.",
            "updated_by": "Gabe",
        }
    ]
    current = theme_pack_from_db(pg_conn)
    delta = diff_theme_packs(incoming, current)

    applied = apply_theme_pack_delta(pg_conn, incoming, delta)
    exported = theme_pack_from_db(pg_conn)

    assert applied == {"themes": 1, "memberships": 1}
    assert exported["themes"][0]["status"] == "canonical"
    assert exported["themes"][0]["updated_by"] == "Gabe"
    assert exported["memberships"][0]["ticker"] == "TSLA"
    assert exported["memberships"][0]["status"] == "rejected"
    assert exported["memberships"][0]["updated_by"] == "Gabe"
