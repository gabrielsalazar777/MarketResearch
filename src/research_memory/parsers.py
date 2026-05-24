"""Source-shape adapters."""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from pypdf import PdfReader

from .cleaning import ZERO_WIDTH_RE, iter_records, normalize_text, strip_unsafe_text_chars
from .email_sanitizer import REDACTED_EMAIL, sanitize_text, strip_url_tracking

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
EMAIL_LINK_RE = re.compile(r"<(?:https?://|mailto:)[^>]+>", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
NEWSLETTER_MARKDOWN_BODY_HEADING = "## Cleaned Body"
NEWSLETTER_MARKDOWN_SCHEMA = "newsletter_markdown_v1"
SIGN_UP_INLINE_RE = re.compile(
    r"\b(sign up now|if you(?:'|’)re not already on the list)\b.*$",
    re.IGNORECASE,
)
YOUR_WATCHLIST_RE = re.compile(r"\byour\s+watchlist\b", re.IGNORECASE)
FOOTER_START_RE = re.compile(
    r"^(more from bloomberg|enjoying .+ you might also like:|we(?:'|’)re improving "
    r"your newsletter experience|follow us|you received this message|unsubscribe|"
    r"bloomberg\.com\b|contact us\b|bloomberg l\.p\.|731 lexington avenue|"
    r"new york, ny 10022|talk to us|please share your thoughts)",
    re.IGNORECASE,
)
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
OPINION_SECTION_HEADINGS = {"Bloomberg Opinion", "Opinion", "More Opinions"}
OPINION_RESUME_HEADINGS = {
    "In other AI news",
    "China",
    "For Your Commute",
    "What You’ll Need to Know Tomorrow",
    "What You'll Need to Know Tomorrow",
    "Before You Go",
    "One number to start your day",
    "What else we’re reading",
    "What else we're reading",
    "A Couple More",
}
JUNK_SECTION_HEADINGS = {"Play Alphadots!"}
JUNK_RESUME_HEADINGS = {
    "Before You Go",
    "One number to start your day",
    "What else we’re reading",
    "What else we're reading",
    "A Couple More",
    "More From Bloomberg",
    "More from Bloomberg",
}
NEWSLETTER_TEXT_REPAIRS = (
    (re.compile(r"\btoconsider\b", re.IGNORECASE), "to consider"),
    (re.compile(r"\banimplosion\b", re.IGNORECASE), "an implosion"),
    (re.compile(r"\bBezosis\b"), "Bezos is"),
)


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
class ParsedNewsletterEmail:
    """Normalized representation of a local .eml newsletter export."""

    source_document_id: str
    title: str
    source_name: str
    sender_name: Optional[str]
    sender_email: Optional[str]
    newsletter_name: Optional[str]
    url: Optional[str]
    published_at: Optional[datetime]
    raw_text: str
    body_text: str
    normalized_text: str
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


def stable_newsletter_hash(
    *,
    source_document_id: str,
    title: str,
    published_at: Optional[datetime],
    url: Optional[str],
    body_text: str,
) -> str:
    payload = {
        "source_document_id": source_document_id,
        "title": title,
        "published_at": published_at.isoformat() if published_at else None,
        "url": strip_url_tracking(url) if url else None,
        "body_text": body_text,
    }
    return stable_json_hash(payload)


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


def parse_email_timestamp(value: Any) -> TimestampDerivation:
    if not value or not isinstance(value, str):
        return TimestampDerivation(value=None, source="not_found")
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return TimestampDerivation(value=None, source="not_found", raw_value=value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return TimestampDerivation(
        value=parsed.astimezone(timezone.utc),
        source="email_header:date",
        raw_value=value,
    )


def extract_email_part(message: Any, content_type: str) -> str:
    if message.get_content_type() == content_type and not message.is_multipart():
        return strip_unsafe_text_chars(message.get_content())
    for part in message.walk():
        if part.is_multipart() or part.get_content_type() != content_type:
            continue
        return strip_unsafe_text_chars(part.get_content())
    return ""


def html_to_text(value: str) -> str:
    text = re.sub(r"(?i)<br\s*/?>", "\n", value or "")
    text = re.sub(r"(?i)</p\s*>", "\n\n", text)
    text = HTML_TAG_RE.sub(" ", text)
    return strip_unsafe_text_chars(html.unescape(text))


def infer_newsletter_name(subject: str, plain_text: str) -> str:
    if ":" in subject:
        prefix = subject.split(":", 1)[0].strip()
        if prefix:
            return prefix
    for line in plain_text.splitlines()[:20]:
        candidate = normalize_text(line).replace("Bloomberg ", "").strip()
        if "Briefing Americas" in candidate:
            return candidate
    return "Bloomberg Newsletter"


def first_bloomberg_newsletter_url(text: str) -> Optional[str]:
    for match in re.finditer(r"<(https://www\.bloomberg\.com/news/newsletters/[^>]+)>", text):
        url = urlsplit(match.group(1))
        return urlunsplit((url.scheme, url.netloc, url.path, "", ""))
    return None


def strip_newsletter_links(line: str) -> str:
    text = EMAIL_LINK_RE.sub(" ", line)
    text = SIGN_UP_INLINE_RE.sub("", text)
    text = YOUR_WATCHLIST_RE.sub("", text)
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    text = normalize_text(text)
    for pattern, replacement in NEWSLETTER_TEXT_REPAIRS:
        text = pattern.sub(replacement, text)
    return text


def is_noise_newsletter_line(line: str) -> bool:
    lowered = line.lower()
    return (
        line in {"<>", ".", "|"}
        or line == "Read in browser"
        or line == "Read more"
        or line == "Play now!"
        or line.lower() == "watchlist"
        or lowered.startswith("market data as of ")
        or lowered.startswith("welcome to bloomberg")
        or "photographer:" in lowered
        or "if you’re not already on the list" in lowered
        or "if you're not already on the list" in lowered
        or bool(re.fullmatch(r"<[^>]+>", line))
    )


def clean_newsletter_plain_text(raw_text: str) -> tuple[str, Dict[str, Any]]:
    """Remove recurring newsletter furniture from a plaintext email body."""
    kept: List[str] = []
    removed_sections: List[Dict[str, Any]] = []
    skip_mode: Optional[str] = None
    raw_lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    removed_lines = 0
    footer_truncated_at: Optional[str] = None

    for index, raw_line in enumerate(raw_lines):
        line = ZERO_WIDTH_RE.sub("", strip_unsafe_text_chars(raw_line)).strip()
        if not line:
            continue

        if skip_mode == "intro":
            removed_lines += 1
            if "on the list" in line.lower():
                skip_mode = None
            continue
        if skip_mode == "opinion" and line not in OPINION_RESUME_HEADINGS:
            removed_lines += 1
            continue
        if skip_mode == "junk" and line not in JUNK_RESUME_HEADINGS:
            removed_lines += 1
            continue
        skip_mode = None

        if FOOTER_START_RE.match(line):
            footer_truncated_at = line
            removed_lines += len(raw_lines) - index
            break
        if line.lower().startswith("welcome to bloomberg"):
            skip_mode = "intro"
            removed_sections.append({"section": line, "reason": "newsletter_intro"})
            removed_lines += 1
            continue
        if line in OPINION_SECTION_HEADINGS:
            skip_mode = "opinion"
            removed_sections.append({"section": line, "reason": "opinion"})
            removed_lines += 1
            continue
        if line in JUNK_SECTION_HEADINGS:
            skip_mode = "junk"
            removed_sections.append({"section": line, "reason": "newsletter_junk"})
            removed_lines += 1
            continue
        if is_noise_newsletter_line(line):
            removed_lines += 1
            continue

        cleaned_line = strip_newsletter_links(line)
        if not cleaned_line or is_noise_newsletter_line(cleaned_line):
            removed_lines += 1
            continue
        kept.append(cleaned_line)

    cleaned_text = "\n".join(kept).strip()
    metadata = {
        "raw_line_count": len(raw_lines),
        "kept_line_count": len(kept),
        "removed_line_count": removed_lines,
        "removed_sections": removed_sections,
        "footer_truncated_at": footer_truncated_at,
    }
    return cleaned_text, metadata


def sanitize_newsletter_body_text(text: str, metadata: Dict[str, Any]) -> str:
    """Apply final PII/link sanitization to a cleaned newsletter body."""
    sanitized, email_replacements, url_replacements = sanitize_text(text)
    metadata["artifact_sanitization"] = {
        "email_replacements": email_replacements,
        "url_replacements": url_replacements,
    }
    return sanitized.strip()


def safe_newsletter_headers(headers: Dict[str, str]) -> Dict[str, str]:
    safe_headers: Dict[str, str] = {}
    for key in ("Subject", "Date", "Message-ID"):
        if headers.get(key):
            safe_headers[key] = headers[key]
    if headers.get("From"):
        sender_name, _ = parseaddr(headers["From"])
        safe_headers["From"] = sender_name or "Research Memory Sender"
    return safe_headers


def quote_frontmatter_value(value: Any) -> str:
    text = "" if value is None else str(value)
    text = normalize_text(text).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def render_newsletter_markdown(
    newsletter: ParsedNewsletterEmail,
    *,
    original_filename: Optional[str] = None,
) -> str:
    """Render a cleaned newsletter artifact for git sharing and re-ingestion."""
    frontmatter = {
        "research_memory_type": "newsletter_email",
        "schema_version": NEWSLETTER_MARKDOWN_SCHEMA,
        "title": newsletter.title,
        "source": newsletter.source_name,
        "sender_name": newsletter.sender_name or "",
        "sender_email": REDACTED_EMAIL,
        "newsletter_name": newsletter.newsletter_name or "",
        "published_at": newsletter.published_at.isoformat() if newsletter.published_at else "",
        "source_document_id": newsletter.source_document_id,
        "message_id": newsletter.metadata.get("message_id") or newsletter.source_document_id,
        "url": newsletter.url or "",
        "original_filename": original_filename or newsletter.metadata.get("filename") or "",
        "canonical_content_hash": newsletter.content_hash,
    }
    metadata_lines = [
        f"{key}: {quote_frontmatter_value(value)}"
        for key, value in frontmatter.items()
        if value is not None
    ]
    visible_metadata = [
        f"Source: {newsletter.source_name}",
        f"Published: {newsletter.published_at.isoformat() if newsletter.published_at else 'Unknown'}",
    ]
    if newsletter.url:
        visible_metadata.append(f"URL: {newsletter.url}")
    body = newsletter.body_text.strip()
    return "\n".join(
        [
            "---",
            *metadata_lines,
            "---",
            "",
            f"# {newsletter.title}",
            "",
            *visible_metadata,
            "",
            NEWSLETTER_MARKDOWN_BODY_HEADING,
            "",
            body,
            "",
        ]
    )


def write_newsletter_markdown_file(
    newsletter: ParsedNewsletterEmail,
    destination: Path,
    *,
    original_filename: Optional[str] = None,
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        render_newsletter_markdown(newsletter, original_filename=original_filename),
        encoding="utf-8",
    )
    return destination


def extract_newsletter_markdown_body(body: str) -> str:
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == NEWSLETTER_MARKDOWN_BODY_HEADING:
            return "\n".join(lines[index + 1 :]).strip()
    return body.strip()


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
        raw_value = value.strip()
        if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {"'", '"'}:
            raw_value = raw_value[1:-1]
        metadata[key.strip().lower()] = raw_value.replace('\\"', '"').replace("\\\\", "\\")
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


def parse_newsletter_email_file(path: Path) -> ParsedNewsletterEmail:
    """Parse a Gmail-downloaded .eml newsletter export."""
    raw_bytes = path.read_bytes()
    original_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    headers = {key: str(value) for key, value in message.items()}
    subject = str(message.get("subject") or title_from_filename(path))
    sender_name, sender_email = parseaddr(str(message.get("from") or ""))
    plain_text = extract_email_part(message, "text/plain")
    html_text = extract_email_part(message, "text/html")
    raw_text = plain_text or html_to_text(html_text)
    body_text, cleaning_metadata = clean_newsletter_plain_text(raw_text)
    body_text = sanitize_newsletter_body_text(body_text, cleaning_metadata)
    timestamp = parse_email_timestamp(message.get("date"))
    message_id = str(message.get("message-id") or "").strip()
    source_document_id = message_id or f"newsletter_email:{original_sha256}"
    newsletter_name = infer_newsletter_name(subject, raw_text)
    url = first_bloomberg_newsletter_url(raw_text)
    source_name = newsletter_name or sender_name or sender_email or "Email Newsletter"
    content_hash = stable_newsletter_hash(
        source_document_id=source_document_id,
        title=subject,
        published_at=timestamp.value,
        url=url,
        body_text=body_text,
    )
    metadata = {
        "parser": "newsletter_email_v1",
        "filename": path.name,
        "message_id": message_id or None,
        "sender_email": REDACTED_EMAIL if sender_email else None,
        "newsletter_name": newsletter_name,
        "timestamp": timestamp.as_metadata(),
        "cleaning": cleaning_metadata,
        "source_document_id_strategy": "message_id" if message_id else "content_hash",
        "original_sha256": original_sha256,
    }

    return ParsedNewsletterEmail(
        source_document_id=source_document_id,
        title=subject,
        source_name=source_name,
        sender_name=sender_name or None,
        sender_email=REDACTED_EMAIL if sender_email else None,
        newsletter_name=newsletter_name,
        url=url,
        published_at=timestamp.value,
        raw_text=body_text,
        body_text=body_text,
        normalized_text=normalize_text(body_text),
        raw_payload={
            "format": "eml",
            "filename": path.name,
            "sha256": original_sha256,
            "headers": safe_newsletter_headers(headers),
            "cleaned_text": body_text,
        },
        metadata=metadata,
        content_hash=content_hash,
    )


def parse_newsletter_markdown_file(path: Path) -> ParsedNewsletterEmail:
    """Parse a cleaned processed newsletter Markdown artifact."""
    raw_markdown = strip_unsafe_text_chars(path.read_text(encoding="utf-8"))
    frontmatter, body = parse_simple_frontmatter(raw_markdown)
    body_text = extract_newsletter_markdown_body(body)
    timestamp = parse_frontmatter_timestamp(frontmatter)
    title = frontmatter.get("title") or first_markdown_heading(body) or title_from_filename(path)
    source_document_id = (
        frontmatter.get("source_document_id")
        or frontmatter.get("message_id")
        or frontmatter.get("url")
        or f"newsletter_markdown:{stable_text_hash(body_text)}"
    )
    url = frontmatter.get("url") or None
    source_name = (
        frontmatter.get("source")
        or frontmatter.get("newsletter_name")
        or "Email Newsletter"
    )
    body_text = sanitize_newsletter_body_text(body_text, {})
    content_hash = stable_newsletter_hash(
        source_document_id=source_document_id,
        title=title,
        published_at=timestamp.value,
        url=url,
        body_text=body_text,
    )
    metadata = {
        "parser": NEWSLETTER_MARKDOWN_SCHEMA,
        "filename": path.name,
        "message_id": frontmatter.get("message_id") or None,
        "sender_email": frontmatter.get("sender_email") or None,
        "newsletter_name": frontmatter.get("newsletter_name") or None,
        "timestamp": timestamp.as_metadata(),
        "frontmatter": frontmatter,
        "source_document_id_strategy": (
            "frontmatter:source_document_id"
            if frontmatter.get("source_document_id")
            else "content_hash"
        ),
    }

    return ParsedNewsletterEmail(
        source_document_id=source_document_id,
        title=title,
        source_name=source_name,
        sender_name=frontmatter.get("sender_name") or None,
        sender_email=frontmatter.get("sender_email") or None,
        newsletter_name=frontmatter.get("newsletter_name") or None,
        url=url,
        published_at=timestamp.value,
        raw_text=body_text,
        body_text=body_text,
        normalized_text=normalize_text(body_text),
        raw_payload={
            "format": "newsletter_markdown",
            "filename": path.name,
            "frontmatter": frontmatter,
            "cleaned_text": body_text,
        },
        metadata=metadata,
        content_hash=content_hash,
    )
