from pypdf import PdfWriter

from research_memory.parsers import (
    infer_pdf_source_name,
    parse_current_tweet_export,
    parse_markdown_article_file,
    parse_pdf_file,
    parse_pdf_timestamp,
    parse_tweet_timestamp,
)


def test_parse_tweet_timestamp_accepts_root_export_format():
    parsed = parse_tweet_timestamp("2026-05-18 09:20:04 -04:00")

    assert parsed is not None
    assert parsed.year == 2026
    assert parsed.utcoffset().total_seconds() == -4 * 60 * 60


def test_parse_current_tweet_export_preserves_raw_payload_and_metadata():
    payload = [
        {
            "id": "2056364195923316744",
            "created_at": "2026-05-18 09:20:04 -04:00",
            "full_text": "I've been saying that $CRWV's debt profile is an issue.",
            "screen_name": "ParadisLabs",
            "name": "Paradis Labs",
            "user_id": "2032976046023389184",
            "quoted_status": "2050548304165957710",
            "favorite_count": 22,
            "url": "https://twitter.com/ParadisLabs/status/2056364195923316744",
        }
    ]

    tweets = parse_current_tweet_export(payload)

    assert len(tweets) == 1
    tweet = tweets[0]
    assert tweet.source_document_id == "2056364195923316744"
    assert tweet.screen_name == "ParadisLabs"
    assert tweet.normalized_text == "I've been saying that $CRWV's debt profile is an issue."
    assert tweet.raw_payload is payload[0]
    assert tweet.metadata["quoted_status"] == "2050548304165957710"
    assert tweet.metadata["engagement"]["favorite_count"] == 22
    assert tweet.content_hash


def test_parse_markdown_article_file_uses_frontmatter_when_available(tmp_path):
    path = tmp_path / "article.md"
    path.write_text(
        """---
title: AI Supply Chain Interview
source: X Articles
author: insane_analyst
url: https://example.com/article
published_at: 2026-05-18 09:20:04 -04:00
---
# Ignored Because Title Exists

Discussion of $AMD and optics.
""",
        encoding="utf-8",
    )

    article = parse_markdown_article_file(path)

    assert article.title == "AI Supply Chain Interview"
    assert article.source_name == "X Articles"
    assert article.author_name == "insane_analyst"
    assert article.url == "https://example.com/article"
    assert article.source_document_id == "https://example.com/article"
    assert "Discussion of $AMD" in article.normalized_text
    assert article.raw_payload["raw_markdown"].startswith("---")


def test_parse_markdown_article_file_falls_back_to_filename_for_generic_heading(tmp_path):
    path = tmp_path / "insane_analyst_x_interview.md"
    path.write_text("# Article\n\nInterview body.", encoding="utf-8")

    article = parse_markdown_article_file(path)

    assert article.title == "Insane Analyst X Interview"
    assert article.source_name == "Local Markdown"
    assert article.source_document_id.startswith("markdown:")


def test_parse_pdf_timestamp_accepts_pdf_metadata_format():
    parsed = parse_pdf_timestamp("D:20260416191159Z")

    assert parsed is not None
    assert parsed.isoformat() == "2026-04-16T19:11:59+00:00"


def test_infer_pdf_source_name_prefers_goldman_when_text_mentions_it():
    source = infer_pdf_source_name({"Author": "girquark"}, "Report by Goldman Sachs research")

    assert source == "Goldman Sachs"


def test_parse_pdf_file_preserves_metadata_for_blank_pdf(tmp_path):
    path = tmp_path / "sample.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata(
        {
            "/Title": "Optical Networking",
            "/Author": "Goldman Sachs",
            "/CreationDate": "D:20260416191159Z",
        }
    )
    with path.open("wb") as handle:
        writer.write(handle)

    pdf = parse_pdf_file(path)

    assert pdf.title == "Optical Networking"
    assert pdf.source_name == "Goldman Sachs"
    assert pdf.author_name == "Goldman Sachs"
    assert pdf.published_at is not None
    assert pdf.published_at.isoformat() == "2026-04-16T19:11:59+00:00"
    assert pdf.source_document_id.startswith("pdf:")
    assert pdf.raw_payload["page_count"] == 1
    assert pdf.raw_payload["pdf_metadata"]["Title"] == "Optical Networking"
