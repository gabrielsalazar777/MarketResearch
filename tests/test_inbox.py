from pathlib import Path
from email.message import EmailMessage
import json

import research_memory.inbox as inbox_module
from research_memory.inbox import ensure_inbox_dirs, ensure_personal_inbox_dirs, unique_destination
from research_memory.store import IngestionResult


def test_ensure_inbox_dirs_creates_local_staging_tree(tmp_path: Path):
    ensure_inbox_dirs(tmp_path)

    assert (tmp_path / "inbox" / "tweets").is_dir()
    assert (tmp_path / "inbox" / "articles").is_dir()
    assert (tmp_path / "inbox" / "pdfs").is_dir()
    assert (tmp_path / "inbox" / "newsletters").is_dir()
    assert (tmp_path / "data" / "processed" / "tweets").is_dir()
    assert (tmp_path / "data" / "processed" / "articles").is_dir()
    assert (tmp_path / "data" / "processed" / "pdfs").is_dir()
    assert (tmp_path / "data" / "processed" / "newsletters").is_dir()
    assert (tmp_path / "data" / "failed" / "tweets").is_dir()
    assert (tmp_path / "data" / "failed" / "articles").is_dir()
    assert (tmp_path / "data" / "failed" / "pdfs").is_dir()
    assert (tmp_path / "data" / "failed" / "newsletters").is_dir()
    assert (tmp_path / "data" / "logs").is_dir()


def test_ensure_personal_inbox_dirs_creates_local_only_staging_tree(tmp_path: Path):
    ensure_personal_inbox_dirs(tmp_path)

    for folder in ("tweets", "articles", "pdfs", "newsletters"):
        assert (tmp_path / "inbox" / "personal" / folder).is_dir()
        assert (tmp_path / "data" / "processed" / "personal" / folder).is_dir()
        assert (tmp_path / "data" / "failed" / "personal" / folder).is_dir()
    assert (tmp_path / "data" / "logs").is_dir()


def test_unique_destination_avoids_overwrite(tmp_path: Path):
    source = tmp_path / "tweet-export.json"
    source.write_text("[]", encoding="utf-8")
    destination_dir = tmp_path / "processed"
    destination_dir.mkdir()
    first = destination_dir / "20260518-120000-tweet-export.json"
    first.write_text("[]", encoding="utf-8")

    destination = unique_destination(destination_dir, source, "20260518-120000")

    assert destination == destination_dir / "20260518-120000-tweet-export-2.json"


def test_ingest_inbox_writes_processed_newsletter_markdown(tmp_path: Path, monkeypatch):
    ensure_inbox_dirs(tmp_path)
    source = tmp_path / "inbox" / "newsletters" / "newsletter.eml"
    message = EmailMessage()
    message["Delivered-To"] = "gabe@example.com"
    message["Subject"] = "Markets Daily"
    message["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    message["To"] = "gabe@example.com"
    message["Date"] = "Wed, 20 May 2026 10:04:10 +0000"
    message["Message-ID"] = "<sample-newsletter@example.com>"
    message.set_content(
        "Read https://www.bloomberg.com/news?email=gabe@example.com&hash=abc "
        "or contact gabe@example.com."
    )
    source.write_bytes(message.as_bytes())

    def fake_ingest_newsletter_markdown(_conn, path):
        assert path.suffix == ".md"
        markdown_text = path.read_text(encoding="utf-8")
        assert "## Cleaned Body" in markdown_text
        assert "Delivered-To" not in markdown_text
        assert "gabe@example.com" not in markdown_text
        assert "hash=abc" not in markdown_text
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=0,
            entities_seen=0,
        )

    monkeypatch.setattr(
        inbox_module,
        "ingest_newsletter_markdown_file",
        fake_ingest_newsletter_markdown,
    )

    result = inbox_module.ingest_inbox(object(), tmp_path)
    processed_path = Path(result.results[0].destination_path)
    processed_text = processed_path.read_text(encoding="utf-8")

    assert result.files_succeeded == 1
    assert processed_path.suffix == ".md"
    assert not source.exists()
    assert result.results[0].sanitized
    assert result.results[0].sanitize_email_replacements >= 1
    assert "gabe@example.com" not in processed_text
    assert "hash=abc" not in processed_text
    assert "Delivered-To" not in processed_text


def test_ingest_inbox_converts_x_article_json_to_processed_markdown(
    tmp_path: Path,
    monkeypatch,
):
    ensure_inbox_dirs(tmp_path)
    source = tmp_path / "inbox" / "articles" / "x-article.json"
    source.write_text(
        json.dumps(
            [
                {
                    "id": "tweet-1",
                    "created_at": "2026-05-19 06:59:03 -04:00",
                    "full_text": "https://t.co/article",
                    "screen_name": "researcher",
                    "name": "Researcher",
                    "user_id": "user-1",
                    "url": "https://twitter.com/researcher/status/tweet-1",
                    "metadata": {
                        "article": {
                            "article_results": {
                                "result": {
                                    "rest_id": "article-1",
                                    "title": "Optics Article",
                                    "metadata": {"first_published_at_secs": 1779188343},
                                    "content_state": {
                                        "blocks": [
                                            {"text": " ", "data": {}},
                                            {
                                                "text": "Useful $COHR details.",
                                                "data": {"cashtags": [{"text": "COHR"}]},
                                            },
                                        ]
                                    },
                                }
                            }
                        },
                        "legacy": {
                            "entities": {
                                "urls": [
                                    {
                                        "expanded_url": "https://x.com/i/article/article-1",
                                        "url": "https://t.co/article",
                                    }
                                ]
                            }
                        },
                    },
                }
            ]
        ),
        encoding="utf-8",
    )

    def fake_ingest_x_article_markdown_file(_conn, path):
        text = path.read_text(encoding="utf-8")
        assert path.suffix == ".md"
        assert 'research_memory_type: "x_article_export"' in text
        assert "## Article Body" in text
        assert "Useful $COHR details." in text
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=1,
            entities_seen=1,
        )

    monkeypatch.setattr(
        inbox_module,
        "ingest_x_article_markdown_file",
        fake_ingest_x_article_markdown_file,
    )

    result = inbox_module.ingest_inbox(object(), tmp_path)
    processed_path = Path(result.results[0].destination_path)

    assert result.files_succeeded == 1
    assert result.results[0].status == "processed:x_article"
    assert processed_path.suffix == ".md"
    assert not source.exists()


def test_ingest_personal_inbox_moves_pdf_to_personal_processed(
    tmp_path: Path,
    monkeypatch,
):
    ensure_personal_inbox_dirs(tmp_path)
    source = tmp_path / "inbox" / "personal" / "pdfs" / "sample.pdf"
    source.write_bytes(b"%PDF-1.4 sample")

    def fake_ingest_pdf_file(_conn, path):
        assert path == source
        return IngestionResult(
            run_id="run",
            documents_seen=1,
            documents_inserted=1,
            documents_updated=0,
            mentions_created=2,
            entities_seen=2,
        )

    monkeypatch.setattr(inbox_module, "ingest_pdf_file", fake_ingest_pdf_file)

    result = inbox_module.ingest_personal_inbox(object(), tmp_path)
    processed_path = Path(result.results[0].destination_path)

    assert result.files_succeeded == 1
    assert result.results[0].status == "processed:pdf"
    assert result.results[0].mentions_created == 2
    assert processed_path.parent == tmp_path / "data" / "processed" / "personal" / "pdfs"
    assert processed_path.name.endswith("-sample.pdf")
    assert "ingest-personal-inbox-" in result.log_path
    assert not source.exists()
