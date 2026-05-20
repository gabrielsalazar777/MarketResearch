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
