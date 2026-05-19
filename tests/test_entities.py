from research_memory.entities import extract_cashtags, normalize_ticker, unique_tickers


def test_extract_cashtags_preserves_offsets_and_normalizes():
    text = "Debt watch: $CRWV vs $NBIS. Not cash$FLOW or $bad."

    mentions = extract_cashtags(text)

    assert [mention.ticker for mention in mentions] == ["CRWV", "NBIS"]
    assert [mention.mention_text for mention in mentions] == ["$CRWV", "$NBIS"]
    assert text[mentions[0].start_index : mentions[0].end_index] == "$CRWV"


def test_normalize_ticker_accepts_plain_or_cashtag():
    assert normalize_ticker("$amd") == "AMD"
    assert normalize_ticker("nbis") == "NBIS"


def test_unique_tickers_sorts_mentions():
    mentions = extract_cashtags("$NBIS $CRWV $NBIS")

    assert unique_tickers(mentions) == ["CRWV", "NBIS"]
