from research_memory.quality import score_document_quality


def test_google_cloud_joke_commentary_scores_as_noise():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": "Google Cloud will supply compute to everyone except GDM LOL",
            "url": "https://twitter.com/zephyr_z9/status/123",
        },
        mention_count=0,
    )

    assert decision.quality_label == "noise"
    assert decision.negative_count >= 3
    assert decision.positive_count == 0


def test_short_ticker_link_is_not_noise():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": "$AMD https://example.com",
            "url": "https://example.com",
        },
        mention_count=1,
    )

    assert decision.quality_label != "noise"


def test_url_only_tweet_scores_low_signal_not_normal():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": "https://t.co/S11vn4AWjQ",
        },
        mention_count=0,
    )

    assert decision.quality_label == "low_signal"
    assert any(reason["rule"] == "link_or_media_only_tweet" for reason in decision.reasons)
    assert not any(reason["rule"] == "has_numeric_detail" for reason in decision.reasons)


def test_reaction_link_only_tweet_scores_as_noise():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": "LOL https://t.co/aCZoH4mWc4",
        },
        mention_count=0,
    )

    assert decision.quality_label == "noise"


def test_url_digits_do_not_count_as_numeric_detail():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": "Interesting chart https://t.co/UEmTkHJ19Z",
        },
        mention_count=0,
    )

    assert not any(reason["rule"] == "has_numeric_detail" for reason in decision.reasons)


def test_short_no_entity_link_commentary_with_number_scores_low_signal():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": "5 months late https://t.co/xcFGUDlfrS",
        },
        mention_count=0,
    )

    assert decision.quality_label == "low_signal"


def test_social_personal_numeric_tweet_scores_low_signal():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": (
                "Great update, now we know how many of our followers are active. "
                "92% is insane! Drop me your best gif in the comments "
                "https://t.co/1Wg5Ge0exP"
            ),
        },
        mention_count=0,
    )

    assert decision.quality_label == "low_signal"


def test_social_words_do_not_downrank_long_form_documents():
    decision = score_document_quality(
        {
            "document_type": "newsletter_email",
            "title": "Markets Daily",
            "normalized_text": (
                "Markets opened stronger as semiconductor demand expanded 18 percent "
                "while management comments pointed to higher data center investment. "
                "The report also noted followers of the sector are watching supply."
            ),
        },
        mention_count=1,
    )

    assert decision.quality_label == "normal"


def test_long_sourced_numeric_item_scores_normal():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": (
                "$AMD posted a 22 percent data center revenue increase while management "
                "said MI300 demand remains supply constrained into the next quarter "
                "https://example.com/source"
            ),
            "url": "https://example.com/source",
        },
        mention_count=1,
    )

    assert decision.quality_label == "normal"


def test_meaningful_korean_tweet_does_not_score_as_noise():
    decision = score_document_quality(
        {
            "document_type": "tweet",
            "normalized_text": (
                "반도체수요가예상보다강하고고객사재고조정이마무리되면서"
                "하반기메모리가격상승가능성이커지고있습니다"
            ),
        },
        mention_count=0,
    )

    assert decision.quality_label != "noise"
    assert any(reason["rule"] == "meaningful_non_english_length" for reason in decision.reasons)
