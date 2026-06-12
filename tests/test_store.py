from research_memory.parsers import ParsedPdfDocument, ParsedPdfPage
from research_memory.store import (
    build_pdf_page_chunks,
    merge_hybrid_results,
    update_chunk_embeddings,
    upsert_translation_embeddings,
)


class RecordingCursor:
    def __init__(self) -> None:
        self.calls = []
        self.rowcount = 2

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        self.calls.append((str(query), list(params or [])))


class RecordingConnection:
    def __init__(self) -> None:
        self.cursor_obj = RecordingCursor()

    def cursor(self):
        return self.cursor_obj


def test_build_pdf_page_chunks_keeps_page_metadata():
    pdf = ParsedPdfDocument(
        source_document_id="pdf:abc",
        title="Sample",
        source_name="Local PDF",
        author_name=None,
        url=None,
        published_at=None,
        raw_text="Page one\n\nPage two",
        normalized_text="Page one Page two",
        pages=[
            ParsedPdfPage(
                page_number=1,
                raw_text="Page one mentions optical networking.",
                normalized_text="Page one mentions optical networking.",
                char_count=37,
            ),
            ParsedPdfPage(
                page_number=2,
                raw_text="Page two mentions co-packaged optics.",
                normalized_text="Page two mentions co-packaged optics.",
                char_count=37,
            ),
        ],
        raw_payload={},
        metadata={},
        content_hash="abc",
    )

    chunks, chunk_metadata = build_pdf_page_chunks(pdf)

    assert chunks == [
        "Page one mentions optical networking.",
        "Page two mentions co-packaged optics.",
    ]
    assert chunk_metadata[0]["page_number"] == 1
    assert chunk_metadata[1]["page_number"] == 2
    assert chunk_metadata[1]["source"] == "pdf_page"


def test_merge_hybrid_results_combines_text_and_semantic_hits():
    text_results = [
        {
            "document_id": 1,
            "posted_at": "2026-05-19T12:00:00+00:00",
            "reason_returned": "text_search",
            "directness": "direct_text",
        }
    ]
    semantic_results = [
        {
            "document_id": 1,
            "posted_at": "2026-05-19T12:00:00+00:00",
            "reason_returned": "semantic_vector",
            "directness": "semantic_chunk",
            "semantic_distance": 0.22,
            "location": "page 3",
        },
        {
            "document_id": 2,
            "posted_at": None,
            "reason_returned": "semantic_vector",
            "directness": "semantic_chunk",
            "semantic_distance": 0.31,
        },
    ]

    merged = merge_hybrid_results(text_results, semantic_results, limit=10)

    assert merged[0]["document_id"] == 1
    assert merged[0]["reason_returned"] == "hybrid_text_semantic"
    assert merged[0]["directness"] == "text_and_semantic"
    assert merged[0]["retrieval_modes"] == ["text", "semantic"]
    assert merged[0]["location"] == "page 3"
    assert merged[1]["document_id"] == 2


def test_merge_hybrid_results_downranks_noise():
    text_results = [
        {
            "document_id": 1,
            "posted_at": "2026-05-19T12:00:00+00:00",
            "reason_returned": "text_search",
            "directness": "direct_text",
            "quality_label": "noise",
        },
        {
            "document_id": 2,
            "posted_at": "2026-05-19T11:00:00+00:00",
            "reason_returned": "text_search",
            "directness": "direct_text",
            "quality_label": "normal",
        },
    ]

    merged = merge_hybrid_results(text_results, [], limit=10)

    assert merged[0]["document_id"] == 2
    assert merged[1]["document_id"] == 1


def test_update_chunk_embeddings_uses_one_batch_statement():
    conn = RecordingConnection()

    updated = update_chunk_embeddings(
        conn,
        rows=[(1, [0.1, 0.2]), (2, [0.3, 0.4])],
        model="test-model",
    )

    assert updated == 2
    assert len(conn.cursor_obj.calls) == 1
    query, params = conn.cursor_obj.calls[0]
    assert "UPDATE document_chunks AS dc" in query
    assert params == ["test-model", 1, "[0.1,0.2]", 2, "[0.3,0.4]"]


def test_upsert_translation_embeddings_uses_one_batch_statement():
    conn = RecordingConnection()

    updated = upsert_translation_embeddings(
        conn,
        rows=[(10, [0.1, 0.2]), (11, [0.3, 0.4])],
        model="test-model",
    )

    assert updated == 2
    assert len(conn.cursor_obj.calls) == 1
    query, params = conn.cursor_obj.calls[0]
    assert "INSERT INTO chunk_translation_embeddings" in query
    assert "ON CONFLICT" in query
    assert params == [
        10,
        "[0.1,0.2]",
        "test-model",
        11,
        "[0.3,0.4]",
        "test-model",
    ]
