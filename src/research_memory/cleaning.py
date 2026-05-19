"""Text and tweet cleaning helpers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

KEEP_TWEET_FIELDS = (
    "id",
    "created_at",
    "full_text",
    "screen_name",
    "name",
    "user_id",
    "in_reply_to",
    "retweeted_status",
    "quoted_status",
    "favorite_count",
    "retweet_count",
    "bookmark_count",
    "quote_count",
    "reply_count",
    "views_count",
    "url",
)

WHITESPACE_RE = re.compile(r"\s+")
ZERO_WIDTH_RE = re.compile("[\u200b\u200c\u200d\ufeff]")
POSTGRES_UNSAFE_RE = re.compile("\x00")
PARAGRAPH_RE = re.compile(r"\n+")


def strip_unsafe_text_chars(text: Optional[str]) -> str:
    """Remove text characters that cannot be stored in Postgres TEXT/JSONB."""
    if not text:
        return ""
    return POSTGRES_UNSAFE_RE.sub("", text)


def normalize_text(text: Optional[str]) -> str:
    """Normalize source text for search while preserving meaningful characters."""
    if not text:
        return ""
    cleaned = strip_unsafe_text_chars(text)
    cleaned = ZERO_WIDTH_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = WHITESPACE_RE.sub(" ", cleaned)
    return cleaned.strip()


def compact_snippet(text: str, limit: int = 280) -> str:
    """Return a compact display snippet."""
    normalized = normalize_text(text)
    if len(normalized) <= limit:
        return normalized
    return normalized[: max(0, limit - 3)].rstrip() + "..."


def split_text_chunks(text: str, max_chars: int = 2400) -> List[str]:
    """Split longer text into paragraph-ish chunks for search and embeddings."""
    paragraphs = [normalize_text(part) for part in PARAGRAPH_RE.split(text or "")]
    paragraphs = [part for part in paragraphs if part]
    chunks: List[str] = []
    current = ""

    for paragraph in paragraphs:
        if len(paragraph) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            words = paragraph.split()
            piece = ""
            for word in words:
                candidate = f"{piece} {word}".strip()
                if len(candidate) <= max_chars:
                    piece = candidate
                else:
                    if piece:
                        chunks.append(piece)
                    piece = word
            if piece:
                chunks.append(piece)
            continue

        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = paragraph

    if current:
        chunks.append(current)
    return chunks or [normalize_text(text)]


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def iter_records(payload: Any) -> Iterable[Dict[str, Any]]:
    """Yield dict records from a list, single dict, or {'data': [...]} payload."""
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict) and isinstance(payload.get("data"), list):
        records = payload["data"]
    elif isinstance(payload, dict):
        records = [payload]
    else:
        raise ValueError("Unsupported JSON structure; expected list or dict.")

    for item in records:
        if isinstance(item, dict):
            yield item


def clean_tweet_records(payload: Any) -> List[Dict[str, Any]]:
    """Create a compact cleaned view of tweet records without mutating raw input."""
    cleaned = []
    for item in iter_records(payload):
        record = {field: item.get(field) for field in KEEP_TWEET_FIELDS}
        record["normalized_text"] = normalize_text(item.get("full_text"))
        cleaned.append(record)
    return cleaned
