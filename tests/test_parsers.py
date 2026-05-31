from pathlib import Path
from email.message import EmailMessage

from pypdf import PdfWriter

from research_memory.parsers import (
    clean_newsletter_plain_text,
    detect_tweet_article_link_candidates,
    infer_pdf_source_name,
    parse_current_tweet_export,
    parse_filename_timestamp,
    parse_frontmatter_timestamp,
    parse_markdown_article_file,
    parse_newsletter_email_file,
    parse_newsletter_markdown_file,
    parse_pdf_file,
    parse_pdf_metadata_timestamp,
    parse_pdf_timestamp,
    parse_tweet_timestamp,
    parse_visible_source_timestamp,
    parse_x_article_export_payload,
    parse_x_article_markdown_file,
    render_x_article_markdown,
    write_newsletter_markdown_file,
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


def test_detect_tweet_article_link_candidates_finds_literal_and_hidden_x_article_url():
    tweets = parse_current_tweet_export(
        [
            {
                "id": "1",
                "created_at": "2026-05-18 09:20:04 -04:00",
                "full_text": "Good article on $AMD supply chains.",
                "screen_name": "source_a",
                "url": "https://twitter.com/source_a/status/1",
            },
            {
                "id": "2",
                "created_at": "2026-05-18 10:20:04 -04:00",
                "full_text": "https://t.co/abc",
                "screen_name": "source_b",
                "url": "https://twitter.com/source_b/status/2",
                "metadata": {
                    "legacy": {
                        "entities": {
                            "urls": [
                                {
                                    "expanded_url": "http://x.com/i/article/2056688641448321024",
                                    "url": "https://t.co/abc",
                                }
                            ]
                        }
                    }
                },
            },
            {
                "id": "3",
                "full_text": "Ordinary market note",
                "screen_name": "source_c",
            },
        ]
    )

    candidates = detect_tweet_article_link_candidates(tweets)

    assert len(candidates) == 2
    assert candidates[0].tweet_id == "1"
    assert candidates[0].article_url is None
    assert candidates[0].reasons == ["article_word"]
    assert candidates[1].tweet_id == "2"
    assert candidates[1].article_url == "https://x.com/i/article/2056688641448321024"
    assert candidates[1].reasons == ["x_article_url"]


def sample_x_article_payload():
    return [
        {
            "id": "2056691097594925522",
            "created_at": "2026-05-19 06:59:03 -04:00",
            "full_text": "https://t.co/IJPmDDBHcq",
            "screen_name": "aleabitoreddit",
            "name": "Alea",
            "user_id": "1940360837547565056",
            "url": "https://twitter.com/aleabitoreddit/status/2056691097594925522",
            "metadata": {
                "article": {
                    "article_results": {
                        "result": {
                            "rest_id": "2056688641448321024",
                            "title": "SIVE - The CPO Laser Chokepoint for Hyperscalers",
                            "preview_text": "Sivers Photonics is important among $LITE and $COHR.",
                            "summary_text": "- Sivers remains a critical CW laser chokepoint.",
                            "metadata": {"first_published_at_secs": 1779188343},
                            "content_state": {
                                "blocks": [
                                    {"text": " ", "data": {}},
                                    {
                                        "text": "Sivers Photonics maps to $LITE and $COHR.\n\nNo AI rewrite.",
                                        "data": {
                                            "cashtags": [{"text": "LITE"}, {"text": "COHR"}]
                                        },
                                    },
                                    {
                                        "text": "Second block preserves → arrows and numbers 2027.",
                                        "data": {
                                            "urls": [
                                                {
                                                    "expanded_url": "https://example.com/source",
                                                }
                                            ]
                                        },
                                    },
                                ]
                            },
                            "cover_media": {
                                "media_info": {
                                    "original_img_url": "https://pbs.twimg.com/media/cover.jpg"
                                }
                            },
                            "media_entities": [
                                {
                                    "media_info": {
                                        "original_img_url": "https://pbs.twimg.com/media/body.jpg"
                                    }
                                }
                            ],
                        }
                    }
                },
                "legacy": {
                    "entities": {
                        "urls": [
                            {
                                "expanded_url": "http://x.com/i/article/2056688641448321024",
                                "url": "https://t.co/IJPmDDBHcq",
                            }
                        ]
                    }
                },
            },
        }
    ]


def test_parse_x_article_export_payload_cleans_blocks_and_extracts_metadata():
    article = parse_x_article_export_payload(sample_x_article_payload(), filename="sample.json")

    assert article.title == "SIVE - The CPO Laser Chokepoint for Hyperscalers"
    assert article.source_document_id == "https://x.com/i/article/2056688641448321024"
    assert article.url == "https://x.com/i/article/2056688641448321024"
    assert article.author_handle == "aleabitoreddit"
    assert article.parent_tweet_id == "2056691097594925522"
    assert article.published_at is not None
    assert article.metadata["timestamp"]["source"] == "x_article:first_published_at_secs"
    assert len(article.blocks) == 2
    assert "No AI rewrite." in article.body_text
    assert "→ arrows and numbers 2027" in article.body_text
    assert article.metadata["cashtags"] == ["LITE", "COHR"]
    assert "https://example.com/source" in article.metadata["visible_urls"]
    assert article.metadata["media_urls"] == [
        "https://pbs.twimg.com/media/cover.jpg",
        "https://pbs.twimg.com/media/body.jpg",
    ]


def test_x_article_markdown_round_trips_as_distinct_marked_artifact(tmp_path):
    article = parse_x_article_export_payload(sample_x_article_payload(), filename="sample.json")
    markdown = render_x_article_markdown(article, original_filename="sample.json")
    path = tmp_path / "x-article.md"
    path.write_text(markdown, encoding="utf-8")

    parsed = parse_x_article_markdown_file(path)

    assert 'research_memory_type: "x_article_export"' in markdown
    assert parsed.source_document_id == article.source_document_id
    assert parsed.title == article.title
    assert parsed.body_text == article.body_text
    assert parsed.metadata["parent_tweet_url"] == article.parent_tweet_url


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
    assert article.published_at is not None
    assert article.published_at.isoformat() == "2026-05-18T09:20:04-04:00"
    assert article.metadata["timestamp"]["source"] == "frontmatter:published_at"
    assert "Discussion of $AMD" in article.normalized_text
    assert article.raw_payload["raw_markdown"].startswith("---")


def test_parse_markdown_article_file_falls_back_to_filename_for_generic_heading(tmp_path):
    path = tmp_path / "insane_analyst_x_interview.md"
    path.write_text("# Article\n\nInterview body.", encoding="utf-8")

    article = parse_markdown_article_file(path)

    assert article.title == "Insane Analyst X Interview"
    assert article.source_name == "Local Markdown"
    assert article.source_document_id.startswith("markdown:")
    assert article.published_at is None
    assert article.metadata["timestamp"]["source"] == "unknown"


def test_parse_markdown_article_file_uses_visible_date_before_frontmatter(tmp_path):
    path = tmp_path / "article.md"
    path.write_text(
        """---
published_at: 2026-05-18T09:20:04Z
---
Published April 17, 2026 | 2:11AM HKT

Interview body.
""",
        encoding="utf-8",
    )

    article = parse_markdown_article_file(path)

    assert article.published_at is not None
    assert article.published_at.isoformat() == "2026-04-16T18:11:00+00:00"
    assert article.metadata["timestamp"]["source"] == "visible_text"
    assert article.metadata["timestamp"]["raw_value"] == "April 17, 2026 | 2:11AM HKT"


def test_parse_markdown_article_file_uses_filename_date_when_needed(tmp_path):
    path = tmp_path / "article-2026-05-18.md"
    path.write_text("# Article\n\nInterview body.", encoding="utf-8")

    article = parse_markdown_article_file(path)

    assert article.published_at is not None
    assert article.published_at.isoformat() == "2026-05-18T00:00:00+00:00"
    assert article.metadata["timestamp"]["source"] == "filename"


def test_clean_newsletter_plain_text_removes_bloomberg_furniture_and_opinion():
    cleaned, metadata = clean_newsletter_plain_text(
        "\n".join(
            [
                "Read in browser",
                "<https://example.com/browser>",
                "Main factual lead about $NVDA and AI infrastructure.",
                "Bloomberg Opinion",
                "This is a columnist view that should not be searchable.",
                "<https://www.bloomberg.com/opinion/articles/example>",
                "In other AI news",
                "OpenAI committed $300 million to a Singapore lab.",
                "Play Alphadots!",
                "Our daily word puzzle with a plot twist.",
                "One number to start your day",
                "$129 million",
                "The move would likely need toconsider raising rates.",
                "Bill WintersPhotographer: Jason Alden/Bloomberg",
                "More From Bloomberg",
                "Enjoying this newsletter? You might also like another one.",
                "Contact Us <https://www.bloomberg.com/help/>Bloomberg L.P.",
                "731 Lexington Avenue",
            ]
        )
    )

    assert "Main factual lead" in cleaned
    assert "In other AI news" in cleaned
    assert "$129 million" in cleaned
    assert "to consider raising" in cleaned
    assert "Photographer:" not in cleaned
    assert "columnist view" not in cleaned
    assert "Read in browser" not in cleaned
    assert "Play Alphadots" not in cleaned
    assert "More From Bloomberg" not in cleaned
    assert "731 Lexington" not in cleaned
    assert metadata["removed_sections"][0]["reason"] == "opinion"


def test_parse_newsletter_email_file_uses_email_headers_and_clean_body(tmp_path):
    path = tmp_path / "sample.eml"
    message = EmailMessage()
    message["Subject"] = "Markets Daily: Nvidia and the red-hot chip rally"
    message["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    message["Date"] = "Wed, 20 May 2026 10:04:10 +0000"
    message["Message-ID"] = "<sample-newsletter@example.com>"
    message.set_content(
        """Tech Bulls Are Looking to Nvidia for Stocks Revival
Read in browser
<https://www.bloomberg.com/news/newsletters/2026-05-20/tech-bulls>
Bloomberg Opinion
This opinion item should be removed.
One number to start your day
$129 million
More From Bloomberg
Unsubscribe
Bloomberg L.P.
731 Lexington Avenue
"""
    )
    path.write_bytes(message.as_bytes())

    newsletter = parse_newsletter_email_file(path)

    assert newsletter.source_document_id == "<sample-newsletter@example.com>"
    assert newsletter.title == "Markets Daily: Nvidia and the red-hot chip rally"
    assert newsletter.newsletter_name == "Markets Daily"
    assert newsletter.sender_email == "redacted-email@example.invalid"
    assert newsletter.published_at is not None
    assert newsletter.published_at.isoformat() == "2026-05-20T10:04:10+00:00"
    assert newsletter.url == "https://www.bloomberg.com/news/newsletters/2026-05-20/tech-bulls"
    assert "Tech Bulls" in newsletter.body_text
    assert "$129 million" in newsletter.body_text
    assert "opinion item" not in newsletter.body_text
    assert "Unsubscribe" not in newsletter.body_text
    assert newsletter.raw_payload["headers"]["Subject"].startswith("Markets Daily")
    assert "raw_html" not in newsletter.raw_payload
    assert newsletter.raw_text == newsletter.body_text


def test_newsletter_markdown_artifact_round_trips_clean_db_content(tmp_path):
    email_path = tmp_path / "sample.eml"
    message = EmailMessage()
    message["Subject"] = "Evening Briefing: Era of the colossal IPO"
    message["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    message["Date"] = "Wed, 20 May 2026 21:56:04 +0000"
    message["Message-ID"] = "<sample-newsletter@example.com>"
    message.set_content(
        """SpaceX Files, OpenAI Prepares for Hot IPO Summer
Read in browser
<https://www.bloomberg.com/news/newsletters/2026-05-20/spacex-openai>
OpenAI is getting ready. The artificial intelligence firm is preparing an IPO filing.
Contact gabe@example.com for details.
Bloomberg Opinion
This opinion item should be removed.
More From Bloomberg
Unsubscribe
"""
    )
    email_path.write_bytes(message.as_bytes())
    from_email = parse_newsletter_email_file(email_path)
    markdown_path = tmp_path / "sample.md"

    write_newsletter_markdown_file(
        from_email,
        markdown_path,
        original_filename=email_path.name,
    )
    from_markdown = parse_newsletter_markdown_file(markdown_path)
    markdown_text = markdown_path.read_text(encoding="utf-8")

    assert markdown_path.suffix == ".md"
    assert "## Cleaned Body" in markdown_text
    assert "raw_html" not in markdown_text
    assert "gabe@example.com" not in markdown_text
    assert from_markdown.source_document_id == from_email.source_document_id
    assert from_markdown.title == from_email.title
    assert from_markdown.published_at == from_email.published_at
    assert from_markdown.body_text == from_email.body_text
    assert from_markdown.normalized_text == from_email.normalized_text
    assert from_markdown.content_hash == from_email.content_hash


def test_parse_visible_source_timestamp_accepts_report_header_with_timezone():
    timestamp = parse_visible_source_timestamp(
        "EQUITY RESEARCH | April 17, 2026 | 2:11AM HKT The Goldman Sachs Group"
    )

    assert timestamp.value is not None
    assert timestamp.value.isoformat() == "2026-04-16T18:11:00+00:00"
    assert timestamp.raw_value == "April 17, 2026 | 2:11AM HKT"


def test_parse_frontmatter_timestamp_accepts_iso_date():
    timestamp = parse_frontmatter_timestamp({"date": "2026-05-18T09:20:04Z"})

    assert timestamp.value is not None
    assert timestamp.value.isoformat() == "2026-05-18T09:20:04+00:00"
    assert timestamp.source == "frontmatter:date"


def test_parse_filename_timestamp_accepts_undelimited_date():
    timestamp = parse_filename_timestamp(Path("report-20260518.md"))

    assert timestamp.value is not None
    assert timestamp.value.isoformat() == "2026-05-18T00:00:00+00:00"
    assert timestamp.raw_value == "20260518"


def test_parse_pdf_timestamp_accepts_pdf_metadata_format():
    parsed = parse_pdf_timestamp("D:20260416191159Z")

    assert parsed is not None
    assert parsed.isoformat() == "2026-04-16T19:11:59+00:00"


def test_parse_pdf_metadata_timestamp_reports_source_key():
    timestamp = parse_pdf_metadata_timestamp({"CreationDate": "D:20260416191159Z"})

    assert timestamp.value is not None
    assert timestamp.value.isoformat() == "2026-04-16T19:11:59+00:00"
    assert timestamp.source == "pdf_metadata:CreationDate"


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
    assert pdf.metadata["timestamp"]["source"] == "pdf_metadata:CreationDate"
    assert pdf.source_document_id.startswith("pdf:")
    assert pdf.raw_payload["page_count"] == 1
    assert pdf.raw_payload["pdf_metadata"]["Title"] == "Optical Networking"
