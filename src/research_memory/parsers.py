"""Source-shape adapters."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pypdf import PdfReader

from .cleaning import iter_records, normalize_text, strip_unsafe_text_chars

MONTH_NUMBERS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
VISIBLE_MONTH_PATTERN = "|".join(MONTH_NUMBERS)
VISIBLE_TIMESTAMP_RE = re.compile(
    rf"\b(?P<month>{VISIBLE_MONTH_PATTERN})\s+"
    r"(?P<day>\d{1,2}),\s+"
    r"(?P<year>\d{4})"
    r"(?:\s*(?:\||,|-)?\s*"
    r"(?P<hour>\d{1,2})"
    r"(?::(?P<minute>\d{2}))?"
    r"\s*(?P<ampm>am|pm)?"
    r"\s*(?P<tz>[A-Z]{2,4})?"
    r")?",
    re.IGNORECASE,
)
FILENAME_DATE_RE = re.compile(r"\b(?P<year>20\d{2})[-_](?P<month>\d{1,2})[-_](?P<day>\d{1,2})\b")
FILENAME_COMPACT_DATE_RE = re.compile(r"\b(?P<year>20\d{2})(?P<month>\d{2})(?P<day>\d{2})\b")
TIMEZONE_OFFSETS = {
    "UTC": timezone.utc,
    "GMT": timezone.utc,
    "HKT": timezone(timedelta(hours=8)),
    "EST": timezone(timedelta(hours=-5)),
    "EDT": timezone(timedelta(hours=-4)),
    "CST": timezone(timedelta(hours=-6)),
    "CDT": timezone(timedelta(hours=-5)),
    "MST": timezone(timedelta(hours=-7)),
    "MDT": timezone(timedelta(hours=-6)),
    "PST": timezone(timedelta(hours=-8)),
    "PDT": timezone(timedelta(hours=-7)),
}


@dataclass(frozen=True)
class ParsedTweet:
    """Normalized representation of the current root tweet export shape."""

    source_document_id: str
    created_at: Optional[datetime]
    raw_text: str
    normalized_text: str
    screen_name: Optional[str]
    name: Optional[str]
    user_id: Optional[str]
    url: Optional[str]
    raw_payload: Dict[str, Any]
    metadata: Dict[str, Any]
    content_hash: str


@dataclass(frozen=True)
class ParsedMarkdownArticle:
    """Normalized representation of a local Markdown article file."""

    source_document_id: str
    title: str
    source_name: str
    author_name: Optional[str]
    author_handle: Optional[str]
    url: Optional[str]
    published_at: Optional[datetime]
    raw_text: str
    body_text: str
    normalized_text: str
    raw_payload: Dict[str, Any]
    metadata: Dict[str, Any]
    content_hash: str


@dataclass(frozen=True)
class ParsedPdfPage:
    """Extracted text for one PDF page."""

    page_number: int
    raw_text: str
    normalized_text: str
    char_count: int


@dataclass(frozen=True)
class ParsedPdfDocument:
    """Normalized representation of a local PDF document."""

    source_document_id: str
    title: str
    source_name: str
    author_name: Optional[str]
    url: Optional[str]
    published_at: Optional[datetime]
    raw_text: str
    normalized_text: str
    pages: List[ParsedPdfPage]
    raw_payload: Dict[str, Any]
    metadata: Dict[str, Any]
    content_hash: str


@dataclass(frozen=True)
class TimestampDerivation:
    value: Optional[datetime]
    source: str
    raw_value: Optional[str] = None

    def as_metadata(self) -> Dict[str, Optional[str]]:
        return {
            "source": self.source,
            "raw_value": self.raw_value,
            "value": self.value.isoformat() if self.value else None,
        }


def stable_json_hash(payload: Dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def stable_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_tweet_timestamp(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    candidates = [
        "%Y-%m-%d %H:%M:%S %z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
    ]
    normalized = value.replace("Z", "+00:00")
    for fmt in candidates:
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def parse_pdf_timestamp(value: Any) -> Optional[datetime]:
    """Parse common PDF metadata date values like D:20260416191159Z."""
    if not value or not isinstance(value, str):
        return None
    match = re.match(
        r"^D:(?P<year>\d{4})"
        r"(?P<month>\d{2})?"
        r"(?P<day>\d{2})?"
        r"(?P<hour>\d{2})?"
        r"(?P<minute>\d{2})?"
        r"(?P<second>\d{2})?"
        r"(?P<tz>Z|[+-]\d{2}'?\d{2}'?)?$",
        value.strip(),
    )
    if not match:
        return parse_tweet_timestamp(value)

    groups = match.groupdict()
    parts = {
        "year": int(groups["year"]),
        "month": int(groups["month"] or "1"),
        "day": int(groups["day"] or "1"),
        "hour": int(groups["hour"] or "0"),
        "minute": int(groups["minute"] or "0"),
        "second": int(groups["second"] or "0"),
    }
    tz_value = groups.get("tz")
    tzinfo = None
    if tz_value == "Z":
        tzinfo = timezone.utc
    elif tz_value:
        sign = 1 if tz_value.startswith("+") else -1
        digits = re.sub(r"\D", "", tz_value)
        hours = int(digits[:2] or "0")
        minutes = int(digits[2:4] or "0")
        tzinfo = timezone(sign * timedelta(hours=hours, minutes=minutes))

    try:
        return datetime(**parts, tzinfo=tzinfo)
    except ValueError:
        return None


def make_visible_datetime(match: re.Match[str]) -> Optional[datetime]:
    month = MONTH_NUMBERS[match.group("month").lower()]
    day = int(match.group("day"))
    year = int(match.group("year"))
    hour_raw = match.group("hour")
    minute_raw = match.group("minute")
    ampm = (match.group("ampm") or "").lower()
    tz_name = (match.group("tz") or "UTC").upper()

    hour = int(hour_raw) if hour_raw else 0
    minute = int(minute_raw) if minute_raw else 0
    if ampm == "pm" and hour != 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0

    tzinfo = TIMEZONE_OFFSETS.get(tz_name, timezone.utc)
    try:
        return datetime(year, month, day, hour, minute, tzinfo=tzinfo).astimezone(timezone.utc)
    except ValueError:
        return None


def parse_visible_source_timestamp(text: str, *, max_chars: int = 5000) -> TimestampDerivation:
    """Find a visible source/header date in the leading source text."""
    search_text = text[:max_chars]
    for match in VISIBLE_TIMESTAMP_RE.finditer(search_text):
        parsed = make_visible_datetime(match)
        if parsed:
            return TimestampDerivation(
                value=parsed,
                source="visible_text",
                raw_value=match.group(0).strip(),
            )
    return TimestampDerivation(value=None, source="not_found")


def parse_frontmatter_timestamp(frontmatter: Dict[str, str]) -> TimestampDerivation:
    for key in ("published_at", "published", "date", "created_at"):
        raw_value = frontmatter.get(key)
        parsed = parse_tweet_timestamp(raw_value)
        if parsed:
            return TimestampDerivation(
                value=parsed,
                source=f"frontmatter:{key}",
                raw_value=raw_value,
            )
    return TimestampDerivation(value=None, source="not_found")


def parse_filename_timestamp(path: Path) -> TimestampDerivation:
    match = FILENAME_COMPACT_DATE_RE.search(path.name) or FILENAME_DATE_RE.search(path.name)
    if not match:
        return TimestampDerivation(value=None, source="not_found")
    try:
        parsed = datetime(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return TimestampDerivation(value=None, source="not_found")
    return TimestampDerivation(
        value=parsed,
        source="filename",
        raw_value=match.group(0),
    )


def parse_pdf_metadata_timestamp(pdf_metadata: Dict[str, str]) -> TimestampDerivation:
    for key in ("CreationDate", "ModDate"):
        raw_value = pdf_metadata.get(key)
        parsed = parse_pdf_timestamp(raw_value)
        if parsed:
            return TimestampDerivation(
                value=parsed,
                source=f"pdf_metadata:{key}",
                raw_value=raw_value,
            )
    return TimestampDerivation(value=None, source="not_found")


def first_found_timestamp(*candidates: TimestampDerivation) -> TimestampDerivation:
    for candidate in candidates:
        if candidate.value:
            return candidate
    return TimestampDerivation(value=None, source="unknown")


def parse_simple_frontmatter(text: str) -> tuple[Dict[str, str], str]:
    """Parse optional simple YAML-style frontmatter without requiring PyYAML."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_index = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_index = index
            break
    if end_index is None:
        return {}, text

    metadata: Dict[str, str] = {}
    for line in lines[1:end_index]:
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[key.strip().lower()] = value.strip().strip("\"'")
    body = "\n".join(lines[end_index + 1 :]).strip()
    return metadata, body


def first_markdown_heading(text: str) -> Optional[str]:
    for line in text.splitlines():
        match = re.match(r"^#\s+(.+?)\s*$", line)
        if match:
            heading = match.group(1).strip()
            if heading and heading.lower() not in {"article", "untitled"}:
                return heading
    return None


def title_from_filename(path: Path) -> str:
    title = path.stem.replace("_", " ").replace("-", " ").strip()
    return " ".join(part.capitalize() for part in title.split()) or path.stem


def normalize_pdf_metadata(metadata: Any) -> Dict[str, str]:
    if not metadata:
        return {}
    normalized: Dict[str, str] = {}
    for key, value in dict(metadata).items():
        clean_key = str(key).lstrip("/")
        if value is None:
            continue
        normalized[clean_key] = str(value)
    return normalized


def infer_pdf_source_name(pdf_metadata: Dict[str, str], normalized_text: str) -> str:
    text_sample = normalized_text[:10000].lower()
    metadata_sample = " ".join(pdf_metadata.values()).lower()
    if "goldman sachs" in text_sample or "goldman sachs" in metadata_sample:
        return "Goldman Sachs"

    for key in ("Company", "Author", "Creator", "Producer"):
        candidate = (pdf_metadata.get(key) or "").strip()
        if not candidate:
            continue
        if "quark" in candidate.lower():
            continue
        return candidate
    return "Local PDF"


def parse_current_tweet_export(payload: Any) -> List[ParsedTweet]:
    """Parse the current root tweet export shape."""
    tweets: List[ParsedTweet] = []
    for index, item in enumerate(iter_records(payload)):
        source_document_id = str(item.get("id") or item.get("url") or f"tweet-{index}")
        raw_text = strip_unsafe_text_chars(str(item.get("full_text") or ""))
        metadata = {
            "in_reply_to": item.get("in_reply_to"),
            "retweeted_status": item.get("retweeted_status"),
            "quoted_status": item.get("quoted_status"),
            "media": item.get("media") or [],
            "media_tags": item.get("media_tags") or [],
            "engagement": {
                "favorite_count": item.get("favorite_count"),
                "retweet_count": item.get("retweet_count"),
                "bookmark_count": item.get("bookmark_count"),
                "quote_count": item.get("quote_count"),
                "reply_count": item.get("reply_count"),
                "views_count": item.get("views_count"),
            },
            "booleans": {
                "favorited": item.get("favorited"),
                "retweeted": item.get("retweeted"),
                "bookmarked": item.get("bookmarked"),
            },
            "parser": "current_tweet_export_v1",
        }
        tweets.append(
            ParsedTweet(
                source_document_id=source_document_id,
                created_at=parse_tweet_timestamp(item.get("created_at")),
                raw_text=raw_text,
                normalized_text=normalize_text(raw_text),
                screen_name=item.get("screen_name"),
                name=item.get("name"),
                user_id=str(item.get("user_id")) if item.get("user_id") is not None else None,
                url=item.get("url"),
                raw_payload=item,
                metadata=metadata,
                content_hash=stable_json_hash(item),
            )
        )
    return tweets


def parse_markdown_article_file(path: Path) -> ParsedMarkdownArticle:
    """Parse a local Markdown article with optional simple frontmatter."""
    raw_text = strip_unsafe_text_chars(path.read_text(encoding="utf-8"))
    frontmatter, body = parse_simple_frontmatter(raw_text)
    body_text = body or raw_text
    content_hash = stable_text_hash(raw_text)

    title = (
        frontmatter.get("title")
        or first_markdown_heading(body_text)
        or title_from_filename(path)
    )
    source_name = (
        frontmatter.get("source")
        or frontmatter.get("publisher")
        or frontmatter.get("site")
        or "Local Markdown"
    )
    url = frontmatter.get("url") or frontmatter.get("source_url")
    timestamp = first_found_timestamp(
        parse_visible_source_timestamp(body_text),
        parse_frontmatter_timestamp(frontmatter),
        parse_filename_timestamp(path),
    )
    source_document_id = url or f"markdown:{content_hash}"
    metadata = {
        "parser": "markdown_article_v1",
        "filename": path.name,
        "frontmatter": frontmatter,
        "timestamp": timestamp.as_metadata(),
        "source_document_id_strategy": "url" if url else "content_hash",
    }

    return ParsedMarkdownArticle(
        source_document_id=source_document_id,
        title=title,
        source_name=source_name,
        author_name=frontmatter.get("author"),
        author_handle=frontmatter.get("author_handle") or frontmatter.get("handle"),
        url=url,
        published_at=timestamp.value,
        raw_text=raw_text,
        body_text=body_text,
        normalized_text=normalize_text(body_text),
        raw_payload={
            "format": "markdown",
            "filename": path.name,
            "frontmatter": frontmatter,
            "raw_markdown": raw_text,
        },
        metadata=metadata,
        content_hash=content_hash,
    )


def parse_pdf_file(path: Path) -> ParsedPdfDocument:
    """Extract searchable text and metadata from a local PDF file."""
    content_hash = stable_file_hash(path)
    reader = PdfReader(str(path))
    pdf_metadata = normalize_pdf_metadata(reader.metadata)

    pages: List[ParsedPdfPage] = []
    raw_page_texts: List[str] = []
    for index, page in enumerate(reader.pages, start=1):
        page_text = strip_unsafe_text_chars(page.extract_text() or "")
        normalized_page_text = normalize_text(page_text)
        raw_page_texts.append(page_text)
        pages.append(
            ParsedPdfPage(
                page_number=index,
                raw_text=page_text,
                normalized_text=normalized_page_text,
                char_count=len(normalized_page_text),
            )
        )

    raw_text = "\n\n".join(part for part in raw_page_texts if part)
    normalized_text = normalize_text(raw_text)
    title = pdf_metadata.get("Title") or title_from_filename(path)
    source_name = infer_pdf_source_name(pdf_metadata, normalized_text)
    timestamp = first_found_timestamp(
        parse_visible_source_timestamp(normalized_text),
        parse_pdf_metadata_timestamp(pdf_metadata),
        parse_filename_timestamp(path),
    )
    source_document_id = f"pdf:{content_hash}"
    extraction_stats = [
        {
            "page_number": page.page_number,
            "char_count": page.char_count,
            "has_text": bool(page.normalized_text),
        }
        for page in pages
    ]
    metadata = {
        "parser": "pdf_document_v1",
        "filename": path.name,
        "page_count": len(pages),
        "pdf_metadata": pdf_metadata,
        "timestamp": timestamp.as_metadata(),
        "source_document_id_strategy": "content_hash",
    }

    return ParsedPdfDocument(
        source_document_id=source_document_id,
        title=title,
        source_name=source_name,
        author_name=pdf_metadata.get("Author"),
        url=None,
        published_at=timestamp.value,
        raw_text=raw_text,
        normalized_text=normalized_text,
        pages=pages,
        raw_payload={
            "format": "pdf",
            "filename": path.name,
            "sha256": content_hash,
            "page_count": len(pages),
            "pdf_metadata": pdf_metadata,
            "extraction_stats": extraction_stats,
        },
        metadata=metadata,
        content_hash=content_hash,
    )
