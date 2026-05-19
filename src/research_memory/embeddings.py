"""Embedding provider interfaces and OpenAI implementation."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Protocol

from .config import openai_api_key

OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"


@dataclass(frozen=True)
class EmbeddingUsage:
    prompt_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class EmbeddingBatch:
    embeddings: List[List[float]]
    usage: EmbeddingUsage


class EmbeddingProvider(Protocol):
    def embed_texts(
        self,
        texts: List[str],
        *,
        model: str,
        dimensions: int,
    ) -> EmbeddingBatch:
        """Return embeddings in the same order as input texts."""


def embedding_to_pgvector(values: List[float]) -> str:
    """Serialize an embedding for pgvector's text input format."""
    return "[" + ",".join(f"{float(value):.9g}" for value in values) + "]"


def parse_embedding_response(payload: Dict[str, Any], expected_count: int) -> EmbeddingBatch:
    rows = sorted(payload.get("data", []), key=lambda item: item.get("index", 0))
    embeddings = [list(row["embedding"]) for row in rows]
    if len(embeddings) != expected_count:
        raise RuntimeError(
            f"Embedding response returned {len(embeddings)} vectors for {expected_count} inputs."
        )
    usage = payload.get("usage") or {}
    return EmbeddingBatch(
        embeddings=embeddings,
        usage=EmbeddingUsage(
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
        ),
    )


class OpenAIEmbeddingClient:
    """Small stdlib OpenAI embeddings adapter."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = OPENAI_EMBEDDINGS_URL,
        timeout_seconds: int = 60,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    @classmethod
    def from_env(cls) -> "OpenAIEmbeddingClient":
        return cls(api_key=openai_api_key())

    def embed_texts(
        self,
        texts: List[str],
        *,
        model: str,
        dimensions: int,
    ) -> EmbeddingBatch:
        if not texts:
            return EmbeddingBatch(embeddings=[], usage=EmbeddingUsage())

        payload: Dict[str, Any] = {
            "input": texts,
            "model": model,
            "dimensions": dimensions,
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
                return parse_embedding_response(response_payload, len(texts))
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504}:
                    raise RuntimeError(f"OpenAI embeddings request failed with HTTP {exc.code}.") from exc
            except urllib.error.URLError as exc:
                last_error = exc

            if attempt < self.max_retries:
                time.sleep(min(2 ** attempt, 8))

        raise RuntimeError("OpenAI embeddings request failed after retries.") from last_error
