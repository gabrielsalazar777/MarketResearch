import json

import pytest

from research_memory.translation import parse_translation_payload


def response_payload(body: dict) -> dict:
    return {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(body),
                    }
                ],
            }
        ],
        "usage": {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18},
    }


def test_parse_translation_payload_validates_and_returns_usage():
    batch = parse_translation_payload(
        response_payload(
            {
                "translations": [
                    {
                        "id": "101",
                        "source_language": "ko",
                        "target_language": "en",
                        "translated_text": "Memory demand is improving.",
                        "confidence": 0.91,
                        "notes": "Preserved market wording.",
                    }
                ]
            }
        ),
        expected_ids=["101"],
        target_language="en",
    )

    assert batch.translations[0].translated_text == "Memory demand is improving."
    assert batch.translations[0].confidence == 0.91
    assert batch.usage.total_tokens == 18


def test_parse_translation_payload_rejects_missing_ids():
    with pytest.raises(RuntimeError, match="omitted ids"):
        parse_translation_payload(
            response_payload({"translations": []}),
            expected_ids=["101"],
            target_language="en",
        )


def test_parse_translation_payload_rejects_wrong_target_language():
    with pytest.raises(RuntimeError, match="targeted"):
        parse_translation_payload(
            response_payload(
                {
                    "translations": [
                        {
                            "id": "101",
                            "source_language": "ko",
                            "target_language": "es",
                            "translated_text": "La demanda mejora.",
                            "confidence": 0.9,
                            "notes": "",
                        }
                    ]
                }
            ),
            expected_ids=["101"],
            target_language="en",
        )
