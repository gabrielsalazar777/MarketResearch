from research_memory.language import detect_language, is_translatable_bucket


def test_detects_korean_hangul():
    detection = detect_language("삼성전자와 SK하이닉스 반도체 수요가 강합니다")

    assert detection.bucket == "ko"
    assert is_translatable_bucket(detection.bucket)


def test_detects_japanese_kana():
    detection = detect_language("半導体需要がかなり強いです")

    assert detection.bucket == "ja"
    assert is_translatable_bucket(detection.bucket)


def test_detects_cjk_only_text():
    detection = detect_language("半導体需要急増利益率改善")

    assert detection.bucket == "cjk"
    assert is_translatable_bucket(detection.bucket)


def test_detects_mixed_japanese_korean_signal():
    detection = detect_language("삼성 半導体 수요가 強い")

    assert detection.bucket == "mixed_ja_ko"


def test_detects_latin_and_unknown():
    assert detect_language("AMD data center revenue up").bucket == "latin"
    assert detect_language("12345 !!!").bucket == "unknown"
