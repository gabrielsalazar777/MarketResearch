from research_memory.language import detect_language, is_translatable_bucket


def test_detects_korean_hangul():
    detection = detect_language("삼성전자와 SK하이닉스 반도체 수요가 강합니다")

    assert detection.bucket == "ko"
    assert is_translatable_bucket(detection.bucket)


def test_detects_japanese_kana():
    detection = detect_language("半導体 需要 が かなり 強い です 利益率 も 改善")

    assert detection.bucket == "ja"
    assert is_translatable_bucket(detection.bucket)


def test_detects_cjk_only_text():
    detection = detect_language("半導体需要急増利益率改善")

    assert detection.bucket == "cjk"
    assert is_translatable_bucket(detection.bucket)


def test_detects_mixed_japanese_korean_signal():
    detection = detect_language("삼성전자와 하이닉스 반도체 수요가 강하고 半導体 需要 が かなり 強い です")

    assert detection.bucket == "mixed_ja_ko"


def test_detects_latin_and_unknown():
    assert detect_language("AMD data center revenue up").bucket == "latin"
    assert detect_language("12345 !!!").bucket == "unknown"


def test_detects_french_without_treating_english_as_translatable_latin():
    french = detect_language(
        "Ceci est une note sur les semi-conducteurs, avec des détails sur la demande."
    )
    english = detect_language("This is a note about semiconductors with demand details.")

    assert french.bucket == "fr"
    assert is_translatable_bucket(french.bucket)
    assert english.bucket == "latin"
    assert not is_translatable_bucket(english.bucket)


def test_long_english_chunk_with_a_few_accents_is_not_french():
    text = (
        "Want to work at Anthropic? Job ads frequently mention elite resumes and "
        "large compensation packages. Candidates often polish their résumé and "
        "discuss café meetings, but the broader article is ordinary English "
        "market commentary about AI jobs, hiring pressure, and startup funding. "
        "The passage keeps going with English-language details about investors, "
        "data centers, and software demand without switching into French."
    )

    assert detect_language(text).bucket == "latin"


def test_short_foreign_snippets_below_five_word_threshold_are_not_translatable():
    assert detect_language("진심으로 축하").bucket == "unknown"
    assert detect_language("素晴らしい要約").bucket == "unknown"
    assert detect_language("résumé café").bucket == "latin"


def test_mixed_foreign_words_must_have_five_in_one_language():
    detection = detect_language("삼성 반도체 半導体 需要 強い")

    assert detection.bucket == "unknown"
    assert not is_translatable_bucket(detection.bucket)
