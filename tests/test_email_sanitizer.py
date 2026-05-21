from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

from research_memory.email_sanitizer import (
    REDACTED_EMAIL,
    sanitize_email_paths,
    sanitize_eml_file,
    sanitize_text,
)
from research_memory.parsers import parse_newsletter_email_file


def test_sanitize_text_redacts_emails_and_strips_url_tracking():
    cleaned, email_count, url_count = sanitize_text(
        "Read https://www.bloomberg.com/news/articles/example?email=gabriel@example.com&hash=abc "
        "or mailto:gabriel@example.com."
    )

    assert "gabriel@example.com" not in cleaned
    assert "hash=abc" not in cleaned
    assert "https://www.bloomberg.com/news/articles/example" in cleaned
    assert f"mailto:{REDACTED_EMAIL}" in cleaned
    assert email_count >= 1
    assert url_count == 1


def test_sanitize_eml_file_removes_personal_headers_and_keeps_ingestable_newsletter(tmp_path):
    path = tmp_path / "newsletter.eml"
    message = EmailMessage()
    message["Delivered-To"] = "gabriel.salazar777@gmail.com"
    message["Received"] = "from example by mx.google.com for <gabriel.salazar777@gmail.com>"
    message["Subject"] = "Markets Daily: Nvidia and the red-hot chip rally"
    message["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    message["To"] = '"Gabriel Salazar" <gabriel.salazar777@gmail.com>'
    message["Date"] = "Wed, 20 May 2026 10:04:10 +0000"
    message["Message-ID"] = "<sample-newsletter@example.com>"
    message["List-Unsubscribe"] = (
        "<https://www.bloomberg.com/email-settings/out/?email=gabriel.salazar777@gmail.com&hash=abc>"
    )
    message.set_content(
        """Tech Bulls Are Looking to Nvidia for Stocks Revival
<https://www.bloomberg.com/news/newsletters/2026-05-20/tech-bulls?email=gabriel.salazar777@gmail.com&hash=abc>
Contact Gabriel at gabriel.salazar777@gmail.com or mailto:gabriel.salazar777@gmail.com.
One number to start your day
$129 million
"""
    )
    path.write_bytes(message.as_bytes())

    result = sanitize_eml_file(path)
    raw = path.read_text(encoding="utf-8")
    parsed = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    newsletter = parse_newsletter_email_file(path)

    assert result.changed
    assert result.dropped_headers >= 3
    assert "gabriel.salazar777@gmail.com" not in raw
    assert "hash=abc" not in raw
    assert "Delivered-To" not in parsed
    assert "List-Unsubscribe" not in parsed
    assert parsed["X-Research-Memory-Sanitized"] == "true"
    assert newsletter.source_document_id == "<sample-newsletter@example.com>"
    assert newsletter.title == "Markets Daily: Nvidia and the red-hot chip rally"
    assert newsletter.published_at is not None
    assert "Tech Bulls" in newsletter.body_text
    assert "$129 million" in newsletter.body_text

    second_result = sanitize_eml_file(path)
    assert not second_result.changed
    assert second_result.email_replacements == 0


def test_sanitize_email_paths_handles_directories_and_dry_run(tmp_path):
    directory = tmp_path / "newsletters"
    directory.mkdir()
    path = directory / "newsletter.eml"
    message = EmailMessage()
    message["Subject"] = "AI Today: From hype to execution"
    message["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    message["To"] = "gabriel.salazar777@gmail.com"
    message.set_content("Hello gabriel.salazar777@gmail.com")
    path.write_bytes(message.as_bytes())

    dry_run = sanitize_email_paths([directory], dry_run=True)
    assert dry_run.files_seen == 1
    assert dry_run.files_changed == 1
    assert "gabriel.salazar777@gmail.com" in path.read_text(encoding="utf-8")

    applied = sanitize_email_paths([directory])
    assert applied.files_seen == 1
    assert applied.files_changed == 1
    assert "gabriel.salazar777@gmail.com" not in path.read_text(encoding="utf-8")
