"""Deterministic script/language detection for local evidence text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict

DETECTOR_VERSION = "script_language_v3"
LANGUAGE_BUCKETS = ("ko", "ja", "cjk", "mixed_ja_ko", "fr", "latin", "unknown")
TRANSLATABLE_LANGUAGE_BUCKETS = ("ko", "ja", "cjk", "mixed_ja_ko", "fr")
MIN_FOREIGN_WORDS = 5

HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
HIRAGANA_KATAKANA_RE = re.compile(r"[\u3040-\u30ff]")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN_RE = re.compile(r"[A-Za-z]")
SIGNAL_RE = re.compile(r"[\w\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
FRENCH_ACCENT_RE = re.compile(r"[àâçéèêëîïôùûüÿœæÀÂÇÉÈÊËÎÏÔÙÛÜŸŒÆ]")
HANGUL_WORD_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+")
KANA_WORD_RE = re.compile(r"[\u3040-\u30ff]+")
CJK_WORD_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
LATIN_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ']+")
FRENCH_MARKERS = {
    "alors",
    "apres",
    "après",
    "au",
    "aux",
    "avec",
    "cela",
    "ce",
    "ces",
    "cet",
    "cette",
    "comme",
    "dans",
    "de",
    "des",
    "du",
    "elle",
    "elles",
    "en",
    "est",
    "et",
    "etre",
    "être",
    "fait",
    "il",
    "ils",
    "je",
    "la",
    "le",
    "les",
    "leur",
    "leurs",
    "mais",
    "mes",
    "mon",
    "nous",
    "ou",
    "où",
    "par",
    "pas",
    "plus",
    "pour",
    "que",
    "qui",
    "se",
    "ses",
    "sont",
    "sur",
    "tout",
    "tres",
    "très",
    "un",
    "une",
    "vos",
    "votre",
    "vous",
}


@dataclass(frozen=True)
class LanguageDetection:
    bucket: str
    confidence: float
    detector_version: str
    counts: Dict[str, int]

    def to_metadata(self) -> Dict[str, Any]:
        return {
            "bucket": self.bucket,
            "confidence": self.confidence,
            "detector_version": self.detector_version,
            "counts": self.counts,
        }


def count_matches(pattern: re.Pattern[str], text: str) -> int:
    return len(pattern.findall(text))


def signal_length(text: str) -> int:
    return sum(len(match.group(0)) for match in SIGNAL_RE.finditer(text or ""))


def estimated_script_word_count(pattern: re.Pattern[str], text: str) -> int:
    """Estimate word count for scripts where source text may omit spaces."""
    count = 0
    for match in pattern.findall(text or ""):
        if len(match) >= MIN_FOREIGN_WORDS * 2:
            count += max(1, (len(match) + 1) // 2)
        else:
            count += 1
    return count


def french_word_count(text: str) -> int:
    words = [word.strip("'").lower() for word in LATIN_WORD_RE.findall(text or "")]
    marker_words = sum(1 for word in words if word in FRENCH_MARKERS)
    accented_words = sum(1 for word in words if FRENCH_ACCENT_RE.search(word))
    apostrophe_markers = len(
        re.findall(r"\b[ldjcmntsLDJCMNTS]['’][A-Za-zÀ-ÖØ-öø-ÿ]+", text or "")
    )
    return marker_words + accented_words + apostrophe_markers


def is_probably_french(text: str, *, latin_count: int, foreign_words: int) -> bool:
    if latin_count < 12:
        return False
    words = [word.strip("'").lower() for word in LATIN_WORD_RE.findall(text or "")]
    if not words:
        return False
    accent_chars = count_matches(FRENCH_ACCENT_RE, text or "")
    marker_words = sum(1 for word in words if word in FRENCH_MARKERS)
    apostrophe_markers = len(re.findall(r"\b[ldjcmntsLDJCMNTS]['’][A-Za-zÀ-ÖØ-öø-ÿ]+", text or ""))
    if foreign_words < MIN_FOREIGN_WORDS:
        return False
    marker_ratio = foreign_words / max(len(words), 1)
    if len(words) <= 20:
        return marker_ratio >= 0.12
    return (
        (accent_chars >= 1 and marker_words >= 3 and marker_ratio >= 0.06)
        or (marker_words + apostrophe_markers >= MIN_FOREIGN_WORDS and marker_ratio >= 0.08)
    )


def detect_language(text: str, *, detector_version: str = DETECTOR_VERSION) -> LanguageDetection:
    value = text or ""
    hangul = count_matches(HANGUL_RE, value)
    kana = count_matches(HIRAGANA_KATAKANA_RE, value)
    cjk = count_matches(CJK_RE, value)
    latin = count_matches(LATIN_RE, value)
    hangul_words = estimated_script_word_count(HANGUL_WORD_RE, value)
    kana_words = estimated_script_word_count(KANA_WORD_RE, value)
    cjk_words = estimated_script_word_count(CJK_WORD_RE, value)
    japanese_words = kana_words + cjk_words
    french_words = french_word_count(value)
    signal = signal_length(value)

    if hangul and (kana or cjk) and (
        hangul_words >= MIN_FOREIGN_WORDS or japanese_words >= MIN_FOREIGN_WORDS
    ):
        bucket = "mixed_ja_ko"
        bucket_count = hangul + kana + cjk
        foreign_word_count = max(hangul_words, japanese_words)
    elif kana and japanese_words >= MIN_FOREIGN_WORDS:
        bucket = "ja"
        bucket_count = kana + cjk
        foreign_word_count = japanese_words
    elif hangul and hangul_words >= MIN_FOREIGN_WORDS:
        bucket = "ko"
        bucket_count = hangul
        foreign_word_count = hangul_words
    elif cjk and cjk_words >= MIN_FOREIGN_WORDS:
        bucket = "cjk"
        bucket_count = cjk
        foreign_word_count = cjk_words
    elif is_probably_french(value, latin_count=latin, foreign_words=french_words):
        bucket = "fr"
        bucket_count = max(french_words, 1)
        foreign_word_count = french_words
    elif latin:
        bucket = "latin"
        bucket_count = latin
        foreign_word_count = 0
    else:
        bucket = "unknown"
        bucket_count = 0
        foreign_word_count = 0

    confidence = round(bucket_count / signal, 4) if signal else 0.0
    return LanguageDetection(
        bucket=bucket,
        confidence=confidence,
        detector_version=detector_version,
        counts={
            "hangul": hangul,
            "kana": kana,
            "cjk": cjk,
            "latin": latin,
            "hangul_words": hangul_words,
            "kana_words": kana_words,
            "cjk_words": cjk_words,
            "japanese_words": japanese_words,
            "french_words": french_words,
            "foreign_words": foreign_word_count,
            "min_foreign_words": MIN_FOREIGN_WORDS,
            "signal": signal,
        },
    )


def is_translatable_bucket(bucket: str | None) -> bool:
    return bool(bucket in TRANSLATABLE_LANGUAGE_BUCKETS)
