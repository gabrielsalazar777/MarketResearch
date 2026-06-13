"""Translation provider interfaces and OpenAI Responses implementation."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol

from .config import openai_api_key

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
AUTO_TRANSLATION_PROMPT_VERSION = "auto"
TWEET_TRANSLATION_PROMPT_VERSION = "finance_tweet_translation_v2"
CONTEXT_TRANSLATION_PROMPT_VERSION = "market_evidence_context_translation_v1"
DEFAULT_TRANSLATION_PROMPT_VERSION = AUTO_TRANSLATION_PROMPT_VERSION


@dataclass(frozen=True)
class TranslationInput:
    id: str
    text: str
    source_language: str
    document_type: str = "tweet"
    title: Optional[str] = None
    source_document_id: Optional[str] = None
    chunk_index: Optional[int] = None
    chunk_count: Optional[int] = None
    previous_text: Optional[str] = None
    next_text: Optional[str] = None

    @property
    def is_tweet(self) -> bool:
        return self.document_type == "tweet"


@dataclass(frozen=True)
class TranslationOutput:
    id: str
    source_language: str
    target_language: str
    translated_text: str
    confidence: float
    notes: str = ""


@dataclass(frozen=True)
class TranslationUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class TranslationBatch:
    translations: List[TranslationOutput]
    usage: TranslationUsage


class TranslationProvider(Protocol):
    def translate_texts(
        self,
        items: List[TranslationInput],
        *,
        target_language: str,
        model: str,
        prompt_version: str,
    ) -> TranslationBatch:
        """Return translations in the same logical id space as input items."""


def translation_mode_for_document_type(document_type: str | None) -> str:
    return "tweet" if document_type == "tweet" else "context"


def effective_translation_prompt_version(prompt_version: str, translation_mode: str) -> str:
    if prompt_version != AUTO_TRANSLATION_PROMPT_VERSION:
        return prompt_version
    if translation_mode == "tweet":
        return TWEET_TRANSLATION_PROMPT_VERSION
    return CONTEXT_TRANSLATION_PROMPT_VERSION


def short_form_translation_prompt() -> str:
    return (
        "You translate non-English finance and market tweets into English. Return JSON only. "
        "Every natural-language phrase from the source text must be translated into English. "
        "Do not leave source-language sentences untranslated unless the phrase is a proper "
        "noun, ticker, company/product/person name, @handle, URL, or cashtag. Translate "
        "faithfully without summarizing, interpreting, adding investment advice, or removing "
        "uncertainty. Preserve cashtags, tickers, proper names, @handles, URLs, numbers, "
        "dates, percentages, units, and market slang as literally as possible."
    )


def context_translation_prompt() -> str:
    return (
        "You translate non-English market research evidence chunks into English. Return JSON "
        "only. Each item has a target text chunk and may include title, document type, source "
        "id, previous chunk, and next chunk. Use surrounding context only to resolve pronouns, "
        "abbreviations, section references, and domain terminology. Translate only the target "
        "text field; do not translate the surrounding context as part of the output. Do not "
        "summarize, interpret, add investment advice, omit uncertainty, or rewrite the author's "
        "meaning. Preserve cashtags, tickers, proper names, @handles, URLs, numbers, dates, "
        "percentages, units, bullets, arrows, and market terminology as literally as possible."
    )


def system_prompt_for_items(items: List[TranslationInput]) -> str:
    if items and all(item.is_tweet for item in items):
        return short_form_translation_prompt()
    return context_translation_prompt()


def input_payload_for_item(item: TranslationInput) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "id": item.id,
        "source_language": item.source_language,
        "text": item.text,
    }
    if not item.is_tweet:
        payload.update(
            {
                "document_type": item.document_type,
                "title": item.title,
                "source_document_id": item.source_document_id,
                "chunk_index": item.chunk_index,
                "chunk_count": item.chunk_count,
                "previous_chunk_context": item.previous_text,
                "next_chunk_context": item.next_text,
            }
        )
    return payload


def translation_response_schema() -> Dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "translations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string"},
                        "source_language": {"type": "string"},
                        "target_language": {"type": "string"},
                        "translated_text": {"type": "string"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "notes": {"type": "string"},
                    },
                    "required": [
                        "id",
                        "source_language",
                        "target_language",
                        "translated_text",
                        "confidence",
                        "notes",
                    ],
                },
            }
        },
        "required": ["translations"],
    }


def extract_response_text(payload: Dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct

    pieces: List[str] = []
    for output_item in payload.get("output", []) or []:
        for content_item in output_item.get("content", []) or []:
            item_type = content_item.get("type")
            text = content_item.get("text")
            if item_type in {"output_text", "text"} and isinstance(text, str):
                pieces.append(text)
    if not pieces:
        raise RuntimeError("OpenAI translation response did not include output text.")
    return "".join(pieces)


def usage_from_response(payload: Dict[str, Any]) -> TranslationUsage:
    usage = payload.get("usage") or {}
    input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or input_tokens + output_tokens)
    return TranslationUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
    )


def parse_translation_payload(
    payload: Dict[str, Any],
    *,
    expected_ids: List[str],
    target_language: str,
) -> TranslationBatch:
    text = extract_response_text(payload)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("OpenAI translation response was not valid JSON.") from exc

    rows = parsed.get("translations")
    if not isinstance(rows, list):
        raise RuntimeError("OpenAI translation JSON omitted translations array.")

    expected = set(expected_ids)
    seen: set[str] = set()
    outputs: List[TranslationOutput] = []
    for row in rows:
        if not isinstance(row, dict):
            raise RuntimeError("OpenAI translation item was not an object.")
        item_id = str(row.get("id") or "")
        if not item_id:
            raise RuntimeError("OpenAI translation item omitted id.")
        if item_id in seen:
            raise RuntimeError(f"OpenAI translation response duplicated id {item_id}.")
        if item_id not in expected:
            raise RuntimeError(f"OpenAI translation response returned unexpected id {item_id}.")
        translated_text = str(row.get("translated_text") or "").strip()
        if not translated_text:
            raise RuntimeError(f"OpenAI translation response for {item_id} was empty.")
        row_target = str(row.get("target_language") or "")
        if row_target != target_language:
            raise RuntimeError(
                f"OpenAI translation response for {item_id} targeted {row_target!r}, "
                f"expected {target_language!r}."
            )
        confidence = float(row.get("confidence") or 0)
        if confidence < 0 or confidence > 1:
            raise RuntimeError(f"OpenAI translation confidence for {item_id} was out of range.")
        outputs.append(
            TranslationOutput(
                id=item_id,
                source_language=str(row.get("source_language") or ""),
                target_language=row_target,
                translated_text=translated_text,
                confidence=confidence,
                notes=str(row.get("notes") or ""),
            )
        )
        seen.add(item_id)

    missing = expected - seen
    if missing:
        missing_text = ", ".join(sorted(missing))
        raise RuntimeError(f"OpenAI translation response omitted ids: {missing_text}.")

    return TranslationBatch(translations=outputs, usage=usage_from_response(payload))


class OpenAITranslationClient:
    """Small stdlib OpenAI Responses API adapter for cached translation."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = OPENAI_RESPONSES_URL,
        timeout_seconds: int = 90,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    @classmethod
    def from_env(cls) -> "OpenAITranslationClient":
        return cls(api_key=openai_api_key())

    def translate_texts(
        self,
        items: List[TranslationInput],
        *,
        target_language: str,
        model: str,
        prompt_version: str,
    ) -> TranslationBatch:
        if not items:
            return TranslationBatch(translations=[], usage=TranslationUsage())

        payload: Dict[str, Any] = {
            "model": model,
            "input": [
                {
                    "role": "system",
                    "content": system_prompt_for_items(items),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "target_language": target_language,
                            "prompt_version": prompt_version,
                            "items": [input_payload_for_item(item) for item in items],
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "research_memory_translation_batch",
                    "strict": True,
                    "schema": translation_response_schema(),
                }
            },
        }
        encoded = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            request = urllib.request.Request(
                self.base_url,
                data=encoded,
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    response_payload = json.loads(response.read().decode("utf-8"))
                return parse_translation_payload(
                    response_payload,
                    expected_ids=[item.id for item in items],
                    target_language=target_language,
                )
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504}:
                    detail = exc.read().decode("utf-8", errors="replace")[:500]
                    raise RuntimeError(
                        f"OpenAI translation request failed with HTTP {exc.code}: {detail}"
                    ) from exc
            except urllib.error.URLError as exc:
                last_error = exc

            if attempt < self.max_retries:
                time.sleep(min(2 ** attempt, 8))

        raise RuntimeError("OpenAI translation request failed after retries.") from last_error
