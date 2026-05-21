"""Sanitize processed newsletter emails before sharing them through git."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, parseaddr
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

REDACTED_EMAIL = "redacted-email@example.invalid"
URL_RE = re.compile(r"https?://[^\s<>'\")]+", re.IGNORECASE)
MAILTO_RE = re.compile(r"mailto:[^\s<>'\")]+", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
TRAILING_URL_PUNCTUATION = ".,);]"
SAFE_HEADERS = {"subject", "from", "date", "message-id"}
REMOVED_HEADER_NAMES = {
    "authentication-results",
    "delivered-to",
    "feedback-id",
    "list-unsubscribe",
    "received",
    "received-spf",
    "return-path",
    "x-gm-message-state",
    "x-google-dkim-signature",
    "x-google-smtp-source",
    "x-msfbl",
    "x-received",
}
SENSITIVE_TOKEN_RE = re.compile(
    r"(?i)(newsletter_unsub|[?&;](?:email|hash|token|uid|user|recipient)=|Z2Fic)"
)


@dataclass(frozen=True)
class SanitizedEmail:
    """Result for one sanitized .eml file."""

    path: Path
    changed: bool
    email_replacements: int
    url_replacements: int
    dropped_headers: int


@dataclass(frozen=True)
class SanitizedEmailBatch:
    """Aggregate result for a directory sanitization run."""

    files_seen: int
    files_changed: int
    email_replacements: int
    url_replacements: int
    dropped_headers: int
    results: list[SanitizedEmail]


def extract_first_part(message: Any, content_type: str) -> str:
    if message.get_content_type() == content_type and not message.is_multipart():
        return str(message.get_content() or "")
    for part in message.walk():
        if part.is_multipart() or part.get_content_type() != content_type:
            continue
        return str(part.get_content() or "")
    return ""


def strip_trailing_url_punctuation(value: str) -> tuple[str, str]:
    trailing = ""
    while value and value[-1] in TRAILING_URL_PUNCTUATION:
        trailing = value[-1] + trailing
        value = value[:-1]
    return value, trailing


def strip_url_tracking(value: str) -> str:
    url, trailing = strip_trailing_url_punctuation(value)
    parsed = urlsplit(url)
    if not parsed.scheme or not parsed.netloc:
        return value
    clean_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    return clean_url + trailing


def sanitize_text(value: str) -> tuple[str, int, int]:
    """Redact email addresses and remove URL query/fragment tracking."""
    email_replacements = 0
    url_replacements = 0

    def replace_url(match: re.Match[str]) -> str:
        nonlocal url_replacements
        original = match.group(0)
        cleaned = strip_url_tracking(original)
        if cleaned != original:
            url_replacements += 1
        return cleaned

    def replace_mailto(match: re.Match[str]) -> str:
        nonlocal email_replacements
        email_replacements += 1
        return f"mailto:{REDACTED_EMAIL}"

    def replace_email(_: re.Match[str]) -> str:
        nonlocal email_replacements
        email_replacements += 1
        return REDACTED_EMAIL

    text = URL_RE.sub(replace_url, value or "")
    text = MAILTO_RE.sub(replace_mailto, text)
    text = EMAIL_RE.sub(replace_email, text)
    return text, email_replacements, url_replacements


def has_unredacted_email(value: str) -> bool:
    for match in EMAIL_RE.finditer(value or ""):
        if match.group(0).lower() != REDACTED_EMAIL:
            return True
    return False


def message_has_sensitive_content(message: Any) -> bool:
    for key, value in message.items():
        lowered = key.lower()
        if lowered in REMOVED_HEADER_NAMES:
            return True
        if lowered == "message-id":
            continue
        text = str(value)
        if has_unredacted_email(text) or SENSITIVE_TOKEN_RE.search(text):
            return True
    for content_type in ("text/plain", "text/html"):
        body = extract_first_part(message, content_type)
        if has_unredacted_email(body) or SENSITIVE_TOKEN_RE.search(body):
            return True
    return False


def sanitize_address_header(value: Optional[str]) -> tuple[str, int]:
    display_name, address = parseaddr(value or "")
    if not display_name and not address:
        return formataddr(("Research Memory Sender", REDACTED_EMAIL)), 0
    return formataddr((display_name or "Research Memory Sender", REDACTED_EMAIL)), 1


def add_safe_headers(source: Any, target: EmailMessage) -> tuple[int, int, int]:
    email_replacements = 0
    url_replacements = 0
    dropped_headers = 0
    for key, value in source.items():
        lowered = key.lower()
        if lowered not in SAFE_HEADERS:
            dropped_headers += 1
            continue
        if lowered == "from":
            clean_value, replacements = sanitize_address_header(str(value))
            email_replacements += replacements
        elif lowered == "message-id":
            clean_value = str(value)
        else:
            clean_value, email_count, url_count = sanitize_text(str(value))
            email_replacements += email_count
            url_replacements += url_count
        target[key] = clean_value
    if "To" not in target:
        target["To"] = formataddr(("Research Memory Shared Archive", REDACTED_EMAIL))
        email_replacements += 1
    target["X-Research-Memory-Sanitized"] = "true"
    return email_replacements, url_replacements, dropped_headers


def build_sanitized_message(message: Any) -> tuple[EmailMessage, int, int, int]:
    sanitized = EmailMessage(policy=policy.default)
    header_emails, header_urls, dropped_headers = add_safe_headers(message, sanitized)
    plain_text = extract_first_part(message, "text/plain")
    html_text = extract_first_part(message, "text/html")
    body_emails = 0
    body_urls = 0

    if plain_text:
        clean_plain, email_count, url_count = sanitize_text(plain_text)
        body_emails += email_count
        body_urls += url_count
        sanitized.set_content(clean_plain)
    if html_text:
        clean_html, email_count, url_count = sanitize_text(html_text)
        body_emails += email_count
        body_urls += url_count
        if plain_text:
            sanitized.add_alternative(clean_html, subtype="html")
        else:
            sanitized.set_content(clean_html, subtype="html")
    if not plain_text and not html_text:
        sanitized.set_content("")

    return sanitized, header_emails + body_emails, header_urls + body_urls, dropped_headers


def sanitize_eml_bytes(raw_bytes: bytes) -> tuple[bytes, int, int, int]:
    source = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    already_sanitized = str(source.get("X-Research-Memory-Sanitized") or "").lower() == "true"
    if already_sanitized and not message_has_sensitive_content(source):
        return raw_bytes, 0, 0, 0
    sanitized, email_replacements, url_replacements, dropped_headers = build_sanitized_message(
        source
    )
    return sanitized.as_bytes(policy=policy.default), email_replacements, url_replacements, dropped_headers


def sanitize_eml_file(path: Path, *, dry_run: bool = False) -> SanitizedEmail:
    raw_bytes = path.read_bytes()
    sanitized_bytes, email_replacements, url_replacements, dropped_headers = sanitize_eml_bytes(
        raw_bytes
    )
    changed = sanitized_bytes != raw_bytes
    if changed and not dry_run:
        path.write_bytes(sanitized_bytes)
    return SanitizedEmail(
        path=path,
        changed=changed,
        email_replacements=email_replacements,
        url_replacements=url_replacements,
        dropped_headers=dropped_headers,
    )


def iter_eml_files(paths: Iterable[Path]) -> Iterable[Path]:
    for path in paths:
        if path.is_dir():
            yield from sorted(item for item in path.rglob("*.eml") if item.is_file())
        elif path.suffix.lower() == ".eml" and path.is_file():
            yield path


def sanitize_email_paths(paths: Iterable[Path], *, dry_run: bool = False) -> SanitizedEmailBatch:
    results = [sanitize_eml_file(path, dry_run=dry_run) for path in iter_eml_files(paths)]
    return SanitizedEmailBatch(
        files_seen=len(results),
        files_changed=sum(1 for result in results if result.changed),
        email_replacements=sum(result.email_replacements for result in results),
        url_replacements=sum(result.url_replacements for result in results),
        dropped_headers=sum(result.dropped_headers for result in results),
        results=results,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sanitize processed newsletter .eml files before sharing them."
    )
    parser.add_argument("paths", nargs="+", type=Path, help="Newsletter .eml files or directories.")
    parser.add_argument("--dry-run", action="store_true", help="Report changes without writing files.")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    batch = sanitize_email_paths(args.paths, dry_run=args.dry_run)
    action = "Would sanitize" if args.dry_run else "Sanitized"
    print(
        f"{action} {batch.files_changed}/{batch.files_seen} email files; "
        f"email_replacements={batch.email_replacements}, "
        f"url_replacements={batch.url_replacements}, "
        f"dropped_headers={batch.dropped_headers}."
    )
    for result in batch.results:
        status = "changed" if result.changed else "unchanged"
        print(f"- {status}: {result.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
