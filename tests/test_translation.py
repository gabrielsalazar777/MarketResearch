import json

import pytest

from research_memory.translation import (
    TranslationInput,
    context_translation_prompt,
    input_payload_for_item,
    parse_translation_payload,
    short_form_translation_prompt,
    system_prompt_for_items,
)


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


def test_translation_prompt_uses_tweet_mode_for_tweets_only():
    prompt = system_prompt_for_items(
        [TranslationInput(id="1", text="반도체 수요 강함", source_language="ko")]
    )

    assert prompt == short_form_translation_prompt()
    assert "tweets" in prompt


def test_translation_prompt_uses_context_mode_for_long_form_chunks():
    item = TranslationInput(
        id="2",
        text="La demande de mémoire augmente fortement.",
        source_language="fr",
        document_type="x_article",
        title="Semi analysis",
        source_document_id="article:1",
        chunk_index=1,
        chunk_count=3,
        previous_text="Contexte avant.",
        next_text="Contexte après.",
    )

    prompt = system_prompt_for_items([item])
    payload = input_payload_for_item(item)

    assert prompt == context_translation_prompt()
    assert "surrounding context" in prompt
    assert payload["previous_chunk_context"] == "Contexte avant."
    assert payload["next_chunk_context"] == "Contexte après."
