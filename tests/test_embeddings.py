import pytest

from research_memory.embeddings import embedding_to_pgvector, parse_embedding_response


def test_embedding_to_pgvector_formats_numeric_values():
    assert embedding_to_pgvector([0.1, -2, 3.1415926535]) == "[0.1,-2,3.14159265]"


def test_parse_embedding_response_preserves_input_order_and_usage():
    payload = {
        "data": [
            {"index": 1, "embedding": [0.3, 0.4]},
            {"index": 0, "embedding": [0.1, 0.2]},
        ],
        "usage": {"prompt_tokens": 12, "total_tokens": 12},
    }

    batch = parse_embedding_response(payload, expected_count=2)

    assert batch.embeddings == [[0.1, 0.2], [0.3, 0.4]]
    assert batch.usage.prompt_tokens == 12
    assert batch.usage.total_tokens == 12


def test_parse_embedding_response_rejects_count_mismatch():
    with pytest.raises(RuntimeError):
        parse_embedding_response({"data": []}, expected_count=1)
