from research_memory.cleaning import clean_tweet_records, normalize_text, split_text_chunks


def test_normalize_text_collapses_whitespace_and_keeps_symbols():
    assert normalize_text("  Hello\n\n$AMD\tworld  ") == "Hello $AMD world"


def test_normalize_text_removes_postgres_unsafe_nul_bytes():
    assert normalize_text("optical\x00networking") == "opticalnetworking"


def test_clean_tweet_records_keeps_current_shape_fields():
    payload = [
        {
            "id": "1",
            "created_at": "2026-05-18 09:20:04 -04:00",
            "full_text": "Hello\n$AMD",
            "screen_name": "example",
            "ignored": "drop",
        }
    ]

    cleaned = clean_tweet_records(payload)

    assert cleaned == [
        {
            "id": "1",
            "created_at": "2026-05-18 09:20:04 -04:00",
            "full_text": "Hello\n$AMD",
            "screen_name": "example",
            "name": None,
            "user_id": None,
            "in_reply_to": None,
            "retweeted_status": None,
            "quoted_status": None,
            "favorite_count": None,
            "retweet_count": None,
            "bookmark_count": None,
            "quote_count": None,
            "reply_count": None,
            "views_count": None,
            "url": None,
            "normalized_text": "Hello $AMD",
        }
    ]


def test_split_text_chunks_keeps_long_articles_in_order():
    text = "Para one.\nPara two is longer.\nPara three."

    chunks = split_text_chunks(text, max_chars=20)

    assert chunks == ["Para one.", "Para two is longer.", "Para three."]
